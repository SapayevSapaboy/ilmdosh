"""CLICK SHOP API: https://docs.click.uz/shop-api/requests and /shop-api/errors.

Amounts are in so'm. The signature is made of the values exactly as they have arrived.
"""

import hashlib
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, urlencode

from app.models.enums import PaymentStatus
from app.services.payments.base import CallbackRequest, CallbackResponse, same_secret
from app.services.payments.core import PaymentRefused, PaymentService

PAY_URL = "https://my.click.uz/services/pay/"

Answer = tuple[int, str]
OK: Answer = (0, "Success")
BAD_SIGN: Answer = (-1, "SIGN CHECK FAILED!")
BAD_AMOUNT: Answer = (-2, "Incorrect parameter amount")
BAD_ACTION: Answer = (-3, "Action not found")
ALREADY_PAID: Answer = (-4, "Already paid")
NO_ORDER: Answer = (-5, "User does not exist")
NO_TRANSACTION: Answer = (-6, "Transaction does not exist")
BAD_REQUEST: Answer = (-8, "Error in request from click")
CANCELLED: Answer = (-9, "Transaction cancelled")

REFUSALS = {
    "order_not_found": NO_ORDER,
    "order_closed": CANCELLED,
    "already_paid": ALREADY_PAID,
    "amount": BAD_AMOUNT,
    "not_found": NO_TRANSACTION,
    "cancelled": CANCELLED,
}
PREPARE, COMPLETE = "0", "1"


class ClickProvider:
    name = "click"
    title = "Click"

    def __init__(
        self, payments: PaymentService, service_id: int, merchant_id: int, secret_key: str
    ) -> None:
        self._payments = payments
        self._service_id = str(service_id)
        self._merchant_id = str(merchant_id)
        self._secret_key = secret_key

    def create_link(self, order_id: int, price: int, return_url: str, lang: str) -> str:
        query = {
            "service_id": self._service_id,
            "merchant_id": self._merchant_id,
            "amount": f"{price}.00",
            "transaction_param": str(order_id),
            "return_url": return_url,
        }
        return f"{PAY_URL}?{urlencode(query)}"

    def sign(self, data: dict[str, str]) -> str:
        prepare_id = data.get("merchant_prepare_id", "") if data.get("action") == COMPLETE else ""
        parts = [
            data.get("click_trans_id", ""),
            data.get("service_id", ""),
            self._secret_key,
            data.get("merchant_trans_id", ""),
            prepare_id,
            data.get("amount", ""),
            data.get("action", ""),
            data.get("sign_time", ""),
        ]
        return hashlib.md5("".join(parts).encode()).hexdigest()

    async def refund_status(self, transaction_id: str) -> PaymentStatus | None:
        payment = await self._payments.find(self.name, transaction_id)
        return payment.status if payment else None

    async def handle_callback(self, request: CallbackRequest) -> CallbackResponse:
        data = dict(parse_qsl(request.body.decode("utf-8", "replace"), keep_blank_values=True))
        answer = {
            "click_trans_id": _number(data.get("click_trans_id")),
            "merchant_trans_id": data.get("merchant_trans_id", ""),
        }
        try:
            (code, note), payment_id = await self._answer(data)
        except PaymentRefused as exc:
            (code, note), payment_id = REFUSALS[exc.code], None
        if payment_id is not None:
            complete = data["action"] == COMPLETE
            answer["merchant_confirm_id" if complete else "merchant_prepare_id"] = payment_id
        return CallbackResponse(answer | {"error": code, "error_note": note})

    async def _answer(self, data: dict[str, str]) -> tuple[Answer, int | None]:
        if data.get("action") not in (PREPARE, COMPLETE):
            return BAD_ACTION, None
        if not same_secret(data.get("sign_string", "").lower(), self.sign(data)):
            return BAD_SIGN, None
        error = _number(data.get("error"))
        transaction_id = data.get("click_trans_id", "")
        if data.get("service_id") != self._service_id or error is None or not transaction_id:
            return BAD_REQUEST, None
        order_id = _number(data.get("merchant_trans_id"))
        if order_id is None or not 0 < order_id < 2**31:
            return NO_ORDER, None
        # An order never costs 0, so a broken amount is refused as a wrong one.
        amount = _som(data.get("amount", "")) or 0
        if data["action"] == PREPARE:
            if error < 0:
                return BAD_REQUEST, None
            reference = data.get("click_paydoc_id")
            return await self._prepare(transaction_id, order_id, amount, reference)
        prepare_id = _number(data.get("merchant_prepare_id"))
        return await self._complete(transaction_id, order_id, amount, prepare_id, error)

    async def _prepare(
        self, transaction_id: str, order_id: int, amount: int, reference: str | None
    ) -> tuple[Answer, int | None]:
        payment = await self._payments.begin(
            self.name,
            transaction_id,
            order_id,
            amount,
            # The student may open the payment page again after an unfinished attempt.
            exclusive=False,
            reference=reference,
        )
        if payment.status in (PaymentStatus.CANCELLED, PaymentStatus.REFUNDED):
            return CANCELLED, None
        if payment.status != PaymentStatus.PENDING:
            return ALREADY_PAID, None
        return OK, payment.id

    async def _complete(
        self, transaction_id: str, order_id: int, amount: int, prepare_id: int | None, error: int
    ) -> tuple[Answer, int | None]:
        payment = await self._payments.find(self.name, transaction_id)
        if payment is None or payment.id != prepare_id or payment.order_id != order_id:
            return NO_TRANSACTION, None
        if error < 0:
            # CLICK could not take the money, or has returned it.
            await self._payments.cancel(self.name, transaction_id)
            return CANCELLED, None
        if payment.amount != amount:
            return BAD_AMOUNT, None
        payment, changed = await self._payments.complete(
            self.name, transaction_id, money_taken=True
        )
        return (OK if changed else ALREADY_PAID), payment.id


def _number(value: str | None) -> int | None:
    try:
        return int(value or "")
    except ValueError:
        return None


def _som(value: str) -> int | None:
    """Whole so'm of "1000", "1000.0" or "1000.00". Tiyins are never expected."""
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    if not amount.is_finite() or not 0 < amount < 10**9:
        return None
    return int(amount) if amount == amount.to_integral_value() else None
