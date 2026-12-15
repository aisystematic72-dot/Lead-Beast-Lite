"""Business 360 snapshots in the database."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.business360.lights import compute_lights
from leadbeast.business360.rank import effective_weights, score, sort_key
from leadbeast.evidence import ledger
from leadbeast.models import Business, Business360Snapshot, Campaign, CampaignBusiness
from leadbeast.packs import load_pack


@dataclass
class Ranked:
    business: Business
    snapshot: Business360Snapshot


def campaign_weights(campaign: Campaign, pack: dict[str, Any]) -> dict[str, float]:
    override = (campaign.target_by or {}).get("business360_weights")
    return effective_weights(pack, campaign.services or None, override)


async def refresh(session: AsyncSession, campaign_id: int) -> int:
    """Write a new snapshot for every business in the campaign. Returns how many."""
    pack = load_pack("business360")
    campaign = await session.get(Campaign, campaign_id)
    if campaign is None:
        return 0
    weights = campaign_weights(campaign, pack)
    res = await session.execute(
        select(Business)
        .join(CampaignBusiness, CampaignBusiness.business_id == Business.id)
        .where(CampaignBusiness.campaign_id == campaign_id)
    )
    businesses = list(res.scalars())
    facts = await ledger.facts_for(session, [b.id for b in businesses])
    snaps = []
    for b in businesses:
        lights = compute_lights(facts[b.id], pack)
        s = score({k: v.health for k, v in lights.items()}, weights, pack, closed=bool(b.closed_reason))
        snap = Business360Snapshot(
            business_id=b.id,
            campaign_id=campaign_id,
            lights={k: v.to_json() for k, v in lights.items()},
            opportunity=s.opportunity,
            priority=s.priority,
            confidence=s.confidence,
            known_count=s.known_count,
            model_version=pack["_ref"],
        )
        session.add(snap)
        snaps.append((b, snap))
    await session.flush()
    await assign_ranks(session, campaign_id, snaps)
    return len(snaps)


async def assign_ranks(
    session: AsyncSession, campaign_id: int, snaps: list[tuple[Business, Business360Snapshot]]
) -> None:
    ordered = sorted(snaps, key=lambda t: sort_key(t[1].priority, t[1].opportunity, t[0].name))
    rank_of = {b.id: i + 1 for i, (b, _) in enumerate(ordered)}
    res = await session.execute(select(CampaignBusiness).where(CampaignBusiness.campaign_id == campaign_id))
    for cb in res.scalars():
        cb.rank = rank_of.get(cb.business_id)
    await session.flush()


async def latest(session: AsyncSession, campaign_id: int) -> list[Ranked]:
    """Latest snapshot per business, sorted by the ranking rules."""
    sub = (
        select(Business360Snapshot)
        .where(Business360Snapshot.campaign_id == campaign_id)
        .ext(distinct_on(Business360Snapshot.business_id))
        .order_by(
            Business360Snapshot.business_id, Business360Snapshot.computed_at.desc(), Business360Snapshot.id.desc()
        )
        .subquery()
    )
    from sqlalchemy.orm import aliased

    snap = aliased(Business360Snapshot, sub)
    res = await session.execute(select(Business, snap).join(snap, snap.business_id == Business.id))
    rows = [Ranked(b, s) for b, s in res.all()]
    rows.sort(key=lambda r: sort_key(r.snapshot.priority, r.snapshot.opportunity, r.business.name))
    return rows


async def latest_for_business(
    session: AsyncSession, business_id: int, campaign_id: int | None = None
) -> Business360Snapshot | None:
    q = select(Business360Snapshot).where(Business360Snapshot.business_id == business_id)
    if campaign_id is not None:
        q = q.where(Business360Snapshot.campaign_id == campaign_id)
    q = q.order_by(Business360Snapshot.computed_at.desc(), Business360Snapshot.id.desc()).limit(1)
    return (await session.execute(q)).scalar_one_or_none()


async def campaigns_for_business(session: AsyncSession, business_id: int) -> list[int]:
    res = await session.execute(select(CampaignBusiness.campaign_id).where(CampaignBusiness.business_id == business_id))
    return list(res.scalars())
