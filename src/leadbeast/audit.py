"""Audit log: every On/Off, add, remove, approve and outcome is written here."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.models import AuditLog


async def record(
    session: AsyncSession, actor: str, action: str, entity: str, before: Any = None, after: Any = None
) -> None:
    session.add(AuditLog(actor=actor, action=action, entity=entity, before=before, after=after))
    await session.flush()
