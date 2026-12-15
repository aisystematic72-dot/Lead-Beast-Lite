"""Do-not-contact list (doc 2, section 12). There is deliberately no delete here."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.audit import record
from leadbeast.models import Business, Contact, DoNotContact
from leadbeast.normalize import domain_of, email_key, phone_key


class DoNotContactError(PermissionError):
    """Raised when an action would reach a business on the do-not-contact list."""

    code = "do_not_contact"


class EntryError(ValueError):
    pass


async def add(
    session: AsyncSession,
    *,
    reason: str,
    actor: str,
    added_by: int | None = None,
    business_id: int | None = None,
    phone: str | None = None,
    email: str | None = None,
    domain: str | None = None,
) -> DoNotContact:
    reason = (reason or "").strip()
    if not reason:
        raise EntryError("Give a reason.")
    p, e = phone_key(phone), email_key(email)
    d = domain_of(domain) if domain else None
    if business_id is not None:
        b = await session.get(Business, business_id)
        if b is None:
            raise EntryError("Business not found.")
        p = p or b.phone_key
        d = d or b.domain
    if business_id is None and not (p or e or d):
        raise EntryError("Give a phone, an email or a domain.")
    if business_id is None:
        business_id = await _match_business(session, p, e, d)
    entry = DoNotContact(business_id=business_id, phone=p, email=e, domain=d, reason=reason, added_by=added_by)
    session.add(entry)
    await session.flush()
    await record(
        session, actor, "dnc.add", f"do_not_contact:{entry.id}", None, {"business_id": business_id, "reason": reason}
    )
    return entry


async def _match_business(session: AsyncSession, p: str | None, e: str | None, d: str | None) -> int | None:
    conds = []
    if p:
        conds.append(Business.phone_key == p)
    if d:
        conds.append(Business.domain == d)
    if conds:
        b = (await session.execute(select(Business.id).where(or_(*conds)).limit(1))).scalar_one_or_none()
        if b:
            return b
    if e:
        c = (await session.execute(select(Contact.business_id).where(Contact.email == e).limit(1))).scalar()
        if c:
            return c
    return None


async def blocked_ids(session: AsyncSession, business_ids: Sequence[int]) -> set[int]:
    """Which of these businesses match the list by id, phone, email or domain."""
    ids = list(business_ids)
    if not ids:
        return set()
    entries = list((await session.execute(select(DoNotContact))).scalars())
    if not entries:
        return set()
    by_id = {x.business_id for x in entries if x.business_id}
    phones = {x.phone for x in entries if x.phone}
    emails = {x.email for x in entries if x.email}
    domains = {x.domain for x in entries if x.domain}
    out = {i for i in ids if i in by_id}
    res = await session.execute(select(Business.id, Business.phone_key, Business.domain).where(Business.id.in_(ids)))
    for bid, pk, dom in res.all():
        if (pk and pk in phones) or (dom and dom in domains):
            out.add(bid)
    if emails or phones or domains:
        res2 = await session.execute(
            select(Contact.business_id, Contact.email, Contact.phone).where(Contact.business_id.in_(ids))
        )
        for bid, em, ph in res2.all():
            ek = email_key(em)
            if (ek and (ek in emails or domain_of(ek) in domains)) or (phone_key(ph) in phones):
                out.add(bid)
    return out


async def is_blocked(session: AsyncSession, business_id: int, email: str | None = None) -> bool:
    if business_id in await blocked_ids(session, [business_id]):
        return True
    ek = email_key(email)
    if ek:
        hit = await session.execute(
            select(DoNotContact.id).where(or_(DoNotContact.email == ek, DoNotContact.domain == domain_of(ek))).limit(1)
        )
        if hit.scalar_one_or_none():
            return True
    return False


async def ensure_allowed(session: AsyncSession, business_id: int, email: str | None = None) -> None:
    if await is_blocked(session, business_id, email):
        raise DoNotContactError("This business is on the do-not-contact list.")


async def list_entries(session: AsyncSession) -> list[tuple[DoNotContact, Business | None, str]]:
    from leadbeast.models import User

    res = await session.execute(
        select(DoNotContact, Business, User.name)
        .outerjoin(Business, Business.id == DoNotContact.business_id)
        .outerjoin(User, User.id == DoNotContact.added_by)
        .order_by(DoNotContact.added_at.desc())
    )
    return [(d, b, name or "system") for d, b, name in res.all()]
