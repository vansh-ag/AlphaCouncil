import httpx
import pytest
import pytest_asyncio

from backend.config import Settings

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client():
    from backend.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as app_client:
        yield app_client


async def test_root_without_credentials(client):
    response = await client.get("/")
    assert response.status_code == 200
    assert response.json() == {"name": "AlphaCouncil", "version": "0.1.0", "status": "ok"}


async def test_health(client):
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_missing_credentials(client, respx_mock):
    response = await client.get("/api/v1/providers/status")
    assert response.status_code == 200
    assert set(response.json()) == {"upstox", "tavily", "openai", "gemini"}
    assert all(
        status
        == {"configured": False, "connectivity": "not_tested", "detail": "Missing credentials"}
        for status in response.json().values()
    )
    assert len(respx_mock.calls) == 0


async def test_configured_provider_is_untested(respx_mock):
    from backend.main import create_app

    secret = "test-only-openai-token"
    app = create_app(Settings(_env_file=None, openai_api_key=secret))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/providers/status")
    assert response.status_code == 200
    assert response.json()["openai"] == {
        "configured": True,
        "connectivity": "not_tested",
        "detail": "Configuration only",
    }
    assert secret not in response.text
    assert len(respx_mock.calls) == 0


async def test_cors_uses_explicit_origins(client):
    allowed = await client.get("/api/v1/health", headers={"Origin": "http://localhost:3000"})
    denied = await client.get("/api/v1/health", headers={"Origin": "https://example.test"})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "access-control-allow-origin" not in denied.headers
