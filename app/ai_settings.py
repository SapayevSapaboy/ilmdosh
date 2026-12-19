"""Which AI provider is used, its prices and the daily limit. Read from ai.yaml."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

AI_FILE = Path(__file__).resolve().parent.parent / "ai.yaml"
MILLION = Decimal(1_000_000)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProviderSettings(_Strict):
    model: str | None = None
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    base_url: str | None = None
    input_usd: Decimal | None = Field(default=None, ge=0)
    output_usd: Decimal | None = Field(default=None, ge=0)

    def cost(self, input_tokens: int, output_tokens: int) -> Decimal | None:
        if self.input_usd is None or self.output_usd is None:
            return None
        return (self.input_usd * input_tokens + self.output_usd * output_tokens) / MILLION


class AISettings(_Strict):
    provider: str
    daily_requests: int = Field(gt=0)
    providers: dict[str, ProviderSettings]

    @model_validator(mode="after")
    def _provider_is_ready(self) -> Self:
        if self.provider not in self.providers or not self.current.model:
            raise ValueError("the chosen provider needs a model in ai.yaml")
        return self

    @property
    def current(self) -> ProviderSettings:
        return self.providers[self.provider]


@lru_cache
def load_ai_settings(path: Path = AI_FILE) -> AISettings:
    return AISettings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
