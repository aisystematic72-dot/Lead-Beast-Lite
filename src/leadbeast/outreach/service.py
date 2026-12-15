"""Email drafts, approval and the CSV hand-off file (doc 2, section 11)."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.audit import record
from leadbeast.business360 import service as b360
from leadbeast.business360.lights import LETTERS
from leadbeast.config import get_settings
from leadbeast.dnc import service as dnc
from leadbeast.models import Business, EmailDraft, Handoff, User, utcnow
from leadbeast.normalize import email_key

CSV_FIELDS = ["business", "contact", "email", "subject", "body", "lights", "approved_by", "approved_at"]


class DraftError(ValueError):
    code = "draft_error"


class AlreadyDecided(DraftError):
    code = "already_decided"


async def create_draft(
    session: AsyncSession,
    *,
    business_id: int,
    campaign_id: int | None,
    to_email: str,
    subject: str,
    body: str,
    contact_name: str | None,
    user_id: int | None,
    actor: str,
) -> EmailDraft:
    e = email_key(to_email)
    if not e:
        raise DraftError("There is no valid email address for this business.")
    if not subject.strip() or not body.strip():
        raise DraftError("Subject and body are required.")
    if await session.get(Business, business_id) is None:
        raise DraftError("Business not found.")
    await dnc.ensure_allowed(session, business_id, e)
    existing = await session.execute(
        select(EmailDraft.id)
        .where(EmailDraft.business_id == business_id, EmailDraft.status.in_(["pending", "approved"]))
        .limit(1)
    )
    if existing.scalar_one_or_none():
        raise DraftError("A draft for this business already exists.")
    d = EmailDraft(
        business_id=business_id,
        campaign_id=campaign_id,
        to_email=e,
        subject=subject.strip(),
        body=body.strip(),
        contact_name=contact_name,
        created_by=user_id,
    )
    session.add(d)
    await session.flush()
    await record(session, actor, "draft.create", f"email_draft:{d.id}", None, {"business_id": business_id})
    return d


def lights_text(lights: dict[str, dict[str, object]] | None) -> str:
    if not lights:
        return ""
    return " ".join(f"{LETTERS.get(k, k)}:{v.get('colour')}" for k, v in lights.items())


def build_csv(draft: EmailDraft, business: Business, lights: str, approver: str) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS)
    w.writeheader()
    w.writerow(
        {
            "business": business.name,
            "contact": draft.contact_name or "",
            "email": draft.to_email,
            "subject": draft.subject,
            "body": draft.body,
            "lights": lights,
            "approved_by": approver,
            "approved_at": draft.decided_at.isoformat() if draft.decided_at else "",
        }
    )
    return buf.getvalue()


async def approve(session: AsyncSession, draft_id: int, owner: User) -> Handoff:
    draft = await session.get(EmailDraft, draft_id)
    if draft is None:
        raise DraftError("Draft not found.")
    if draft.status != "pending":
        raise AlreadyDecided("This draft was already decided. It can be approved once only.")
    await dnc.ensure_allowed(session, draft.business_id, draft.to_email)  # checked again at approval
    now = utcnow()
    # Approve-once lock: only one transaction can move pending -> approved.
    res = await session.execute(
        update(EmailDraft)
        .where(EmailDraft.id == draft_id, EmailDraft.status == "pending")
        .values(status="approved", decided_by=owner.id, decided_at=now)
        .returning(EmailDraft.id)
    )
    if res.scalar_one_or_none() is None:
        raise AlreadyDecided("This draft was already decided. It can be approved once only.")
    await session.refresh(draft)
    business = await session.get(Business, draft.business_id)
    assert business is not None
    snap = await b360.latest_for_business(session, business.id, draft.campaign_id)
    content = build_csv(draft, business, lights_text(snap.lights if snap else None), owner.email)
    name = f"handoff-draft-{draft.id}.csv"
    # The file lives in the database, so it can be downloaded later from any server.
    # A copy is also written to the hand-off folder when the disk allows it (local installs).
    try:
        folder = Path(get_settings().handoff_dir)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content, encoding="utf-8", newline="")
    except OSError:
        pass
    h = Handoff(draft_id=draft.id, format="csv", file_ref=name, content=content)
    session.add(h)
    await session.flush()  # unique(draft_id) is a second lock against a double hand-off
    await record(
        session,
        owner.email,
        "draft.approve",
        f"email_draft:{draft.id}",
        {"status": "pending"},
        {"status": "approved", "handoff": h.id},
    )
    return h


async def reject(session: AsyncSession, draft_id: int, owner: User) -> EmailDraft:
    res = await session.execute(
        update(EmailDraft)
        .where(EmailDraft.id == draft_id, EmailDraft.status == "pending")
        .values(status="rejected", decided_by=owner.id, decided_at=utcnow())
        .returning(EmailDraft.id)
    )
    if res.scalar_one_or_none() is None:
        raise AlreadyDecided("This draft was already decided.")
    draft = await session.get(EmailDraft, draft_id)
    assert draft is not None
    await session.refresh(draft)
    await record(
        session, owner.email, "draft.reject", f"email_draft:{draft_id}", {"status": "pending"}, {"status": "rejected"}
    )
    return draft


async def handoff_file(session: AsyncSession, handoff_id: int) -> tuple[str, bytes]:
    h = await session.get(Handoff, handoff_id)
    if h is None:
        raise DraftError("Hand-off not found.")
    draft = await session.get(EmailDraft, h.draft_id)
    if draft is None:
        raise DraftError("Draft not found.")
    await dnc.ensure_allowed(session, draft.business_id, draft.to_email)  # checked before export
    if h.content is not None:
        return h.file_ref, h.content.encode("utf-8")
    folder = Path(get_settings().handoff_dir).resolve()
    path = (folder / h.file_ref).resolve()
    if folder not in path.parents:
        raise DraftError("Bad file reference.")
    return h.file_ref, path.read_bytes()


async def list_drafts(
    session: AsyncSession, created_by: int | None = None
) -> list[tuple[EmailDraft, Business, Handoff | None]]:
    q = (
        select(EmailDraft, Business, Handoff)
        .join(Business, Business.id == EmailDraft.business_id)
        .outerjoin(Handoff, Handoff.draft_id == EmailDraft.id)
        .order_by(EmailDraft.created_at.desc())
    )
    if created_by is not None:
        q = q.where(EmailDraft.created_by == created_by)
    return [(d, b, h) for d, b, h in (await session.execute(q)).all()]
