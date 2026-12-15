"""Safety tests (doc 4 section 4.3)."""

from __future__ import annotations

import logging
import re
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from helpers import fake_fetcher
from leadbeast.config import DEFAULT_SECRET_KEY, ConfigError, Settings
from leadbeast.sourcing import registry
from leadbeast.sourcing.fetcher import Fetcher, FetchError
from leadbeast.sourcing.plan import build_plan
from leadbeast.sourcing.policy import SettingView
from leadbeast.sourcing.safety import UnsafeUrl, public_url
from leadbeast.sourcing.websites import CrawlTarget, crawl_one

ROOT = Path(__file__).resolve().parents[2]


def test_plan_refuses_google_maps_scraping_with_setting_on():
    src = registry.sources()
    views = {k: SettingView(enabled=True, added=True) for k in src}
    plan = build_plan(src.values(), views, "Roofing", paid_approved=list(src), ai_bot_allowed=True)
    assert "google_maps_scrape" not in plan.chosen_ids
    assert "linkedin_scrape" not in plan.chosen_ids


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://10.0.0.5/",
        "http://localhost/",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data",
        "http://192.168.1.1/",
        "ftp://example.com/",
        "http://user:pw@example.com/",
        "http://example.com:8080/",
    ],
)
async def test_private_and_odd_urls_are_refused(url):
    with pytest.raises(UnsafeUrl):
        await public_url(url)


async def test_redirect_into_a_private_address_is_refused():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "http://10.0.0.5/admin"})

    f = Fetcher("t", transport=httpx.MockTransport(handler), per_host_delay=0)
    with pytest.raises(FetchError, match="unsafe"):
        await f.fetch("http://93.184.215.14/")  # a literal public address, then a redirect inward
    await f.close()


async def test_robots_disallow_is_not_fetched_and_recorded_as_skipped(vg_pack):
    f = fake_fetcher()
    out = await crawl_one(
        f,
        CrawlTarget(0, "Blocked Co", "https://blocked-by-robots.com/", None),
        city="Dallas",
        keywords=["roofing"],
        region_words=["TX"],
        region_code="TX",
        pack=vg_pack,
        guess=False,
    )
    assert out.status == "robots"
    assert ("https://blocked-by-robots.com/", "robots") in f.log
    assert not any(u == "https://blocked-by-robots.com/" and o.isdigit() for u, o in f.log)
    await f.close()


async def test_two_requests_to_one_host_are_spaced_by_the_pacing_delay():
    now = [100.0]
    sleeps: list[float] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)
        now[0] += s

    def handler(req: httpx.Request) -> httpx.Response:
        now[0] += 0.05
        return httpx.Response(404) if req.url.path == "/robots.txt" else httpx.Response(200, text="ok")

    async def ok(u: str) -> str:
        return u

    f = Fetcher(
        "t",
        transport=httpx.MockTransport(handler),
        guard=ok,
        per_host_delay=0.5,
        clock=lambda: now[0],
        sleep=fake_sleep,
    )
    await f.fetch("https://example.com/a")
    t1 = now[0]
    await f.fetch("https://example.com/b")
    assert sleeps and all(s > 0 for s in sleeps)
    assert now[0] - t1 >= 0.5  # second request waited at least the delay
    await f.close()


async def test_robots_crawl_delay_is_obeyed():
    now = [0.0]
    sleeps: list[float] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)
        now[0] += s

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nCrawl-delay: 3\n")
        return httpx.Response(200, text="ok")

    async def ok(u: str) -> str:
        return u

    f = Fetcher(
        "t",
        transport=httpx.MockTransport(handler),
        guard=ok,
        per_host_delay=0.5,
        clock=lambda: now[0],
        sleep=fake_sleep,
    )
    await f.fetch("https://slow.example/a")
    await f.fetch("https://slow.example/b")
    assert max(sleeps) >= 2.9
    await f.close()


async def test_per_host_cap():
    async def ok(u: str) -> str:
        return u

    f = Fetcher(
        "t",
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text="x")),
        guard=ok,
        per_host_delay=0,
        per_host_cap=2,
    )
    await f.fetch("https://cap.example/1")
    await f.fetch("https://cap.example/2")
    with pytest.raises(FetchError, match="cap"):
        await f.fetch("https://cap.example/3")
    await f.close()


def test_prod_refuses_default_secret_key():
    with pytest.raises(ConfigError, match="LB_SECRET_KEY"):
        Settings(
            environment="prod",
            database_url="postgresql://x/y",
            secret_key=DEFAULT_SECRET_KEY,
            app_db_password="a-real-password",
        )
    with pytest.raises(ConfigError):
        Settings(environment="prod", database_url="postgresql://x/y", secret_key="x" * 40)  # default db password
    Settings(environment="prod", database_url="postgresql://x/y", secret_key="x" * 40, app_db_password="strong-pw")


def test_missing_database_url_stops_the_app(monkeypatch):
    monkeypatch.delenv("LB_DATABASE_URL", raising=False)
    with pytest.raises(ConfigError, match="LB_DATABASE_URL"):
        Settings(_env_file=None)


async def test_paid_api_key_never_appears_in_logs_or_errors(monkeypatch, caplog):
    from leadbeast.sourcing.areas import resolve
    from leadbeast.sourcing.collectors.base import Context
    from leadbeast.sourcing.collectors.listing_apis import GooglePlacesCollector

    key = "AIzaTESTSECRET-0123456789"
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", key)
    seen_headers: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_headers.append(req.headers.get("x-goog-api-key", ""))
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(403, json={"error": {"message": "API key not valid"}})

    async def ok(u: str) -> str:
        return u

    f = Fetcher("t", transport=httpx.MockTransport(handler), guard=ok, per_host_delay=0)
    src = registry.sources()["google_places"]
    from leadbeast.config import get_settings

    ctx = Context(
        industry="Roofing",
        keywords=["roofing"],
        categories=[],
        area=resolve("Dallas, TX"),
        cap=20,
        fetcher=f,
        settings=get_settings(),
        source=src,
        key_ref="GOOGLE_PLACES_API_KEY",
    )
    caplog.set_level(logging.DEBUG)
    with pytest.raises(FetchError) as ei:
        await GooglePlacesCollector().collect(ctx)
    await f.close()
    assert key in seen_headers  # the key is sent to the API in a header...
    assert key not in str(ei.value)  # ...but never shown in errors
    assert key not in caplog.text
    assert all(key not in u for u, _ in f.log)  # nor in the fetch log (not in the URL)


def test_database_stores_only_the_secret_name():
    from leadbeast.models import SourceSetting

    cols = set(SourceSetting.__table__.columns.keys())
    assert "key_ref" in cols and not ({"key", "api_key", "secret", "token"} & cols)


def test_no_code_path_sends_email_sms_or_calls():
    src = ROOT / "src" / "leadbeast"
    bad = re.compile(r"^\s*(import|from)\s+(smtplib|aiosmtplib|twilio|sendgrid|telnyx|vonage|plivo)\b", re.M)
    for p in src.rglob("*.py"):
        assert not bad.search(p.read_text(encoding="utf-8")), p
    exe = Path(sys.executable).with_name("lint-imports.exe" if sys.platform == "win32" else "lint-imports")
    res = subprocess.run([str(exe)], cwd=ROOT, capture_output=True, text=True, timeout=120)  # noqa: S603
    assert res.returncode == 0, res.stdout + res.stderr
    assert "broken" in res.stdout and "0 broken" in res.stdout
