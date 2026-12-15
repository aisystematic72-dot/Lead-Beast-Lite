"""Store the hand-off CSV in the database (servers without a lasting disk, such as Vercel).

Revision ID: 0005
Revises: 0004
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("handoff")}
    if "content" not in cols:
        op.add_column("handoff", sa.Column("content", sa.Text(), nullable=True))


def downgrade() -> None:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("handoff")}
    if "content" in cols:
        op.drop_column("handoff", "content")
