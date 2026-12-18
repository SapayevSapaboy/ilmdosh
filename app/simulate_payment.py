"""Plays the part of Click or Payme on this computer: no money moves, no request leaves it.

docker compose exec bot python -m app.simulate_payment 12 --provider click
docker compose exec bot python -m app.simulate_payment 12 --provider payme --cancel

Works only while PAYMENT_TEST_MODE=true. Any test values of the keys in .env are enough.
"""

import argparse
import asyncio
import base64
import json
import secrets
import sys
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.config import Settings, get_settings
from app.db import create_engine, create_sessions
from app.repositories.orders import OrderRepository
from app.services.payments.click import ClickProvider
from app.services.payments.payme import ACCOUNT, TIYIN

API_URL = "http://api:8000/payments"


def _post(path: str, body: bytes, headers: dict[str, str]) -> dict:
    request = Request(f"{API_URL}/{path}", data=body, headers=headers, method="POST")
    with urlopen(request, timeout=30) as response:
        answer = json.load(response)
    print(path, "->", json.dumps(answer, ensure_ascii=False))
    return answer


def click(settings: Settings, order_id: int, price: int, cancel: bool) -> None:
    key = settings.click_secret_key.get_secret_value()
    signer = ClickProvider(None, settings.click_service_id, settings.click_merchant_id, key)
    data = {
        "click_trans_id": str(secrets.randbelow(10**9) + 1),
        "service_id": str(settings.click_service_id),
        "click_paydoc_id": str(secrets.randbelow(10**9) + 1),
        "merchant_trans_id": str(order_id),
        "amount": f"{price}.0",
        "action": "0",
        "error": "0",
        "error_note": "Success",
        "sign_time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    def send(path: str) -> dict:
        body = urlencode(data | {"sign_string": signer.sign(data)}).encode()
        return _post(path, body, {"Content-Type": "application/x-www-form-urlencoded"})

    answer = send("click/prepare")
    if answer["error"]:
        return
    data |= {"action": "1", "merchant_prepare_id": str(answer["merchant_prepare_id"])}
    send("click/complete")
    if cancel:
        data |= {"error": "-5017", "error_note": "Cancelled"}
        send("click/complete")


def payme(settings: Settings, order_id: int, price: int, cancel: bool) -> None:
    login = f"{settings.payme_login}:{settings.payme_key.get_secret_value()}"
    headers = {
        "Content-Type": "application/json",
        "Authorization": "Basic " + base64.b64encode(login.encode()).decode(),
    }

    def call(method: str, **params) -> bool:
        body = json.dumps({"id": 1, "method": method, "params": params}).encode()
        return "error" not in _post("payme", body, headers)

    transaction_id = secrets.token_hex(12)
    order = {"amount": price * TIYIN, "account": {ACCOUNT: str(order_id)}}
    now = round(time.time() * 1000)
    paid = (
        call("CheckPerformTransaction", **order)
        and call("CreateTransaction", id=transaction_id, time=now, **order)
        and call("PerformTransaction", id=transaction_id)
    )
    if paid and cancel:
        call("CancelTransaction", id=transaction_id, reason=5)


async def price_of(settings: Settings, order_id: int) -> int | None:
    engine = create_engine(settings.database_url)
    try:
        async with create_sessions(engine)() as session:
            order = await OrderRepository(session).get(order_id)
            return order.price if order else None
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Pretend that an order has been paid")
    parser.add_argument("order_id", type=int)
    parser.add_argument("--provider", choices=["click", "payme"], required=True)
    parser.add_argument("--cancel", action="store_true", help="return the money afterwards")
    args = parser.parse_args()
    settings = get_settings()
    if not settings.payment_test_mode:
        sys.exit("Only for PAYMENT_TEST_MODE=true")
    names = {
        "click": (settings.click_service_id, settings.click_merchant_id, settings.click_secret_key),
        "payme": (settings.payme_merchant_id, settings.payme_login, settings.payme_key),
    }
    if not all(names[args.provider]):
        sys.exit(f"Set the {args.provider.upper()} values in .env first")
    price = asyncio.run(price_of(settings, args.order_id))
    if price is None:
        sys.exit(f"There is no order {args.order_id}")
    {"click": click, "payme": payme}[args.provider](settings, args.order_id, price, args.cancel)


if __name__ == "__main__":
    main()
