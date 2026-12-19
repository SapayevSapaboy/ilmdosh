from functools import lru_cache
from typing import Annotated

from pydantic import AfterValidator, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class ConfigError(RuntimeError):
    """Configuration is missing or invalid."""


def _hex_key(value: SecretStr) -> SecretStr:
    try:
        size = len(bytes.fromhex(value.get_secret_value()))
    except ValueError:
        size = 0
    if size != 32:
        raise ValueError("64 hexadecimal digits are needed")
    return value


class Settings(BaseSettings):
    """What the api and the worker need. The worker must not hold the token of the bot."""

    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "ilmdosh"
    postgres_password: SecretStr
    postgres_db: str = "ilmdosh"

    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: SecretStr

    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    s3_bucket: str = "ilmdosh"

    # Without this key the files, the codes of the panel and the copies cannot be read.
    encryption_key: Annotated[SecretStr, AfterValidator(_hex_key)]

    # The container that opens the files of students.
    engine_host: str = "localhost"
    engine_port: int = 8100
    worker_jobs: int = Field(default=2, ge=1, le=32)

    # Use a draft template, with a warning, while a university has no approved one.
    use_draft_templates: bool = False
    # Telegram id of the administrator who is told about new requests.
    admin_telegram_id: int | None = None

    # Test mode: Payme's sandbox, and only the administrator is offered to buy.
    payment_test_mode: bool = True
    # A provider is used only when all of its values are set.
    click_service_id: int | None = None
    click_merchant_id: int | None = None
    click_secret_key: SecretStr | None = None
    payme_merchant_id: str | None = None
    payme_login: str | None = None
    payme_key: SecretStr | None = None

    # The plan assistant is switched on by the key of the provider chosen in ai.yaml.
    ai_api_key: SecretStr | None = None
    # Both are optional: a free key raises the daily limit, an address gives a steadier service.
    openalex_api_key: SecretStr | None = None
    crossref_mailto: str | None = None

    log_level: str = "INFO"

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


class BotSettings(Settings):
    bot_token: SecretStr
    # Both are set on a server: Telegram sends updates to the domain. Otherwise the bot asks.
    domain: str | None = None
    webhook_secret: SecretStr | None = None
    # Errors of all services are sent there without any data of students. Optional.
    sentry_dsn: SecretStr | None = None


def load_settings[T: Settings](env_file: str | None = ".env", kind: type[T] = Settings) -> T:
    try:
        return kind(_env_file=env_file)
    except ValidationError as exc:
        # Pydantic's own message echoes input values, which may be secrets.
        problems = ", ".join(
            f"{str(e['loc'][0]).upper()} ({e['type']})" for e in exc.errors(include_input=False)
        )
        raise ConfigError(f"Missing or invalid settings: {problems}. See .env.example") from None


@lru_cache
def get_settings() -> Settings:
    return load_settings()


@lru_cache
def get_bot_settings() -> BotSettings:
    settings = load_settings(kind=BotSettings)
    if settings.domain and not settings.webhook_secret:
        # Anybody could send updates in the name of any student.
        raise ConfigError("DOMAIN is set, so WEBHOOK_SECRET is needed. See .env.example")
    return settings
