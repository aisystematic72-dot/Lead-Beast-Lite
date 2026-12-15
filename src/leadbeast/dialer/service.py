"""Suggested words for one business, with the optional AI version and its checker."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.business360 import service as b360
from leadbeast.business360.lights import describe
from leadbeast.dialer import ai
from leadbeast.dialer.board import best_contact, contacts_for
from leadbeast.dialer.checker import check_ai, numbers_in
from leadbeast.dialer.suggest import Suggestion, standard
from leadbeast.evidence import ledger
from leadbeast.models import Business, Campaign, SuggestionLog
from leadbeast.packs import load_pack


class NotFound(LookupError):
    pass


@dataclass
class WordsResult:
    standard: Suggestion
    shown: str
    kind: str  # standard | ai
    checker: str | None = None  # None when AI was not asked for
    facts: list[str] = field(default_factory=list)


async def suggestion(session: AsyncSession, business_id: int, campaign_id: int, use_ai: bool = False) -> WordsResult:
    business = await session.get(Business, business_id)
    campaign = await session.get(Campaign, campaign_id)
    if business is None or campaign is None:
        raise NotFound("Business or campaign not found.")
    snap = await b360.latest_for_business(session, business_id, campaign_id)
    if snap is None:
        raise NotFound("This business has no Business 360 result in this campaign.")
    pack = load_pack("dialer")
    b_pack = load_pack("business360")
    facts = (await ledger.facts_for(session, [business_id]))[business_id]
    contact = best_contact((await contacts_for(session, [business_id]))[business_id])
    city = business.city or campaign.area
    std = standard(
        business_name=business.name,
        industry=campaign.industry,
        city=city,
        lights=snap.lights,
        facts=facts,
        pack=pack,
        light_order=list(b_pack["light_order"]),
        sold=campaign.services or None,
        contact_name=contact.name if contact else None,
    )
    fact_lines = [line for light in b_pack["light_order"] for line in describe(light, facts)]
    result = WordsResult(standard=std, shown=std.say, kind="standard", facts=fact_lines)
    session.add(
        SuggestionLog(business_id=business_id, kind="standard", prompt_version=None, checker_result=None, text=std.say)
    )
    if use_ai:
        writer = ai.get_writer()
        try:
            text = await writer.rewrite(std.say, fact_lines)
        except ai.AiUnavailable as exc:
            result.checker = f"rejected - {exc}"
        else:
            allowed = numbers_in(std.say) | numbers_in(" ".join(fact_lines))
            if business.phone_key:
                allowed |= numbers_in(business.phone or "")
            chk = check_ai(
                text,
                allowed_numbers=allowed,
                business_domain=business.domain,
                max_length=int(pack["max_length"]),
                placeholder=pack["placeholder"],
                banned_phrases=pack["banned_phrases"],
            )
            session.add(
                SuggestionLog(
                    business_id=business_id,
                    kind="ai",
                    prompt_version=writer.prompt_version,
                    checker_result=chk.reason,
                    text=text,
                )
            )
            if chk.ok:
                result.shown, result.kind, result.checker = text, "ai", "passed"
            else:
                result.checker = f"rejected - {chk.reason}"
    await session.flush()
    return result
