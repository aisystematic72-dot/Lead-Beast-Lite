"""Company websites (crawl method): visit each business's own public pages and record facts.

For a business with no known website, a few likely domains are tried; a guessed site is used only
if its home page names the business and its region (or shows its phone). Such facts are stored with
lower confidence and the website itself as ``inferred``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from leadbeast.detectors.online_presence import (
    CrawledPage,
    analyze,
    guess_domains,
    name_tokens,
    page_names_business,
    pick_links,
)
from leadbeast.evidence.ledger import NewFact
from leadbeast.normalize import domain_of, name_key, normalise_url, phone_key
from leadbeast.sourcing.fetcher import Fetcher, FetchError, HostCapReached, Page, RobotsDisallowed
from leadbeast.sourcing.html import find_emails, parse_html
from leadbeast.sourcing.policy import PolicyError

FREE_MAIL = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "aol.com", "icloud.com", "live.com", "msn.com"}


@dataclass
class CrawlTarget:
    key: int  # index of the merged business
    name: str
    website: str | None
    phone: str | None


@dataclass
class CrawlOutcome:
    key: int
    website: str | None = None
    facts: list[NewFact] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    status: str = "skipped"  # crawled guessed failed robots no_site skipped
    message: str = ""


def to_crawled(p: Page) -> CrawledPage:
    return CrawledPage(p.url, p.final_url, p.status, p.headers, parse_html(p.text), p.elapsed_ms)


async def _try_fetch(fetcher: Fetcher, url: str) -> Page | None:
    try:
        return await fetcher.fetch(url)
    except (FetchError, PolicyError):
        return None


async def crawl_one(
    fetcher: Fetcher,
    t: CrawlTarget,
    *,
    city: str,
    keywords: list[str],
    region_words: list[str],
    region_code: str,
    pack: dict[str, Any],
    guess: bool,
) -> CrawlOutcome:
    out = CrawlOutcome(key=t.key)
    home: Page | None = None
    guessed = False
    url = normalise_url(t.website)
    if url:
        try:
            home = await fetcher.fetch(url)
        except RobotsDisallowed as exc:
            out.status, out.message = "robots", str(exc)
            out.website = url
            return out
        except (FetchError, PolicyError) as exc:
            out.status, out.message = "failed", str(exc)
            out.website = url
            # The site is listed but could not be fetched: Website stays Unknown, not "no".
            out.facts.append(NewFact("website_fetch", "unknown", str(exc)[:200], 0.5, url))
            return out
        if home.status >= 400:
            out.status, out.message = "failed", f"Home page returned {home.status}"
            out.website = url
            out.facts.append(NewFact("website_fetch", "unknown", home.status, 0.5, url))
            return out
    elif guess:
        tokens = name_tokens(name_key(t.name), keywords)
        pk = phone_key(t.phone)
        for dom in guess_domains(name_key(t.name), region_code):
            page = await _try_fetch(fetcher, f"https://{dom}/") or await _try_fetch(fetcher, f"http://{dom}/")
            if page is None or page.status >= 400:
                continue
            cp = to_crawled(page)
            if page_names_business(cp, tokens, int(pack["domain_guess_min_name_tokens"]), pk, region_words):
                home, guessed = page, True
                break
        if home is None:
            out.status, out.message = "no_site", "No website found from the listing or likely domains"
            return out
    else:
        out.status = "no_site"
        return out

    home_cp = to_crawled(home)
    extra: list[CrawledPage] = []
    for link in pick_links(home_cp, pack):
        try:
            p = await fetcher.fetch(link)
        except HostCapReached:
            break
        except (FetchError, PolicyError):
            continue
        if p.ok:
            extra.append(to_crawled(p))
    facts = analyze(home_cp, extra, city=city, industry_keywords=keywords, pack=pack)
    if guessed:
        facts = [
            NewFact(
                f.signal,
                "inferred" if f.state == "observed_yes" else f.state,
                f.value,
                round(f.confidence * 0.7, 2),
                f.source_url,
            )
            for f in facts
        ]
        facts.append(NewFact("website_url", "inferred", home.final_url, 0.6, home.final_url))
    else:
        facts.append(NewFact("website_url", "observed_yes", home.final_url, 0.95, home.final_url))
    out.facts = facts
    out.website = home.final_url
    out.status = "guessed" if guessed else "crawled"
    site_dom = domain_of(home.final_url)
    for cp in [home_cp, *extra]:
        for e in find_emails(cp.doc):
            d = domain_of(e)
            if (d == site_dom or d in FREE_MAIL) and e not in out.emails:
                out.emails.append(e)
        for tel in cp.doc.tel:
            if phone_key(tel) and tel not in out.phones:
                out.phones.append(tel)
    return out


async def crawl_all(
    fetcher: Fetcher,
    targets: list[CrawlTarget],
    *,
    city: str,
    keywords: list[str],
    region_words: list[str],
    region_code: str,
    pack: dict[str, Any],
    guess: bool = True,
    concurrency: int = 8,
) -> list[CrawlOutcome]:
    sem = asyncio.Semaphore(concurrency)

    async def one(t: CrawlTarget) -> CrawlOutcome:
        async with sem:
            try:
                return await crawl_one(
                    fetcher,
                    t,
                    city=city,
                    keywords=keywords,
                    region_words=region_words,
                    region_code=region_code,
                    pack=pack,
                    guess=guess,
                )
            except Exception as exc:  # noqa: BLE001 - one bad site never stops the run
                return CrawlOutcome(key=t.key, status="failed", message=f"{type(exc).__name__}: {exc}"[:300])

    return list(await asyncio.gather(*(one(t) for t in targets)))
