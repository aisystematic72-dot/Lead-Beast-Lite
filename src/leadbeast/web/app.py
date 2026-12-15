"""FastAPI application: JSON API under /api, server pages (Jinja + HTMX) everywhere else."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from leadbeast.config import get_settings
from leadbeast.db import dispose_engine, sessionmaker
from leadbeast.dnc.service import DoNotContactError
from leadbeast.packs import PackError, load_pack, verify_published
from leadbeast.sourcing.policy import PolicyError

log = logging.getLogger("leadbeast")
STATIC = Path(__file__).with_name("static")


def error_body(code: str, message: str) -> dict[str, str]:
    return {"error": code, "message": message}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    problems = verify_published()
    if problems:
        raise PackError("; ".join(problems))
    for name in ("business360", "visibility_gap", "dialer"):
        load_pack(name)
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()  # raises ConfigError on a missing or unsafe setting
    app = FastAPI(
        title="LeadBeast Lite", lifespan=lifespan, docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json"
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="lb_session",
        https_only=settings.environment == "prod",
        same_site="lax",
        max_age=60 * 60 * 12,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        resp: Response = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    def wants_json(request: Request) -> bool:
        return request.url.path.startswith("/api/")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
        detail = (
            exc.detail
            if isinstance(exc.detail, dict)
            else error_body(
                {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "error"), str(exc.detail)
            )
        )
        if not wants_json(request):
            if exc.status_code == 401:
                if request.headers.get("hx-request"):
                    return Response(status_code=200, headers={"HX-Redirect": "/login"})
                return RedirectResponse("/login", status_code=303)
            from leadbeast.web.pages import render_error

            return render_error(request, exc.status_code, detail.get("message", "Something went wrong."))
        return JSONResponse(detail, status_code=exc.status_code)

    @app.exception_handler(PolicyError)
    async def policy_error(request: Request, exc: PolicyError) -> Response:
        return JSONResponse(error_body(exc.code, str(exc)), status_code=403)

    @app.exception_handler(DoNotContactError)
    async def dnc_error(request: Request, exc: DoNotContactError) -> Response:
        return JSONResponse(error_body(exc.code, str(exc)), status_code=403)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> Response:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(x) for x in first.get("loc", []) if x != "body")
        return JSONResponse(
            error_body("invalid", f"Check the field {where}: {first.get('msg', 'invalid')}"), status_code=422
        )

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> JSONResponse:
        db_ok, queue_ok, queue_waiting = False, False, None
        try:
            async with sessionmaker()() as s:
                await s.execute(text("SELECT 1"))
                db_ok = True
                row = (
                    await s.execute(text("SELECT count(*) FROM procrastinate_jobs WHERE status IN ('todo','doing')"))
                ).scalar()
                queue_ok, queue_waiting = True, int(row or 0)
        except Exception as exc:  # noqa: BLE001
            log.warning("healthz: %s", type(exc).__name__)
        status = 200 if db_ok and queue_ok else 503
        return JSONResponse(
            {
                "database": "ok" if db_ok else "down",
                "queue": "ok" if queue_ok else "down",
                "jobs_waiting": queue_waiting,
            },
            status_code=status,
        )

    from leadbeast.web.api import router as api_router
    from leadbeast.web.pages import router as pages_router

    app.include_router(api_router)
    app.include_router(pages_router)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
