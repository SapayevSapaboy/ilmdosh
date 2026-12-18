import pytest

from app.config import ConfigError, load_settings

REQUIRED = {
    "BOT_TOKEN": "token-value",
    "POSTGRES_PASSWORD": "p@ss/word",
    "S3_ACCESS_KEY": "access",
    "S3_SECRET_KEY": "secret-value",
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
    assert "token-value" not in repr(settings)
    assert "p%40ss%2Fword" in settings.database_url.render_as_string(hide_password=False)
