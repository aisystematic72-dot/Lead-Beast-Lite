"""JSON API (doc 2, section 13). All routes need login; owner-only routes say so."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast import imports, jobs
from leadbeast.auth import any_user, authenticate, check_csrf, csrf_token, owner_only
from leadbeast.calls import service as calls
from leadbeast.campaigns import service as campaigns
from leadbeast.dialer import service as words
from leadbeast.dialer.board import best_contact, contacts_for
from leadbeast.dnc import service as dnc
from leadbeast.models import Campaign, Run, User
from leadbeast.outreach import service as outreach
from leadbeast.sourcing import service as sources
from leadbeast.web import views
from leadbeast.web.deps import db_session

router = APIRouter(prefix="/api")
WRITE = [Depends(check_csrf)]


def err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": code, "message": message}, status_code=status)


# ---- auth -----------------------------------------------------------------------------------------


class LoginIn(BaseModel):
    email: str
    password: str


@router.get("/auth/csrf")
async def get_csrf(request: Request) -> dict[str, str]:
    return {"csrf_token": csrf_token(request)}


@router.post("/auth/login", dependencies=WRITE)
async def login(body: LoginIn, request: Request, session: AsyncSession = Depends(db_session)) -> Any:
    u = await authenticate(session, body.email, body.password)
    if u is None:
        return err(401, "bad_login", "Email or password is wrong.")
    request.session.clear()
    request.session["uid"] = u.id
    return {"id": u.id, "name": u.name, "role": u.role, "csrf_token": csrf_token(request)}


@router.post("/auth/logout", dependencies=WRITE)
async def logout(request: Request) -> dict[str, bool]:
    request.session.clear()
    return {"ok": True}


# ---- campaigns and runs ---------------------------------------------------------------------------


class CampaignIn(BaseModel):
    name: str = ""
    industry: str
    area: str
    cap: int = Field(ge=5, le=500)
    services: list[str]


def campaign_json(c: Campaign) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "industry": c.industry,
        "area": c.area,
        "cap": c.cap,
        "services": c.services,
        "created_at": c.created_at.isoformat(),
    }


@router.get("/campaigns")
async def list_campaigns(user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)) -> Any:
    return [campaign_json(c) for c in await campaigns.list_campaigns(session)]


@router.post("/campaigns", dependencies=WRITE, status_code=201)
async def create_campaign(
    body: CampaignIn, user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)
) -> Any:
    try:
        c = await campaigns.create(
            session,
            name=body.name,
            industry=body.industry,
            area=body.area,
            cap=body.cap,
            services=body.services,
            user_id=user.id,
            actor=user.email,
        )
    except campaigns.CampaignError as exc:
        return err(422, exc.code, str(exc))
    await session.commit()
    return campaign_json(c)


class RunIn(BaseModel):
    approve_paid: bool = False


@router.post("/campaigns/{campaign_id}/run", dependencies=WRITE, status_code=202)
async def start_run(
    campaign_id: int,
    body: RunIn | None = None,
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Any:
    c = await session.get(Campaign, campaign_id)
    if c is None:
        return err(404, "not_found", "Campaign not found.")
    try:
        run = await campaigns.start_run(
            session, c, user_id=user.id, actor=user.email, approve_paid=bool(body and body.approve_paid)
        )
    except campaigns.CampaignError as exc:
        return err(409 if isinstance(exc, campaigns.RunBusy) else 422, exc.code, str(exc))
    await session.commit()
    await jobs.enqueue_run(run.id, c.id)
    return {"run_id": run.id, "status": run.status}


@router.get("/runs/{run_id}")
async def get_run(run_id: int, user: User = Depends(any_user), session: AsyncSession = Depends(db_session)) -> Any:
    run = await session.get(Run, run_id)
    if run is None:
        return err(404, "not_found", "Run not found.")
    stats = await campaigns.run_stats(session, run_id)
    return {
        "id": run.id,
        "campaign_id": run.campaign_id,
        "status": run.status,
        "step": run.step,
        "steps": campaigns.step_states(run),
        "ranked": run.ranked_count,
        "error": run.error,
        "sources": [
            {
                "source_id": s.source_id,
                "requested": s.requested,
                "returned": s.returned,
                "new_records": s.new_records,
                "duplicates": s.duplicates,
                "with_email": s.with_email,
                "errors": s.errors,
                "message": s.error_message,
                "skipped_reason": s.skipped_reason,
                "cost": s.cost,
            }
            for s in stats
        ],
    }


# ---- sources --------------------------------------------------------------------------------------


@router.get("/sources")
async def list_sources(
    industry: str | None = None, user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)
) -> Any:
    rows = await sources.list_sources(session, industry)
    return [
        {
            "id": r.src.id,
            "name": r.src.name,
            "note": r.src.note,
            "layer": r.src.layer,
            "method": r.src.method,
            "scope": r.src.scope,
            "relevance": r.relevance,
            "enabled": r.setting.enabled,
            "added": r.setting.added,
            "key_ref": r.setting.key_ref,
            "last_run_count": r.last_count,
            "can_switch": r.can_switch,
            "switch_note": r.switch_note,
            "cost_per_request": r.src.cost_per_request,
        }
        for r in rows
    ]


class SourcePatch(BaseModel):
    enabled: bool | None = None
    added: bool | None = None


@router.patch("/sources/{source_id}", dependencies=WRITE)
async def patch_source(
    source_id: str,
    body: SourcePatch,
    industry: str | None = None,
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Any:
    st = await sources.change(
        session, source_id, actor=user.email, enabled=body.enabled, added=body.added, industry=industry
    )
    await session.commit()
    return {"id": source_id, "enabled": st.enabled, "added": st.added}


# ---- Business 360 ---------------------------------------------------------------------------------


@router.get("/business360/campaigns/{campaign_id}")
async def b360_list(
    campaign_id: int,
    priority: str | None = None,
    q: str | None = None,
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Any:
    rows, counts = await views.business360_list(session, campaign_id, priority, q)
    return {"campaign_id": campaign_id, "counts": counts, "businesses": rows}


@router.get("/business360/businesses/{business_id}")
async def b360_detail(
    business_id: int,
    campaign_id: int | None = None,
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Any:
    d = await views.business_detail(session, business_id, campaign_id)
    if d is None:
        return err(404, "not_found", "Business not found.")
    return d["json"]


# ---- dialer ---------------------------------------------------------------------------------------


@router.get("/dialer/campaigns/{campaign_id}/board")
async def board(
    campaign_id: int,
    include_low: bool = False,
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Any:
    return {"campaign_id": campaign_id, "businesses": await views.board_rows(session, campaign_id, include_low)}


@router.get("/dialer/businesses/{business_id}/suggestion")
async def suggestion(
    business_id: int,
    campaign_id: int,
    ai: bool = False,
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Any:
    try:
        r = await words.suggestion(session, business_id, campaign_id, use_ai=ai)
    except words.NotFound as exc:
        return err(404, "not_found", str(exc))
    await session.commit()
    return {
        "kind": r.kind,
        "text": r.shown,
        "standard": r.standard.say,
        "checker": r.checker,
        "email": {"subject": r.standard.subject, "body": r.standard.body},
        "facts": r.facts,
    }


class CallIn(BaseModel):
    business_id: int
    outcome: str
    campaign_id: int | None = None
    note: str | None = None


@router.post("/calls", dependencies=WRITE, status_code=201)
async def log_call(body: CallIn, user: User = Depends(any_user), session: AsyncSession = Depends(db_session)) -> Any:
    try:
        act = await calls.log_outcome(
            session,
            business_id=body.business_id,
            outcome=body.outcome,
            actor=user.email,
            user_id=user.id,
            campaign_id=body.campaign_id,
            note=body.note,
        )
    except calls.OutcomeError as exc:
        return err(422, "invalid", str(exc))
    await session.commit()
    return {"id": act.id, "outcome": act.outcome}


# ---- drafts and hand-off --------------------------------------------------------------------------


class DraftIn(BaseModel):
    business_id: int
    campaign_id: int
    subject: str | None = None
    body: str | None = None


async def make_draft(
    session: AsyncSession,
    user: User,
    business_id: int,
    campaign_id: int,
    subject: str | None = None,
    body: str | None = None,
) -> Any:
    contact = best_contact((await contacts_for(session, [business_id]))[business_id])
    if contact is None or not contact.email:
        raise outreach.DraftError("No email address was found for this business.")
    if subject is None or body is None:
        r = await words.suggestion(session, business_id, campaign_id)
        subject, body = r.standard.subject, r.standard.body
    return await outreach.create_draft(
        session,
        business_id=business_id,
        campaign_id=campaign_id,
        to_email=contact.email,
        subject=subject,
        body=body,
        contact_name=contact.name,
        user_id=user.id,
        actor=user.email,
    )


@router.post("/drafts", dependencies=WRITE, status_code=201)
async def create_draft(
    body: DraftIn, user: User = Depends(any_user), session: AsyncSession = Depends(db_session)
) -> Any:
    try:
        d = await make_draft(session, user, body.business_id, body.campaign_id, body.subject, body.body)
    except (outreach.DraftError, words.NotFound) as exc:
        return err(422, "draft_error", str(exc))
    await session.commit()
    return {"id": d.id, "status": d.status, "to": d.to_email}


@router.post("/drafts/{draft_id}/approve", dependencies=WRITE)
async def approve(draft_id: int, user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)) -> Any:
    try:
        h = await outreach.approve(session, draft_id, user)
    except outreach.AlreadyDecided as exc:
        return err(409, exc.code, str(exc))
    except outreach.DraftError as exc:
        return err(404, exc.code, str(exc))
    await session.commit()
    return {
        "draft_id": draft_id,
        "status": "approved",
        "handoff_id": h.id,
        "message": "Handed off. A CSV file is ready. LeadBeast itself sent nothing.",
    }


@router.post("/drafts/{draft_id}/reject", dependencies=WRITE)
async def reject(draft_id: int, user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)) -> Any:
    try:
        await outreach.reject(session, draft_id, user)
    except outreach.AlreadyDecided as exc:
        return err(409, exc.code, str(exc))
    await session.commit()
    return {"draft_id": draft_id, "status": "rejected", "message": "Rejected. Nothing was sent."}


@router.get("/handoffs/{handoff_id}/file")
async def handoff_file(
    handoff_id: int, user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)
) -> Any:
    try:
        name, data = await outreach.handoff_file(session, handoff_id)
    except outreach.DraftError as exc:
        return err(404, "not_found", str(exc))
    return Response(data, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---- do not contact -------------------------------------------------------------------------------


class DncIn(BaseModel):
    reason: str
    business_id: int | None = None
    phone: str | None = None
    email: str | None = None
    domain: str | None = None


@router.get("/do-not-contact")
async def dnc_list(user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)) -> Any:
    return [
        {
            "id": d.id,
            "business_id": d.business_id,
            "business": b.name if b else None,
            "phone": d.phone,
            "email": d.email,
            "domain": d.domain,
            "reason": d.reason,
            "added_by": d.added_by,
            "added_at": d.added_at.isoformat(),
        }
        for d, b, _who in await dnc.list_entries(session)
    ]


@router.post("/do-not-contact", dependencies=WRITE, status_code=201)
async def dnc_add(body: DncIn, user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)) -> Any:
    try:
        e = await dnc.add(
            session,
            reason=body.reason,
            actor=user.email,
            added_by=user.id,
            business_id=body.business_id,
            phone=body.phone,
            email=body.email,
            domain=body.domain,
        )
    except dnc.EntryError as exc:
        return err(422, "invalid", str(exc))
    await session.commit()
    return {"id": e.id, "business_id": e.business_id}


# ---- overview and imports -------------------------------------------------------------------------


@router.get("/overview")
async def overview(user: User = Depends(any_user), session: AsyncSession = Depends(db_session)) -> Any:
    o = await views.overview(session)
    return {
        "businesses_sourced": o["sourced"],
        "top_candidates": o["top"],
        "need_more_data": o["needs_data"],
        "calls_logged": o["calls"],
        "approved_handoffs": o["handoffs"],
        "waiting_approval": o["waiting"],
        "most_common_gap": o["gaps"],
        "priority_mix": o["priority_mix"],
        "campaign_history": [
            {
                "campaign": h["campaign"].name,
                "industry": h["campaign"].industry,
                "run_date": h["run"].created_at.isoformat() if h["run"] else None,
                "found": h["found"],
                "top": h["top"],
                "status": h["run"].status if h["run"] else "not run",
            }
            for h in o["history"]
        ],
        "recent_activity": [{"text": views.activity_text(a), "at": a.at.isoformat()} for a in o["activity"]],
    }


@router.post("/imports/gmb", dependencies=WRITE)
async def import_gmb(
    file: UploadFile = File(...), user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)
) -> Any:
    try:
        res = await imports.import_gmb(session, (await file.read()).decode("utf-8", "replace"), user.email)
    except imports.ImportErrorPlain as exc:
        return err(422, "invalid", str(exc))
    await session.commit()
    await jobs.evidence_added(sorted(res.campaigns))
    return {"rows": res.rows, "matched": res.matched, "skipped": res.skipped}


@router.post("/imports/businesses", dependencies=WRITE)
async def import_hand(
    file: UploadFile = File(...), user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)
) -> Any:
    try:
        res = await imports.import_hand(session, (await file.read()).decode("utf-8", "replace"), user.email, user.id)
    except imports.ImportErrorPlain as exc:
        return err(422, "invalid", str(exc))
    await session.commit()
    return {"rows": res.rows, "added": res.added, "skipped": res.skipped}


@router.get("/me")
async def me(user: User = Depends(any_user)) -> Any:
    return {"id": user.id, "email": user.email, "name": user.name, "role": user.role}
