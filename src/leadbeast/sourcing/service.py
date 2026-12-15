"""Sources screen and PATCH /api/sources: settings, relevance, last-run counts. Policy gate applies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.audit import record
from leadbeast.config import get_settings
from leadbeast.models import Run, RunSourceStats, SourceSetting
from leadbeast.sourcing import registry
from leadbeast.sourcing.plan import relevance_label
from leadbeast.sourcing.policy import PolicyError, SettingView, check_switch, is_blocked


@dataclass
class SourceRow:
    src: registry.SourceDef
    setting: SourceSetting
    relevance: str
    last_count: int | None
    last_error: str | None
    can_switch: bool
    switch_note: str


async def _settings(session: AsyncSession) -> dict[str, SourceSetting]:
    return {s.source_id: s for s in (await session.execute(select(SourceSetting))).scalars()}


async def last_run_counts(session: AsyncSession) -> dict[str, tuple[int, str | None]]:
    """Latest finished stats row per source."""
    res = await session.execute(
        select(RunSourceStats)
        .join(Run, Run.id == RunSourceStats.run_id)
        .where(RunSourceStats.skipped_reason.is_(None))
        .order_by(RunSourceStats.source_id, RunSourceStats.at.desc())
        .ext(distinct_on(RunSourceStats.source_id))
    )
    return {r.source_id: (r.returned, r.error_message) for r in res.scalars()}


async def list_sources(session: AsyncSession, industry: str | None) -> list[SourceRow]:
    settings = await _settings(session)
    counts = await last_run_counts(session)
    ai_ok = get_settings().ai_bot_allowed
    rows = []
    for src in registry.sources().values():
        st = settings.get(src.id) or SourceSetting(source_id=src.id, enabled=False, added=False)
        rel = relevance_label(src, industry)
        can, note = True, ""
        if is_blocked(src):
            can, note = False, "Blocked by policy"
        elif src.method == "ai_bot" and not ai_ok:
            can, note = False, "Off until the owner decides"
        elif rel.startswith("Not for"):
            can, note = False, rel
        elif src.layer == "paid" and not st.added:
            can, note = False, "Add it first"
        cnt = counts.get(src.id)
        rows.append(SourceRow(src, st, rel, cnt[0] if cnt else None, cnt[1] if cnt else None, can, note))
    return rows


async def change(
    session: AsyncSession,
    source_id: str,
    *,
    actor: str,
    enabled: bool | None = None,
    added: bool | None = None,
    industry: str | None = None,
) -> SourceSetting:
    src = registry.sources().get(source_id)
    if src is None:
        raise PolicyError("Unknown source", "not_found")
    settings = await _settings(session)
    st = settings.get(source_id)
    if st is None:
        st = SourceSetting(source_id=source_id, enabled=False, added=False, key_ref=src.default_key_ref)
        session.add(st)
    before: dict[str, Any] = {"enabled": st.enabled, "added": st.added}
    if added is not None:
        if src.layer != "paid":
            raise PolicyError("Only paid sources are added or removed.", "not_paid")
        st.added = added
        if not added:
            st.enabled = False  # removing a paid source switches it off
    if enabled is not None:
        if enabled and industry and relevance_label(src, industry).startswith("Not for"):
            raise PolicyError(f"Not for {industry}.", "not_relevant")
        check_switch(
            src,
            SettingView(enabled=st.enabled, added=st.added),
            turn_on=enabled,
            ai_bot_allowed=get_settings().ai_bot_allowed,
        )
        st.enabled = enabled
    await session.flush()
    action = "source.add" if added else "source.remove" if added is False else "source.on" if enabled else "source.off"
    await record(session, actor, action, f"source:{source_id}", before, {"enabled": st.enabled, "added": st.added})
    return st
