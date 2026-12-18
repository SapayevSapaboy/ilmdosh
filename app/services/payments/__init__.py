from app.config import Settings
from app.services.payments.base import CallbackRequest, CallbackResponse, PaymentProvider
from app.services.payments.click import ClickProvider
from app.services.payments.core import PaymentService
from app.services.payments.payme import PaymeProvider
from app.tariffs import Tariffs

__all__ = [
    "CallbackRequest",
    "CallbackResponse",
    "PaymentProvider",
    "PaymentService",
    "build_providers",
]


def build_providers(
    settings: Settings, payments: PaymentService, tariffs: Tariffs
) -> dict[str, PaymentProvider]:
    """Only the providers whose keys are set."""
    providers: list[PaymentProvider] = []
    s = settings
    if s.click_service_id and s.click_merchant_id and s.click_secret_key:
        key = s.click_secret_key.get_secret_value()
        providers.append(ClickProvider(payments, s.click_service_id, s.click_merchant_id, key))
    if s.payme_merchant_id and s.payme_login and s.payme_key:
        key = s.payme_key.get_secret_value()
        providers.append(
            PaymeProvider(
                payments, tariffs, s.payme_merchant_id, s.payme_login, key, s.payment_test_mode
            )
        )
    return {provider.name: provider for provider in providers}
