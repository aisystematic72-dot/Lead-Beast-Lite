"""Database tests on PostgreSQL (doc 4 section 4.2)."""

from __future__ import annotations

import psycopg
import pytest
from sqlalchemy import select, text

from helpers import HAND_CSV, fake_fetcher
from leadbeast import imports
from leadbeast.auth import create_user
from leadbeast.business360 import service as b360
from leadbeast.calls import service as calls
from leadbeast.campaigns import service as campaigns
from leadbeast.campaigns.runner import execute_run
from leadbeast.db import session_scope
from leadbeast.dialer import board as dialer_board
from leadbeast.dnc import service as dnc
from leadbeast.evidence import ledger
from leadbeast.evidence.ledger import NewFact
from leadbeast.models import Business, Evidence, Handoff, Run, RunSourceStats, SourceSetting
from leadbeast.outreach import service as outreach
from leadbeast.sourcing import service as sources

pytestmark = pytest.mark.db


async def only_hand_and_crawl(extra_on: tuple[str, ...] = ()) -> None:
    async with session_scope() as s:
        for st in (await s.execute(select(SourceSetting))).scalars():
            st.enabled = st.source_id in ("hand_entry", "company_websites", *extra_on)


async def setup_campaign(extra_on: tuple[str, ...] = ()) -> tuple[int, int]:
    """Owner, sample hand entries, a Roofing/Dallas campaign, one finished run."""
    await only_hand_and_crawl(extra_on)
    async with session_scope() as s:
        owner = await create_user(s, email="owner@test.local", name="Owner", role="owner", password="password123")
        await imports.import_hand(s, HAND_CSV, owner.email, owner.id)
        c = await campaigns.create(
            s,
            name="Roofing Dallas",
            industry="Roofing",
            area="Dallas, TX",
            cap=50,
            services=["website", "seo", "gmb", "content", "aeo"],
            user_id=owner.id,
            actor=owner.email,
        )
        run = await campaigns.start_run(s, c, user_id=owner.id, actor=owner.email)
        cid, rid = c.id, run.id
    f = fake_fetcher()
    await execute_run(rid, fetcher=f)
    await f.close()
    return cid, rid


# ---- migrations -----------------------------------------------------------------------------------


def test_migrations_run_clean_and_twice(database):
    from alembic import command
    from alembic.config import Config

    from conftest import ROOT, migrate_test_db

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    command.downgrade(cfg, "base")
    migrate_test_db()
    migrate_test_db()  # second run is a no-op without error
    command.downgrade(cfg, "0003")
    migrate_test_db()


# ---- evidence -------------------------------------------------------------------------------------


async def test_evidence_update_and_delete_refused_for_app_role(session):
    b = Business(name="X", name_key="x", industry="Roofing", city="Dallas", city_key="dallas")
    session.add(b)
    await session.flush()
    await ledger.add(session, b.id, "test", [NewFact("https", "observed_yes", True)])
    await session.commit()
    for stmt in ("UPDATE evidence SET state = 'observed_no'", "DELETE FROM evidence", "TRUNCATE evidence"):
        with pytest.raises(Exception, match="(?i)permission denied|append only"):
            async with session_scope() as s2:
                await s2.execute(text(stmt))


async def test_do_not_contact_cannot_be_deleted_by_app_role(session):
    await dnc.add(session, reason="asked", actor="t", phone="(214) 555-0199")
    await session.commit()
    with pytest.raises(Exception, match="(?i)permission denied|append only"):
        async with session_scope() as s2:
            await s2.execute(text("DELETE FROM do_not_contact"))


def test_evidence_append_only_even_for_owner(owner_sql, database):
    with owner_sql() as c:
        c.execute(
            "INSERT INTO business (name, name_key, industry, city, city_key, created_at) "
            "VALUES ('Y','y','Roofing','Dallas','dallas', now()) RETURNING id"
        )
        bid = c.execute("SELECT max(id) FROM business").fetchone()[0]
        c.execute(
            "INSERT INTO evidence (business_id, signal, state, source_id, observed_at, confidence) "
            "VALUES (%s, 'https', 'observed_yes', 't', now(), 1)",
            (bid,),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM evidence WHERE business_id = %s", (bid,))


async def test_not_found_is_stored_apart_from_no(session):
    b = Business(name="Z", name_key="z", industry="Roofing", city="Dallas", city_key="dallas")
    session.add(b)
    await session.flush()
    await ledger.add(
        session,
        b.id,
        "test",
        [NewFact("faq_markup", "not_detected", False), NewFact("gmb_claimed", "observed_no", False)],
    )
    rows = {e.signal: e.state for e in (await session.execute(select(Evidence))).scalars()}
    assert rows == {"faq_markup": "not_detected", "gmb_claimed": "observed_no"}


# ---- run ------------------------------------------------------------------------------------------


async def test_run_completes_with_six_steps_and_counts(db):
    cid, rid = await setup_campaign()
    async with session_scope() as s:
        run = await s.get(Run, rid)
        assert run.status == "done" and run.step == 6 and run.ranked_count == 4  # Plano entry is not in Dallas
        stats = {x.source_id: x for x in await campaigns.run_stats(s, rid)}
        assert stats["hand_entry"].returned == 4 and stats["hand_entry"].new_records == 4
        assert stats["company_websites"].returned == 3  # acme, bob and the parked page were fetched
        assert stats["towing_permits"].skipped_reason
        ranked = await b360.latest(s, cid)
        names = [r.business.name for r in ranked]
        assert names[0] in ("Bob's Roofs", "Parked Roof Co")
        acme = next(r for r in ranked if r.business.name == "Acme Roofing")
        assert acme.snapshot.lights["website"]["colour"] == "green"
        assert acme.snapshot.lights["gmb"]["reason"] == "No listing data yet"
        mystery = next(r for r in ranked if r.business.name == "Mystery Roofing")
        assert mystery.snapshot.priority == "needs_data"


async def test_rerun_keeps_old_results(db):
    cid, rid = await setup_campaign()
    async with session_scope() as s:
        from leadbeast.models import Campaign

        c = await s.get(Campaign, cid)
        run2 = await campaigns.start_run(s, c, user_id=None, actor="t")
        r2 = run2.id
    f = fake_fetcher()
    await execute_run(r2, fetcher=f)
    await f.close()
    async with session_scope() as s:
        assert (await s.get(Run, rid)).status == "done"
        assert (await s.get(Run, r2)).status == "done"
        n_biz = len((await s.execute(select(Business))).scalars().all())
        assert n_biz == 4  # merged into the same businesses, not duplicated
        ev = (await s.execute(select(Evidence))).scalars().all()
        assert {e.run_id for e in ev} >= {rid, r2}  # old evidence kept


async def test_failed_source_is_recorded_and_run_still_finishes(db):
    cid, rid = await setup_campaign(extra_on=("state_registry",))
    async with session_scope() as s:
        run = await s.get(Run, rid)
        assert run.status == "done"
        st = (
            await s.execute(
                select(RunSourceStats).where(RunSourceStats.run_id == rid, RunSourceStats.source_id == "state_registry")
            )
        ).scalar_one()
        assert st.errors == 1 and "500" in (st.error_message or "")
        assert any("Business registry" in w for w in run.notes.get("2", []))


async def test_busy_campaign_refuses_second_run(db):
    await only_hand_and_crawl()
    async with session_scope() as s:
        c = await campaigns.create(
            s, name="x", industry="Roofing", area="Dallas, TX", cap=10, services=["website"], user_id=None, actor="t"
        )
        await campaigns.start_run(s, c, user_id=None, actor="t")
        with pytest.raises(campaigns.RunBusy):
            await campaigns.start_run(s, c, user_id=None, actor="t")


# ---- snapshot -------------------------------------------------------------------------------------


async def test_new_evidence_changes_snapshot_and_board_order(db):
    cid, _ = await setup_campaign()
    async with session_scope() as s:
        before = [r.business.name for r in await dialer_board.board(s, cid)]
        mystery = (await s.execute(select(Business).where(Business.name == "Mystery Roofing"))).scalar_one()
        assert before.index("Mystery Roofing") > before.index("Bob's Roofs")  # unscored after scored
        # GMB import says: no listing; plus an explicit "no website" checked by a person
        await ledger.add(
            s,
            mystery.id,
            "gmb_import",
            [
                NewFact("gmb_listing_exists", "manually_verified", False),
                NewFact("gmb_reviews", "manually_verified", 0),
                NewFact("gmb_photos", "manually_verified", 0),
                NewFact("has_website", "manually_verified", False),
            ],
        )
        await b360.refresh(s, cid)
    async with session_scope() as s:
        snap = await b360.latest_for_business(s, mystery.id, cid)
        assert snap.priority == "top" and snap.opportunity == 100
        after = [r.business.name for r in await dialer_board.board(s, cid)]
        assert after[0] == "Mystery Roofing"


# ---- do not contact -------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["phone", "email", "domain"])
async def test_dnc_match_removes_from_board_and_blocks_drafts_and_approval(db, kind):
    cid, _ = await setup_campaign()
    async with session_scope() as s:
        acme = (await s.execute(select(Business).where(Business.name == "Bob's Roofs"))).scalar_one()
        owner = await create_user(s, email="o2@test.local", name="O2", role="owner", password="password123")
        draft = await outreach.create_draft(
            s,
            business_id=acme.id,
            campaign_id=cid,
            to_email="bob@bobsroofs.com",
            subject="Hi",
            body="Body [your name]",
            contact_name="Bob",
            user_id=owner.id,
            actor="t",
        )
        did = draft.id
        value = {"phone": "214-555-0102", "email": "BOB@bobsroofs.com", "domain": "bobsroofs.com"}[kind]
        await dnc.add(s, reason="asked", actor="t", **{kind: value})
    async with session_scope() as s:
        board = [r.business.name for r in await dialer_board.board(s, cid)]
        assert "Bob's Roofs" not in board
        with pytest.raises(dnc.DoNotContactError):
            await outreach.create_draft(
                s,
                business_id=acme.id,
                campaign_id=cid,
                to_email="bob@bobsroofs.com",
                subject="Hi",
                body="B",
                contact_name=None,
                user_id=None,
                actor="t",
            )
        with pytest.raises(dnc.DoNotContactError):
            await outreach.approve(s, did, owner)


async def test_do_not_contact_outcome_adds_at_once(db):
    cid, _ = await setup_campaign()
    async with session_scope() as s:
        bob = (await s.execute(select(Business).where(Business.name == "Bob's Roofs"))).scalar_one()
        await calls.log_outcome(
            s, business_id=bob.id, outcome="do_not_contact", actor="t", user_id=None, campaign_id=cid
        )
    async with session_scope() as s:
        assert await dnc.is_blocked(s, bob.id)
        assert "Bob's Roofs" not in [r.business.name for r in await dialer_board.board(s, cid)]


# ---- approve once ---------------------------------------------------------------------------------


async def test_approve_once_makes_one_file(db):
    cid, _ = await setup_campaign()
    async with session_scope() as s:
        owner = await create_user(s, email="o3@test.local", name="O3", role="owner", password="password123")
        acme = (await s.execute(select(Business).where(Business.name == "Acme Roofing"))).scalar_one()
        d = await outreach.create_draft(
            s,
            business_id=acme.id,
            campaign_id=cid,
            to_email="info@acmeroofing.com",
            subject="Hello",
            body="Hi Ann,\n\nText\n\n[your name]",
            contact_name="Ann Acme",
            user_id=owner.id,
            actor="t",
        )
        h = await outreach.approve(s, d.id, owner)
        name, data = await outreach.handoff_file(s, h.id)
        body = data.decode()
        assert body.splitlines()[0] == "business,contact,email,subject,body,lights,approved_by,approved_at"
        assert "Acme Roofing" in body and "info@acmeroofing.com" in body and "W:green" in body
        with pytest.raises(outreach.AlreadyDecided):
            await outreach.approve(s, d.id, owner)
        did = d.id
    async with session_scope() as s:
        assert len((await s.execute(select(Handoff).where(Handoff.draft_id == did))).scalars().all()) == 1


async def test_second_draft_for_same_business_is_refused(db):
    cid, _ = await setup_campaign()
    async with session_scope() as s:
        acme = (await s.execute(select(Business).where(Business.name == "Acme Roofing"))).scalar_one()
        kw = dict(
            business_id=acme.id,
            campaign_id=cid,
            to_email="info@acmeroofing.com",
            subject="s",
            body="b",
            contact_name=None,
            user_id=None,
            actor="t",
        )
        await outreach.create_draft(s, **kw)
        with pytest.raises(outreach.DraftError):
            await outreach.create_draft(s, **kw)


# ---- sources --------------------------------------------------------------------------------------


async def test_source_switches_and_audit(session):
    from leadbeast.models import AuditLog
    from leadbeast.sourcing.policy import PolicyError

    with pytest.raises(PolicyError):
        await sources.change(session, "google_places", actor="o", enabled=True)
    await sources.change(session, "google_places", actor="o", added=True)
    st = await sources.change(session, "google_places", actor="o", enabled=True)
    assert st.enabled and st.added
    st = await sources.change(session, "google_places", actor="o", added=False)
    assert not st.enabled  # removing switches it off
    with pytest.raises(PolicyError):
        await sources.change(session, "google_maps_scrape", actor="o", enabled=True)
    with pytest.raises(PolicyError):
        await sources.change(session, "ai_bot", actor="o", enabled=True)
    with pytest.raises(PolicyError):
        await sources.change(session, "towing_permits", actor="o", enabled=True, industry="Roofing")
    actions = [a.action for a in (await session.execute(select(AuditLog))).scalars()]
    assert actions == ["source.add", "source.on", "source.remove"]


async def test_paid_source_cost_needs_owner_ok_and_spend_cap(session):
    from leadbeast.models import Campaign

    await sources.change(session, "google_places", actor="o", added=True)
    await sources.change(session, "google_places", actor="o", enabled=True)
    c = Campaign(name="c", industry="Roofing", area="Dallas, TX", cap=50, services=["gmb"], target_by={})
    session.add(c)
    await session.flush()
    paid = await campaigns.paid_sources_needing_ok(session, c)
    assert [p["id"] for p in paid] == ["google_places"] and paid[0]["cost"] > 0
    run = await campaigns.start_run(session, c, user_id=None, actor="o", approve_paid=False)
    assert run.paid_approved == []
    run.status = "done"
    run2 = await campaigns.start_run(session, c, user_id=None, actor="o", approve_paid=True)
    assert run2.paid_approved == ["google_places"]
