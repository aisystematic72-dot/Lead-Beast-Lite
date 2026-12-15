"""Source registry loaded from configuration, and seeding of the starter On set."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.models import SourceRegistry, SourceSetting

REGISTRY_FILE = Path(__file__).with_name("registry.yaml")
LAYERS = ("unpaid", "paid", "blocked")
METHODS = ("direct", "crawl", "scrape", "hand", "ai_bot")


@dataclass(frozen=True)
class SourceDef:
    id: str
    name: str
    note: str
    layer: str
    method: str
    scope: str
    starts_on: bool
    collector: str | None
    cost_per_request: float = 0.0
    default_key_ref: str | None = None
    terms_url: str | None = None
    reviewed_on: str | None = None
    config: dict[str, Any] = field(default_factory=dict)


@lru_cache(maxsize=1)
def load_registry() -> dict[str, Any]:
    data = yaml.safe_load(REGISTRY_FILE.read_text(encoding="utf-8"))
    sources: dict[str, SourceDef] = {}
    for row in data["sources"]:
        if row["layer"] not in LAYERS or row["method"] not in METHODS:
            raise ValueError(f"Bad layer or method for source {row['id']}")
        if row["layer"] == "blocked" and row.get("starts_on"):
            raise ValueError(f"Blocked source {row['id']} cannot start On")
        sources[row["id"]] = SourceDef(
            id=row["id"],
            name=row["name"],
            note=row.get("note", ""),
            layer=row["layer"],
            method=row["method"],
            scope=row.get("scope", "all"),
            starts_on=bool(row.get("starts_on")),
            collector=row.get("collector"),
            cost_per_request=float(row.get("cost_per_request", 0.0)),
            default_key_ref=row.get("default_key_ref"),
            terms_url=row.get("terms_url"),
            reviewed_on=row.get("reviewed_on"),
            config=row.get("config") or {},
        )
    return {"sources": sources, "industries": data.get("industries", {})}


def sources() -> dict[str, SourceDef]:
    return dict(load_registry()["sources"])


def industries() -> dict[str, dict[str, Any]]:
    return dict(load_registry()["industries"])


async def seed(session: AsyncSession) -> int:
    """Load the registry into the database. Existing settings are kept; new sources start as configured."""
    count = 0
    existing = {r.id: r for r in (await session.execute(select(SourceRegistry))).scalars()}
    settings = {s.source_id: s for s in (await session.execute(select(SourceSetting))).scalars()}
    for s in sources().values():
        row = existing.get(s.id) or SourceRegistry(id=s.id)
        row.name, row.note, row.layer, row.method = s.name, s.note, s.layer, s.method
        row.industry_scope, row.terms_url, row.reviewed_on = s.scope, s.terms_url, s.reviewed_on
        row.cost_per_request, row.starts_on = s.cost_per_request, s.starts_on
        if s.id not in existing:
            session.add(row)
            count += 1
        await session.flush()
        st = settings.get(s.id)
        if st is None:
            # Default every source Off, then switch on the starter set (open item O39).
            st = SourceSetting(source_id=s.id, enabled=False, added=False, key_ref=s.default_key_ref)
            if s.starts_on and s.layer == "unpaid":
                st.enabled = True
            session.add(st)
        if s.layer == "blocked":
            st.enabled = False  # never On, whatever the database said
    await session.flush()
    return count
