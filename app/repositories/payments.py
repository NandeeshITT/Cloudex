"""Payment events: every gateway callback we have accepted."""

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import PaymentEvent


class PaymentEventRepository(Protocol):
    def exists(self, event_id: str) -> bool: ...

    def add(self, event: PaymentEvent) -> None: ...


class SqlPaymentEventRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def exists(self, event_id: str) -> bool:
        query = select(PaymentEvent.id).where(PaymentEvent.event_id == event_id)
        return self._session.scalar(query) is not None

    def add(self, event: PaymentEvent) -> None:
        self._session.add(event)
