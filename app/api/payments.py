"""The payment gateway's callback, and the fake gateway used for demos and tests."""

from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Request
from starlette.concurrency import run_in_threadpool

from app.adapters.clock import Clock, SystemClock
from app.adapters.security import CurrentUser
from app.api.dependencies import SessionDep, require_role
from app.config import Settings, get_settings
from app.domain.enums import Role
from app.domain.errors import NotFoundError
from app.repositories.audit import SqlAuditRepository
from app.repositories.invoices import SqlDocumentCounterRepository, SqlInvoiceRepository
from app.repositories.orders import SqlOrderRepository
from app.repositories.partners import SqlCustomerRepository, SqlPartnerRepository
from app.repositories.payments import SqlPaymentEventRepository
from app.schemas.payments import CallbackResult, FakePayRequest
from app.services.billing import BillingService
from app.services.payments import FakeGatewayService, PaymentService

router = APIRouter(tags=["payments"])

SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_webhook_secret(settings: SettingsDep) -> str:
    return settings.payment_webhook_secret.get_secret_value()


def get_clock() -> Clock:
    return SystemClock()


def get_fake_gateway_enabled(settings: SettingsDep) -> bool:
    return settings.fake_gateway_enabled


SecretDep = Annotated[str, Depends(get_webhook_secret)]


def _payment_service(
    session: SessionDep,
    secret: SecretDep,
    settings: SettingsDep,
    clock: Annotated[Clock, Depends(get_clock)],
) -> PaymentService:
    billing = BillingService(
        session,
        SqlInvoiceRepository(session),
        SqlDocumentCounterRepository(session),
        SqlAuditRepository(session),
        clock,
        ZoneInfo(settings.business_timezone),
    )
    return PaymentService(
        session,
        SqlOrderRepository(session),
        SqlPaymentEventRepository(session),
        billing,
        SqlAuditRepository(session),
        secret,
    )


PaymentServiceDep = Annotated[PaymentService, Depends(_payment_service)]


@router.post("/api/payments/callback")
async def payment_callback(
    request: Request,
    service: PaymentServiceDep,
    x_signature: Annotated[str | None, Header()] = None,
) -> CallbackResult:
    """Called by the payment gateway. No login: the signature proves who sent it."""
    # The signature covers the exact bytes sent, so read them before any parsing.
    raw_body = await request.body()
    # The database work is ordinary blocking code: run it off the event loop.
    return await run_in_threadpool(service.handle_callback, raw_body, x_signature)


@router.post("/api/fake-gateway/pay")
def fake_gateway_pay(
    body: FakePayRequest,
    customer: Annotated[CurrentUser, Depends(require_role(Role.CUSTOMER))],
    session: SessionDep,
    payments: PaymentServiceDep,
    secret: SecretDep,
    enabled: Annotated[bool, Depends(get_fake_gateway_enabled)],
) -> CallbackResult:
    """Simulation only: finish paying one of your online orders, succeeding or failing."""
    if not enabled:
        raise NotFoundError("FAKE_GATEWAY_DISABLED", "The fake payment gateway is switched off")
    service = FakeGatewayService(
        SqlOrderRepository(session),
        SqlCustomerRepository(session),
        SqlPartnerRepository(session),
        payments,
        secret,
    )
    return service.pay(customer, body.order_id, body.outcome)
