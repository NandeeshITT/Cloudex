"""Entry point: builds the FastAPI application."""

from fastapi import FastAPI

from app.api import auth, health
from app.api.errors import register_error_handlers


def create_app() -> FastAPI:
    app = FastAPI(title="Cloudex", summary="Billing and reseller commerce API")
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    return app


app = create_app()
