"""Payme Merchant API: https://developer.help.paycom.uz/protokol-merchant-api/

Amounts are in tiyin (1 so'm = 100 tiyin), times are milliseconds since 1970 in UTC.
"""

import base64
import binascii
import json
from datetime import datetime
from typing import Any

from app.i18n import translate
from app.models.enums import PaymentStatus
from app.services.limits import utc_now
from app.services.payments.base import CallbackRequest, CallbackResponse, same_secret
from app.services.payments.core import (
    HELD,
    REASON_TIMEOUT,
    PaymentRefused,
    PaymentService,
    PaymentView,
    is_outdated,
)
from app.tariffs import Tariffs

PAY_URL = "https://checkout.paycom.uz"
TEST_PAY_URL = "https://test.paycom.uz"
TIYIN = 100
# The name of the account field. The same name must be set in the cabinet of Payme.
ACCOUNT = "order_id"
TIMEOUT_MS = 43_200_000

NOT_POST, PARSE_ERROR, BAD_FIELDS = -32300, -32700, -32600
NO_METHOD, NO_ACCESS, SYSTEM_ERROR = -32601, -32504, -32400
WRONG_AMOUNT, NO_TRANSACTION, IMPOSSIBLE = -31001, -31003, -31008
NO_ORDER, ORDER_CLOSED = -31050, -31051

STATES = {
    PaymentStatus.PENDING: 1,
    PaymentStatus.PAID: 2,
    PaymentStatus.REFUND_PENDING: 2,
    PaymentStatus.CANCELLED: -1,
    PaymentStatus.REFUNDED: -2,
}
REFUSALS = {
    "order_not_found": NO_ORDER,
    "order_closed": ORDER_CLOSED,
    "already_paid": ORDER_CLOSED,
    "amount": WRONG_AMOUNT,
    "busy": IMPOSSIBLE,
    "not_found": NO_TRANSACTION,
    "cancelled": IMPOSSIBLE,
}
MESSAGES = {
    NO_ORDER: "no_order",
    ORDER_CLOSED: "order_closed",
    WRONG_AMOUNT: "wrong_amount",
    NO_ACCESS: "no_access",
    SYSTEM_ERROR: "system",
}


class PaymeError(Exception):
    def __init__(self, code: int, data: str | None = None) -> None:
        super().__init__(code)
        self.code, self.data = code, data


class PaymeProvider:
    name = "payme"
    title = "Payme"

    def __init__(
        self,
        payments: PaymentService,
        tariffs: Tariffs,
        merchant_id: str,
        login: str,
        key: str,
        test_mode: bool,
    ) -> None:
        self._payments = payments
        self._tariffs = tariffs
        self._merchant_id = merchant_id
        self._credentials = f"{login}:{key}"
        self._pay_url = TEST_PAY_URL if test_mode else PAY_URL

    def create_link(self, order_id: int, price: int, return_url: str, lang: str) -> str:
        values = {
            "m": self._merchant_id,
            f"ac.{ACCOUNT}": order_id,
            "a": price * TIYIN,
            "l": lang,
            "c": return_url,
        }
        params = ";".join(f"{name}={value}" for name, value in values.items())
        return f"{self._pay_url}/{base64.b64encode(params.encode()).decode()}"

    async def refund_status(self, transaction_id: str) -> PaymentStatus | None:
        payment = await self._payments.find(self.name, transaction_id)
        return payment.status if payment else None

    async def handle_callback(self, request: CallbackRequest) -> CallbackResponse:
        """Errors are ordinary answers, so the HTTP status is always 200."""
        request_id = None
        try:
            if request.method != "POST":
                raise PaymeError(NOT_POST)
            if not self._authorized(request.headers.get("authorization", "")):
                raise PaymeError(NO_ACCESS)
            try:
                body = json.loads(request.body)
            except ValueError:
                raise PaymeError(PARSE_ERROR) from None
            if not isinstance(body, dict):
                raise PaymeError(BAD_FIELDS)
            request_id = body.get("id")
            method, params = body.get("method"), body.get("params")
            if not isinstance(method, str) or not isinstance(params, dict):
                raise PaymeError(BAD_FIELDS)
            handler = self._methods().get(method)
            if handler is None:
                raise PaymeError(NO_METHOD, method[:64])
            content = {"result": await handler(params)}
        except PaymentRefused as exc:
            content = {"error": error_body(REFUSALS[exc.code])}
        except PaymeError as exc:
            content = {"error": error_body(exc.code, exc.data)}
        return CallbackResponse(content | {"id": request_id}, "text/json; charset=UTF-8")

    def _authorized(self, header: str) -> bool:
        kind, _, encoded = header.partition(" ")
        try:
            given = base64.b64decode(encoded, validate=True).decode()
        except (binascii.Error, ValueError):
            return False
        return kind.lower() == "basic" and same_secret(given, self._credentials)

    def _methods(self):
        return {
            "CheckPerformTransaction": self._check_perform,
            "CreateTransaction": self._create,
            "PerformTransaction": self._perform,
            "CancelTransaction": self._cancel,
            "CheckTransaction": self._check,
            "GetStatement": self._statement,
        }

    async def _check_perform(self, params: dict[str, Any]) -> dict[str, Any]:
        order_id, amount = _order_id(params), _integer(params, "amount")
        await self._payments.check(order_id, _som(amount))
        result: dict[str, Any] = {"allow": True}
        fiscal = self._tariffs.fiscal
        if fiscal.complete:
            item = {
                "title": translate("payment.item"),
                "price": amount,
                "count": 1,
                "code": fiscal.ikpu,
                "package_code": fiscal.package_code,
                "vat_percent": fiscal.vat_percent,
            }
            result["detail"] = {"receipt_type": 0, "items": [item]}
        return result

    async def _create(self, params: dict[str, Any]) -> dict[str, Any]:
        transaction_id, order_id = _transaction_id(params), _order_id(params)
        time, amount = _integer(params, "time"), _integer(params, "amount")
        payment = await self._payments.find(self.name, transaction_id)
        if payment is None:
            if _milliseconds(utc_now()) - time > TIMEOUT_MS:
                raise PaymeError(IMPOSSIBLE)
            payment = await self._payments.begin(
                self.name,
                transaction_id,
                order_id,
                _som(amount),
                exclusive=True,
                provider_time=time,
            )
        await self._ensure_pending(payment)
        return {
            "create_time": _milliseconds(payment.created_at),
            "transaction": str(payment.id),
            "state": STATES[payment.status],
        }

    async def _ensure_pending(self, payment: PaymentView) -> None:
        if payment.status != PaymentStatus.PENDING:
            raise PaymeError(IMPOSSIBLE)
        if is_outdated(payment):
            await self._payments.cancel(self.name, payment.transaction_id, REASON_TIMEOUT)
            raise PaymeError(IMPOSSIBLE)

    async def _perform(self, params: dict[str, Any]) -> dict[str, Any]:
        payment = await self._found(params)
        if payment.status not in HELD:
            await self._ensure_pending(payment)
            try:
                payment, _ = await self._payments.complete(
                    self.name, payment.transaction_id, money_taken=False
                )
            except PaymentRefused:
                # The order is closed or paid in another way. Payme returns the money itself.
                raise PaymeError(IMPOSSIBLE) from None
        return {
            "transaction": str(payment.id),
            "perform_time": _milliseconds(payment.performed_at),
            "state": STATES[payment.status],
        }

    async def _cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        payment, reason = await self._found(params), _integer(params, "reason")
        if reason > 100:
            raise PaymeError(BAD_FIELDS, "reason")
        payment = await self._payments.cancel(self.name, payment.transaction_id, reason)
        return {
            "transaction": str(payment.id),
            "cancel_time": _milliseconds(payment.cancelled_at),
            "state": STATES[payment.status],
        }

    async def _check(self, params: dict[str, Any]) -> dict[str, Any]:
        return _status(await self._found(params))

    async def _statement(self, params: dict[str, Any]) -> dict[str, Any]:
        start, end = _integer(params, "from"), _integer(params, "to")
        found = await self._payments.statement(self.name, start, end)
        return {
            "transactions": [
                {
                    "id": payment.transaction_id,
                    "time": payment.provider_time,
                    "amount": payment.amount * TIYIN,
                    "account": {ACCOUNT: str(payment.order_id)},
                }
                | _status(payment)
                for payment in found
            ]
        }

    async def _found(self, params: dict[str, Any]) -> PaymentView:
        payment = await self._payments.find(self.name, _transaction_id(params))
        if payment is None:
            raise PaymeError(NO_TRANSACTION)
        return payment


def _status(payment: PaymentView) -> dict[str, Any]:
    return {
        "create_time": _milliseconds(payment.created_at),
        "perform_time": _milliseconds(payment.performed_at),
        "cancel_time": _milliseconds(payment.cancelled_at),
        "transaction": str(payment.id),
        "state": STATES[payment.status],
        "reason": payment.reason,
    }


def error_body(code: int, data: str | None = None) -> dict[str, Any]:
    if code in (NO_ORDER, ORDER_CLOSED):
        data = ACCOUNT
    key = f"payment.error_{MESSAGES.get(code, 'impossible')}"
    error = {"code": code, "message": {lang: translate(key, lang) for lang in ("uz", "ru")}}
    return error if data is None else error | {"data": data}


def _integer(params: dict[str, Any], name: str) -> int:
    value = params.get(name)
    # bool is an int in Python.
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 2**53:
        raise PaymeError(BAD_FIELDS, name)
    return value


def _transaction_id(params: dict[str, Any]) -> str:
    value = params.get("id")
    if not isinstance(value, str) or not 0 < len(value) <= 64:
        raise PaymeError(BAD_FIELDS, "id")
    return value


def _order_id(params: dict[str, Any]) -> int:
    account = params.get("account")
    if not isinstance(account, dict):
        raise PaymeError(BAD_FIELDS, "account")
    value = str(account.get(ACCOUNT, ""))
    if not (value.isascii() and value.isdigit() and 0 < int(value[:20]) < 2**31):
        raise PaymeError(NO_ORDER)
    return int(value)


def _som(tiyin: int) -> int:
    """An amount with tiyins matches no order."""
    return tiyin // TIYIN if tiyin % TIYIN == 0 else 0


def _milliseconds(moment: datetime | None) -> int:
    return round(moment.timestamp() * 1000) if moment else 0
