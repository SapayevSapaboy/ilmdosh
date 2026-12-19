import pytest

from app.config import BotSettings, ConfigError, get_bot_settings, load_settings

REQUIRED = {
    "POSTGRES_PASSWORD": "p@ss/word",
    "S3_ACCESS_KEY": "access",
    "S3_SECRET_KEY": "secret-value",
    "REDIS_PASSWORD": "redis-value",
    "ENCRYPTION_KEY": "ab" * 32,
}


@pytest.fixture(autouse=True)
def required_env(monkeypatch):
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize("name", REQUIRED)
@pytest.mark.parametrize("empty", [True, False])
def test_missing_required_value_is_named(monkeypatch, name, empty):
    if empty:
        monkeypatch.setenv(name, "")
    else:
        monkeypatch.delenv(name)
    with pytest.raises(ConfigError, match=name):
        load_settings(env_file=None)


def test_error_does_not_leak_values(monkeypatch):
    monkeypatch.setenv("POSTGRES_PORT", "not-a-port")
    with pytest.raises(ConfigError, match="POSTGRES_PORT") as error:
        load_settings(env_file=None)
    assert "not-a-port" not in str(error.value)
    assert "secret-value" not in str(error.value)


def test_secrets_are_masked_and_password_is_escaped():
    settings = load_settings(env_file=None)
    assert "secret-value" not in repr(settings) and "abab" not in repr(settings)
    assert "p%40ss%2Fword" in settings.database_url.render_as_string(hide_password=False)


@pytest.mark.parametrize("key", ["short", "zz" * 32, "ab" * 31])
def test_weak_encryption_key_is_refused_and_not_shown(monkeypatch, key):
    monkeypatch.setenv("ENCRYPTION_KEY", key)
    with pytest.raises(ConfigError, match="ENCRYPTION_KEY") as error:
        load_settings(env_file=None)
    assert key not in str(error.value)


def test_only_the_bot_needs_its_token(monkeypatch):
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    assert not hasattr(load_settings(env_file=None), "bot_token")
    with pytest.raises(ConfigError, match="BOT_TOKEN"):
        load_settings(env_file=None, kind=BotSettings)


def test_updates_from_the_internet_need_a_secret(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "token-value")
    monkeypatch.setenv("DOMAIN", "bot.example.uz")
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    get_bot_settings.cache_clear()
    with pytest.raises(ConfigError, match="WEBHOOK_SECRET"):
        get_bot_settings()
    monkeypatch.setenv("WEBHOOK_SECRET", "s")
    assert get_bot_settings().domain == "bot.example.uz"
    get_bot_settings.cache_clear()
