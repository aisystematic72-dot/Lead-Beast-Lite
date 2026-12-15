"""Background jobs on Procrastinate (PostgreSQL-backed queue).

``campaign_run`` runs the six steps. ``business360_refresh`` runs when new evidence arrives
(EvidenceAdded, for example a GMB listing import) and at the end of each run. With
``LB_INLINE_JOBS=true`` the same functions run inside the web process instead.
"""

from __future__ import annotations

import asyncio
import logging

import procrastinate

from leadbeast.config import get_settings
from leadbeast.db import plain_url, session_scope

log = logging.getLogger("leadbeast.jobs")


def _connector() -> procrastinate.PsycopgConnector:
    # Small pool, no prepared statements: works behind Neon's pooler and in serverless functions.
    return procrastinate.PsycopgConnector(
        conninfo=plain_url(get_settings().database_url),
        min_size=1,
        max_size=4,
        kwargs={"prepare_threshold": None},
    )


def inline() -> bool:
    """Run jobs in this process? Never on a serverless host: the function stops after the response."""
    from leadbeast.config import is_serverless

    return get_settings().inline_jobs and not is_serverless()


app: procrastinate.App | None = None  # built lazily so importing this module needs no database


def get_app() -> procrastinate.App:
    global app
    if app is None:
        app = procrastinate.App(connector=_connector())
        _register(app)
    return app


def _register(a: procrastinate.App) -> None:
    @a.task(name="campaign_run", queue="runs", queueing_lock="campaign_run")
    async def campaign_run(run_id: int) -> None:
        from leadbeast.campaigns.runner import execute_run

        await execute_run(run_id)

    @a.task(name="business360_refresh", queue="refresh")
    async def business360_refresh(campaign_id: int) -> None:
        from leadbeast.business360 import service as b360

        async with session_scope() as s:
            await b360.refresh(s, campaign_id)


_background: set[asyncio.Task[None]] = set()


def _keep(task: asyncio.Task[None]) -> None:
    _background.add(task)
    task.add_done_callback(_background.discard)


async def enqueue_run(run_id: int, campaign_id: int) -> None:
    if inline():
        from leadbeast.campaigns.runner import execute_run

        _keep(asyncio.create_task(execute_run(run_id)))
        return
    a = get_app()
    async with a.open_async():
        await a.configure_task("campaign_run", queueing_lock=f"campaign-{campaign_id}").defer_async(run_id=run_id)


async def evidence_added(campaign_ids: list[int]) -> None:
    """EvidenceAdded: refresh Business 360 for the affected campaigns.

    A refresh takes a second or two, so on a serverless host it runs inside the request.
    """
    from leadbeast.config import is_serverless

    if inline() or is_serverless():
        from leadbeast.business360 import service as b360

        for cid in campaign_ids:
            async with session_scope() as s:
                await b360.refresh(s, cid)
        return
    a = get_app()
    async with a.open_async():
        for cid in campaign_ids:
            await a.configure_task("business360_refresh").defer_async(campaign_id=cid)


async def wait_background() -> None:
    """Tests: wait for inline jobs to finish."""
    while _background:
        await asyncio.gather(*list(_background), return_exceptions=True)
