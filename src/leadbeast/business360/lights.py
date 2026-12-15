"""Five lights from facts (doc 2, sections 7 and 8). Pure. Every number comes from the pack."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from leadbeast.evidence.facts import Facts

LIGHTS = ("website", "seo", "gmb", "content", "aeo")
LETTERS = {"website": "W", "seo": "S", "gmb": "G", "content": "C", "aeo": "A"}
LABELS = {"website": "Website", "seo": "SEO", "gmb": "GMB", "content": "Content", "aeo": "AEO"}
NO_LISTING = "No listing data yet"
NO_EVIDENCE = "No evidence yet (Unknown)"


@dataclass
class LightResult:
    name: str
    colour: str  # green amber red unknown
    health: float | None
    coverage: float
    reason: str = ""
    lines: list[str] = field(default_factory=list)  # plain-word facts

    @property
    def known(self) -> bool:
        return self.colour != "unknown"

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["health"] = None if self.health is None else round(self.health, 1)
        d["coverage"] = round(self.coverage, 2)
        return d


def colour_for(health: float, pack: dict[str, Any]) -> str:
    c = pack["colour"]
    if health >= c["green_min"]:
        return "green"
    if health >= c["amber_min"]:
        return "amber"
    return "red"


def signal_score(spec: dict[str, Any], facts: Facts, signal: str) -> float | None:
    f = facts.get(signal)
    if f is None or not f.checked:
        return None
    kind = spec["kind"]
    if kind == "bool":
        t = f.truthy
        return None if t is None else (1.0 if t else 0.0)
    n = f.number()
    if n is None:
        return None
    if kind == "min":
        target = float(spec["target"])
        return max(0.0, min(n / target, 1.0)) if target > 0 else 1.0
    if kind == "max":
        good, bad = float(spec["good"]), float(spec["bad"])
        if n <= good:
            return 1.0
        if n >= bad:
            return 0.0
        return (bad - n) / (bad - good)
    raise ValueError(f"Unknown signal kind {kind}")


def light_from_signals(name: str, facts: Facts, pack: dict[str, Any]) -> LightResult:
    specs: dict[str, dict[str, Any]] = pack["signals"][name]
    total = len(specs)
    got = 0.0
    possible = 0.0
    checked = 0
    for signal, spec in specs.items():
        s = signal_score(spec, facts, signal)
        if s is None:
            continue
        checked += 1
        got += s * float(spec["points"])
        possible += float(spec["points"])
    coverage = checked / total if total else 0.0
    lines = describe(name, facts)
    if coverage < pack["unknown_below_coverage"] or possible == 0:
        reason = NO_LISTING if name == "gmb" and checked == 0 else NO_EVIDENCE
        return LightResult(name, "unknown", None, coverage, reason, lines)
    health = 100.0 * got / possible
    return LightResult(name, colour_for(health, pack), health, coverage, "", lines)


def compute_lights(facts: Facts, pack: dict[str, Any]) -> dict[str, LightResult]:
    has_site = facts.is_yes("has_website")
    parked = facts.is_yes("parked") is True
    out: dict[str, LightResult] = {}
    if has_site is False or parked:
        why = "The website is a parked page" if parked else "No website found"
        out["website"] = LightResult("website", "red", 0.0, 1.0, why, [why])
        for name in ("seo", "content", "aeo"):
            out[name] = LightResult(name, "unknown", None, 0.0, f"{NO_EVIDENCE}: no website", [])
    else:
        for name in ("website", "seo", "content", "aeo"):
            out[name] = light_from_signals(name, facts, pack)
        if has_site is None and not out["website"].known:
            out["website"].reason = "Site could not be fetched"
    out["gmb"] = light_from_signals("gmb", facts, pack)
    return {n: out[n] for n in pack.get("light_order", LIGHTS)}


# ---- plain-word facts for the detail card and for suggested words -----------------------------

_BOOL_TEXT: dict[str, tuple[str, str]] = {
    "has_website": ("Has a website", "No website found"),
    "https": ("Website uses HTTPS", "Website does not use HTTPS (not secure)"),
    "mobile_viewport": ("Website is set up for phones", "Website is not set up for phones"),
    "contact_form": ("Website has a contact form", "No contact form found on the website"),
    "title_ok": ("Page title is a good length", "Page title is missing or a poor length"),
    "meta_description": ("Has a meta description", "No meta description on the home page"),
    "h1_present": ("Home page has a main heading", "Home page has no main heading"),
    "local_keywords": ("Home page names the city", "Home page does not name the city"),
    "indexable": ("Search engines may index the site", "The site asks search engines not to index it"),
    "gmb_listing_exists": ("Has a Google Business Profile", "No Google Business Profile found"),
    "gmb_claimed": ("Profile is claimed", "Profile is not claimed"),
    "gmb_hours": ("Profile shows opening hours", "Profile has no opening hours"),
    "gmb_recent_posts": ("Profile has recent posts", "No recent posts on the profile"),
    "gmb_phone_match": ("Profile phone matches", "Profile phone does not match"),
    "faq_markup": ("Has FAQ markup", "No FAQ markup found"),
    "structured_data": ("Has structured data", "No structured data found"),
    "local_business_schema": ("Has local business markup", "No local business markup"),
    "service_location_text": ("Says clearly what it does and where", "Does not say clearly what it does and where"),
}

_SIGNALS_BY_LIGHT = {
    "website": ["has_website", "https", "mobile_viewport", "load_time_ms", "contact_form"],
    "seo": ["title_ok", "meta_description", "h1_present", "local_keywords", "indexable"],
    "gmb": [
        "gmb_listing_exists",
        "gmb_claimed",
        "gmb_hours",
        "gmb_photos",
        "gmb_reviews",
        "gmb_recent_posts",
        "gmb_phone_match",
    ],
    "content": ["service_pages", "blog_posts", "word_count"],
    "aeo": ["faq_markup", "structured_data", "local_business_schema", "service_location_text"],
}


def fact_text(signal: str, facts: Facts) -> str | None:
    f = facts.get(signal)
    if f is None or not f.checked:
        return None
    if signal in _BOOL_TEXT:
        yes, no = _BOOL_TEXT[signal]
        return yes if f.truthy else no
    n = f.number()
    if n is None:
        return None
    v = int(round(n))
    if v == 0:
        zero = {
            "service_pages": "No service pages found",
            "blog_posts": "No blog posts found",
            "gmb_photos": "No photos on the profile",
            "gmb_reviews": "No reviews on the profile",
        }
        if signal in zero:
            return zero[signal]
    if v == 1:
        one = {
            "service_pages": "Only 1 service page found",
            "blog_posts": "Only 1 blog post found",
            "gmb_photos": "Only 1 photo on the profile",
            "gmb_reviews": "Only 1 review on the profile",
        }
        if signal in one:
            return one[signal]
    return {
        "load_time_ms": f"Home page took {v / 1000:.1f} seconds to load",
        "service_pages": f"{v} service pages found",
        "blog_posts": f"{v} blog posts found",
        "word_count": f"Home page has about {v} words",
        "gmb_photos": f"{v} photos on the profile",
        "gmb_reviews": f"{v} reviews on the profile",
    }.get(signal)


def describe(light: str, facts: Facts) -> list[str]:
    return [t for s in _SIGNALS_BY_LIGHT.get(light, []) if (t := fact_text(s, facts))]


def weak_lines(light: str, facts: Facts) -> list[str]:
    """Plain-word facts that show weakness, in signal order."""
    out = []
    for s in _SIGNALS_BY_LIGHT.get(light, []):
        f = facts.get(s)
        if f is None or not f.checked:
            continue
        if s in _BOOL_TEXT:
            if f.truthy is False:
                out.append(_BOOL_TEXT[s][1])
        elif s == "load_time_ms":
            n = f.number()
            if n is not None and n > 4000:
                t = fact_text(s, facts)
                if t:
                    out.append(t)
        else:
            n = f.number()
            if n is not None and n <= 1:
                t = fact_text(s, facts)
                if t:
                    out.append(t)
    return out
