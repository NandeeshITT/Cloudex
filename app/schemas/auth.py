"""Login request and response."""

from pydantic import BaseModel, Field

from app.domain.enums import Role


class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=254)
    # The upper limit stops huge passwords from tying up the slow hash function.
    password: str = Field(min_length=1, max_length=128)


class LoginResponse(BaseModel):
    token: str
    role: Role
