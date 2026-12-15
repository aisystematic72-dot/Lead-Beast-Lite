"""Web tests: login, roles, CSRF, errors, and the full UI path of doc 3 section 6 over HTTP."""

from __future__ import annotations

import re

import httpx
import pytest
from sqlalchemy import select

from helpers import HAND_CSV, fake_fetcher
from leadbeast import jobs
from leadbeast.auth import create_user
from leadbeast.db import session_scope
from leadbeast.models import Business, SourceSetting
from leadbeast.web.app import create_app

pytestmark = pytest.mark.db


@pytest.fixture
async def users(db):
    async with session_scope() as s:
        await create_user(s, email="owner@t.local", name="Olive Owner", role="owner", password="ownerpass1")
        await create_user(s, email="caller@t.local", name="Cal Caller", role="caller", password="callerpass1")
        for st in (await s.execute(select(SourceSetting))).scalars():
            st.enabled = st.source_id in ("hand_entry", "company_websites")


@pytest.fixture
async def run_with_fake_web(monkeypatch):
    from leadbeast.campaigns.runner import execute_run

    async def enqueue(run_id: int, campaign_id: int) -> None:
        f = fake_fetcher()
        try:
            await execute_run(run_id, fetcher=f)
        finally:
            await f.close()

    monkeypatch.setattr(jobs, "enqueue_run", enqueue)


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test", follow_redirects=False
    )


def token(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html) or re.search(r'"X-CSRF-Token": "([^"]+)"', html)
    assert m, "no csrf token in page"
    return m.group(1)


async def login(c: httpx.AsyncClient, email: str, pw: str) -> str:
    r = await c.get("/login")
    r = await c.post("/login", data={"email": email, "password": pw, "csrf_token": token(r.text)})
    assert r.status_code == 303, r.text
    page = await c.get("/")
    assert page.status_code == 200
    return token(page.text)


async def test_pages_need_login_and_api_says_so(users):
    async with client() as c:
        r = await c.get("/")
        assert r.status_code == 303 and r.headers["location"] == "/login"
        r = await c.get("/api/overview")
        assert r.status_code == 401 and r.json()["error"] == "login_required"


async def test_bad_password(users):
    async with client() as c:
        r = await c.get("/login")
        r = await c.post("/login", data={"email": "owner@t.local", "password": "nope", "csrf_token": token(r.text)})
        assert r.status_code == 401 and "wrong" in r.text


async def test_post_without_csrf_is_refused(users):
    async with client() as c:
        await login(c, "owner@t.local", "ownerpass1")
        r = await c.post(
            "/api/campaigns", json={"industry": "Roofing", "area": "Dallas, TX", "cap": 10, "services": ["website"]}
        )
        assert r.status_code == 403 and r.json()["error"] == "csrf"


async def test_caller_gets_403_on_owner_routes(users):
    async with client() as c:
        tok = await login(c, "caller@t.local", "callerpass1")
        h = {"X-CSRF-Token": tok}
        for method, path, body in [
            ("GET", "/api/campaigns", None),
            ("POST", "/api/campaigns", {"industry": "Roofing", "area": "Dallas", "cap": 10, "services": ["seo"]}),
            ("POST", "/api/campaigns/1/run", {}),
            ("GET", "/api/sources", None),
            ("PATCH", "/api/sources/google_places", {"added": True}),
            ("POST", "/api/drafts/1/approve", None),
            ("POST", "/api/drafts/1/reject", None),
            ("GET", "/api/handoffs/1/file", None),
            ("GET", "/api/do-not-contact", None),
            ("POST", "/api/do-not-contact", {"reason": "x", "phone": "2145550100"}),
        ]:
            r = await c.request(method, path, json=body, headers=h)
            assert r.status_code == 403, (method, path, r.status_code)
            assert r.json()["error"] == "forbidden"
        for page in ("/campaign", "/sources", "/dnc"):
            assert (await c.get(page)).status_code == 403
        home = await c.get("/")
        assert "Sources</a>" not in home.text and "Dialer board" in home.text


async def test_blocked_source_patch_returns_403_with_reason(users):
    async with client() as c:
        tok = await login(c, "owner@t.local", "ownerpass1")
        r = await c.patch("/api/sources/google_maps_scrape", json={"enabled": True}, headers={"X-CSRF-Token": tok})
        assert r.status_code == 403 and r.json() == {
            "error": "blocked_by_policy",
            "message": "Blocked by policy. This source can never be switched on.",
        }


async def test_empty_states_on_a_new_install(users):
    async with client() as c:
        await login(c, "owner@t.local", "ownerpass1")
        assert "No campaigns yet." in (await c.get("/")).text
        assert "Create campaign" in (await c.get("/")).text
        assert "No drafts yet." in (await c.get("/approvals")).text
        assert "The list is empty." in (await c.get("/dnc")).text
        assert "No campaigns yet." in (await c.get("/business360")).text


async def test_full_ui_path(users, run_with_fake_web):
    """Doc 3 section 6: log in as Owner, create a Roofing campaign, run it, see businesses ranked, open the top
    one on the Dialer board, read the words, log Voicemail, send a draft, approve it, download the file, add a
    second business to Do not contact; it leaves the board and Business 360 shows the red tag."""
    async with client() as c:
        tok = await login(c, "owner@t.local", "ownerpass1")
        r = await c.post(
            "/imports/businesses", files={"file": ("b.csv", HAND_CSV, "text/csv")}, headers={"X-CSRF-Token": tok}
        )
        assert "4 businesses added" in r.text or "5 businesses added" in r.text

        r = await c.post(
            "/campaign",
            data={
                "csrf_token": tok,
                "name": "Roofing Dallas",
                "industry": "Roofing",
                "area": "Dallas, TX",
                "cap": "50",
                "services": ["website", "seo", "gmb", "content", "aeo"],
            },
        )
        assert r.status_code == 303
        cid = int(r.headers["location"].split("=")[1])
        page = await c.get(r.headers["location"])
        assert "Run sourcing" in page.text and "Build source plan" in page.text

        r = await c.post(f"/campaign/{cid}/run", headers={"X-CSRF-Token": tok, "HX-Request": "true"})
        assert r.status_code == 200
        prog = await c.get(f"/campaign/{cid}/progress")
        assert "Done. 4 businesses ranked." in prog.text
        assert prog.text.count("✓") == 6
        assert "Run again" in prog.text

        lst = await c.get(f"/business360/list?campaign_id={cid}")
        assert "Bob&#39;s Roofs" in lst.text and "Top candidate" in lst.text or "Good" in lst.text

        board = await c.get(f"/dialer/list?campaign_id={cid}")
        ids = re.findall(r'hx-get="/dialer/(\d+)\?campaign_id', board.text)
        assert ids
        top_id = int(ids[0])
        card = await c.get(f"/dialer/{top_id}?campaign_id={cid}")
        assert "[your name]" in card.text and 'href="tel:' in card.text
        ai = await c.get(f"/dialer/{top_id}?campaign_id={cid}&ai=true")
        assert "Checker: rejected - no AI model is set up yet (decision D6). Standard wording shown instead." in ai.text

        r = await c.post(
            f"/dialer/{top_id}/outcome",
            data={"campaign_id": cid, "outcome": "voicemail"},
            headers={"X-CSRF-Token": tok},
        )
        assert "Logged: Voicemail." in r.text

        r = await c.post(f"/dialer/{top_id}/draft", data={"campaign_id": cid}, headers={"X-CSRF-Token": tok})
        assert "Email sent to Approvals" in r.text, r.text
        assert "A draft already exists." in r.text

        appr = await c.get("/approvals")
        did = int(re.search(r'hx-post="/approvals/(\d+)/approve"', appr.text).group(1))
        r = await c.post(f"/approvals/{did}/approve", headers={"X-CSRF-Token": tok})
        assert "Handed off. A CSV file is ready. LeadBeast itself sent nothing." in r.text
        hid = int(re.search(r'href="/handoffs/(\d+)/file"', r.text).group(1))
        f = await c.get(f"/handoffs/{hid}/file")
        assert f.status_code == 200 and f.headers["content-type"].startswith("text/csv")
        assert "Bob" in f.text and "approved_by" in f.text

        async with session_scope() as s:
            acme = (await s.execute(select(Business).where(Business.name == "Acme Roofing"))).scalar_one()
        r = await c.post(
            "/dnc", data={"csrf_token": tok, "kind": "phone", "value": "214 555 0101", "reason": "Asked us to stop"}
        )
        assert "Added." in r.text and "Acme Roofing" in r.text
        board = await c.get(f"/dialer/list?campaign_id={cid}")
        assert "Acme Roofing" not in board.text
        lst = await c.get(f"/business360/list?campaign_id={cid}&q=Acme")
        assert "Do not contact" in lst.text
        detail = await c.get(f"/business360/{acme.id}?campaign_id={cid}")
        assert "Open on Dialer board" not in detail.text

        api = await c.get("/api/overview")
        o = api.json()
        assert o["businesses_sourced"] == 4 and o["calls_logged"] == 1 and o["approved_handoffs"] == 1


async def test_api_run_and_board(users, run_with_fake_web):
    async with client() as c:
        tok = await login(c, "owner@t.local", "ownerpass1")
        h = {"X-CSRF-Token": tok}
        await c.post("/api/imports/businesses", files={"file": ("b.csv", HAND_CSV, "text/csv")}, headers=h)
        r = await c.post(
            "/api/campaigns",
            json={
                "industry": "Roofing",
                "area": "Dallas, TX",
                "cap": 20,
                "services": ["website", "seo", "content", "aeo"],
            },
            headers=h,
        )
        assert r.status_code == 201
        cid = r.json()["id"]
        r = await c.post(f"/api/campaigns/{cid}/run", json={}, headers=h)
        assert r.status_code == 202
        run = (await c.get(f"/api/runs/{r.json()['run_id']}")).json()
        assert run["status"] == "done" and run["step"] == 6 and len(run["steps"]) == 6
        board = (await c.get(f"/api/dialer/campaigns/{cid}/board")).json()["businesses"]
        assert board and all(b["priority"] in ("top", "good", "needs_data") for b in board)
        bid = board[0]["business_id"]
        sug = (await c.get(f"/api/dialer/businesses/{bid}/suggestion?campaign_id={cid}")).json()
        assert "[your name]" in sug["text"] and sug["kind"] == "standard"
        d = (await c.get(f"/api/business360/businesses/{bid}?campaign_id={cid}")).json()
        assert d["evidence"] and {"source", "date", "confidence"} <= set(d["evidence"][0])
        r = await c.post("/api/calls", json={"business_id": bid, "outcome": "bogus"}, headers=h)
        assert r.status_code == 422 and r.json()["error"] == "invalid"
        r = await c.post(
            "/api/campaigns",
            json={"industry": "Roofing", "area": "Atlantis", "cap": 20, "services": ["seo"]},
            headers=h,
        )
        assert r.status_code == 422 and "Area not known" in r.json()["message"]


async def test_healthz(users):
    async with client() as c:
        r = await c.get("/healthz")
        assert r.status_code == 200 and r.json()["database"] == "ok" and r.json()["queue"] == "ok"
