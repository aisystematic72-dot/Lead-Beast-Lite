"""Data for screens, shared by the JSON API and the HTML pages."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.business360 import service as b360
from leadbeast.business360.lights import LABELS, LETTERS, LIGHTS
from leadbeast.business360.rank import PRIORITY_LABEL, PRIORITY_ORDER
from leadbeast.calls.service import OUTCOMES
from leadbeast.campaigns import service as campaigns
from leadbeast.dialer import board as dialer_board
from leadbeast.dnc import service as dnc
from leadbeast.evidence import ledger
from leadbeast.models import (
    AuditLog,
    Business,
    Business360Snapshot,
    CallActivity,
    Campaign,
    CampaignBusiness,
    DoNotContact,
    EmailDraft,
    Handoff,
    Run,
)

SOURCE_NAMES: dict[str, str] = {}


def source_name(source_id: str) -> str:
    if not SOURCE_NAMES:
        from leadbeast.sourcing import registry

        SOURCE_NAMES.update({k: v.name for k, v in registry.sources().items()})
    return SOURCE_NAMES.get(source_id, source_id)


def lights_view(lights: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for n in LIGHTS:
        v = lights.get(n, {})
        out.append(
            {
                "key": n,
                "letter": LETTERS[n],
                "label": LABELS[n],
                "colour": v.get("colour", "unknown"),
                "health": v.get("health"),
                "reason": v.get("reason", ""),
                "lines": v.get("lines", []),
            }
        )
    return out


def snapshot_json(b: Business, s: Business360Snapshot, blocked: bool) -> dict[str, Any]:
    return {
        "business_id": b.id,
        "name": b.name,
        "city": b.city,
        "website": b.website,
        "phone": b.phone,
        "lights": s.lights,
        "opportunity": s.opportunity,
        "priority": s.priority,
        "priority_label": PRIORITY_LABEL.get(s.priority, s.priority),
        "confidence": s.confidence,
        "known_count": s.known_count,
        "closed_reason": b.closed_reason,
        "do_not_contact": blocked,
        "model_version": s.model_version,
        "computed_at": s.computed_at.isoformat(),
    }


async def business360_list(
    session: AsyncSession, campaign_id: int, priority: str | None = None, q: str | None = None
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    ranked = await b360.latest(session, campaign_id)
    blocked = await dnc.blocked_ids(session, [r.business.id for r in ranked])
    counts = Counter(r.snapshot.priority for r in ranked)
    rows = []
    for r in ranked:
        if priority and priority != "all" and r.snapshot.priority != priority:
            continue
        if q and q.lower() not in r.business.name.lower():
            continue
        rows.append(snapshot_json(r.business, r.snapshot, r.business.id in blocked))
    return rows, dict(counts)


async def business_detail(session: AsyncSession, business_id: int, campaign_id: int | None) -> dict[str, Any] | None:
    b = await session.get(Business, business_id)
    if b is None:
        return None
    snap = await b360.latest_for_business(session, business_id, campaign_id)
    blocked = await dnc.is_blocked(session, business_id)
    ev = (await ledger.rows_for(session, [business_id]))[business_id]
    evidence = [
        {
            "signal": e.signal,
            "state": e.state,
            "value": e.value,
            "source": source_name(e.source_id),
            "source_id": e.source_id,
            "url": e.source_url,
            "date": e.observed_at.isoformat(),
            "confidence": e.confidence,
        }
        for e in reversed(ev)
    ]
    return {
        "business": b,
        "snapshot": snap,
        "blocked": blocked,
        "evidence": evidence,
        "lights": lights_view(snap.lights) if snap else [],
        "json": {
            **(snapshot_json(b, snap, blocked) if snap else {"business_id": b.id, "name": b.name}),
            "evidence": evidence,
        },
    }


async def board_rows(session: AsyncSession, campaign_id: int, include_low: bool = False) -> list[dict[str, Any]]:
    rows = await dialer_board.board(session, campaign_id, include_low)
    return [
        {
            "business_id": r.business.id,
            "name": r.business.name,
            "city": r.business.city,
            "contact_name": r.contact.name if r.contact else None,
            "contact_role": r.contact.role if r.contact else None,
            "phone": r.phone,
            "email": r.email,
            "website": r.business.website,
            "lights": r.snapshot.lights,
            "priority": r.snapshot.priority,
            "priority_label": PRIORITY_LABEL.get(r.snapshot.priority),
            "opportunity": r.snapshot.opportunity,
            "known_count": r.snapshot.known_count,
            "last_outcome": r.last.outcome if r.last else None,
            "last_outcome_label": OUTCOMES.get(r.last.outcome) if r.last else None,
            "group": r.group,
        }
        for r in rows
    ]


@dataclass
class Badges:
    business360: int = 0
    dialer: int = 0
    approvals: int = 0
    dnc: int = 0


async def badges(session: AsyncSession, campaign_id: int | None) -> Badges:
    b = Badges()
    if campaign_id:
        b.business360 = int(
            (
                await session.execute(
                    select(func.count(CampaignBusiness.id)).where(CampaignBusiness.campaign_id == campaign_id)
                )
            ).scalar()
            or 0
        )
        b.dialer = len(await dialer_board.board(session, campaign_id))
    b.approvals = int(
        (await session.execute(select(func.count(EmailDraft.id)).where(EmailDraft.status == "pending"))).scalar() or 0
    )
    b.dnc = int((await session.execute(select(func.count(DoNotContact.id)))).scalar() or 0)
    return b


async def overview(session: AsyncSession) -> dict[str, Any]:
    sourced = int((await session.execute(select(func.count(Business.id)))).scalar() or 0)
    # Latest snapshot per (business, campaign)
    sub = (
        select(Business360Snapshot)
        .ext(distinct_on(Business360Snapshot.business_id, Business360Snapshot.campaign_id))
        .order_by(
            Business360Snapshot.business_id,
            Business360Snapshot.campaign_id,
            Business360Snapshot.computed_at.desc(),
            Business360Snapshot.id.desc(),
        )
    )
    snaps = list((await session.execute(sub)).scalars())
    # One view per business: its most recent snapshot in any campaign
    latest: dict[int, Business360Snapshot] = {}
    for s in snaps:
        cur = latest.get(s.business_id)
        if cur is None or s.computed_at > cur.computed_at:
            latest[s.business_id] = s
    prio = Counter(s.priority for s in latest.values())
    red: Counter[str] = Counter()
    for s in latest.values():
        for n, v in (s.lights or {}).items():
            if v.get("colour") == "red":
                red[n] += 1
    calls = int((await session.execute(select(func.count(CallActivity.id)))).scalar() or 0)
    handoffs = int((await session.execute(select(func.count(Handoff.id)))).scalar() or 0)
    waiting = int(
        (await session.execute(select(func.count(EmailDraft.id)).where(EmailDraft.status == "pending"))).scalar() or 0
    )
    history: list[dict[str, Any]] = []
    for c in await campaigns.list_campaigns(session):
        runs = list(
            (
                await session.execute(select(Run).where(Run.campaign_id == c.id).order_by(Run.created_at.desc()))
            ).scalars()
        )
        found = int(
            (
                await session.execute(
                    select(func.count(CampaignBusiness.id)).where(CampaignBusiness.campaign_id == c.id)
                )
            ).scalar()
            or 0
        )
        top = sum(1 for s in snaps if s.campaign_id == c.id and s.priority == "top")
        if not runs:
            history.append({"campaign": c, "run": None, "found": found, "top": top})
        for r in runs[:3]:
            history.append({"campaign": c, "run": r, "found": found, "top": top})
    activity = list((await session.execute(select(AuditLog).order_by(AuditLog.at.desc()).limit(12))).scalars())
    return {
        "sourced": sourced,
        "top": prio.get("top", 0),
        "needs_data": prio.get("needs_data", 0),
        "calls": calls,
        "handoffs": handoffs,
        "waiting": waiting,
        "gaps": [{"key": n, "label": LABELS[n], "count": red.get(n, 0)} for n in LIGHTS],
        "priority_mix": [
            {"key": p, "label": PRIORITY_LABEL[p], "count": prio.get(p, 0)}
            for p in sorted(PRIORITY_LABEL, key=lambda k: PRIORITY_ORDER[k])
        ],
        "history": history,
        "activity": activity,
    }


def activity_text(a: AuditLog) -> str:
    after = a.after or {}
    return {
        "campaign.create": f"Campaign created ({after.get('industry', '')} in {after.get('area', '')})",
        "campaign.update": "Campaign changed",
        "run.start": "Sourcing run started",
        "source.on": f"Source switched On: {source_name(a.entity.split(':', 1)[-1])}",
        "source.off": f"Source switched Off: {source_name(a.entity.split(':', 1)[-1])}",
        "source.add": f"Paid source added: {source_name(a.entity.split(':', 1)[-1])}",
        "source.remove": f"Paid source removed: {source_name(a.entity.split(':', 1)[-1])}",
        "call.outcome": f"Call outcome logged: {OUTCOMES.get(after.get('outcome', ''), '')}",
        "draft.create": "Email draft sent for approval",
        "draft.approve": "Email approved and handed off (nothing sent)",
        "draft.reject": "Email draft rejected",
        "dnc.add": "Added to Do not contact",
        "user.create": "User created",
        "gmb.import": "GMB listing data imported",
        "hand.import": "Businesses imported by hand",
    }.get(a.action, a.action)


async def campaign_or_latest(session: AsyncSession, campaign_id: int | None) -> Campaign | None:
    if campaign_id:
        c = await session.get(Campaign, campaign_id)
        if c:
            return c
    cs = await campaigns.list_campaigns(session)
    return cs[0] if cs else None
