"""Entry point: builds the FastAPI application."""

from fastapi import FastAPI

from app.api import health


def create_app() -> FastAPI:
    app = FastAPI(title="Cloudex", summary="Billing and reseller commerce API")
    app.include_router(health.router)
    return app


app = create_app()
