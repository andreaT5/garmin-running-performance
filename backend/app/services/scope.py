"""Tenant scoping helpers.

Every read/write of athlete data goes through a :class:`TenantScope`, which
binds the tenant and the owning user. Query helpers in this module always
apply both filters so a missing ``where`` clause cannot leak data across
tenants.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, tzinfo
from typing import Any, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import defer
from sqlalchemy.orm.strategy_options import _AbstractLoad
from sqlmodel import Session, SQLModel, select
from sqlmodel.sql.expression import SelectOfScalar

T = TypeVar("T", bound=SQLModel)


@dataclass(frozen=True)
class TenantScope:
    tenant_id: uuid.UUID
    user_id: uuid.UUID

    def select(self, model: type[T]) -> SelectOfScalar[T]:
        """``select(model)`` filtered on tenant and owner."""
        table: Any = model
        return select(model).where(
            table.tenant_id == self.tenant_id, table.user_id == self.user_id
        )

    def get(self, session: Session, model: type[T], id: uuid.UUID) -> T | None:
        """Primary-key lookup that returns ``None`` for rows outside the scope."""
        obj = session.get(model, id)
        if obj is None:
            return None
        row: Any = obj
        if row.tenant_id != self.tenant_id or row.user_id != self.user_id:
            return None
        return obj


def resolve_tz(name: str | None) -> tzinfo:
    if not name:
        return UTC
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError:
        return UTC


def deferred(*columns: Any) -> list[_AbstractLoad]:
    """Loader options deferring heavy (JSON) columns not needed by a query."""
    return [defer(c) for c in columns]
