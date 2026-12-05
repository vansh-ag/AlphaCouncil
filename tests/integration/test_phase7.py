"""Disposable SQLite, mocked LLMs and real local SSE transport."""

import asyncio
import json
import os
import socket
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
import uvicorn
from alembic import command
from alembic.config import Config
from test_council_api import FULL, REQUEST, STAMP, SyntheticProvider

from backend.config import PROJECT_ROOT, Settings
from backend.db.jobs import JobRepository
from backend.db.runs import RunRepository
from backend.db.schema import events, snapshots
from backend.db.session import Database, DatabaseError
from backend.llm.budget import Ledger
from backend.main import create_app
from backend.schemas.llm import LLMRequest
from scripts.check_database import backup

ROOT = "/api/v1"
pytestmark = pytest.mark.asyncio


def migrate(settings, direction="upgrade"):
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["database_url"] = settings.database_url
    if direction == "upgrade":
        command.upgrade(config, "head")
    else:
        command.downgrade(config, "base")


@pytest_asyncio.fixture
async def settings(tmp_path, monkeypatch):
    from backend.db.runs import utc

    monkeypatch.setattr("backend.db.jobs.utc", lambda: utc(STAMP))
    config = Settings(
        _env_file=None,
        database_enabled=True,
        database_url=f"sqlite+aiosqlite:///{tmp_path.as_posix()}/test.db",
        job_max_queued_runs=1,
        job_shutdown_grace_seconds=0.1,
        sse_heartbeat_interval_seconds=0.05,
        sse_max_connections=1,
        sse_replay_batch_size=2,
        **FULL,
    )
    await asyncio.to_thread(migrate, config)
    return config


@asynccontextmanager
async def running(settings, *, socket_http=False):
    app = create_app(settings)
    fake = SyntheticProvider()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(fake.transport)) as upstream,
    ):
        app.state.council_engine.now = lambda: STAMP
        research = app.state.research_engine
        research.analytics.profile = fake.profile
        for adapter in research.adapters.values():
            adapter.client = upstream
        if not socket_http:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                yield app, fake, client
            return
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", int(os.getenv("PHASE7_SMOKE_PORT", "0"))))
            address = listener.getsockname()
            server = uvicorn.Server(
                uvicorn.Config(app, lifespan="off", log_level="error", ws="none")
            )
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        if task.done():
                            await task
                        await asyncio.sleep(0.01)
                async with httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{address[1]}", trust_env=False
                ) as client:
                    yield app, fake, client
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, 10)
        with socket.socket() as probe:
            probe.settimeout(0.2)
            assert probe.connect_ex(address) != 0


async def terminal(client, url, desired):
    async with asyncio.timeout(10):
        while True:
            row = (await client.get(url)).json()
            if row["status"] in desired:
                return row
            await asyncio.sleep(0.01)


def progress(content):
    return [json.loads(line[6:]) for line in content.splitlines() if line.startswith("data: ")]


async def test_migrations_integrity_lock_backup_and_restore(settings, tmp_path):
    await asyncio.to_thread(migrate, settings)
    config = settings.model_copy(update={"database_busy_timeout_ms": 100})
    db = Database(config)
    try:
        await db.verify()
        repository = JobRepository(db, RunRepository(db))
        original_job = await repository.submit("research", REQUEST, "fixture", "backup", 2)
        async with db.transaction() as connection:
            assert await connection.scalar(sa.text("PRAGMA foreign_keys")) == 1
            assert await connection.scalar(sa.text("PRAGMA journal_mode")) == "wal"
        with pytest.raises(DatabaseError):
            async with db.transaction(write=True) as connection:
                await connection.execute(
                    events.insert().values(
                        job_id="missing",
                        sequence=1,
                        type="JOB_STARTED",
                        stage="RUNNING",
                        created_at=STAMP.isoformat(),
                        metadata={},
                    )
                )
        async with db.transaction(write=True) as connection:
            with pytest.raises(DatabaseError, match="lock"):
                async with db.transaction(write=True):
                    pass
            assert await connection.scalar(sa.select(sa.func.count()).select_from(events)) == 1
        dest = tmp_path / "backup.db"
        await asyncio.to_thread(backup, settings, dest)
        restored = Settings(database_url=f"sqlite+aiosqlite:///{dest.as_posix()}")
        restore_db = Database(restored)
        try:
            await restore_db.verify()
            restored_repo = JobRepository(restore_db, RunRepository(restore_db))
            assert (await restored_repo.get(original_job.id)).status == "QUEUED"
        finally:
            await restore_db.close()
        with pytest.raises(FileExistsError):
            await asyncio.to_thread(backup, settings, dest)
    finally:
        await db.close()
    await asyncio.to_thread(migrate, settings, "downgrade")
    new_db = Database(settings)
    try:
        with pytest.raises(DatabaseError, match="alembic upgrade"):
            await new_db.verify()
    finally:
        await new_db.close()
    await asyncio.to_thread(migrate, settings)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        pass


async def test_durable_council_over_socket_and_replay_after_restart(settings):
    async with running(settings, socket_http=True) as (app, fake, client):
        fake.wait = asyncio.Event()
        submit = await client.post(
            ROOT + "/jobs/council", json=REQUEST, headers={"Idempotency-Key": "council-once"}
        )
        assert submit.status_code == 202, submit.text
        job = submit.json()
        assert job["status"] == "QUEUED"
        async with asyncio.timeout(10):
            while not fake.started.is_set():
                status = (await client.get(job["status_url"])).json()
                assert status["status"] in {"QUEUED", "RUNNING"}, status
                await asyncio.sleep(0.01)
        assert (await client.get(job["status_url"])).json()["status"] == "RUNNING"
        async with asyncio.timeout(8), client.stream("GET", job["events_url"]) as streamed:
            assert streamed.headers["content-type"].startswith("text/event-stream")
            lines = streamed.aiter_lines()
            async for line in lines:
                if line == ": heartbeat":
                    break
            else:
                pytest.fail("SSE closed before its heartbeat")
            async with client.stream("GET", job["events_url"]) as limited:
                assert limited.status_code == 429
        assert (await client.get(job["status_url"])).json()["status"] == "RUNNING"
        fake.wait.set()
        done = await terminal(client, job["status_url"], {"COMPLETED", "FAILED"})
        result = (await client.get(job["result_url"])).json()
        assert done["status"] == "COMPLETED", done
        assert len(fake.calls) == 5 and result["final_signal"] == "HOLD"
        transcript = (await client.get(f"{ROOT}/council/runs/{result['run_id']}/transcript")).json()
        assert transcript == result["transcript"]
        data = (await client.get(job["events_url"])).text
        timeline = progress(data)
        assert [row["sequence"] for row in timeline] == list(range(1, len(timeline) + 1))
        assert timeline[-1]["type"] == "JOB_COMPLETED"
        assert "synthetic-council-key" not in data
        usage = (await client.get(ROOT + "/usage/summary", params={"job_id": job["job_id"]})).json()
        assert usage["dispatched_attempts"] == usage["reserved_attempts"] == 5
        assert usage["reported_token_totals"]["reasoning_tokens"] == 60
        assert Decimal(usage["estimated_cost_usd"]) == Decimal("0.00145")
        assert usage["actual_billed_usd"] is None
        assert (await client.post(job["status_url"] + "/cancel")).status_code == 409
        evidence_url = ROOT + "/research/evidence/" + result["snapshot_id"]
        original = (await client.get(evidence_url)).json()
        council_history = (
            await client.get(
                ROOT + "/council/history",
                params={"symbol": "SYNT", "provider": "gemini", "signal": "HOLD", "limit": 1},
            )
        ).json()
        assert council_history["items"][0]["id"] == result["run_id"]
        assert "transcript" not in council_history["items"][0]
        assert (await client.get(ROOT + "/jobs")).json()[0]["job_id"] == job["job_id"]
        assert (await client.get(ROOT + "/research/history")).json() == {
            "items": [],
            "next_cursor": None,
        }
        research = await client.post(ROOT + "/jobs/research", json=REQUEST)
        assert research.status_code == 202
        research_job = research.json()
        assert (await terminal(client, research_job["status_url"], {"COMPLETED", "FAILED"}))[
            "status"
        ] == "COMPLETED"
        assert (await client.get(research_job["result_url"])).json()["status"] == "complete"
        assert (await client.get("/openapi.json")).json()["paths"].keys() >= {
            ROOT + "/research/history",
            ROOT + "/council/history",
            ROOT + "/usage/summary",
        }
        manager = app.state.jobs
    assert manager.worker.done() and manager.repo.db.engine.pool.checkedout() == 0
    async with running(settings) as (_, fake, client):
        assert (await client.get(evidence_url)).json() == original
        assert (await client.get(job["result_url"])).json() == result
        assert (await client.get(ROOT + "/council/latest")).json() == result
        replay = await client.get(job["events_url"], headers={"Last-Event-ID": timeline[2]["id"]})
        assert progress(replay.text) == timeline[3:]
        duplicate = await client.post(
            ROOT + "/jobs/council", json=REQUEST, headers={"Idempotency-Key": "council-once"}
        )
        assert duplicate.json()["job_id"] == job["job_id"] and not fake.calls
        assert (
            await client.get(job["events_url"], headers={"Last-Event-ID": str(uuid4()) + ":1"})
        ).status_code == 400


async def test_queue_idempotency_cancellation_and_unknown_usage(settings):
    async with running(settings) as (_app, fake, client):
        fake.wait = asyncio.Event()
        first = (await client.post(ROOT + "/jobs/council", json=REQUEST)).json()
        async with asyncio.timeout(10):
            await fake.started.wait()
        headers = {"Idempotency-Key": "queued"}
        a, b = await asyncio.gather(
            *(client.post(ROOT + "/jobs/research", json=REQUEST, headers=headers) for _ in range(2))
        )
        assert a.json()["job_id"] == b.json()["job_id"]
        conflict = await client.post(
            ROOT + "/jobs/research", json={**REQUEST, "force_refresh": True}, headers=headers
        )
        assert conflict.status_code == 409
        assert (await client.post(ROOT + "/jobs/research", json=REQUEST)).status_code == 429
        queued = a.json()
        assert (await client.post(queued["status_url"] + "/cancel")).json()["status"] == "CANCELLED"
        stop = await client.post(first["status_url"] + "/cancel")
        assert stop.json()["status"] == "CANCELLATION_REQUESTED"
        await terminal(client, first["status_url"], {"CANCELLED"})
        usage = (
            await client.get(ROOT + "/usage/summary", params={"job_id": first["job_id"]})
        ).json()
        assert usage["uncertain_attempts"] >= 1
        assert usage["reserved_attempts"] == 5 and usage["estimated_cost_usd"] is None
        assert all(stage == "OPENING_ANALYSES" for stage, _, _ in fake.calls)


async def test_restart_recovers_queued_and_preserves_interrupted(settings):
    db = Database(settings)
    repo = JobRepository(db, RunRepository(db))
    try:
        prior = await repo.submit("council", REQUEST, "first", None, 2)
        active = await repo.claim("previous-process")
        queued = await repo.submit("council", REQUEST, "second", None, 2)
        assert active.id == prior.id
        run_id = str(uuid4())
        assert await repo.reserve(
            run_id,
            active.id,
            Ledger(40000, Decimal(".1"), 8),
            date(2026, 12, 2),
            1000,
            Decimal(".01"),
            1,
            None,
        )
        await repo.dispatch(
            run_id,
            active.id,
            "gemini",
            LLMRequest(
                model=REQUEST["model"], system="ignored", evidence="ignored", output_limit=100
            ),
            "OPENING_ANALYSES",
            "bull",
            1,
            "initial",
        )
        await repo.progress(
            active.id,
            "STAGE_VALIDATED",
            "OPENINGS",
            partial={"opening": "synthetic validated record"},
        )
    finally:
        await db.close()
    async with running(settings) as (_app, fake, client):
        await terminal(client, ROOT + "/jobs/" + queued.id, {"COMPLETED"})
        old = (await client.get(ROOT + "/jobs/" + active.id)).json()
        assert old["status"] == "INTERRUPTED"
        partial = (await client.get(old["result_url"])).json()
        assert partial["partial"]["opening"] == "synthetic validated record"
        usage = (await client.get(ROOT + "/usage/summary", params={"job_id": active.id})).json()
        assert usage["uncertain_attempts"] == usage["reserved_attempts"] == 1
        assert len(fake.calls) == 5


async def test_news_impact_history_snapshot_dedup_and_integrity(settings, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return STAMP.astimezone(tz)

    monkeypatch.setattr("backend.research.service.datetime", Clock)
    async with running(settings) as (app, fake, client):
        news = app.state.news_engine
        news.clock = news.collector.clock = app.state.impact_engine.clock = lambda: STAMP

        def rss(request):
            assert request.url.host == "www.livemint.com"
            return httpx.Response(
                200, content=b"<rss><channel/></rss>", headers={"Content-Type": "text/xml"}
            )

        news.enabled["google_rss"] = news.enabled["gdelt"] = False
        from backend.news_engine.sources import FEEDS

        news.settings = settings.model_copy(update={"news_feeds": ("mint_markets",)})
        assert FEEDS["mint_markets"].enabled
        async with httpx.AsyncClient(transport=httpx.MockTransport(rss)) as discovery:
            news.collector.network.client = discovery
            created = await client.post(ROOT + "/news/run", json={"providers": ["publisher_rss"]})
        assert created.status_code == 200, created.text
        news_run = created.json()
        mapped = await client.post(ROOT + "/impact/run", json={"news_run_id": news_run["run_id"]})
        assert mapped.status_code == 200, mapped.text
        impact_run = mapped.json()
        request = {
            **REQUEST,
            "news_run_id": news_run["run_id"],
            "impact_run_id": impact_run["run_id"],
            "force_refresh": True,
        }
        results = [
            (await client.post(ROOT + "/research/run", json=request)).json() for _ in range(2)
        ]
        assert all(row["status"] == "complete" for row in results), results
        assert len(fake.calls) == 4 and results[0]["snapshot_id"] == results[1]["snapshot_id"]
        assert results[0]["run_id"] != results[1]["run_id"]
    async with running(settings) as (app, fake, client):
        assert (await client.get(ROOT + "/news/latest")).json() == news_run
        assert (await client.get(ROOT + "/impact/latest")).json() == impact_run
        filters = {
            "limit": 1,
            "security_id": "INE002Z01015",
            "horizon": "medium_term",
            "status": "complete",
            "start": STAMP.isoformat(),
            "end": STAMP.isoformat(),
        }
        first = (await client.get(ROOT + "/research/history", params=filters)).json()
        second = (
            await client.get(
                ROOT + "/research/history", params={**filters, "cursor": first["next_cursor"]}
            )
        ).json()
        assert len(first["items"]) == len(second["items"]) == 1 and second["next_cursor"] is None
        assert {first["items"][0]["id"], second["items"][0]["id"]} == {r["run_id"] for r in results}
        snapshot_id = results[0]["snapshot_id"]
        assert (
            await client.get(ROOT + "/research/runs/" + results[0]["run_id"])
        ).json() == results[0]
        url = ROOT + "/research/evidence/" + snapshot_id
        assert (await client.get(url)).json()["content_hash"] == snapshot_id
        assert (await client.get(ROOT + "/research/runs/" + str(uuid4()))).status_code == 404
        assert (await client.get(ROOT + "/research/runs/invalid")).status_code == 422
        assert (
            await client.get(
                ROOT + "/research/history", headers={"Origin": "https://external.test"}
            )
        ).status_code == 403
        async with app.state.jobs.repo.db.transaction(write=True) as connection:
            assert await connection.scalar(sa.select(sa.func.count()).select_from(snapshots)) == 1
            payload = await connection.scalar(
                sa.select(snapshots.c.payload).where(snapshots.c.id == snapshot_id)
            )
            edited = json.loads(payload)
            edited["name"] = "tampered"
            await connection.execute(
                snapshots.update()
                .where(snapshots.c.id == snapshot_id)
                .values(payload=json.dumps(edited))
            )
        assert (await client.get(url)).status_code == 503
        assert not fake.calls


async def test_durable_daily_reservations_gate_jobs_and_synchronous_inference(settings):
    async with running(settings) as (_app, fake, client):
        response = await client.post(ROOT + "/council/run", json=REQUEST)
        assert response.status_code == 200 and response.json()["state"] == "COMPLETED"
        usage = (await client.get(ROOT + "/usage/summary")).json()
        assert len(fake.calls) == usage["reserved_attempts"] == 5
        daily_limit = Decimal(usage["reserved_cost_usd"])
        assert daily_limit > 0
    config = settings.model_copy(update={"llm_daily_budget_usd": daily_limit})
    async with running(config) as (_app, fake, client):
        job = (await client.post(ROOT + "/jobs/council", json=REQUEST)).json()
        done = await terminal(client, job["status_url"], {"ABSTAINED", "FAILED"})
        assert done["status"] == "ABSTAINED" and done["failure"] == "workflow_budget_exhausted"
        result = (await client.get(job["result_url"])).json()
        assert result["final_signal"] == "INSUFFICIENT_EVIDENCE"
        assert not fake.calls
        assert (await client.get(ROOT + "/usage/summary")).json()["reserved_attempts"] == 5


async def test_shutdown_stops_active_generation_and_does_not_replay_it(settings):
    async with running(settings) as (app, fake, client):
        fake.wait = asyncio.Event()
        job = (await client.post(ROOT + "/jobs/council", json=REQUEST)).json()
        async with asyncio.timeout(10):
            await fake.started.wait()
        manager = app.state.jobs
    assert manager.worker.done() and not fake.pending
    async with running(settings) as (_app, next_provider, client):
        resumed = (await client.get(job["status_url"])).json()
        assert resumed["status"] == "INTERRUPTED" and resumed["failure"] == "worker_stopped"
        assert resumed["snapshot_id"]
        audit = (await client.get(ROOT + "/usage/summary", params={"job_id": job["job_id"]})).json()
        assert audit["uncertain_attempts"] >= 1 and audit["reserved_attempts"] == 5
        assert not next_provider.calls


async def test_diagnostic_mode_cannot_dispatch_unaccounted_inference(settings):
    config = settings.model_copy(update={"database_enabled": False})
    async with running(config) as (_app, fake, client):
        response = await client.post(ROOT + "/council/run", json=REQUEST)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "database_required"
        assert (await client.post(ROOT + "/jobs/research", json=REQUEST)).status_code == 503
        assert not fake.calls
