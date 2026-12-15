"""Test setup. Database tests use a separate PostgreSQL database, ``leadbeast_test``.

The app connects as the limited role ``leadbeast_app``; the fixtures use the owner role only to
create the database, run migrations and clear tables between tests.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
OWNER_BASE = os.environ.get("LB_TEST_OWNER_URL", "postgresql://leadbeast:leadbeast@localhost:5433")
APP_BASE = os.environ.get("LB_TEST_APP_URL", "postgresql://leadbeast_app:leadbeast_app@localhost:5433")
TEST_DB = "leadbeast_test"

os.environ["LB_ENVIRONMENT"] = "test"
os.environ["LB_DATABASE_URL"] = f"{APP_BASE}/{TEST_DB}"
os.environ["LB_MIGRATION_DATABASE_URL"] = f"{OWNER_BASE}/{TEST_DB}"
os.environ["LB_INLINE_JOBS"] = "true"
os.environ["LB_SECRET_KEY"] = "test-secret-key-0123456789-0123456789"
os.environ["LB_MONTHLY_SPEND_CAP"] = "10"
os.environ.setdefault("LB_HANDOFF_DIR", str(ROOT / "var" / "test-handoffs"))
os.chdir(ROOT)

from leadbeast.evidence.facts import Fact, Facts, fold  # noqa: E402
from leadbeast.packs import load_pack  # noqa: E402


def pytest_asyncio_loop_factories(config: Any, item: Any) -> Any:
    """psycopg's async driver needs a selector event loop on Windows."""
    if sys.platform == "win32":
        return {"selector": asyncio.SelectorEventLoop}
    return None


# ---- pure helpers ---------------------------------------------------------------------------------

NOW = datetime(2026, 12, 15, tzinfo=UTC)


def facts(**signals: Any) -> Facts:
    """facts(https=True, word_count=300, gmb_listing_exists=None) -> True=observed_yes, False=not_detected."""
    rows = []
    for i, (k, v) in enumerate(signals.items()):
        if v is None:
            rows.append(Fact(k, "unknown", None, "test", NOW, 1.0, i))
        elif v is True:
            rows.append(Fact(k, "observed_yes", True, "test", NOW, 1.0, i))
        elif v is False:
            rows.append(Fact(k, "not_detected", False, "test", NOW, 1.0, i))
        else:
            rows.append(Fact(k, "observed_yes", v, "test", NOW, 1.0, i))
    return fold(rows)


@pytest.fixture(scope="session")
def b360_pack() -> dict[str, Any]:
    return load_pack("business360")


@pytest.fixture(scope="session")
def vg_pack() -> dict[str, Any]:
    return load_pack("visibility_gap")


@pytest.fixture(scope="session")
def dialer_pack() -> dict[str, Any]:
    return load_pack("dialer")


# ---- database -------------------------------------------------------------------------------------


def _owner_conn(dbname: str):  # type: ignore[no-untyped-def]
    import psycopg

    return psycopg.connect(f"{OWNER_BASE}/{dbname}", autocommit=True)


def _db_available() -> bool:
    try:
        with _owner_conn("postgres"):
            return True
    except Exception:  # noqa: BLE001
        return False


def migrate_test_db() -> None:
    from alembic import command
    from alembic.config import Config

    from leadbeast.config import reset_settings_cache

    reset_settings_cache()
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def database() -> Iterator[None]:
    if not _db_available():
        pytest.fail("PostgreSQL is not reachable. Start it with: docker compose up -d postgres")
    with _owner_conn("postgres") as c:
        c.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {TEST_DB}")
    migrate_test_db()
    yield


APP_TABLES = [
    "audit_log",
    "suggestion_log",
    "handoff",
    "email_draft",
    "do_not_contact",
    "call_activity",
    "business360",
    "contact",
    "evidence",
    "campaign_business",
    "business_source",
    "business",
    "hand_entry",
    "run_source_stats",
    "run",
    "campaign",
    "source_setting",
    "source_registry",
    '"user"',
]


@pytest.fixture
async def db(database: None) -> AsyncIterator[None]:
    """Clean tables (as owner), seed the registry, and give each test a fresh engine."""
    from leadbeast.db import dispose_engine, session_scope
    from leadbeast.sourcing import registry

    with _owner_conn(TEST_DB) as c:
        c.execute(f"TRUNCATE {', '.join(APP_TABLES)} RESTART IDENTITY CASCADE")
        c.execute("TRUNCATE procrastinate_jobs RESTART IDENTITY CASCADE")
    await dispose_engine()
    async with session_scope() as s:
        await registry.seed(s)
    yield
    from leadbeast.jobs import wait_background

    await wait_background()
    await dispose_engine()


@pytest.fixture
async def session(db: None) -> AsyncIterator[Any]:
    from leadbeast.db import session_scope

    async with session_scope() as s:
        yield s


@pytest.fixture
def owner_sql() -> Any:
    return lambda: _owner_conn(TEST_DB)
