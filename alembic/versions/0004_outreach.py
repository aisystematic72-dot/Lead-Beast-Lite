"""Outreach hand-off: email drafts, hand-off files, suggestion log.

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

import importlib.util
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from alembic import op  # noqa: E402
from lb_migration_helpers import create_tables, drop_tables  # noqa: E402

from leadbeast import models  # noqa: E402, F401

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TABLES = ["email_draft", "handoff", "suggestion_log"]


def _safety():  # type: ignore[no-untyped-def]
    path = os.path.join(os.path.dirname(__file__), "0003_safety.py")
    spec = importlib.util.spec_from_file_location("lb_0003_safety", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def upgrade() -> None:
    create_tables(TABLES)
    _safety().grant_app_role(op.get_bind())


def downgrade() -> None:
    drop_tables(TABLES)
