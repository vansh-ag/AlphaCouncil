import httpx
import pytest

from backend.config import Settings
from backend.providers.readiness import check_providers
from scripts.check_apis import main

OPENAI_MODELS = "https://api.openai.com/v1/models"


@pytest.mark.asyncio
async def test_probes_use_documented_requests(respx_mock):
    settings = Settings(
        _env_file=None,
        upstox_analytics_token="test-upstox",
        tavily_api_key="test-tavily",
        openai_api_key="test-openai",
        google_api_key="test-google",
    )
    upstox = respx_mock.get(
        "https://api.upstox.com/v3/market-quote/ltp",
        params={"instrument_key": "NSE_EQ|INE848E01016"},
    ).respond(json={"status": "success", "data": {}})
    tavily = respx_mock.get("https://api.tavily.com/usage").respond(json={"key": {}})
    openai = respx_mock.get(OPENAI_MODELS).respond(json={"object": "list", "data": []})
    gemini = respx_mock.get(
        "https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": "1"}
    ).respond(json={"models": []})

    statuses = await check_providers(settings, live=True)

    assert set(statuses) == {"upstox", "tavily", "openai", "gemini"}
    assert all(status.connectivity == "connected" for status in statuses.values())
    for route, key in [(upstox, "test-upstox"), (tavily, "test-tavily"), (openai, "test-openai")]:
        assert route.calls.last.request.headers["authorization"] == f"Bearer {key}"
    assert gemini.calls.last.request.headers["x-goog-api-key"] == "test-google"
    assert "test-google" not in str(gemini.calls.last.request.url)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "detail"), [(401, "Authentication"), (403, "Authentication"), (429, "Rate limited")]
)
async def test_http_failures_are_redacted_and_not_retried(respx_mock, code, detail):
    settings = Settings(_env_file=None, openai_api_key="test-secret")
    route = respx_mock.get(OPENAI_MODELS).respond(code, text="test-secret")
    statuses = await check_providers(settings, live=True)
    assert statuses["openai"].connectivity == "connection_failed"
    assert detail in statuses["openai"].detail
    assert "test-secret" not in str(statuses)
    assert len(route.calls) == 1
    assert statuses["upstox"].detail == "Missing credentials"
    assert statuses["upstox"].connectivity == "not_tested"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "detail"),
    [(httpx.ReadTimeout, "Request timed out"), (httpx.ConnectError, "Network error")],
)
async def test_transport_failures_have_bounded_retries(respx_mock, error, detail):
    settings = Settings(_env_file=None, openai_api_key="test-secret")
    route = respx_mock.get(OPENAI_MODELS).mock(side_effect=error("test-secret"))
    result = (await check_providers(settings, live=True))["openai"]
    assert result.connectivity == "connection_failed"
    assert result.detail == detail
    assert len(route.calls) == 2


@pytest.mark.asyncio
async def test_non_api_success_does_not_mark_connected(respx_mock):
    settings = Settings(_env_file=None, openai_api_key="test-secret")
    respx_mock.get(OPENAI_MODELS).respond(200, text="<html>proxied response</html>")
    result = (await check_providers(settings, live=True))["openai"]
    assert result.connectivity == "connection_failed"
    assert result.detail == "Unexpected provider response"


def test_cli_defaults_to_configuration_only(monkeypatch, capsys, respx_mock):
    settings = Settings(
        _env_file=None, google_api_key="test-secret", gemini_default_model="private-invalid-model"
    )
    monkeypatch.setattr("scripts.check_apis.Settings", lambda: settings)
    monkeypatch.setattr("sys.argv", ["check_apis.py"])
    assert main() == 0
    output = capsys.readouterr().out
    assert "live checks NOT RUN" in output
    assert "gemini: Configured | Not tested" in output
    assert "openai: Not configured | Not tested | Missing credentials" in output
    assert "test-secret" not in output
    assert "private-invalid-model" not in output
    assert "unsupported default" in output and "GEMINI_DEFAULT_MODEL" in output
    assert "gemini-3.5-flash-lite" in output
    assert len(respx_mock.calls) == 0
