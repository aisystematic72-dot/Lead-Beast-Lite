"""Campaigns and runs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.audit import record
from leadbeast.business360.lights import LIGHTS
from leadbeast.config import get_settings
from leadbeast.models import Campaign, Run, RunSourceStats, SourceSetting
from leadbeast.sourcing import registry
from leadbeast.sourcing.areas import UnknownArea, resolve
from leadbeast.sourcing.plan import relevant

STEPS = [
    "Build source plan",
    "Collect from sources",
    "Merge and de-duplicate",
    "Save evidence",
    "Run Business 360",
    "Rank the weakest",
]
MIN_CAP, MAX_CAP = 5, 500
# Rough request count per paid source for a run; used for the cost shown before the owner approves.
PAID_REQUESTS = {"google_places": lambda cap: min(5, max(1, (cap + 19) // 20)), "contact_finder": lambda cap: cap}


class CampaignError(ValueError):
    code = "invalid"


class RunBusy(CampaignError):
    code = "run_in_progress"


def validate(industry: str, area: str, cap: int, services: list[str]) -> None:
    if industry not in registry.industries():
        raise CampaignError("Choose an Industry from the list.")
    if not area.strip():
        raise CampaignError("Give an area.")
    try:
        resolve(area)
    except UnknownArea as exc:
        raise CampaignError(str(exc)) from exc
    if not MIN_CAP <= cap <= MAX_CAP:
        raise CampaignError(f"Business cap must be {MIN_CAP} to {MAX_CAP}.")
    bad = [s for s in services if s not in LIGHTS]
    if bad or not services:
        raise CampaignError("Choose at least one service: Website, SEO, GMB, Content, AEO.")


async def create(
    session: AsyncSession,
    *,
    name: str,
    industry: str,
    area: str,
    cap: int,
    services: list[str],
    user_id: int | None,
    actor: str,
) -> Campaign:
    validate(industry, area, cap, services)
    c = Campaign(
        name=name.strip() or f"{industry} in {area}",
        industry=industry,
        area=area.strip(),
        cap=cap,
        services=services,
        target_by={},
        created_by=user_id,
    )
    session.add(c)
    await session.flush()
    await record(
        session,
        actor,
        "campaign.create",
        f"campaign:{c.id}",
        None,
        {"industry": industry, "area": area, "cap": cap, "services": services},
    )
    return c


async def update(
    session: AsyncSession, c: Campaign, *, industry: str, area: str, cap: int, services: list[str], actor: str
) -> Campaign:
    validate(industry, area, cap, services)
    before = {"industry": c.industry, "area": c.area, "cap": c.cap, "services": c.services}
    c.industry, c.area, c.cap, c.services = industry, area.strip(), cap, services
    await session.flush()
    await record(
        session,
        actor,
        "campaign.update",
        f"campaign:{c.id}",
        before,
        {"industry": industry, "area": area, "cap": cap, "services": services},
    )
    return c


async def list_campaigns(session: AsyncSession) -> list[Campaign]:
    return list((await session.execute(select(Campaign).order_by(Campaign.created_at.desc()))).scalars())


async def active_run(session: AsyncSession, campaign_id: int) -> Run | None:
    res = await session.execute(
        select(Run).where(Run.campaign_id == campaign_id, Run.status.in_(["queued", "running"])).limit(1)
    )
    return res.scalar_one_or_none()


async def latest_run(session: AsyncSession, campaign_id: int) -> Run | None:
    res = await session.execute(
        select(Run).where(Run.campaign_id == campaign_id).order_by(Run.created_at.desc(), Run.id.desc()).limit(1)
    )
    return res.scalar_one_or_none()


async def paid_sources_needing_ok(session: AsyncSession, campaign: Campaign) -> list[dict[str, Any]]:
    """Paid sources that are added, On and relevant: each needs the owner's OK and shows its cost."""
    settings = {s.source_id: s for s in (await session.execute(select(SourceSetting))).scalars()}
    out = []
    for src in registry.sources().values():
        st = settings.get(src.id)
        if src.layer != "paid" or st is None or not (st.added and st.enabled) or not relevant(src, campaign.industry):
            continue
        n = PAID_REQUESTS.get(src.id, lambda cap: 1)(campaign.cap)
        out.append({"id": src.id, "name": src.name, "requests": n, "cost": round(n * src.cost_per_request, 2)})
    return out


async def month_spend(session: AsyncSession) -> float:
    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    res = await session.execute(
        select(func.coalesce(func.sum(RunSourceStats.cost), 0.0)).where(RunSourceStats.at >= start)
    )
    return float(res.scalar() or 0.0)


async def start_run(
    session: AsyncSession,
    campaign: Campaign,
    *,
    user_id: int | None,
    actor: str,
    approve_paid: bool = False,
) -> Run:
    if await active_run(session, campaign.id):
        raise RunBusy("A run is already in progress for this campaign.")
    paid = await paid_sources_needing_ok(session, campaign)
    approved: list[str] = []
    cost = 0.0
    if paid and approve_paid:
        cost = sum(p["cost"] for p in paid)
        cap = get_settings().monthly_spend_cap
        if await month_spend(session) + cost > cap:
            raise CampaignError(f"This run would pass the monthly spend cap of ${cap:.2f}. Paid sources were not run.")
        approved = [p["id"] for p in paid]
    run = Run(
        campaign_id=campaign.id,
        status="queued",
        step=0,
        notes={},
        paid_approved=approved,
        approved_cost=cost,
        started_by=user_id,
    )
    session.add(run)
    await session.flush()
    await record(
        session,
        actor,
        "run.start",
        f"run:{run.id}",
        None,
        {"campaign_id": campaign.id, "paid_approved": approved, "approved_cost": cost},
    )
    return run


async def run_stats(session: AsyncSession, run_id: int) -> list[RunSourceStats]:
    res = await session.execute(
        select(RunSourceStats).where(RunSourceStats.run_id == run_id).order_by(RunSourceStats.id)
    )
    return list(res.scalars())


def step_states(run: Run | None) -> list[dict[str, Any]]:
    out = []
    for i, label in enumerate(STEPS, start=1):
        if run is None:
            state = "waiting"
        elif run.status == "done" or run.step > i:
            state = "done"
        elif run.step == i and run.status == "running":
            state = "running"
        elif run.step == i and run.status == "failed":
            state = "failed"
        else:
            state = "waiting"
        warnings = list((run.notes or {}).get(str(i), [])) if run else []
        out.append({"n": i, "label": label, "state": state, "warnings": warnings})
    return out
