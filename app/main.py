"""Entry point: builds the FastAPI application."""

import logging

from fastapi import FastAPI

from app.api import accounts, auth, health, invoices, orders, payments, products, reports
from app.api.errors import register_error_handlers

# Errors logged by the app appear in the server window with a timestamp.
# (Does nothing if logging was already set up, e.g. by a test runner.)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app() -> FastAPI:
    app = FastAPI(title="Cloudex", summary="Billing and reseller commerce API")
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(products.router)
    app.include_router(accounts.partners_router)
    app.include_router(accounts.customers_router)
    app.include_router(orders.router)
    app.include_router(invoices.router)
    app.include_router(payments.router)
    app.include_router(reports.router)
    return app


app = create_app()
