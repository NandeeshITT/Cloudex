"""Liveness check: answers if the API process is up."""

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
def check_health() -> dict[str, str]:
    return {"status": "ok"}
