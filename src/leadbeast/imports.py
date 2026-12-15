"""Owner CSV imports: GMB listing data (decision D2) and hand-entered businesses."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.audit import record
from leadbeast.business360 import service as b360
from leadbeast.evidence import ledger
from leadbeast.evidence.ledger import NewFact
from leadbeast.models import Business, HandEntry
from leadbeast.normalize import city_key, domain_of, email_key, name_key, phone_key
from leadbeast.sourcing import registry

GMB_COLUMNS = [
    "name",
    "city",
    "phone",
    "website",
    "listing_exists",
    "claimed",
    "hours",
    "photos",
    "reviews",
    "recent_posts",
]
HAND_COLUMNS = ["industry", "city", "name", "phone", "website", "email", "contact_name", "contact_role"]
YES = {"yes", "y", "true", "1"}
NO = {"no", "n", "false", "0"}
MAX_ROWS = 5000


class ImportErrorPlain(ValueError):
    pass


@dataclass
class ImportResult:
    rows: int = 0
    matched: int = 0
    added: int = 0
    skipped: list[str] = field(default_factory=list)
    campaigns: set[int] = field(default_factory=set)


def _rows(text: str, required: list[str]) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    cols = [c.strip().lower() for c in (reader.fieldnames or [])]
    missing = [c for c in required if c not in cols]
    if missing:
        raise ImportErrorPlain(f"Missing columns: {', '.join(missing)}")
    out = []
    for i, row in enumerate(reader):
        if i >= MAX_ROWS:
            break
        out.append({(k or "").strip().lower(): (v or "").strip() for k, v in row.items()})
    return out


def _bool_fact(signal: str, raw: str) -> NewFact | None:
    v = raw.lower()
    if v in YES:
        return NewFact(signal, "manually_verified", True, 1.0)
    if v in NO:
        return NewFact(signal, "manually_verified", False, 1.0)
    return None


async def _match(session: AsyncSession, row: dict[str, str]) -> Business | None:
    conds = []
    pk = phone_key(row.get("phone"))
    d = domain_of(row.get("website")) if row.get("website") else None
    if pk:
        conds.append(Business.phone_key == pk)
    if d:
        conds.append(Business.domain == d)
    if conds:
        b = (await session.execute(select(Business).where(or_(*conds)).limit(1))).scalar_one_or_none()
        if b:
            return b
    nk, ck = name_key(row.get("name")), city_key(row.get("city"))
    if nk and ck:
        return (
            await session.execute(select(Business).where(Business.name_key == nk, Business.city_key == ck).limit(1))
        ).scalar_one_or_none()
    return None


async def import_gmb(session: AsyncSession, text: str, actor: str) -> ImportResult:
    res = ImportResult()
    for row in _rows(text, ["name", "listing_exists"]):
        res.rows += 1
        b = await _match(session, row)
        if b is None:
            res.skipped.append(f"{row.get('name')}: no matching business")
            continue
        facts = [
            f
            for f in (
                _bool_fact("gmb_listing_exists", row.get("listing_exists", "")),
                _bool_fact("gmb_claimed", row.get("claimed", "")),
                _bool_fact("gmb_hours", row.get("hours", "")),
                _bool_fact("gmb_recent_posts", row.get("recent_posts", "")),
            )
            if f
        ]
        for col, signal in (("photos", "gmb_photos"), ("reviews", "gmb_reviews")):
            raw = row.get(col, "")
            if raw.isdigit():
                facts.append(NewFact(signal, "manually_verified", int(raw), 1.0))
        if row.get("phone") and b.phone_key:
            facts.append(NewFact("gmb_phone_match", "manually_verified", phone_key(row["phone"]) == b.phone_key, 1.0))
        if not facts:
            res.skipped.append(f"{row.get('name')}: no listing values")
            continue
        await ledger.add(session, b.id, "gmb_import", facts)
        res.matched += 1
        res.campaigns.update(await b360.campaigns_for_business(session, b.id))
    await record(session, actor, "gmb.import", "evidence", None, {"rows": res.rows, "matched": res.matched})
    return res


async def import_hand(session: AsyncSession, text: str, actor: str, user_id: int | None) -> ImportResult:
    res = ImportResult()
    industries = {k.lower(): k for k in registry.industries()}
    for row in _rows(text, ["industry", "city", "name"]):
        res.rows += 1
        ind = industries.get(row["industry"].lower())
        if not ind or not row["name"] or not row["city"]:
            res.skipped.append(f"{row.get('name') or '(no name)'}: needs a known Industry, a name and a city")
            continue
        session.add(
            HandEntry(
                industry=ind,
                city=row["city"],
                name=row["name"],
                phone=row.get("phone") or None,
                website=row.get("website") or None,
                email=email_key(row.get("email")),
                contact_name=row.get("contact_name") or None,
                contact_role=row.get("contact_role") or None,
                added_by=user_id,
            )
        )
        res.added += 1
    await session.flush()
    await record(session, actor, "hand.import", "hand_entry", None, {"rows": res.rows, "added": res.added})
    return res
