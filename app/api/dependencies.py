"""Shared building blocks that FastAPI passes into endpoints."""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.adapters.security import CurrentUser, TokenService
from app.config import Settings, get_settings
from app.db.session import get_session
from app.domain.enums import Role
from app.domain.errors import AuthenticationError, PermissionDeniedError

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
    return tokens.verify(credentials.credentials)


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def require_role(*allowed: Role) -> Callable[[CurrentUser], CurrentUser]:
    """Build a dependency that lets only the given roles through."""

    def check(user: CurrentUserDep) -> CurrentUser:
        if user.role not in allowed:
            raise PermissionDeniedError(
                "FORBIDDEN", "Your role is not allowed to do this"
            )
        return user

    return check


AdminDep = Annotated[CurrentUser, Depends(require_role(Role.ADMIN))]
