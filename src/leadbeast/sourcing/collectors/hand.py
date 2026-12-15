"""Hand entry / CSV import. Rows become evidence marked manually_verified."""

from __future__ import annotations

from leadbeast.evidence.ledger import NewFact
from leadbeast.normalize import city_key
from leadbeast.sourcing.collectors.base import CollectResult, Context, RawRecord


class HandCollector:
    async def collect(self, ctx: Context) -> CollectResult:
        if ctx.hand_rows is None:
            return CollectResult(note="No hand entries")
        rows = await ctx.hand_rows()
        want_city = city_key(ctx.area.city)
        out = []
        for r in rows:
            if r.industry.lower() != ctx.industry.lower():
                continue
            if want_city and city_key(r.city) != want_city:
                continue
            facts = [NewFact("hand_entered", "manually_verified", True, 1.0)]
            out.append(
                RawRecord(
                    source_id=ctx.source.id,
                    name=r.name,
                    city=r.city,
                    phone=r.phone,
                    website=r.website,
                    emails=[r.email.lower()] if r.email else [],
                    contact_name=r.contact_name,
                    contact_role=r.contact_role,
                    external_ref=f"hand:{r.id}",
                    facts=facts,
                    weight=1000.0,
                )
            )
        return CollectResult(records=out, requested=len(rows))
