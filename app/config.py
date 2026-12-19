from functools import lru_cache

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class ConfigError(RuntimeError):
    """Configuration is missing or invalid."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    bot_token: SecretStr

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "ilmdosh"
    postgres_password: SecretStr
    postgres_db: str = "ilmdosh"

    redis_host: str = "localhost"
    redis_port: int = 6379

    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    s3_bucket: str = "ilmdosh"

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


def load_settings(env_file: str | None = ".env") -> Settings:
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        # Pydantic's own message echoes input values, which may be secrets.
        problems = ", ".join(
            f"{str(e['loc'][0]).upper()} ({e['type']})" for e in exc.errors(include_input=False)
        )
        raise ConfigError(f"Missing or invalid settings: {problems}. See .env.example") from None


@lru_cache
def get_settings() -> Settings:
    return load_settings()
