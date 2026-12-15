"""Migration helpers: each migration creates a table only after checking it does not exist."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from leadbeast.db import Base


def create_tables(names: list[str]) -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for name in names:
        if not insp.has_table(name):
            Base.metadata.tables[name].create(bind)


def exec_raw(sql: str) -> None:
    """Run SQL with no parameter parsing (the SQL may contain % signs)."""
    raw = op.get_bind().connection.dbapi_connection
    assert raw is not None
    with raw.cursor() as cur:
        cur.execute(sql)


def drop_tables(names: list[str]) -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for name in reversed(names):
        if insp.has_table(name):
            Base.metadata.tables[name].drop(bind)
