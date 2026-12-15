"""Fake web for tests: a mock HTTP transport serving sample business sites. No real network."""

from __future__ import annotations

from pathlib import Path

import httpx

from leadbeast.sourcing.fetcher import Fetcher

FIX = Path(__file__).parent / "fixtures"

SITES = {
    "acmeroofing.com": {"/": "strong_home.html", "/faq": "strong_faq.html"},
    "bobsroofs.com": {"/": "weak_home.html"},
    "parkedroof.com": {"/": "parked.html"},
}

HAND_CSV = """industry,city,name,phone,website,email,contact_name,contact_role
Roofing,Dallas,Acme Roofing,(214) 555-0101,https://acmeroofing.com,info@acmeroofing.com,Ann Acme,Owner
Roofing,Dallas,Bob's Roofs,(214) 555-0102,http://bobsroofs.com,bob@bobsroofs.com,Bob Roofer,Owner
Roofing,Dallas,Parked Roof Co,(214) 555-0103,https://parkedroof.com,,,
Roofing,Dallas,Mystery Roofing,(214) 555-0104,,,,
Roofing,Plano,Plano Roof Pros,(972) 555-0105,,,,
"""


def handler(request: httpx.Request) -> httpx.Response:
    host = (request.url.host or "").removeprefix("www.")
    path = request.url.path.rstrip("/") or "/"
    if path == "/robots.txt":
        if host == "blocked-by-robots.com":
            return httpx.Response(200, text="User-agent: *\nDisallow: /")
        return httpx.Response(404)
    site = SITES.get(host)
    if site and path in site:
        return httpx.Response(
            200, text=(FIX / site[path]).read_text(encoding="utf-8"), headers={"content-type": "text/html"}
        )
    if host == "data.texas.gov":
        return httpx.Response(500, text="down")
    return httpx.Response(404, text="not found")


async def allow_all(url: str) -> str:
    return url


def fake_fetcher(**kw) -> Fetcher:  # type: ignore[no-untyped-def]
    return Fetcher(
        "LeadBeastTest/1.0", transport=httpx.MockTransport(handler), guard=allow_all, per_host_delay=0.0, **kw
    )
