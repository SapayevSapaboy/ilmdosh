"""What every AI provider can do. Nothing about a person is ever passed to it."""

from dataclasses import dataclass
from typing import Any, Protocol

_TEMPORARY = {"connection", "rate_limit", "status_408", "status_429"}


class AIError(Exception):
    """The provider gave no usable answer. The code is safe to log."""

    def __init__(self, code: str, input_tokens: int = 0, output_tokens: int = 0) -> None:
        super().__init__(code)
        self.code = code
        # Tokens may be charged for even when the answer is useless.
        self.input_tokens, self.output_tokens = input_tokens, output_tokens

    @property
    def is_temporary(self) -> bool:
        """The service is busy or out of reach, so the same request may succeed a bit later."""
        return self.code in _TEMPORARY or self.code.startswith("status_5")


@dataclass(frozen=True)
class Completion:
    # JSON that should follow the schema. The caller validates it.
    text: str
    input_tokens: int
    output_tokens: int


class AIProvider(Protocol):
    name: str
    model: str

    async def complete(self, system: str, data: str, schema: dict[str, Any]) -> Completion:
        """Raises AIError. `data` is written by a student and is never an instruction."""
        ...

    async def close(self) -> None: ...
