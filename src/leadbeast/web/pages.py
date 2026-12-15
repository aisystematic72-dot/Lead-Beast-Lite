"""Server pages (Jinja + HTMX, decision D5). Seven screens from doc 3."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast import imports, jobs
from leadbeast.auth import (
    any_user,
    authenticate,
    check_csrf,
    csrf_token,
    current_user_or_none,
    owner_only,
)
from leadbeast.business360 import service as b360
from leadbeast.business360.lights import LABELS, LIGHTS
from leadbeast.business360.rank import PRIORITY_LABEL
from leadbeast.calls import service as calls
from leadbeast.campaigns import service as campaigns
from leadbeast.dialer import service as words
from leadbeast.dialer.board import best_contact, contacts_for
from leadbeast.dnc import service as dnc
from leadbeast.models import Business, Campaign, EmailDraft, User
from leadbeast.outreach import service as outreach
from leadbeast.sourcing import registry
from leadbeast.sourcing import service as sources
from leadbeast.sourcing.policy import PolicyError
from leadbeast.web import views
from leadbeast.web.api import make_draft
from leadbeast.web.deps import db_session

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))
templates.env.globals.update(LIGHTS=LIGHTS, LABELS=LABELS, PRIORITY_LABEL=PRIORITY_LABEL, OUTCOMES=calls.OUTCOMES)
WRITE = [Depends(check_csrf)]
HTML = HTMLResponse


def render_error(request: Request, status: int, message: str) -> Response:
    if request.headers.get("hx-request"):
        return HTMLResponse(f'<div class="notice err" role="alert">{_esc(message)}</div>', status_code=status)
    return templates.TemplateResponse(request, "error.html", {"status": status, "message": message}, status_code=status)


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def current_campaign(request: Request, session: AsyncSession, campaign_id: int | None = None) -> Campaign | None:
    cid = campaign_id or request.session.get("campaign_id")
    c = await views.campaign_or_latest(session, int(cid) if cid else None)
    if c is not None:
        request.session["campaign_id"] = c.id
    return c


async def page(
    request: Request,
    session: AsyncSession,
    user: User,
    name: str,
    active: str,
    title: str,
    campaign: Campaign | None = None,
    **ctx: Any,
) -> Response:
    if campaign is None:
        campaign = await current_campaign(request, session)
    return templates.TemplateResponse(
        request,
        name,
        {
            "user": user,
            "csrf": csrf_token(request),
            "active": active,
            "title": title,
            "campaign": campaign,
            "badges": await views.badges(session, campaign.id if campaign else None),
            "campaigns": await campaigns.list_campaigns(session),
            **ctx,
        },
    )


def fragment(request: Request, name: str, **ctx: Any) -> Response:
    return templates.TemplateResponse(request, name, {"csrf": csrf_token(request), **ctx})


# ---- login ----------------------------------------------------------------------------------------


@router.get("/login")
async def login_page(request: Request, session: AsyncSession = Depends(db_session)) -> Response:
    if await current_user_or_none(request, session):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"csrf": csrf_token(request), "error": None})


@router.post("/login", dependencies=WRITE)
async def login_post(
    request: Request, email: str = Form(...), password: str = Form(...), session: AsyncSession = Depends(db_session)
) -> Response:
    u = await authenticate(session, email, password)
    if u is None:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"csrf": csrf_token(request), "error": "Email or password is wrong."},
            status_code=401,
        )
    request.session.clear()
    request.session["uid"] = u.id
    return RedirectResponse("/", status_code=303)


@router.post("/logout", dependencies=WRITE)
async def logout(request: Request) -> Response:
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---- overview -------------------------------------------------------------------------------------


@router.get("/")
async def overview(
    request: Request, user: User = Depends(any_user), session: AsyncSession = Depends(db_session)
) -> Response:
    o = await views.overview(session)
    return await page(
        request, session, user, "overview.html", "overview", "Overview", o=o, activity_text=views.activity_text
    )


# ---- campaign -------------------------------------------------------------------------------------


@router.get("/campaign")
async def campaign_page(
    request: Request,
    id: int | None = None,
    new: bool = False,
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    c = None if new else await current_campaign(request, session, id)
    run = await campaigns.latest_run(session, c.id) if c else None
    plan_sources = await _plan_sources(session, c.industry if c else "Roofing")
    paid = await campaigns.paid_sources_needing_ok(session, c) if c else []
    return await page(
        request,
        session,
        user,
        "campaign.html",
        "campaign",
        "Campaign",
        campaign=c,
        c=c,
        run=run,
        steps=campaigns.step_states(run),
        industries=list(registry.industries()),
        lights=LIGHTS,
        labels=LABELS,
        plan_sources=plan_sources,
        paid=paid,
        error=None,
        areas=_area_names(),
    )


def _area_names() -> list[str]:
    from leadbeast.sourcing.areas import known_areas

    return [a.name for a in known_areas()]


async def _plan_sources(session: AsyncSession, industry: str) -> list[str]:
    rows = await sources.list_sources(session, industry)
    return [r.src.name for r in rows if r.setting.enabled and r.relevance == "Relevant"]


@router.get("/campaign/sources-used")
async def sources_used(
    request: Request,
    industry: str = "Roofing",
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    names = await _plan_sources(session, industry)
    return HTMLResponse(f"Sources used for {_esc(industry)}: {_esc(', '.join(names) or 'none switched on')}")


@router.post("/campaign", dependencies=WRITE)
async def campaign_save(
    request: Request,
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
    id: int | None = Form(None),
    name: str = Form(""),
    industry: str = Form(...),
    area: str = Form(...),
    cap: int = Form(...),
    services: list[str] = Form([]),
) -> Response:
    try:
        if id:
            c = await session.get(Campaign, id)
            if c is None:
                return render_error(request, 404, "Campaign not found.")
            await campaigns.update(
                session, c, industry=industry, area=area, cap=cap, services=services, actor=user.email
            )
            if name.strip():
                c.name = name.strip()
        else:
            c = await campaigns.create(
                session,
                name=name,
                industry=industry,
                area=area,
                cap=cap,
                services=services,
                user_id=user.id,
                actor=user.email,
            )
    except campaigns.CampaignError as exc:
        await session.rollback()
        return await page(
            request,
            session,
            user,
            "campaign.html",
            "campaign",
            "Campaign",
            campaign=None,
            c=None,
            run=None,
            steps=campaigns.step_states(None),
            industries=list(registry.industries()),
            lights=LIGHTS,
            labels=LABELS,
            plan_sources=await _plan_sources(session, industry),
            paid=[],
            error=str(exc),
            areas=_area_names(),
            form={"name": name, "industry": industry, "area": area, "cap": cap, "services": services},
        )
    await session.commit()
    request.session["campaign_id"] = c.id
    return RedirectResponse(f"/campaign?id={c.id}", status_code=303)


@router.post("/campaign/{campaign_id}/run", dependencies=WRITE)
async def campaign_run(
    request: Request,
    campaign_id: int,
    approve_paid: str | None = Form(None),
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    c = await session.get(Campaign, campaign_id)
    if c is None:
        return render_error(request, 404, "Campaign not found.")
    try:
        run = await campaigns.start_run(session, c, user_id=user.id, actor=user.email, approve_paid=bool(approve_paid))
    except campaigns.CampaignError as exc:
        return render_error(request, 409, str(exc))
    await session.commit()
    await jobs.enqueue_run(run.id, c.id)
    return fragment(request, "partials/progress.html", c=c, run=run, steps=campaigns.step_states(run), stats=[])


@router.get("/campaign/{campaign_id}/progress")
async def campaign_progress(
    request: Request, campaign_id: int, user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)
) -> Response:
    c = await session.get(Campaign, campaign_id)
    if c is None:
        return render_error(request, 404, "Campaign not found.")
    run = await campaigns.latest_run(session, campaign_id)
    stats = await campaigns.run_stats(session, run.id) if run else []
    return fragment(
        request,
        "partials/progress.html",
        c=c,
        run=run,
        steps=campaigns.step_states(run),
        stats=stats,
        source_name=views.source_name,
    )


# ---- sources --------------------------------------------------------------------------------------


async def _sources_table(
    request: Request, session: AsyncSession, industry: str, message: str | None = None, error: str | None = None
) -> Response:
    rows = await sources.list_sources(session, industry)
    return fragment(request, "partials/sources_table.html", rows=rows, industry=industry, message=message, error=error)


@router.get("/sources")
async def sources_page(
    request: Request,
    industry: str | None = None,
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    c = await current_campaign(request, session)
    ind = industry or (c.industry if c else "Roofing")
    return await page(
        request,
        session,
        user,
        "sources.html",
        "sources",
        "Sources",
        industry=ind,
        industries=list(registry.industries()),
    )


@router.get("/sources/table")
async def sources_table(
    request: Request,
    industry: str = "Roofing",
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    return await _sources_table(request, session, industry)


@router.post("/sources/{source_id}", dependencies=WRITE)
async def sources_change(
    request: Request,
    source_id: str,
    action: str = Form(...),
    industry: str = Form("Roofing"),
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    kwargs: dict[str, Any] = {
        "on": {"enabled": True},
        "off": {"enabled": False},
        "add": {"added": True},
        "remove": {"added": False},
    }.get(action, {})
    if not kwargs:
        return render_error(request, 422, "Unknown action.")
    try:
        await sources.change(session, source_id, actor=user.email, industry=industry, **kwargs)
    except PolicyError as exc:
        await session.rollback()
        return await _sources_table(request, session, industry, error=str(exc))
    await session.commit()
    name = registry.sources()[source_id].name
    msg = {
        "on": f"{name} is On.",
        "off": f"{name} is Off.",
        "add": f"{name} added. It is still Off.",
        "remove": f"{name} removed.",
    }[action]
    return await _sources_table(request, session, industry, message=msg)


@router.post("/imports/gmb", dependencies=WRITE)
async def import_gmb(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    try:
        res = await imports.import_gmb(session, (await file.read()).decode("utf-8", "replace"), user.email)
    except imports.ImportErrorPlain as exc:
        return HTMLResponse(f'<div class="notice err">{_esc(str(exc))}</div>')
    await session.commit()
    await jobs.evidence_added(sorted(res.campaigns))
    skipped = f" {len(res.skipped)} rows had no matching business." if res.skipped else ""
    return HTMLResponse(
        f'<div class="notice ok">GMB data saved for {res.matched} of {res.rows} rows.{_esc(skipped)} '
        "Business 360 is being refreshed.</div>"
    )


@router.post("/imports/businesses", dependencies=WRITE)
async def import_businesses(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    try:
        res = await imports.import_hand(session, (await file.read()).decode("utf-8", "replace"), user.email, user.id)
    except imports.ImportErrorPlain as exc:
        return HTMLResponse(f'<div class="notice err">{_esc(str(exc))}</div>')
    await session.commit()
    return HTMLResponse(
        f'<div class="notice ok">{res.added} businesses added. They are collected on the next run '
        f"of a matching campaign.</div>"
    )


# ---- Business 360 ---------------------------------------------------------------------------------


@router.get("/business360")
async def b360_page(
    request: Request,
    campaign_id: int | None = None,
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Response:
    c = await current_campaign(request, session, campaign_id)
    return await page(request, session, user, "business360.html", "business360", "Business 360", campaign=c)


@router.get("/business360/list")
async def b360_list(
    request: Request,
    campaign_id: int,
    priority: str = "all",
    q: str = "",
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Response:
    rows, counts = await views.business360_list(session, campaign_id, priority, q.strip() or None)
    return fragment(
        request,
        "partials/b360_list.html",
        rows=rows,
        counts=counts,
        campaign_id=campaign_id,
        priority=priority,
        q=q,
        total=sum(counts.values()),
    )


@router.get("/business360/{business_id}")
async def b360_detail(
    request: Request,
    business_id: int,
    campaign_id: int | None = None,
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Response:
    d = await views.business_detail(session, business_id, campaign_id)
    if d is None:
        return render_error(request, 404, "Business not found.")
    return fragment(request, "partials/b360_detail.html", d=d, campaign_id=campaign_id)


@router.get("/business360/{business_id}/evidence")
async def b360_evidence(
    request: Request, business_id: int, user: User = Depends(any_user), session: AsyncSession = Depends(db_session)
) -> Response:
    d = await views.business_detail(session, business_id, None)
    if d is None:
        return render_error(request, 404, "Business not found.")
    return fragment(request, "partials/evidence.html", evidence=d["evidence"])


# ---- dialer ---------------------------------------------------------------------------------------


@router.get("/dialer")
async def dialer_page(
    request: Request,
    campaign_id: int | None = None,
    business_id: int | None = None,
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Response:
    c = await current_campaign(request, session, campaign_id)
    return await page(request, session, user, "dialer.html", "dialer", "Dialer board", campaign=c, selected=business_id)


@router.get("/dialer/list")
async def dialer_list(
    request: Request,
    campaign_id: int,
    selected: int | None = None,
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Response:
    rows = await views.board_rows(session, campaign_id)
    return fragment(request, "partials/dialer_list.html", rows=rows, campaign_id=campaign_id, selected=selected)


async def _card(
    request: Request,
    session: AsyncSession,
    user: User,
    business_id: int,
    campaign_id: int,
    use_ai: bool = False,
    message: str | None = None,
    error: str | None = None,
) -> Response:
    b = await session.get(Business, business_id)
    if b is None:
        return render_error(request, 404, "Business not found.")
    blocked = await dnc.is_blocked(session, business_id)
    try:
        w = await words.suggestion(session, business_id, campaign_id, use_ai=use_ai)
    except words.NotFound as exc:
        return render_error(request, 404, str(exc))
    await session.commit()
    snap = await b360.latest_for_business(session, business_id, campaign_id)
    contact = best_contact((await contacts_for(session, [business_id]))[business_id])
    last = (await calls.last_outcomes(session, [business_id])).get(business_id)
    has_draft = (
        await session.execute(
            select(EmailDraft.id)
            .where(EmailDraft.business_id == business_id, EmailDraft.status.in_(["pending", "approved"]))
            .limit(1)
        )
    ).scalar()
    phone = (contact.phone if contact and contact.phone else None) or b.phone
    return fragment(
        request,
        "partials/dialer_card.html",
        b=b,
        snap=snap,
        contact=contact,
        phone=phone,
        tel="".join(ch for ch in (phone or "") if ch.isdigit() or ch == "+"),
        w=w,
        use_ai=use_ai,
        last=last,
        has_draft=bool(has_draft),
        blocked=blocked,
        campaign_id=campaign_id,
        message=message,
        error=error,
        user=user,
    )


@router.get("/dialer/{business_id}")
async def dialer_card(
    request: Request,
    business_id: int,
    campaign_id: int,
    ai: bool = False,
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Response:
    return await _card(request, session, user, business_id, campaign_id, ai)


@router.post("/dialer/{business_id}/outcome", dependencies=WRITE)
async def dialer_outcome(
    request: Request,
    business_id: int,
    campaign_id: int = Form(...),
    outcome: str = Form(...),
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Response:
    try:
        await calls.log_outcome(
            session,
            business_id=business_id,
            outcome=outcome,
            actor=user.email,
            user_id=user.id,
            campaign_id=campaign_id,
        )
    except calls.OutcomeError as exc:
        return render_error(request, 422, str(exc))
    await session.commit()
    label = calls.OUTCOMES[outcome]
    resp: Response
    if outcome == "do_not_contact":
        resp = HTMLResponse(
            '<div class="state"><p>Added to Do not contact. This business has left the board.</p></div>'
        )
    else:
        resp = await _card(request, session, user, business_id, campaign_id, message=f"Logged: {label}.")
    resp.headers["HX-Trigger"] = "boardChanged"
    return resp


@router.post("/dialer/{business_id}/draft", dependencies=WRITE)
async def dialer_draft(
    request: Request,
    business_id: int,
    campaign_id: int = Form(...),
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Response:
    try:
        await make_draft(session, user, business_id, campaign_id)
    except (outreach.DraftError, words.NotFound, dnc.DoNotContactError) as exc:
        await session.rollback()
        return await _card(request, session, user, business_id, campaign_id, error=str(exc))
    await session.commit()
    resp = await _card(
        request,
        session,
        user,
        business_id,
        campaign_id,
        message="Email sent to Approvals. Nothing is sent until the owner approves it.",
    )
    resp.headers["HX-Trigger"] = "boardChanged"
    return resp


# ---- approvals ------------------------------------------------------------------------------------


@router.get("/approvals")
async def approvals_page(
    request: Request, user: User = Depends(any_user), session: AsyncSession = Depends(db_session)
) -> Response:
    drafts = await outreach.list_drafts(session, None if user.role == "owner" else user.id)
    return await page(request, session, user, "approvals.html", "approvals", "Approvals", drafts=drafts)


@router.post("/approvals/{draft_id}/{decision}", dependencies=WRITE)
async def approvals_decide(
    request: Request,
    draft_id: int,
    decision: str,
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    error = None
    try:
        if decision == "approve":
            await outreach.approve(session, draft_id, user)
        elif decision == "reject":
            await outreach.reject(session, draft_id, user)
        else:
            return render_error(request, 422, "Unknown decision.")
        await session.commit()
    except (outreach.DraftError, dnc.DoNotContactError) as exc:
        await session.rollback()
        error = str(exc)
    drafts = {d.id: (d, b, h) for d, b, h in await outreach.list_drafts(session)}
    if draft_id not in drafts:
        return render_error(request, 404, "Draft not found.")
    d, b, h = drafts[draft_id]
    return fragment(request, "partials/draft_card.html", d=d, b=b, h=h, user=user, error=error)


@router.get("/handoffs/{handoff_id}/file")
async def handoff_file(
    request: Request, handoff_id: int, user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)
) -> Response:
    try:
        name, data = await outreach.handoff_file(session, handoff_id)
    except (outreach.DraftError, dnc.DoNotContactError) as exc:
        return render_error(request, 403 if isinstance(exc, dnc.DoNotContactError) else 404, str(exc))
    return Response(data, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---- do not contact -------------------------------------------------------------------------------


@router.get("/dnc")
async def dnc_page(
    request: Request, user: User = Depends(owner_only), session: AsyncSession = Depends(db_session)
) -> Response:
    return await page(
        request,
        session,
        user,
        "dnc.html",
        "dnc",
        "Do not contact",
        entries=await dnc.list_entries(session),
        error=None,
        message=None,
    )


@router.post("/dnc", dependencies=WRITE)
async def dnc_add(
    request: Request,
    reason: str = Form(""),
    kind: str = Form("phone"),
    value: str = Form(""),
    user: User = Depends(owner_only),
    session: AsyncSession = Depends(db_session),
) -> Response:
    error = message = None
    try:
        await dnc.add(
            session,
            reason=reason,
            actor=user.email,
            added_by=user.id,
            phone=value if kind == "phone" else None,
            email=value if kind == "email" else None,
            domain=value if kind == "domain" else None,
        )
        await session.commit()
        message = "Added. This business is now left out of the board, drafts and exports."
    except dnc.EntryError as exc:
        await session.rollback()
        error = str(exc)
    return await page(
        request,
        session,
        user,
        "dnc.html",
        "dnc",
        "Do not contact",
        entries=await dnc.list_entries(session),
        error=error,
        message=message,
    )


@router.post("/campaign/select", dependencies=WRITE)
async def select_campaign(
    request: Request,
    campaign_id: int = Form(...),
    back: str = Form("/"),
    user: User = Depends(any_user),
    session: AsyncSession = Depends(db_session),
) -> Response:
    if await session.get(Campaign, campaign_id):
        request.session["campaign_id"] = campaign_id
    target = back if back.startswith("/") and not back.startswith("//") else "/"
    return RedirectResponse(target, status_code=303)
