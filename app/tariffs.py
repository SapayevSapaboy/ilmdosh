"""Prices and terms. They are read from tariffs.yaml and never written in code."""

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

TARIFFS_FILE = Path(__file__).resolve().parent.parent / "tariffs.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Tariff(_Strict):
    enabled: bool
    price: int = Field(gt=0)
    days: int = Field(gt=0)
    uploads: int = Field(default=0, ge=0)
    topics: int = Field(default=0, ge=0)


class FreeFix(_Strict):
    """One fixed file for every student, without new versions of it."""

    enabled: bool = False


class Fiscal(_Strict):
    """Data of the fiscal receipt. Used only when every value is filled in."""

    ikpu: str | None = None
    package_code: str | None = None
    vat_percent: int | None = None

    @property
    def complete(self) -> bool:
        return None not in (self.ikpu, self.package_code, self.vat_percent)


class Tariffs(_Strict):
    fix: Tariff
    plan: Tariff
    bundle: Tariff
    free_fix: FreeFix = FreeFix()
    fiscal: Fiscal = Fiscal()

    def get(self, name: str) -> Tariff:
        return getattr(self, name)


@lru_cache
def load_tariffs(path: Path = TARIFFS_FILE) -> Tariffs:
    return Tariffs.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
