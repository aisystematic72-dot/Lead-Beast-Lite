"""The campaign run job: six steps with live progress. A failed source never stops the run (F3)."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.business360 import service as b360
from leadbeast.config import PROJECT_ROOT, get_settings
from leadbeast.db import session_scope
from leadbeast.evidence import ledger
from leadbeast.evidence.ledger import NewFact
from leadbeast.models import (
    Business,
    BusinessSource,
    Campaign,
    CampaignBusiness,
    Contact,
    HandEntry,
    Run,
    RunSourceStats,
    SourceSetting,
    utcnow,
)
from leadbeast.normalize import city_key, domain_of, email_key, format_phone, name_key, phone_key
from leadbeast.packs import load_pack
from leadbeast.sourcing import registry
from leadbeast.sourcing.areas import Area, UnknownArea, resolve
from leadbeast.sourcing.collectors import collector_for
from leadbeast.sourcing.collectors.base import CollectResult, Context, RawRecord, SourceFailed
from leadbeast.sourcing.fetcher import Fetcher, FetchError
from leadbeast.sourcing.merge import Merged, dedupe
from leadbeast.sourcing.plan import Plan, build_plan
from leadbeast.sourcing.policy import PolicyError, SettingView
from leadbeast.sourcing.registry import SourceDef
from leadbeast.sourcing.websites import CrawlOutcome, CrawlTarget, crawl_all

log = logging.getLogger("leadbeast.run")
MAX_PARALLEL_SOURCES = 4
RETRIES = 2
CRAWL_SOURCE = "company_websites"


@dataclass
class SourceTally:
    requested: int = 0
    returned: int = 0
    new_records: int = 0
    duplicates: int = 0
    with_email: int = 0
    errors: int = 0
    error_message: str | None = None
    skipped_reason: str | None = None
    cost: float = 0.0


@dataclass
class RunState:
    run_id: int
    campaign_id: int
    industry: str
    area: Area | None = None
    cap: int = 50
    plan: Plan | None = None
    settings: dict[str, Any] = field(default_factory=dict)
    records: list[RawRecord] = field(default_factory=list)
    merged: list[Merged] = field(default_factory=list)
    crawl: dict[int, CrawlOutcome] = field(default_factory=dict)
    business_ids: dict[int, int] = field(default_factory=dict)  # merged index -> business id
    tally: dict[str, SourceTally] = field(default_factory=lambda: defaultdict(SourceTally))


async def _set_step(run_id: int, step: int, status: str = "running") -> None:
    async with session_scope() as s:
        run = await s.get(Run, run_id)
        assert run is not None
        run.step, run.status = step, status
        if run.started_at is None:
            run.started_at = utcnow()


async def _warn(run_id: int, step: int, message: str) -> None:
    async with session_scope() as s:
        run = await s.get(Run, run_id)
        assert run is not None
        notes = dict(run.notes or {})
        notes.setdefault(str(step), []).append(message)
        run.notes = notes


# ---- step 1 --------------------------------------------------------------------------------------


async def step_plan(st: RunState) -> None:
    async with session_scope() as s:
        run = await s.get(Run, st.run_id)
        campaign = await s.get(Campaign, st.campaign_id)
        assert run is not None and campaign is not None
        st.industry, st.cap = campaign.industry, campaign.cap
        st.area = resolve(campaign.area)
        rows = {x.source_id: x for x in (await s.execute(select(SourceSetting))).scalars()}
        st.settings = {k: v for k, v in rows.items()}
        views = {k: SettingView(enabled=v.enabled, added=v.added) for k, v in rows.items()}
        st.plan = build_plan(
            registry.sources().values(),
            views,
            campaign.industry,
            paid_approved=run.paid_approved or [],
            ai_bot_allowed=get_settings().ai_bot_allowed,
        )
        for src, reason in st.plan.skipped:
            st.tally[src.id].skipped_reason = reason


# ---- step 2 --------------------------------------------------------------------------------------


async def _collect_one(st: RunState, src: SourceDef, fetcher: Fetcher) -> CollectResult:
    collector = collector_for(src.collector)
    if collector is None:
        return CollectResult(note="No collector")
    assert st.area is not None
    ind = registry.industries().get(st.industry, {})

    async def hand_rows() -> list[Any]:
        async with session_scope() as s:
            return list((await s.execute(select(HandEntry))).scalars())

    setting = st.settings.get(src.id)
    ctx = Context(
        industry=st.industry,
        keywords=list(ind.get("keywords", [st.industry.lower()])),
        categories=list(ind.get("overture_categories", [])),
        area=st.area,
        cap=st.cap,
        fetcher=fetcher,
        settings=get_settings(),
        source=src,
        key_ref=setting.key_ref if setting else None,
        hand_rows=hand_rows,
        cache_dir=PROJECT_ROOT / "var" / "cache",
    )
    last: Exception | None = None
    for attempt in range(RETRIES + 1):
        try:
            return await collector.collect(ctx)
        except PolicyError:
            raise
        except (SourceFailed, FetchError, ValueError, KeyError) as exc:
            last = exc
            if attempt < RETRIES:
                await asyncio.sleep(1.0 * (attempt + 1))
    raise SourceFailed(str(last) if last else "failed")


async def step_collect(st: RunState, fetcher: Fetcher) -> None:
    assert st.plan is not None and st.area is not None
    listing = [s for s in st.plan.chosen if s.method != "crawl" and s.id != "contact_finder"]
    sem = asyncio.Semaphore(MAX_PARALLEL_SOURCES)

    async def one(src: SourceDef) -> None:
        async with sem:
            t = st.tally[src.id]
            try:
                res = await _collect_one(st, src, fetcher)
            except (SourceFailed, PolicyError) as exc:
                t.errors += 1
                t.error_message = str(exc)[:500]
                await _warn(st.run_id, 2, f"{src.name}: {exc}. The run continues.")
                return
            except Exception as exc:  # noqa: BLE001 - never stop the run for one source
                t.errors += 1
                t.error_message = f"{type(exc).__name__}: {exc}"[:500]
                await _warn(st.run_id, 2, f"{src.name} failed ({type(exc).__name__}). The run continues.")
                return
            t.requested += res.requested
            t.returned += len(res.records)
            t.cost += res.cost
            t.with_email += sum(1 for r in res.records if r.emails)
            if res.note:
                t.error_message = res.note
            # Put every source on the same 0..1 scale (best first) so the cap draws from all of them.
            # Hand entries keep their high weight: a person asked for them.
            ranked = sorted(res.records, key=lambda r: -r.weight)
            n = len(ranked)
            for i, r in enumerate(ranked):
                if src.method != "hand":
                    r.weight = 1.0 - i / max(n, 1)
            st.records.extend(ranked)

    await asyncio.gather(*(one(s) for s in listing))

    # Merge in memory, then keep the cap: hand entries first, then records seen in more sources.
    merged = dedupe(st.records)
    merged.sort(key=lambda m: (bool(m.closed_reason), -m.weight))
    st.merged = merged[: st.cap]

    if any(s.id == CRAWL_SOURCE for s in st.plan.chosen):
        pack = load_pack("visibility_gap")
        ind = registry.industries().get(st.industry, {})
        targets = [CrawlTarget(i, m.name, m.website, m.phone) for i, m in enumerate(st.merged) if not m.closed_reason]
        outcomes = await crawl_all(
            fetcher,
            targets,
            city=st.area.city,
            keywords=list(ind.get("keywords", [])),
            region_words=st.area.region_words,
            region_code=st.area.region_code,
            pack=pack,
        )
        t = st.tally[CRAWL_SOURCE]
        t.requested = len(targets)
        for o in outcomes:
            st.crawl[o.key] = o
            if o.status in ("crawled", "guessed"):
                t.returned += 1
                if o.emails:
                    t.with_email += 1
            elif o.status in ("failed", "robots"):
                t.errors += 1
        robots = sum(1 for o in outcomes if o.status == "robots")
        guessed = sum(1 for o in outcomes if o.status == "guessed")
        t.error_message = f"{guessed} sites found by domain check; {robots} skipped by robots.txt"


# ---- step 3 --------------------------------------------------------------------------------------


async def _find_existing(s: AsyncSession, m: Merged, industry: str) -> Business | None:
    pks = {phone_key(r.phone) for r in m.records} - {None}
    doms = {domain_of(r.website) for r in m.records if r.website} - {None}
    conds = []
    if pks:
        conds.append(Business.phone_key.in_(pks))
    if doms:
        conds.append(Business.domain.in_(doms))
    if conds:
        b = (await s.execute(select(Business).where(or_(*conds)).limit(1))).scalar_one_or_none()
        if b:
            return b
    nk, ck = name_key(m.name), city_key(m.city)
    if nk and ck:
        return (
            await s.execute(
                select(Business)
                .where(Business.name_key == nk, Business.city_key == ck, Business.industry == industry)
                .limit(1)
            )
        ).scalar_one_or_none()
    return None


async def step_merge(st: RunState) -> None:
    async with session_scope() as s:
        for i, m in enumerate(st.merged):
            crawl = st.crawl.get(i)
            website = m.website or (crawl.website if crawl and crawl.status in ("crawled", "guessed") else None)
            b = await _find_existing(s, m, st.industry)
            is_new = b is None
            if b is None:
                b = Business(
                    name=m.name, name_key=name_key(m.name), industry=st.industry, city=m.city, city_key=city_key(m.city)
                )
                s.add(b)
            b.address = b.address or m.first("address")
            if website and not b.website:
                b.website, b.domain = website, domain_of(website)
            if m.phone and not b.phone:
                b.phone, b.phone_key = format_phone(m.phone), phone_key(m.phone)
            if not b.city and m.city:
                b.city, b.city_key = m.city, city_key(m.city)
            if m.closed_reason:
                b.closed_reason = m.closed_reason
            await s.flush()
            st.business_ids[i] = b.id
            # A new business counts as new for every source that found it; any further record
            # (same source again, or a business we already had) is a duplicate.
            credited: set[str] = set()
            for r in m.records:
                t = st.tally[r.source_id]
                if is_new and r.source_id not in credited:
                    t.new_records += 1
                    credited.add(r.source_id)
                else:
                    t.duplicates += 1
                exists = await s.execute(
                    select(BusinessSource.id).where(
                        BusinessSource.business_id == b.id,
                        BusinessSource.source_id == r.source_id,
                        BusinessSource.external_ref == r.external_ref,
                    )
                )
                if exists.scalar_one_or_none() is None:
                    s.add(
                        BusinessSource(
                            business_id=b.id, source_id=r.source_id, external_ref=r.external_ref, run_id=st.run_id
                        )
                    )
            link = await s.execute(
                select(CampaignBusiness).where(
                    CampaignBusiness.campaign_id == st.campaign_id, CampaignBusiness.business_id == b.id
                )
            )
            if link.scalar_one_or_none() is None:
                s.add(CampaignBusiness(campaign_id=st.campaign_id, business_id=b.id, run_id=st.run_id))
            await s.flush()


# ---- step 4 --------------------------------------------------------------------------------------


async def _add_contact(
    s: AsyncSession,
    business_id: int,
    *,
    email: str | None,
    phone: str | None,
    name: str | None,
    role: str | None,
    evidence_id: int | None,
) -> None:
    ek = email_key(email)
    conds = []
    if ek:
        conds.append(Contact.email == ek)
    elif phone:
        conds.append(Contact.phone == format_phone(phone))
    if conds:
        hit = await s.execute(select(Contact).where(Contact.business_id == business_id, *conds).limit(1))
        c = hit.scalar_one_or_none()
        if c is not None:
            c.name = c.name or name
            c.role = c.role or role
            return
    s.add(
        Contact(
            business_id=business_id,
            name=name,
            role=role,
            email=ek,
            phone=format_phone(phone),
            source_evidence_id=evidence_id,
        )
    )


async def step_evidence(st: RunState) -> None:
    async with session_scope() as s:
        for i, m in enumerate(st.merged):
            bid = st.business_ids[i]
            for r in m.records:
                facts = list(r.facts)
                if r.website:
                    facts.append(NewFact("listed_website", "observed_yes", r.website, 0.8))
                if r.phone:
                    facts.append(NewFact("listed_phone", "observed_yes", format_phone(r.phone), 0.85))
                rows = await ledger.add(s, bid, r.source_id, facts, run_id=st.run_id)
                ev_id = rows[0].id if rows else None
                for e in r.emails:
                    ev = await ledger.add(
                        s, bid, r.source_id, [NewFact("email_found", "observed_yes", e, 0.8)], run_id=st.run_id
                    )
                    await _add_contact(
                        s, bid, email=e, phone=r.phone, name=r.contact_name, role=r.contact_role, evidence_id=ev[0].id
                    )
                if not r.emails and (r.contact_name or r.phone):
                    await _add_contact(
                        s, bid, email=None, phone=r.phone, name=r.contact_name, role=r.contact_role, evidence_id=ev_id
                    )
            crawl = st.crawl.get(i)
            if crawl and crawl.facts:
                await ledger.add(s, bid, CRAWL_SOURCE, crawl.facts, run_id=st.run_id)
            if crawl:
                for e in crawl.emails:
                    ev = await ledger.add(
                        s,
                        bid,
                        CRAWL_SOURCE,
                        [NewFact("email_found", "observed_yes", e, 0.85, crawl.website)],
                        run_id=st.run_id,
                    )
                    await _add_contact(s, bid, email=e, phone=m.phone, name=None, role=None, evidence_id=ev[0].id)
            if crawl and crawl.status in ("crawled", "guessed") and crawl.website:
                b = await s.get(Business, bid)
                if b is not None and not b.website:
                    b.website, b.domain = crawl.website, domain_of(crawl.website)


# ---- steps 5 and 6 -------------------------------------------------------------------------------


async def step_business360(st: RunState) -> int:
    async with session_scope() as s:
        return await b360.refresh(s, st.campaign_id)


async def write_stats(st: RunState) -> None:
    async with session_scope() as s:
        for source_id, t in st.tally.items():
            s.add(
                RunSourceStats(
                    run_id=st.run_id,
                    source_id=source_id,
                    requested=t.requested,
                    returned=t.returned,
                    new_records=t.new_records,
                    duplicates=t.duplicates,
                    with_email=t.with_email,
                    errors=t.errors,
                    error_message=t.error_message,
                    skipped_reason=t.skipped_reason,
                    cost=t.cost,
                )
            )


async def execute_run(run_id: int, fetcher: Fetcher | None = None) -> None:
    async with session_scope() as s:
        run = await s.get(Run, run_id)
        if run is None or run.status not in ("queued", "running"):
            return
        st = RunState(run_id=run_id, campaign_id=run.campaign_id, industry="")
    settings = get_settings()
    own_fetcher = fetcher is None
    fetcher = fetcher or Fetcher(settings.user_agent, timeout=settings.http_timeout)
    try:
        await _set_step(run_id, 1)
        await step_plan(st)
        await _set_step(run_id, 2)
        await step_collect(st, fetcher)
        await _set_step(run_id, 3)
        await step_merge(st)
        await _set_step(run_id, 4)
        await step_evidence(st)
        await _set_step(run_id, 5)
        ranked = await step_business360(st)
        await _set_step(run_id, 6)
        await write_stats(st)
        async with session_scope() as s:
            run = await s.get(Run, run_id)
            assert run is not None
            run.status, run.step, run.ranked_count, run.ended_at = "done", 6, ranked, utcnow()
    except UnknownArea as exc:
        await _fail(run_id, str(exc))
    except Exception as exc:
        log.exception("run %s failed", run_id)
        await _fail(run_id, f"{type(exc).__name__}: {exc}")
        try:
            await write_stats(st)
        except Exception:  # noqa: BLE001, S110
            pass
    finally:
        if own_fetcher:
            await fetcher.close()


async def _fail(run_id: int, message: str) -> None:
    async with session_scope() as s:
        run = await s.get(Run, run_id)
        if run is not None:
            run.status, run.error, run.ended_at = "failed", message[:2000], utcnow()


def cache_dir() -> Path:
    return PROJECT_ROOT / "var" / "cache"
