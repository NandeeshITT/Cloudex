"""The audit log: a record of every change and who made it.

Entries are only added, never changed or deleted. They are written in the same
transaction as the change itself, so the log can't disagree with the data.
"""

import uuid
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.db.models import AuditLog
from app.domain.enums import AuditAction


class AuditRepository(Protocol):
    def record_action(
        self,
        actor_id: uuid.UUID | None,
        action: AuditAction,
        entity_type: str,
        entity_id: uuid.UUID,
        details: dict[str, Any] | None = None,
    ) -> None: ...


class SqlAuditRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def record_action(
        self,
        actor_id: uuid.UUID | None,
        action: AuditAction,
        entity_type: str,
        entity_id: uuid.UUID,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Add an entry. It is saved by the caller's commit, together with the change."""
        self._session.add(
            AuditLog(
                actor_user_id=actor_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                details=details or {},
            )
        )
