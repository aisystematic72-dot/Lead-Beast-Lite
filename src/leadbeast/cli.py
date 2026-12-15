"""Command line: migrate, seed, users, serve, worker, run a campaign from the terminal."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import typer

from leadbeast.config import PROJECT_ROOT, get_settings

app = typer.Typer(help="LeadBeast Lite", no_args_is_help=True)


def run_async(coro: Coroutine[Any, Any, Any]) -> Any:
    """psycopg's async driver needs a selector event loop on Windows."""
    if sys.platform == "win32":
        return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)
    return asyncio.run(coro)


@app.command()
def migrate() -> None:
    """Run Alembic migrations to the latest version (as the database owner)."""
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    command.upgrade(cfg, "head")
    typer.echo("Migrations done.")


@app.command()
def seed(sample_users: bool = typer.Option(False, help="Create the sample Owner and Caller accounts")) -> None:
    """Load the source registry and the starter On set. Optionally create sample users."""

    async def go() -> None:
        from sqlalchemy import select

        from leadbeast.auth import create_user
        from leadbeast.db import dispose_engine, session_scope
        from leadbeast.models import User
        from leadbeast.sourcing import registry

        async with session_scope() as s:
            n = await registry.seed(s)
            typer.echo(f"Source registry loaded ({n} new sources).")
            if sample_users:
                for email, name, role, pw in SAMPLE_USERS:
                    if (await s.execute(select(User).where(User.email == email))).scalar_one_or_none() is None:
                        await create_user(s, email=email, name=name, role=role, password=pw)
                        typer.echo(f"Created {role}: {email}")
        await dispose_engine()

    run_async(go())


SAMPLE_USERS = [
    ("owner@leadbeast.local", "Sample Owner", "owner", "OwnerPass#2026"),
    ("caller@leadbeast.local", "Sample Caller", "caller", "CallerPass#2026"),
]


@app.command("create-user")
def create_user_cmd(
    email: str,
    name: str,
    role: str = typer.Option("caller"),
    password: str = typer.Option(..., prompt=True, hide_input=True, confirmation_prompt=True),
) -> None:
    """Create an Owner or Caller account."""

    async def go() -> None:
        from leadbeast.auth import create_user
        from leadbeast.db import dispose_engine, session_scope

        async with session_scope() as s:
            await create_user(s, email=email, name=name, role=role, password=password)
        await dispose_engine()
        typer.echo(f"Created {role}: {email}")

    run_async(go())


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Start the web app."""
    import uvicorn

    from leadbeast.web.app import create_app

    config = uvicorn.Config(create_app(), host=host, port=port, proxy_headers=True, log_level="info")
    server = uvicorn.Server(config)
    run_async(server.serve())


@app.command()
def worker() -> None:
    """Start the job worker (campaign runs and Business 360 refresh)."""

    async def go() -> None:
        from leadbeast.jobs import get_app

        a = get_app()
        async with a.open_async():
            await a.run_worker_async(queues=["runs", "refresh"], install_signal_handlers=True)

    run_async(go())


@app.command("run-campaign")
def run_campaign(
    industry: str, area: str, cap: int = 50, name: str = "", services: str = "website,seo,gmb,content,aeo"
) -> None:
    """Create a campaign and run it in this process, printing progress (used for phase L6)."""

    async def go() -> None:
        import time

        from sqlalchemy import select

        from leadbeast.campaigns import service as campaigns
        from leadbeast.campaigns.runner import execute_run
        from leadbeast.db import dispose_engine, session_scope
        from leadbeast.models import Run, User

        async with session_scope() as s:
            owner = (await s.execute(select(User).where(User.role == "owner").limit(1))).scalar_one_or_none()
            c = await campaigns.create(
                s,
                name=name or f"{industry} in {area}",
                industry=industry,
                area=area,
                cap=cap,
                services=services.split(","),
                user_id=owner.id if owner else None,
                actor=owner.email if owner else "cli",
            )
            run = await campaigns.start_run(
                s, c, user_id=owner.id if owner else None, actor=owner.email if owner else "cli"
            )
            run_id, cid = run.id, c.id
        t0 = time.monotonic()
        task = asyncio.create_task(execute_run(run_id))
        last = None
        while not task.done():
            await asyncio.sleep(2)
            async with session_scope() as s:
                r = await s.get(Run, run_id)
                if r and (r.step, r.status) != last:
                    last = (r.step, r.status)
                    label = campaigns.STEPS[max(r.step, 1) - 1]
                    typer.echo(f"[{time.monotonic() - t0:6.0f}s] step {r.step}/6 {label}: {r.status}")
        await task
        async with session_scope() as s:
            r = await s.get(Run, run_id)
            assert r is not None
            typer.echo(
                f"Run {run_id} for campaign {cid}: {r.status} in {time.monotonic() - t0:.0f}s, "
                f"{r.ranked_count} ranked. {r.error or ''}"
            )
            for st in await campaigns.run_stats(s, run_id):
                typer.echo(
                    f"  {st.source_id:22} found={st.returned:4} new={st.new_records:4} dup={st.duplicates:4} "
                    f"email={st.with_email:3} err={st.errors} {st.skipped_reason or st.error_message or ''}"
                )
        await dispose_engine()

    run_async(go())


@app.command()
def check() -> None:
    """Check configuration and that no published pack was edited."""
    from leadbeast.packs import verify_published

    s = get_settings()
    problems = verify_published()
    typer.echo(f"Environment: {s.environment}")
    for p in problems:
        typer.echo(f"PROBLEM: {p}")
    if problems:
        raise typer.Exit(1)
    typer.echo("Packs OK.")


@app.command("publish-pack")
def publish_pack(path: str) -> None:
    """Record a new pack version as published (it can never be edited afterwards)."""
    from leadbeast.packs import file_hash, pack_dir, published_hashes

    root = pack_dir()
    p = (root / path).resolve()
    rel = p.relative_to(root.resolve()).as_posix()
    if rel in published_hashes(root):
        typer.echo(f"{rel} is already published. Make a new version instead.")
        raise typer.Exit(1)
    with open(root / "PUBLISHED.sha256", "a", encoding="utf-8") as f:
        f.write(f"{file_hash(p)}  {rel}\n")
    typer.echo(f"Published {rel}")


@app.command("cloud-setup")
def cloud_setup(
    replace: bool = typer.Option(False, "--replace", help="Replace data already in the cloud database"),
) -> None:
    """Prepare the cloud database for Vercel and copy the local data into it."""
    from leadbeast.cloud import SetupError, main

    try:
        main(replace=True if replace else None)
    except SetupError as exc:
        typer.echo(f"\nSTOPPED: {exc}")
        raise typer.Exit(1) from exc


@app.command("set-password")
def set_password_cmd(
    email: str,
    password: str = typer.Option(..., prompt=True, hide_input=True, confirmation_prompt=True),
) -> None:
    """Set a new password for an account (in the database LB_DATABASE_URL points at)."""

    async def go() -> None:
        from sqlalchemy import func, select

        from leadbeast.auth import hash_password
        from leadbeast.db import dispose_engine, session_scope
        from leadbeast.models import User

        if len(password) < 8:
            typer.echo("Password must be at least 8 characters.")
            raise typer.Exit(1)
        async with session_scope() as s:
            u = (await s.execute(select(User).where(func.lower(User.email) == email.lower()))).scalar_one_or_none()
            if u is None:
                typer.echo(f"No account {email}.")
                raise typer.Exit(1)
            u.password_hash = hash_password(password)
        await dispose_engine()
        typer.echo(f"Password changed for {email}.")

    run_async(go())


def main() -> None:  # pragma: no cover
    os.chdir(Path(__file__).resolve().parents[2])
    app()


if __name__ == "__main__":  # pragma: no cover
    app()
