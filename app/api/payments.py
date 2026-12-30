"""The payment gateway's callback, and the simulated gateway used for demos and tests."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from starlette.concurrency import run_in_threadpool

from app.adapters.security import CurrentUser
from app.api.dependencies import BillingDep, SessionDep, require_role
from app.config import Settings, get_settings
from app.domain.enums import Role
from app.domain.errors import NotFoundError
from app.repositories.audit import SqlAuditRepository
from app.repositories.orders import SqlOrderRepository
from app.repositories.partners import SqlCustomerRepository, SqlPartnerRepository
from app.repositories.payments import SqlPaymentEventRepository
from app.schemas.payments import CallbackResult, SimulatedPayRequest
from app.services.payments import SimulatedGatewayService, PaymentService

router = APIRouter(tags=["payments"])

SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_webhook_secret(settings: SettingsDep) -> str:
    return settings.payment_webhook_secret.get_secret_value()


def is_simulated_gateway_enabled(settings: SettingsDep) -> bool:
    return settings.simulated_gateway_enabled


SecretDep = Annotated[str, Depends(get_webhook_secret)]


def _build_payment_service(session: SessionDep, secret: SecretDep, billing: BillingDep) -> PaymentService:
    return PaymentService(
        session,
        SqlOrderRepository(session),
        SqlPaymentEventRepository(session),
        billing,
        SqlAuditRepository(session),
        secret,
    )


PaymentServiceDep = Annotated[PaymentService, Depends(_build_payment_service)]


@router.post("/api/payments/callback")
async def receive_payment_callback(
    request: Request,
    service: PaymentServiceDep,
    x_signature: Annotated[str | None, Header()] = None,
) -> CallbackResult:
    """Called by the payment gateway. No login: the signature proves who sent it."""
    # The signature covers the exact bytes sent, so read them before any parsing.
    raw_body = await request.body()
    # The database work is ordinary blocking code: run it off the event loop.
    return await run_in_threadpool(service.handle_callback, raw_body, x_signature)


@router.post("/api/simulated-gateway/pay")
def simulate_payment_gateway(
    body: SimulatedPayRequest,
    customer: Annotated[CurrentUser, Depends(require_role(Role.CUSTOMER))],
    session: SessionDep,
    payments: PaymentServiceDep,
    secret: SecretDep,
    enabled: Annotated[bool, Depends(is_simulated_gateway_enabled)],
) -> CallbackResult:
    """Simulation only: finish paying one of your online orders, succeeding or failing."""
    if not enabled:
        raise NotFoundError("SIMULATED_GATEWAY_DISABLED", "The simulated payment gateway is switched off")
    service = SimulatedGatewayService(
        SqlOrderRepository(session),
        SqlCustomerRepository(session),
        SqlPartnerRepository(session),
        payments,
        secret,
    )
    return service.simulate_payment(customer, body.order_id, body.outcome)
