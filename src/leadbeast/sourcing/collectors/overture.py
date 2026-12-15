"""Open map data (Overture Maps places). Direct method: reads the public release files.

The release list is read through the Fetcher (robots.txt and pacing apply). The place files are
then read with DuckDB straight from the public bucket. Results are cached per release, Industry
and area, because one query takes several minutes.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from leadbeast.evidence.ledger import NewFact
from leadbeast.sourcing.collectors.base import CollectResult, Context, RawRecord, SourceFailed

BUCKET_HTTP = "https://overturemaps-us-west-2.s3.amazonaws.com"
LIST_URL = BUCKET_HTTP + "/?list-type=2&prefix=release/&delimiter=/"


def _sql_list(items: list[str]) -> str:
    return ", ".join("'" + re.sub(r"[^a-z0-9_]", "", i.lower()) + "'" for i in items)


def build_query(release: str, ctx: Context) -> str:
    a = ctx.area
    cats = _sql_list(ctx.categories or ["none"])
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.\d+", release):
        raise SourceFailed("Unexpected Overture release name")
    # All values are numbers from configuration or sanitised category ids: no user text reaches SQL.
    return f"""
SELECT id, names.primary AS name, taxonomy.primary AS category, websites, phones, emails,
       addresses[1].freeform AS street, addresses[1].locality AS city, addresses[1].region AS region,
       confidence, operating_status
FROM read_parquet('s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*', hive_partitioning=1)
WHERE bbox.xmin >= {float(a.west)} AND bbox.xmax <= {float(a.east)}
  AND bbox.ymin >= {float(a.south)} AND bbox.ymax <= {float(a.north)}
  AND (taxonomy.primary IN ({cats}) OR list_has_any(taxonomy.alternates, [{cats}]))
"""  # noqa: S608


def run_duckdb(sql: str) -> list[dict[str, Any]]:
    import duckdb

    con = duckdb.connect()
    try:
        con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'; SET enable_progress_bar=false;")
        cur = con.execute(sql)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]
    finally:
        con.close()


def to_records(rows: list[dict[str, Any]], source_id: str) -> list[RawRecord]:
    out = []
    for r in rows:
        name = (r.get("name") or "").strip()
        if not name:
            continue
        webs = [w for w in (r.get("websites") or []) if w]
        phones = [p for p in (r.get("phones") or []) if p]
        emails = [e.lower() for e in (r.get("emails") or []) if e]
        status = r.get("operating_status")
        closed = "Permanently closed (open map data)" if status == "permanently_closed" else None
        conf = float(r.get("confidence") or 0.5)
        facts = [NewFact("listed_open_map", "observed_yes", r.get("category"), round(min(conf, 1.0), 2))]
        if closed:
            facts.append(NewFact("closed", "observed_yes", True, round(min(conf, 1.0), 2)))
        out.append(
            RawRecord(
                source_id=source_id,
                name=name,
                city=(r.get("city") or "").strip(),
                address=", ".join(x for x in (r.get("street"), r.get("city"), r.get("region")) if x) or None,
                phone=phones[0] if phones else None,
                website=webs[0] if webs else None,
                emails=emails,
                external_ref=str(r.get("id")),
                closed_reason=closed,
                facts=facts,
                weight=conf,
            )
        )
    return out


class OvertureCollector:
    async def latest_release(self, ctx: Context) -> str:
        page = await ctx.fetcher.fetch(LIST_URL)
        if not page.ok:
            raise SourceFailed(f"Overture release list returned {page.status}")
        releases = re.findall(r"<Prefix>release/(\d{4}-\d{2}-\d{2}\.\d+)/</Prefix>", page.text)
        if not releases:
            raise SourceFailed("No Overture release found")
        return sorted(releases)[-1]

    async def collect(self, ctx: Context) -> CollectResult:
        release = await self.latest_release(ctx)
        cache_dir = Path(ctx.cache_dir or "var/cache")
        cache_dir.mkdir(parents=True, exist_ok=True)
        key = f"overture-{release}-{ctx.industry.lower()}-{ctx.area.key}.json"
        cache = cache_dir / re.sub(r"[^a-z0-9_.-]", "_", key)
        note = None
        if cache.exists():
            rows = json.loads(cache.read_text(encoding="utf-8"))
            note = f"Read from cache of release {release}"
        else:
            sql = build_query(release, ctx)
            try:
                rows = await asyncio.to_thread(run_duckdb, sql)
            except Exception as exc:  # noqa: BLE001 - any failure is recorded, the run continues
                raise SourceFailed(f"Overture query failed: {type(exc).__name__}") from exc
            cache.write_text(json.dumps(rows, default=str), encoding="utf-8")
        recs = to_records(rows, ctx.source.id)
        recs.sort(key=lambda r: -r.weight)
        return CollectResult(records=recs, requested=1, note=note)
