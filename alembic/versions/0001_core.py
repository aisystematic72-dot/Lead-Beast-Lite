"""Core tables: users, campaigns, runs, sources, businesses, evidence, Business 360, calls, audit.

Revision ID: 0001
Revises:
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from lb_migration_helpers import create_tables, drop_tables  # noqa: E402

from leadbeast import models  # noqa: E402, F401

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = [
    "user",
    "campaign",
    "run",
    "run_source_stats",
    "source_registry",
    "source_setting",
    "business",
    "business_source",
    "campaign_business",
    "evidence",
    "contact",
    "business360",
    "call_activity",
    "hand_entry",
    "audit_log",
]


def upgrade() -> None:
    create_tables(TABLES)


def downgrade() -> None:
    drop_tables(TABLES)
