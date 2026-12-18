from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    # The program is not sure: the student should look at the place.
    UNCERTAIN = "uncertain"
    INFO = "info"


@dataclass(frozen=True)
class Location:
    page: int | None = None
    section: str | None = None
    # Number of the closest heading, such as "2" or "2.1".
    heading: str | None = None
    # First words of the place. Shown to the student only: never store or log them.
    excerpt: str | None = None


@dataclass(frozen=True)
class Finding:
    """One problem at one place, before grouping."""

    type: str
    message_key: str
    severity: Severity = Severity.ERROR
    block: int | None = None
    params: dict[str, Any] = field(default_factory=dict)
    auto_fixable: bool = False


@dataclass(frozen=True)
class Issue:
    """The same problem at one or more places."""

    type: str
    severity: Severity
    message_key: str
    params: dict[str, Any]
    auto_fixable: bool
    count: int
    # The first places, in document order.
    locations: list[Location]

    @property
    def location(self) -> Location | None:
        return self.locations[0] if self.locations else None
