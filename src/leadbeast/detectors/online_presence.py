"""Online-presence detectors: website, SEO, content and AEO facts from crawled pages. Pure.

Thresholds come from the ``visibility_gap`` pack. A check that ran and found nothing is stored as
``not_detected``; a check that could not run is not stored at all (so it stays Unknown).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

from leadbeast.evidence.ledger import NewFact
from leadbeast.sourcing.html import Doc

# schema.org LocalBusiness and its subtypes. A plain "Organization" (added by most SEO plugins) does not count.
LOCAL_BUSINESS_TYPES = {
    "LocalBusiness",
    "HomeAndConstructionBusiness",
    "RoofingContractor",
    "GeneralContractor",
    "Plumber",
    "HVACBusiness",
    "Electrician",
    "HousePainter",
    "Locksmith",
    "MovingCompany",
    "AutomotiveBusiness",
    "AutoRepair",
    "TowingService",
    "ProfessionalService",
    "CleaningService",
    "LandscapingBusiness",
}


@dataclass
class CrawledPage:
    url: str
    final_url: str
    status: int
    headers: dict[str, str]
    doc: Doc
    elapsed_ms: int


def yes_no(signal: str, found: bool, url: str | None, confidence: float = 0.9) -> NewFact:
    return NewFact(signal, "observed_yes" if found else "not_detected", found, confidence, url)


def is_parked(page: CrawledPage, pack: dict[str, Any]) -> bool:
    low = (page.doc.title + " " + page.doc.text[:4000]).lower()
    if any(m in low for m in pack["parked_markers"]):
        return True
    # A page with almost no visible text that only sends visitors to a parking lander.
    if len(page.doc.text.split()) < 20:
        return any(m.lower() in page.doc.source_head for m in pack.get("parked_source_markers", []))
    return False


def internal_paths(page: CrawledPage) -> list[str]:
    base = urlsplit(page.final_url)
    host = (base.hostname or "").removeprefix("www.")
    out: list[str] = []
    for href in page.doc.links:
        if href.startswith(("#", "javascript:")):
            continue
        u = urlsplit(urljoin(page.final_url, href))
        h = (u.hostname or "").removeprefix("www.")
        if h != host or u.scheme not in ("http", "https"):
            continue
        path = u.path.rstrip("/").lower() or "/"
        if path not in out:
            out.append(path)
    return out


def pick_links(page: CrawledPage, pack: dict[str, Any]) -> list[str]:
    """Internal pages worth one visit each: contact, services, faq, blog."""
    wanted: list[str] = []
    base = page.final_url
    groups = [pack["contact_path_words"], pack["faq_path_words"], pack["blog_path_words"], pack["service_page_words"]]
    paths = internal_paths(page)
    for words in groups:
        for p in paths:
            segs = [s for s in p.split("/") if s]
            if segs and any(w in segs[0] for w in words):
                url = urljoin(base, p)
                if url not in wanted:
                    wanted.append(url)
                break
    return wanted[: max(0, int(pack["crawl_max_pages"]) - 1)]


def count_service_pages(paths: list[str], pack: dict[str, Any]) -> int:
    words = pack["service_page_words"]
    skip = set(pack["blog_path_words"]) | set(pack["contact_path_words"]) | set(pack["faq_path_words"])
    n = 0
    for p in paths:
        segs = [s for s in p.split("/") if s]
        if not segs or segs[0] in skip:
            continue
        if any(w in p for w in words):
            n += 1
    return n


def count_blog_posts(paths: list[str], pack: dict[str, Any]) -> int:
    n = 0
    for p in paths:
        segs = [s for s in p.split("/") if s]
        if (
            len(segs) >= 2
            and segs[0] in pack["blog_path_words"]
            and segs[1] not in ("page", "category", "tag", "author")
        ):
            n += 1
        elif len(segs) >= 4 and segs[0].isdigit() and len(segs[0]) == 4:  # /2024/05/10/post
            n += 1
    return n


def analyze(
    home: CrawledPage,
    extra: list[CrawledPage],
    *,
    city: str,
    industry_keywords: list[str],
    pack: dict[str, Any],
) -> list[NewFact]:
    url = home.final_url
    d = home.doc
    facts: list[NewFact] = []
    parked = is_parked(home, pack)
    facts.append(NewFact("has_website", "observed_yes", True, 0.95, url))
    facts.append(NewFact("parked", "observed_yes" if parked else "observed_no", parked, 0.8, url))
    if parked:
        return facts
    facts.append(yes_no("https", url.lower().startswith("https://"), url, 1.0))
    if "viewport" in d.metas:
        facts.append(yes_no("mobile_viewport", True, url))
    elif d.viewport_in_source:
        # Added by a script when the page loads: no JavaScript runs here, so this is inferred.
        facts.append(NewFact("mobile_viewport", "inferred", True, 0.6, url))
    else:
        facts.append(yes_no("mobile_viewport", False, url))
    facts.append(NewFact("load_time_ms", "observed_yes", home.elapsed_ms, 0.7, url))
    all_pages = [home, *extra]
    has_form = any(
        p.doc.forms > 0 and any(f in ("email", "tel", "textarea", "text") for f in p.doc.form_fields) for p in all_pages
    )
    facts.append(yes_no("contact_form", has_form, url, 0.8))

    title_len = len(d.title)
    facts.append(yes_no("title_ok", pack["title_min_len"] <= title_len <= pack["title_max_len"], url, 0.95))
    desc = d.metas.get("description", "").strip()
    facts.append(yes_no("meta_description", len(desc) >= pack["meta_min_len"], url, 0.95))
    facts.append(yes_no("h1_present", bool(d.h1), url, 0.95))
    city_low = city.lower().strip()
    head_text = (d.title + " " + " ".join(d.h1) + " " + desc + " " + d.text[:6000]).lower()
    facts.append(yes_no("local_keywords", bool(city_low) and city_low in head_text, url, 0.85))
    robots_meta = d.metas.get("robots", "").lower() + " " + home.headers.get("x-robots-tag", "").lower()
    facts.append(yes_no("indexable", "noindex" not in robots_meta, url, 0.95))

    paths: list[str] = []
    for p in all_pages:
        for path in internal_paths(p):
            if path not in paths:
                paths.append(path)
    facts.append(NewFact("service_pages", "observed_yes", count_service_pages(paths, pack), 0.7, url))
    facts.append(NewFact("blog_posts", "observed_yes", count_blog_posts(paths, pack), 0.6, url))
    facts.append(NewFact("word_count", "observed_yes", len(d.text.split()), 0.8, url))

    types: set[str] = set()
    for p in all_pages:
        types |= p.doc.ld_types()
    facts.append(yes_no("faq_markup", "FAQPage" in types, url, 0.9))
    facts.append(
        yes_no("structured_data", bool(types - {"_unparsed"}) or any(p.doc.jsonld for p in all_pages), url, 0.9)
    )
    facts.append(yes_no("local_business_schema", bool(types & LOCAL_BUSINESS_TYPES), url, 0.9))
    says_what = any(k.lower() in head_text for k in industry_keywords)
    facts.append(yes_no("service_location_text", says_what and bool(city_low) and city_low in head_text, url, 0.75))
    return facts


def name_tokens(name_key: str, industry_keywords: list[str]) -> list[str]:
    generic = {k.lower() for k in industry_keywords} | {
        "and",
        "of",
        "services",
        "service",
        "construction",
        "contractors",
        "contractor",
        "company",
        "group",
        "exteriors",
        "solutions",
        "systems",
        "pros",
        "pro",
        "texas",
        "tx",
        "dallas",
        "dfw",
    }
    return [t for t in name_key.split() if t not in generic and len(t) > 1]


def guess_domains(name_key: str, region_code: str = "") -> list[str]:
    """Candidate domains for a business with no known website: 'kpost roofing' -> kpostroofing.com."""
    words = [w for w in name_key.split() if w.isalnum()]
    if not words:
        return []
    joined = "".join(words)
    out = [f"{joined}.com"]
    if len(words) > 1:
        out.append(f"{'-'.join(words)}.com")
    if region_code:
        out.append(f"{joined}{region_code.lower()}.com")
    return [d for d in out if 4 <= len(d) <= 63]


def page_names_business(
    page: CrawledPage, tokens: list[str], min_tokens: int, phone_key: str | None, region_words: list[str]
) -> bool:
    """Accept a guessed site only if it names the business and its region (or shows its phone)."""
    text = (page.doc.title + " " + " ".join(page.doc.h1) + " " + page.doc.text[:20000]).lower()
    if phone_key and phone_key in "".join(ch for ch in text if ch.isdigit()):
        return True
    need = min(min_tokens, len(tokens))
    if need == 0:
        return False
    hits = sum(1 for t in tokens if t in text)
    words = set(text.replace(",", " ").split())
    return hits >= need and any((w.lower() in words) or (" " in w and w.lower() in text) for w in region_words)
