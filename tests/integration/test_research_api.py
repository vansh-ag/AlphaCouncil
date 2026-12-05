"""Research API, independent provider calls and bounded cache behavior."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from backend.config import Settings
from backend.llm.budget import Ledger
from backend.main import create_app
from backend.market_data.base import MarketDataError
from backend.schemas.analytics import Profile

DATA = Path(__file__).parents[1] / "fixtures" / "llm" / "profile.json"
ROOT = "/api/v1"
KEY = "NSE_EQ|INE002Z01015"
MODEL = "gemini-3.5-flash-lite"
FIXED = {"instrument_key": KEY, "model": MODEL, "as_of": "2026-12-02T22:00:00+05:30"}


def answer(payload, role):
    rows = json.loads(payload["input"])["evidence"]
    row = next(row for row in rows if row[0].startswith("FUND-"))
    meta = next(row[0] for row in rows if row[6] == "limitation")
    fact = {
        "section": "fundamental",
        "kind": "fact",
        "text": row[1],
        "evidence_ids": [row[0]],
        "value": row[2],
        "unit": row[3],
        "period": row[4],
        "operation": None,
    }
    conditional = {
        "kind": "interpretation",
        "evidence_ids": [meta],
        "value": None,
        "unit": None,
        "period": None,
        "operation": None,
    }
    return {
        "role": role,
        "status": "analysis",
        "horizon": "medium_term",
        "summary": "Reported earnings may support a bounded thesis.",
        "conviction": "low",
        "missing_information": [meta],
        "claims": [
            fact,
            {
                **conditional,
                "section": "counterevidence",
                "text": "The missing quote may restrict valuation.",
            },
            {
                **conditional,
                "section": "invalidation",
                "text": "The thesis could weaken if earnings decline.",
            },
        ],
    }


class Harness:
    def __init__(self, **overrides):
        self.requests = []
        self.mode = {}
        self.flags = {"empty": False}
        self.settings = Settings(
            _env_file=None,
            **{
                "google_api_key": SecretStr("offline-fixture-credential"),
                "llm_enable_live_inference": True,
                **overrides,
            },
        )
        self.app = create_app(self.settings)

    async def profile(self, key, as_of, scope, historical, news_id, impact_id):
        if key == "NSE_EQ|invalid":
            raise MarketDataError("instrument_not_found")
        value = Profile.model_validate_json(DATA.read_bytes())
        value.as_of = as_of
        if self.flags["empty"]:
            value.fundamentals.metrics = []
        if news_id:
            value.quality.warnings += ("retained_news_run_unavailable",)
        if impact_id:
            value.quality.warnings += ("retained_impact_run_unavailable",)
        return value

    async def mock(self, req):
        assert req.url.host == "generativelanguage.googleapis.com"
        assert req.headers["x-goog-api-key"] == "offline-fixture-credential"
        if req.method == "GET":
            return httpx.Response(200, json={"name": f"models/{MODEL}"})
        payload = json.loads(req.content)
        role = "bull" if payload["system_instruction"].startswith("Role: bull.") else "bear"
        self.requests.append((role, payload))
        await asyncio.sleep(0.015)  # Keep both initial calls in flight in the same run.
        case = self.mode.get(role)
        if isinstance(case, list):
            case = case.pop(0) if case else None
        if case == "retry":
            return httpx.Response(
                429, headers={"Retry-After": "0"}, json={"error": {"message": "secret"}}
            )
        if case == "fail":
            return httpx.Response(403, json={"error": {"message": "offline-fixture-credential"}})
        content = "malformed" if case == "malformed" else json.dumps(answer(payload, role))
        if case == "escaped_secret":
            output = answer(payload, role)
            output["summary"] = "The evidence may identify offline-fixture-credential."
            content = json.dumps(output).replace("offline-fixture", r"\u006f" + "ffline-fixture")
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "status": "completed",
                "id": f"result_{role}",
                "steps": [{"type": "model_output", "content": [{"type": "text", "text": content}]}],
                "usage": {
                    "total_input_tokens": 200,
                    "total_output_tokens": 80,
                    "total_cached_tokens": 0,
                    "total_thought_tokens": 12,
                    "total_tokens": 292,
                },
            },
        )


@pytest.fixture
def harness(monkeypatch):
    from contextlib import asynccontextmanager

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat("2026-12-03T00:00:00+05:30").astimezone(tz)

    monkeypatch.setattr("backend.research.service.datetime", Clock)

    @asynccontextmanager
    async def opened(**options):
        host = Harness(**options)
        async with (
            host.app.router.lifespan_context(host.app),
            httpx.AsyncClient(transport=httpx.MockTransport(host.mock)) as upstream,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=host.app),
                base_url="http://127.0.0.1",
            ) as local,
        ):
            engine = host.app.state.research_engine
            engine.audit_required = False
            monkeypatch.setattr(engine.analytics, "profile", host.profile)
            engine.adapters["gemini"].client = upstream
            engine.adapters["openai"].client = upstream
            yield host, local

    return opened


@pytest.mark.asyncio
async def test_research_routes_independence_coalescing_and_cache(harness):
    async with harness() as (host, client):
        assert Ledger.from_settings(host.settings, None).max_attempts == 3
        paths = host.app.openapi()["paths"]
        legacy = [
            p
            for p in paths
            if not p.startswith(("/api/v1/council/", "/api/v1/jobs", "/api/v1/usage/"))
            and p != "/api/v1/research/history"
        ]
        assert len(legacy) == 33
        assert (await client.get(f"{ROOT}/health")).status_code == 200
        assert (await client.get(f"{ROOT}/research/latest")).status_code == 404
        providers = (await client.get(f"{ROOT}/llm/providers")).json()
        assert providers[0]["default"] and providers[0]["availability"] == "not_tested"
        models = (await client.get(f"{ROOT}/llm/models", params={"provider": "gemini"})).json()
        assert models[0]["model"] == MODEL and models[0]["pricing"]["output_per_million"] == "2.50"
        both = await asyncio.gather(
            *(client.post(f"{ROOT}/research/run", json=FIXED) for _ in range(2))
        )
        first, two = sorted(
            (row.json() for row in both),
            key=lambda row: row["diagnostics"]["cache_status"],
            reverse=True,
        )
        assert all(row.status_code == 200 for row in both), [row.text for row in both]
        assert first["status"] == "complete" and first["run_id"] == two["run_id"]
        assert {row["diagnostics"]["cache_status"] for row in (first, two)} == {"new", "coalesced"}
        assert first["bull"]["role"] == "bull" and first["bear"]["role"] == "bear"
        assert first["diagnostics"]["usage"]["total_tokens"] == 584
        assert first["diagnostics"]["usage_by_model"][f"gemini/{MODEL}"]["reasoning_tokens"] == 24
        assert first["diagnostics"]["cost"]["actual_billed_usd"] is None
        assert len(host.requests) == 2
        bull, bear = [
            entry[1] for entry in sorted(host.requests, key=lambda entry: entry[0], reverse=True)
        ]
        assert (
            bull["input"] == bear["input"]
            and bull["system_instruction"] != bear["system_instruction"]
        )
        assert "snapshot_hash" in bull["input"] and "candles" not in bull["input"]
        assert "offline-fixture-credential" not in str(first)
        run_id, snapshot_id = first["run_id"], first["snapshot_id"]
        for path in (f"runs/{run_id}", "latest"):
            assert (await client.get(f"{ROOT}/research/{path}")).json()["run_id"] == run_id
        assert (await client.get(f"{ROOT}/research/evidence/{snapshot_id}")).json()[
            "content_hash"
        ] == snapshot_id
        cached = (await client.post(f"{ROOT}/research/run", json=FIXED)).json()
        assert cached["diagnostics"]["cache_status"] == "cached" and len(host.requests) == 2
        fresh = (
            await client.post(f"{ROOT}/research/run", json={**FIXED, "force_refresh": True})
        ).json()
        assert fresh["run_id"] != run_id and len(host.requests) == 4
        changed = {**FIXED, "as_of": "2026-12-02T22:01:00+05:30"}
        different = (await client.post(f"{ROOT}/research/run", json=changed)).json()
        assert different["snapshot_hash"] != snapshot_id and len(host.requests) == 6


@pytest.mark.asyncio
async def test_abstention_missing_credentials_runs_expiry_and_bad_requests(harness, monkeypatch):
    async with harness(google_api_key=None, llm_cache_ttl_seconds=1) as (host, client):
        rejected = await client.post(f"{ROOT}/research/run", json=FIXED)
        assert (
            rejected.status_code == 503
            and rejected.json()["error"]["code"] == "provider_not_configured"
        )
        malformed = await client.post(
            f"{ROOT}/research/run", json={**FIXED, "system_prompt": "secret-not-returned"}
        )
        assert malformed.status_code == 422 and "secret-not-returned" not in malformed.text
        invalid = await client.post(
            f"{ROOT}/research/run", json={**FIXED, "instrument_key": "NSE_EQ|invalid"}
        )
        assert invalid.status_code == 404
        disallowed = await client.post(f"{ROOT}/research/run", json={**FIXED, "model": "any-model"})
        assert disallowed.status_code == 422
        origin = await client.post(
            f"{ROOT}/research/run", json=FIXED, headers={"Origin": "https://foreign.example"}
        )
        assert origin.status_code == 403
        host.flags["empty"] = True
        stamp = [20.0]
        monkeypatch.setattr("backend.market_data.cache.monotonic", lambda: stamp[0])
        run = (
            await client.post(
                f"{ROOT}/research/run",
                json={
                    **FIXED,
                    "news_run_id": str(uuid4()),
                    "impact_run_id": str(uuid4()),
                },
            )
        ).json()
        assert run["status"] == "abstained" and run["diagnostics"]["attempts"] == 0
        assert "retained_news_run_unavailable" in run["sufficiency"]["limitations"]
        assert "retained_impact_run_unavailable" in run["sufficiency"]["limitations"]
        assert not host.requests
        stamp[0] += 1.1
        assert (await client.get(f"{ROOT}/research/runs/{run['run_id']}")).status_code == 404
        assert (
            await client.get(f"{ROOT}/research/evidence/{run['snapshot_id']}")
        ).status_code == 404


@pytest.mark.asyncio
async def test_partial_and_failed_runs_do_not_cache_or_switch(harness):
    async with harness() as (host, client):
        host.mode = {"bull": "fail"}
        partial = (await client.post(f"{ROOT}/research/run", json=FIXED)).json()
        assert (
            partial["status"] == "partial" and partial["bull"]["error"] == "provider_access_denied"
        )
        assert partial["bear"]["status"] == "validated"
        host.mode = {"bull": "fail", "bear": "fail"}
        failed = (await client.post(f"{ROOT}/research/run", json=FIXED)).json()
        assert failed["status"] == "failed" and failed["diagnostics"]["attempts"] == 2
        assert len(host.requests) == 4 and failed["provider"] == "gemini"


@pytest.mark.asyncio
async def test_retry_and_repair_consume_shared_budget(harness):
    async with harness(llm_enable_output_repair=True, llm_max_total_tokens_per_run=16000) as (
        host,
        client,
    ):
        illegal = await client.post(
            f"{ROOT}/research/run", json={**FIXED, "budget": {"max_attempts": 1}}
        )
        assert illegal.status_code == 429 and not host.requests
        host.mode = {"bull": ["retry"], "bear": ["malformed"]}
        run = (await client.post(f"{ROOT}/research/run", json=FIXED)).json()
        assert run["status"] == "partial" and run["diagnostics"]["attempts"] == 3
        assert run["diagnostics"]["repairs"] + run["diagnostics"]["retries"] == 1
        assert run["diagnostics"]["cost"]["reserved_usd"] != "0"
        assert len(host.requests) == 3
    async with harness(
        llm_enable_output_repair=True,
        llm_max_total_tokens_per_run=22000,
        llm_max_inference_attempts_per_run=4,
    ) as (host, client):
        host.mode = {"bull": ["retry"], "bear": ["malformed"]}
        run = (await client.post(f"{ROOT}/research/run", json=FIXED)).json()
        assert run["status"] == "complete"
        assert run["diagnostics"]["repairs"] == run["diagnostics"]["retries"] == 1
        assert len(host.requests) == 4
        original = next(payload for role, payload in host.requests if role == "bear")
        repaired = [payload for role, payload in host.requests if role == "bear"][-1]
        assert (
            original["input"] == repaired["input"]
            and original["system_instruction"] != repaired["system_instruction"]
        )


@pytest.mark.asyncio
async def test_no_live_authorization_or_budget_means_no_dispatch(harness):
    async with harness(llm_enable_live_inference=False) as (host, client):
        response = await client.post(f"{ROOT}/research/run", json=FIXED)
        assert response.status_code == 403 and not host.requests
    async with harness(llm_daily_budget_usd=".00001") as (host, client):
        response = await client.post(f"{ROOT}/research/run", json=FIXED)
        assert response.status_code == 429 and not host.requests


@pytest.mark.asyncio
async def test_escaped_secret_in_upstream_json_is_withheld(harness):
    async with harness() as (host, client):
        host.mode = {"bull": "escaped_secret"}
        response = await client.post(f"{ROOT}/research/run", json=FIXED)
        data = response.json()
        assert data["status"] == "partial" and data["bull"]["error"] == "unsafe_response"
        assert data["bull"]["analysis"] is None
        assert "offline-fixture-credential" not in response.text
