"""Evidence ledger. Append only: this module has no update or delete (rule F4)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.evidence.facts import STATES, Fact, Facts, fold
from leadbeast.models import Evidence, utcnow


@dataclass
class NewFact:
    signal: str
    state: str
    value: Any = None
    confidence: float = 1.0
    source_url: str | None = None


class EvidenceError(ValueError):
    pass


async def add(
    session: AsyncSession,
    business_id: int,
    source_id: str,
    facts: Iterable[NewFact],
    run_id: int | None = None,
    observed_at: datetime | None = None,
) -> list[Evidence]:
    at = observed_at or utcnow()
    rows = []
    for f in facts:
        if f.state not in STATES:
            raise EvidenceError(f"Unknown evidence state {f.state!r}")
        if not 0.0 <= f.confidence <= 1.0:
            raise EvidenceError("Confidence must be between 0 and 1")
        rows.append(
            Evidence(
                business_id=business_id,
                signal=f.signal,
                state=f.state,
                value=f.value,
                source_id=source_id,
                source_url=f.source_url,
                run_id=run_id,
                observed_at=at,
                confidence=f.confidence,
            )
        )
    session.add_all(rows)
    await session.flush()
    return rows


def to_fact(e: Evidence) -> Fact:
    return Fact(
        signal=e.signal,
        state=e.state,
        value=e.value,
        source_id=e.source_id,
        observed_at=e.observed_at,
        confidence=e.confidence,
        id=e.id,
        source_url=e.source_url,
    )


async def rows_for(session: AsyncSession, business_ids: Sequence[int]) -> dict[int, list[Evidence]]:
    out: dict[int, list[Evidence]] = {b: [] for b in business_ids}
    if not business_ids:
        return out
    res = await session.execute(select(Evidence).where(Evidence.business_id.in_(business_ids)).order_by(Evidence.id))
    for e in res.scalars():
        out[e.business_id].append(e)
    return out


async def facts_for(session: AsyncSession, business_ids: Sequence[int]) -> dict[int, Facts]:
    rows = await rows_for(session, business_ids)
    return {b: fold(to_fact(e) for e in es) for b, es in rows.items()}
