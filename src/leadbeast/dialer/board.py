"""Dialer board: call desk joined with Business 360 snapshots and the best contact (doc 2, section 9)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.business360 import service as b360
from leadbeast.calls import service as calls
from leadbeast.dnc import service as dnc
from leadbeast.models import Business, Business360Snapshot, CallActivity, Contact

DESK_GROUPS = ("todo", "follow", "meeting", "fix")
LISTED = ("top", "good", "needs_data")


@dataclass
class DeskEntry:
    business_id: int
    campaign_id: int
    name: str
    priority: str | None  # None when there is no snapshot in this campaign
    opportunity: int | None
    closed: bool
    blocked: bool
    group: str


def group_for(priority: str | None, last_outcome: str | None) -> str:
    if last_outcome == "do_not_contact":
        return "dnc"
    if last_outcome == "not_interested":
        return "done"
    if last_outcome == "spoke_interested":
        return "meeting"
    if last_outcome in ("voicemail", "call_back"):
        return "follow"
    if priority == "needs_data":
        return "fix"
    return "todo"


def pick_desk(entries: Iterable[DeskEntry], campaign_id: int, include_low: bool = False) -> list[DeskEntry]:
    """Keep entries with a snapshot in this campaign, not excluded/closed/blocked, in a working group."""
    listed = set(LISTED) | ({"low"} if include_low else set())
    kept = [
        e
        for e in entries
        if e.campaign_id == campaign_id
        and e.priority is not None
        and e.priority != "excluded"
        and e.priority in listed
        and not e.closed
        and not e.blocked
        and e.group in DESK_GROUPS
    ]
    scored = sorted(
        (e for e in kept if e.opportunity is not None), key=lambda e: (-(e.opportunity or 0), e.name.lower())
    )
    unscored = sorted((e for e in kept if e.opportunity is None), key=lambda e: e.name.lower())
    return scored + unscored


def best_contact(contacts: list[Contact]) -> Contact | None:
    if not contacts:
        return None
    return sorted(contacts, key=lambda c: (not (c.email and c.name), not c.email, not c.name, not c.phone, c.id))[0]


@dataclass
class BoardRow:
    business: Business
    snapshot: Business360Snapshot
    contact: Contact | None
    last: CallActivity | None
    group: str

    @property
    def phone(self) -> str | None:
        return (self.contact.phone if self.contact and self.contact.phone else None) or self.business.phone

    @property
    def email(self) -> str | None:
        return self.contact.email if self.contact else None


async def contacts_for(session: AsyncSession, ids: list[int]) -> dict[int, list[Contact]]:
    out: dict[int, list[Contact]] = {i: [] for i in ids}
    if ids:
        res = await session.execute(select(Contact).where(Contact.business_id.in_(ids)))
        for c in res.scalars():
            out[c.business_id].append(c)
    return out


async def board(session: AsyncSession, campaign_id: int, include_low: bool = False) -> list[BoardRow]:
    ranked = await b360.latest(session, campaign_id)
    ids = [r.business.id for r in ranked]
    blocked = await dnc.blocked_ids(session, ids)
    last = await calls.last_outcomes(session, ids)
    entries = []
    by_id = {}
    for r in ranked:
        lo = last.get(r.business.id)
        g = group_for(r.snapshot.priority, lo.outcome if lo else None)
        entries.append(
            DeskEntry(
                r.business.id,
                campaign_id,
                r.business.name,
                r.snapshot.priority,
                r.snapshot.opportunity,
                bool(r.business.closed_reason),
                r.business.id in blocked,
                g,
            )
        )
        by_id[r.business.id] = (r, g)
    picked = pick_desk(entries, campaign_id, include_low)
    contacts = await contacts_for(session, [e.business_id for e in picked])
    rows = []
    for e in picked:
        r, g = by_id[e.business_id]
        rows.append(BoardRow(r.business, r.snapshot, best_contact(contacts[e.business_id]), last.get(e.business_id), g))
    return rows
