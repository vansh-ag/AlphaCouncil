from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.config import Settings


def test_defaults():
    settings = Settings(_env_file=None)

    assert settings.market == "INDIA"
    assert settings.timezone == "Asia/Kolkata"
    assert settings.max_cost_per_run_usd == Decimal("0.50")
    assert settings.top_news_count == 10
    assert settings.default_llm_provider == "gemini"
    assert not settings.enable_trade_execution


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("app_env", "invalid"),
        ("market", "US"),
        ("timezone", "UTC"),
        ("default_llm_provider", "unsupported"),
        ("news_lookback_hours", 25),
        ("top_news_count", 7),
        ("max_debate_rounds", 0),
        ("max_stocks_per_run", 0),
        ("max_cost_per_run_usd", "NaN"),
        ("max_cost_per_run_usd", -1),
        ("request_timeout_seconds", 0),
        ("enable_trade_execution", True),
        ("cors_origins", ["*"]),
        ("cors_origins", ["http://localhost:3000/"]),
        ("cors_origins", ["https://user:pass@localhost"]),
    ],
)
def test_invalid_config(field, value):
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, **{field: value})
    assert error.value.errors()[0]["loc"] == (field,)


def test_environment_values(monkeypatch):
    monkeypatch.setenv("TOP_NEWS_COUNT", "5")
    monkeypatch.setenv("CORS_ORIGINS", '["http://localhost:4321"]')
    settings = Settings(_env_file=None)
    assert settings.top_news_count == 5
    assert settings.cors_origins == ["http://localhost:4321"]


def test_secrets_are_redacted():
    secret = "test-only-sensitive-value"
    settings = Settings(_env_file=None, openai_api_key=secret, database_url=secret)
    assert secret not in repr(settings)
    assert secret not in settings.model_dump_json()

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, openai_api_key=f"{secret} invalid")
    assert secret not in str(error.value)
