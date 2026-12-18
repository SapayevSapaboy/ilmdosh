"""Addresses that Click and Payme call."""

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.logs import log_failure
from app.services.payments import CallbackRequest, PaymentProvider
from app.services.payments.payme import SYSTEM_ERROR, error_body

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/payments")

# Real requests are far smaller.
MAX_BODY_BYTES = 64 * 1024


async def _handle(request: Request, name: str) -> JSONResponse:
    provider: PaymentProvider | None = request.app.state.payment_providers.get(name)
    if provider is None:
        raise HTTPException(404)
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(413)
    headers = {key.lower(): value for key, value in request.headers.items()}
    answer = await provider.handle_callback(CallbackRequest(bytes(body), headers, request.method))
    return JSONResponse(answer.content, media_type=answer.media_type)


@router.post("/click/prepare")
@router.post("/click/complete")
async def click(request: Request) -> JSONResponse:
    try:
        return await _handle(request, "click")
    except HTTPException:
        raise
    except Exception as exc:
        # An HTTP error makes CLICK repeat the request: a refusal could lose a payment.
        log_failure(logger, "Click request", exc)
        raise HTTPException(500) from None


@router.api_route("/payme", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def payme(request: Request) -> JSONResponse:
    try:
        return await _handle(request, "payme")
    except HTTPException:
        raise
    except Exception as exc:
        log_failure(logger, "Payme request", exc)
        return JSONResponse({"error": error_body(SYSTEM_ERROR), "id": None})
