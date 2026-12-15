"""Dedupe (doc 2, section 6): normalised phone, then website domain, then name plus city. Pure.

Never merge two businesses when only the name matches and the city differs. A record with no
city can join a same-name record only when the name has two or more words.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from leadbeast.normalize import city_key, domain_of, name_key, phone_key
from leadbeast.sourcing.collectors.base import RawRecord

# Domains shared by many businesses: never a reason to merge.
SHARED_DOMAINS = {
    "facebook.com",
    "m.facebook.com",
    "instagram.com",
    "yelp.com",
    "google.com",
    "sites.google.com",
    "business.site",
    "wixsite.com",
    "linktr.ee",
    "nextdoor.com",
    "angi.com",
    "homeadvisor.com",
    "houzz.com",
    "bbb.org",
    "yellowpages.com",
    "thumbtack.com",
    "godaddysites.com",
    "square.site",
    "squarespace.com",
    "weebly.com",
    "x.com",
    "twitter.com",
    "youtube.com",
    "tiktok.com",
    "linkedin.com",
}


@dataclass
class Merged:
    records: list[RawRecord] = field(default_factory=list)

    def first(self, attr: str) -> str | None:
        for r in self.records:
            v = getattr(r, attr)
            if v:
                return str(v)
        return None

    @property
    def name(self) -> str:
        # Prefer a name in mixed case (as the business writes it) over an all-caps registry name.
        for r in self.records:
            if r.name and r.name != r.name.upper():
                return r.name
        return self.records[0].name

    @property
    def city(self) -> str:
        return self.first("city") or ""

    @property
    def website(self) -> str | None:
        for r in self.records:
            d = domain_of(r.website)
            if r.website and d and d not in SHARED_DOMAINS:
                return r.website
        return None

    @property
    def phone(self) -> str | None:
        return self.first("phone")

    @property
    def closed_reason(self) -> str | None:
        return self.first("closed_reason")

    @property
    def emails(self) -> list[str]:
        out: list[str] = []
        for r in self.records:
            for e in r.emails:
                if e not in out:
                    out.append(e)
        return out

    @property
    def weight(self) -> float:
        # Seen in more than one source: a stronger lead, so it comes first within the cap.
        return max(r.weight for r in self.records) + 1.0 * (len({r.source_id for r in self.records}) - 1)


def keys(r: RawRecord) -> dict[str, str | None]:
    d = domain_of(r.website) if r.website else None
    if d in SHARED_DOMAINS:
        d = None
    return {"phone": phone_key(r.phone), "domain": d, "name": name_key(r.name), "city": city_key(r.city)}


def dedupe(records: list[RawRecord]) -> list[Merged]:
    parent = list(range(len(records)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        a, b = find(i), find(j)
        if a != b:
            parent[max(a, b)] = min(a, b)

    ks = [keys(r) for r in records]
    by_phone: dict[str, int] = {}
    by_domain: dict[str, int] = {}
    by_name_city: dict[tuple[str, str], int] = {}
    by_name_any: dict[str, int] = {}
    for i, k in enumerate(ks):
        if k["phone"]:
            if k["phone"] in by_phone:
                union(i, by_phone[k["phone"]])
            else:
                by_phone[k["phone"]] = i
        if k["domain"]:
            if k["domain"] in by_domain:
                union(i, by_domain[k["domain"]])
            else:
                by_domain[k["domain"]] = i
    for i, k in enumerate(ks):
        n, c = k["name"] or "", k["city"] or ""
        if not n:
            continue
        if c:
            if (n, c) in by_name_city:
                union(i, by_name_city[(n, c)])
            else:
                by_name_city[(n, c)] = i
            by_name_any.setdefault(n, i)
    for i, k in enumerate(ks):
        n, c = k["name"] or "", k["city"] or ""
        # No city: may join a same-name business only when the name is specific (2+ words).
        if n and not c and len(n.split()) >= 2 and n in by_name_any:
            union(i, by_name_any[n])
    groups: dict[int, Merged] = {}
    order: list[int] = []
    for i, r in enumerate(records):
        root = find(i)
        if root not in groups:
            groups[root] = Merged()
            order.append(root)
        groups[root].records.append(r)
    return [groups[g] for g in order]
