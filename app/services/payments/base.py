"""What every payment provider can do."""

import hmac
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.models.enums import PaymentStatus


@dataclass(frozen=True)
class CallbackRequest:
    """A request of the provider, as it has arrived. Header names are in lower case."""

    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)
    method: str = "POST"


@dataclass(frozen=True)
class CallbackResponse:
    content: dict[str, Any]
    media_type: str = "application/json"


class PaymentProvider(Protocol):
    name: str
    title: str

    def create_link(self, order_id: int, price: int, return_url: str, lang: str) -> str:
        """The page where the student pays. The price is in so'm."""
        ...

    async def handle_callback(self, request: CallbackRequest) -> CallbackResponse: ...

    async def refund_status(self, transaction_id: str) -> PaymentStatus | None:
        """What is known about the money of a transaction. Nothing is returned automatically."""
        ...


def same_secret(given: str, expected: str) -> bool:
    """Takes the same time for any wrong value."""
    return hmac.compare_digest(given.encode(), expected.encode())
