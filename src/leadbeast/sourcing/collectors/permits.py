"""City permits (Socrata open data). Lists contractors who pulled permits for the Industry's work."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

from leadbeast.evidence.ledger import NewFact
from leadbeast.normalize import name_key, title_case_name
from leadbeast.sourcing.collectors.base import CollectResult, Context, RawRecord, SourceFailed

_PHONE = re.compile(r"\(?\b(\d{3})\)?[\s.-]*(\d{3})[\s.-]*(\d{4})\b")
_ADDR_START = re.compile(r"\s(\d{1,6}\s|P\.?\s?O\.?\s*BOX\b)", re.I)
_CITY = re.compile(r",\s*([A-Za-z .'-]+?),\s*([A-Z]{2})\s*\d{5}", re.I)


def parse_contractor(raw: str) -> dict[str, Any]:
    """'ALL MASTERS PLUMBING 7501 US HWY 287, SuiteC4, ARLINGTON, TX 76001 (817) 969-5050'."""
    s = " ".join(raw.split())
    phone = None
    m = _PHONE.search(s)
    if m:
        phone = f"({m.group(1)}) {m.group(2)}-{m.group(3)}"
    a = _ADDR_START.search(s)
    name = s[: a.start()].strip(" ,") if a else s
    if m and not a:
        name = s[: m.start()].strip(" ,")
    address = None
    if a:
        address = s[a.start() :].strip()
        if m:
            address = address.replace(m.group(0), "").strip(" ,")
    city = ""
    c = _CITY.search(s)
    if c:
        city = c.group(1).strip().title()
    return {"name": title_case_name(name), "phone": phone, "address": address, "city": city}


class SocrataPermitsCollector:
    async def collect(self, ctx: Context) -> CollectResult:
        datasets: dict[str, dict[str, Any]] = ctx.source.config.get("datasets", {})
        cfg = datasets.get(ctx.area.permits_key or "")
        if not cfg:
            return CollectResult(note=f"No permit data is connected for {ctx.area.name}")
        field = cfg["contractor_field"]
        if not re.fullmatch(r"[a-z_]+", field):
            raise SourceFailed("Bad field name in configuration")
        params = {
            "$select": f"{field}, count(*) AS n, max(issued_date) AS last_issued",
            "$where": f"({cfg['where']}) AND {field} IS NOT NULL",
            "$group": field,
            "$order": "n DESC",
            "$limit": str(min(max(ctx.cap * 6, 200), 2000)),
        }
        url = f"https://{cfg['domain']}/resource/{cfg['dataset']}.json?{urlencode(params)}"
        page = await ctx.fetcher.fetch(url)
        if not page.ok:
            raise SourceFailed(f"Permit data returned {page.status}")
        rows = page.json()
        merged: dict[str, dict[str, Any]] = {}
        for r in rows:
            raw = (r.get(field) or "").strip()
            if not raw:
                continue
            p = parse_contractor(raw)
            k = name_key(p["name"])
            if not k:
                continue
            cur = merged.setdefault(k, {"name": p["name"], "phone": None, "address": None, "city": "", "n": 0})
            cur["n"] += int(r.get("n") or 0)
            for f in ("phone", "address"):
                cur[f] = cur[f] or p[f]
            cur["city"] = cur["city"] or p["city"]
        records = []
        for k, v in merged.items():
            facts = [NewFact("permits_pulled", "observed_yes", v["n"], 0.95)]
            records.append(
                RawRecord(
                    source_id=ctx.source.id,
                    name=v["name"],
                    city=v["city"] or "",
                    address=v["address"],
                    phone=v["phone"],
                    external_ref=f"{cfg['dataset']}:{k}",
                    facts=facts,
                    weight=float(v["n"]),
                )
            )
        records.sort(key=lambda r: -r.weight)
        return CollectResult(records=records, requested=1)
