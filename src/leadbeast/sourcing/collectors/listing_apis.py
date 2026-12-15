"""Smaller collectors: state registry, directories, Search Console, paid Google Places, contact finder."""

from __future__ import annotations

import os
from urllib.parse import urlencode

from leadbeast.evidence.ledger import NewFact
from leadbeast.normalize import title_case_name
from leadbeast.sourcing.collectors.base import CollectResult, Context, RawRecord, SourceFailed

# Allowed directories by Industry. Empty until the owner reviews a directory's terms and adds it here.
ALLOWED_DIRECTORIES: dict[str, list[str]] = {}


class TexasRegistryCollector:
    """Texas Comptroller: active franchise tax permit holders (Socrata, data.texas.gov)."""

    URL = "https://data.texas.gov/resource/9cir-efmm.json"

    async def collect(self, ctx: Context) -> CollectResult:
        if ctx.area.region_code != "TX":
            return CollectResult(note="State registry is connected for Texas only")
        kw = ctx.keywords[0].upper() if ctx.keywords else ctx.industry.upper()
        city = ctx.area.city.upper().replace("'", "")
        kw = "".join(ch for ch in kw if ch.isalnum() or ch == " ")
        params = {
            "$where": f"taxpayer_city='{city}' AND upper(taxpayer_name) like '%{kw}%'",
            "$limit": str(min(ctx.cap * 4, 1000)),
        }
        page = await ctx.fetcher.fetch(f"{self.URL}?{urlencode(params)}")
        if not page.ok:
            raise SourceFailed(f"State registry returned {page.status}")
        out = []
        for r in page.json():
            name = (r.get("taxpayer_name") or "").strip()
            if not name:
                continue
            out.append(
                RawRecord(
                    source_id=ctx.source.id,
                    name=title_case_name(name),
                    city=(r.get("taxpayer_city") or "").title(),
                    address=(r.get("taxpayer_address") or None),
                    external_ref=f"tx:{r.get('taxpayer_number', name)}",
                    facts=[NewFact("registered_with_state", "observed_yes", True, 0.95)],
                )
            )
        return CollectResult(records=out, requested=1)


class DirectoriesCollector:
    async def collect(self, ctx: Context) -> CollectResult:
        allowed = ALLOWED_DIRECTORIES.get(ctx.industry, [])
        if not allowed:
            return CollectResult(note=f"No allowed directory is set up for {ctx.industry} yet")
        return CollectResult(note="Directory readers are not built yet")


class SearchConsoleCollector:
    async def collect(self, ctx: Context) -> CollectResult:
        raise SourceFailed("Search Console needs the business owner's access. Not set up.")


class NotConnectedCollector:
    async def collect(self, ctx: Context) -> CollectResult:
        return CollectResult(note=f"Not connected for {ctx.area.name} yet")


def secret(key_ref: str | None) -> str:
    """Read a key by NAME from the environment. The value is never logged or stored."""
    if not key_ref:
        raise SourceFailed("No key_ref is set for this source")
    value = os.environ.get(key_ref)
    if not value:
        raise SourceFailed(f"The secret named {key_ref} is not set")
    return value


class GooglePlacesCollector:
    """Paid. Places API (New) Text Search. Supplies listing data for the GMB light (decision D2)."""

    URL = "https://places.googleapis.com/v1/places:searchText"
    FIELDS = (
        "places.id,places.displayName,places.formattedAddress,places.nationalPhoneNumber,"
        "places.websiteUri,places.userRatingCount,places.regularOpeningHours,places.photos,"
        "places.businessStatus,nextPageToken"
    )

    async def collect(self, ctx: Context) -> CollectResult:
        key = secret(ctx.key_ref)
        out: list[RawRecord] = []
        token = None
        requests = 0
        while len(out) < ctx.cap and requests < 5:
            body = {"textQuery": f"{ctx.industry} in {ctx.area.name}", "pageSize": 20}
            if token:
                body["pageToken"] = token
            data = await ctx.fetcher.post_json(self.URL, body, {"X-Goog-Api-Key": key, "X-Goog-FieldMask": self.FIELDS})
            requests += 1
            for p in data.get("places", []):
                name = (p.get("displayName") or {}).get("text")
                if not name:
                    continue
                facts = [
                    NewFact("gmb_listing_exists", "observed_yes", True, 0.95),
                    NewFact("gmb_reviews", "observed_yes", int(p.get("userRatingCount") or 0), 0.95),
                    NewFact("gmb_photos", "observed_yes", len(p.get("photos") or []), 0.8),
                    NewFact(
                        "gmb_hours",
                        "observed_yes" if p.get("regularOpeningHours") else "not_detected",
                        bool(p.get("regularOpeningHours")),
                        0.9,
                    ),
                ]
                closed = (
                    "Permanently closed (Google Places)" if p.get("businessStatus") == "CLOSED_PERMANENTLY" else None
                )
                addr = p.get("formattedAddress") or ""
                parts = [x.strip() for x in addr.split(",")]
                out.append(
                    RawRecord(
                        source_id=ctx.source.id,
                        name=name,
                        city=parts[-3] if len(parts) >= 3 else "",
                        address=addr or None,
                        phone=p.get("nationalPhoneNumber"),
                        website=p.get("websiteUri"),
                        external_ref=f"places:{p.get('id')}",
                        closed_reason=closed,
                        facts=facts,
                    )
                )
            token = data.get("nextPageToken")
            if not token:
                break
        return CollectResult(records=out, requested=requests, cost=requests * ctx.source.cost_per_request)


class ContactFinderCollector:
    """Paid. Runs after websites are known: see ``sourcing.websites.find_contacts``."""

    async def collect(self, ctx: Context) -> CollectResult:
        return CollectResult(note="Runs after websites are known")
