"""Login endpoint."""

from fastapi import APIRouter

from app.api.dependencies import SessionDep, TokenServiceDep
from app.repositories.users import SqlUserRepository
from app.schemas.auth import LoginRequest, LoginResponse
from app.services.auth import AuthService

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def login(
    body: LoginRequest, session: SessionDep, tokens: TokenServiceDep
) -> LoginResponse:
    result = AuthService(SqlUserRepository(session), tokens).login(
        body.email, body.password
    )
    return LoginResponse(token=result.token, role=result.role)
