"""Shared building blocks that FastAPI passes into endpoints."""

from collections.abc import Callable
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.adapters.clock import Clock, SystemClock
from app.adapters.security import CurrentUser, TokenService
from app.config import Settings, get_settings
from app.db.session import get_session
from app.domain.enums import Role
from app.domain.errors import AuthenticationError, PermissionDeniedError
from app.repositories.audit import SqlAuditRepository
from app.repositories.invoices import SqlDocumentCounterRepository, SqlInvoiceRepository
from app.services.billing import BillingService

SessionDep = Annotated[Session, Depends(get_session)]

# auto_error=False: we raise our own error, so the response has our error shape.
_bearer = HTTPBearer(auto_error=False)


def get_token_service(
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenService:
    return TokenService(
        settings.jwt_secret.get_secret_value(), settings.jwt_expiry_minutes
    )


TokenServiceDep = Annotated[TokenService, Depends(get_token_service)]


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    tokens: TokenServiceDep,
) -> CurrentUser:
    if credentials is None:
        raise AuthenticationError("NOT_AUTHENTICATED", "Please log in")
    return tokens.verify_token(credentials.credentials)


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def require_role(*allowed_roles: Role) -> Callable[[CurrentUser], CurrentUser]:
    """Build a dependency that lets only the given roles through."""

    def check_role(user: CurrentUserDep) -> CurrentUser:
        if user.role not in allowed_roles:
            raise PermissionDeniedError(
                "FORBIDDEN", "Your role is not allowed to do this"
            )
        return user

    return check_role


AdminDep = Annotated[CurrentUser, Depends(require_role(Role.ADMIN))]


def get_clock() -> Clock:
    return SystemClock()


def get_billing_service(
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> BillingService:
    """Marks orders paid. Shared by the payment callback and admin approval."""
    return BillingService(
        session,
        SqlInvoiceRepository(session),
        SqlDocumentCounterRepository(session),
        SqlAuditRepository(session),
        clock,
        ZoneInfo(settings.business_timezone),
    )


BillingDep = Annotated[BillingService, Depends(get_billing_service)]
