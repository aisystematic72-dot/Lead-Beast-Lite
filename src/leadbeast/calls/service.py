"""Call outcome log. LeadBeast never dials; a person calls and logs what happened."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.audit import record
from leadbeast.dnc import service as dnc
from leadbeast.models import Business, CallActivity

OUTCOMES = {
    "spoke_interested": "Spoke - interested",
    "voicemail": "Voicemail",
    "call_back": "Call back",
    "not_interested": "Not interested",
    "do_not_contact": "Do not contact",
}


class OutcomeError(ValueError):
    pass


async def log_outcome(
    session: AsyncSession,
    *,
    business_id: int,
    outcome: str,
    actor: str,
    user_id: int | None,
    campaign_id: int | None = None,
    note: str | None = None,
) -> CallActivity:
    if outcome not in OUTCOMES:
        raise OutcomeError("Unknown outcome.")
    if await session.get(Business, business_id) is None:
        raise OutcomeError("Business not found.")
    act = CallActivity(business_id=business_id, campaign_id=campaign_id, user_id=user_id, outcome=outcome, note=note)
    session.add(act)
    await session.flush()
    await record(session, actor, "call.outcome", f"business:{business_id}", None, {"outcome": outcome})
    if outcome == "do_not_contact":
        # Added at once (F8): the business leaves the board on the next read.
        await dnc.add(
            session,
            business_id=business_id,
            reason="Asked not to be contacted (call outcome)",
            actor=actor,
            added_by=user_id,
        )
    return act


async def last_outcomes(session: AsyncSession, business_ids: Sequence[int]) -> dict[int, CallActivity]:
    if not business_ids:
        return {}
    res = await session.execute(
        select(CallActivity)
        .where(CallActivity.business_id.in_(list(business_ids)))
        .ext(distinct_on(CallActivity.business_id))
        .order_by(CallActivity.business_id, CallActivity.at.desc(), CallActivity.id.desc())
    )
    return {c.business_id: c for c in res.scalars()}


async def count(session: AsyncSession) -> int:
    from sqlalchemy import func

    return int((await session.execute(select(func.count(CallActivity.id)))).scalar() or 0)
