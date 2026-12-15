"""Safety: do_not_contact table, append-only guards, and the limited app database role.

The app connects as ``leadbeast_app``. That role has no UPDATE, DELETE or TRUNCATE on ``evidence``
or ``do_not_contact``. Triggers also refuse UPDATE and DELETE on both tables for every role.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from alembic import op  # noqa: E402
from lb_migration_helpers import create_tables, drop_tables, exec_raw  # noqa: E402

from leadbeast import models  # noqa: E402, F401
from leadbeast.config import get_settings  # noqa: E402

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

APP_ROLE = get_settings().app_db_role  # default leadbeast_app; letters, digits and _ only
GUARDED = ("evidence", "do_not_contact")


def _literal(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def upgrade() -> None:
    create_tables(["do_not_contact"])
    bind = op.get_bind()
    exec_raw(
        """
        CREATE OR REPLACE FUNCTION lb_refuse_change() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION '% is append only: % refused', TG_TABLE_NAME, TG_OP USING ERRCODE = 'insufficient_privilege';
        END; $$ LANGUAGE plpgsql;
        """
    )
    for t in GUARDED:
        bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}")
        bind.exec_driver_sql(
            f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
            "FOR EACH ROW EXECUTE FUNCTION lb_refuse_change()"
        )
    pw = _literal(get_settings().app_db_password)
    exec_raw(
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN "
        f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD {pw}; ELSE ALTER ROLE {APP_ROLE} LOGIN PASSWORD {pw}; END IF; END $$;"
    )
    db = bind.exec_driver_sql("SELECT current_database()").scalar()
    bind.exec_driver_sql(f'GRANT CONNECT ON DATABASE "{db}" TO {APP_ROLE}')
    bind.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    grant_app_role(bind)


def grant_app_role(bind) -> None:  # type: ignore[no-untyped-def]
    """Re-run after every migration that adds tables (0004 calls it too)."""
    bind.exec_driver_sql(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}")
    bind.exec_driver_sql(f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    bind.exec_driver_sql(f"GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {APP_ROLE}")
    for t in GUARDED:
        bind.exec_driver_sql(f"REVOKE UPDATE, DELETE, TRUNCATE ON {t} FROM {APP_ROLE}")
    bind.exec_driver_sql(f"REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}")


def downgrade() -> None:
    bind = op.get_bind()
    for t in GUARDED:
        bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}")
    drop_tables(["do_not_contact"])
    bind.exec_driver_sql("DROP FUNCTION IF EXISTS lb_refuse_change()")
    bind.exec_driver_sql(
        f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN "
        f"EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}'; "
        f"EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {APP_ROLE}'; "
        f"EXECUTE 'REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM {APP_ROLE}'; "
        f"EXECUTE 'REVOKE ALL ON SCHEMA public FROM {APP_ROLE}'; "
        f"EXECUTE 'REVOKE ALL ON DATABASE ' || quote_ident(current_database()) || ' FROM {APP_ROLE}'; "
        "END IF; END $$;"
    )
