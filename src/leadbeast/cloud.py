"""Set up the cloud database for the Vercel deployment and copy the local data into it.

Run on the office PC with ``deploy\\setup-cloud.ps1`` (or ``leadbeast cloud-setup``). It:

1. asks for the cloud database's owner connection string (from Neon or Vercel Storage),
2. runs the migrations there (tables, the limited app role, append-only guards),
3. copies every LeadBeast table from the local database, so the live site shows the same results,
4. sets new passwords for the Owner and Caller accounts (the sample passwords are in the README),
5. writes ``.env.cloud`` (for the worker on this PC) and ``deploy/vercel-env.txt`` (to paste into Vercel).

Secrets are typed into hidden prompts and written only to those two git-ignored files.
"""

from __future__ import annotations

import getpass
import os
import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from leadbeast.config import PROJECT_ROOT

ENV_CLOUD = PROJECT_ROOT / ".env.cloud"
VERCEL_ENV = PROJECT_ROOT / "deploy" / "vercel-env.txt"
LOCAL_CONTAINER = "lb-postgres"
LOCAL_DB = ("leadbeast", "leadbeast")  # owner user, database inside the local container

# Copied in this order (parents before children).
TABLES = [
    "user",
    "source_registry",
    "source_setting",
    "campaign",
    "run",
    "run_source_stats",
    "business",
    "business_source",
    "campaign_business",
    "evidence",
    "contact",
    "business360",
    "call_activity",
    "do_not_contact",
    "email_draft",
    "handoff",
    "suggestion_log",
    "hand_entry",
    "audit_log",
]


class SetupError(RuntimeError):
    pass


def _first(row: tuple[Any, ...] | None) -> Any:
    if row is None:
        raise SetupError("The database returned no row.")
    return row[0]


@dataclass
class CloudUrls:
    owner_pooled: str
    owner_direct: str
    app_pooled: str
    app_direct: str


def normalise(url: str) -> str:
    url = url.strip().strip('"').strip("'")
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if not url.startswith("postgresql://"):
        raise SetupError("That does not look like a PostgreSQL connection string (postgresql://...).")
    return url


def with_user(url: str, user: str, password: str) -> str:
    p = urlsplit(url)
    host = p.hostname or ""
    netloc = f"{quote(user, safe='')}:{quote(password, safe='')}@{host}" + (f":{p.port}" if p.port else "")
    return urlunsplit((p.scheme, netloc, p.path, p.query, p.fragment))


def direct(url: str) -> str:
    """Neon: the host without '-pooler' is the direct (non-pooled) endpoint, needed for migrations and LISTEN."""
    p = urlsplit(url)
    if p.hostname and "-pooler." in p.hostname:
        return url.replace("-pooler.", ".", 1)
    return url


def pooled(url: str) -> str:
    p = urlsplit(url)
    host = p.hostname or ""
    if host.endswith(".neon.tech") and "-pooler." not in host:
        first, rest = host.split(".", 1)
        return url.replace(host, f"{first}-pooler.{rest}", 1)
    return url


def build_urls(owner_url: str, role: str, app_password: str) -> CloudUrls:
    owner_url = normalise(owner_url)
    return CloudUrls(
        owner_pooled=pooled(owner_url),
        owner_direct=direct(owner_url),
        app_pooled=with_user(pooled(owner_url), role, app_password),
        app_direct=with_user(direct(owner_url), role, app_password),
    )


def read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def docker_host(url: str) -> str:
    """A container cannot reach this PC's 'localhost'; Docker Desktop names it host.docker.internal."""
    p = urlsplit(url)
    if p.hostname in ("localhost", "127.0.0.1"):
        return url.replace(f"@{p.hostname}", "@host.docker.internal", 1)
    return url


def run_migrations(owner_direct: str, role: str, app_password: str) -> None:
    from alembic import command
    from alembic.config import Config

    from leadbeast.config import reset_settings_cache

    os.environ.update(
        {
            "LB_MIGRATION_DATABASE_URL": owner_direct,
            "LB_DATABASE_URL": owner_direct,
            "LB_APP_DB_PASSWORD": app_password,
            "LB_APP_DB_ROLE": role,
        }
    )
    reset_settings_cache()
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    command.upgrade(cfg, "head")
    # Migrations create the role only once; make sure it has the password this setup saves.
    import psycopg
    from psycopg import sql

    with psycopg.connect(owner_direct, autocommit=True) as c:
        c.execute(
            sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(app_password))
        )


def cloud_has_data(owner_direct: str) -> int:
    import psycopg

    with psycopg.connect(owner_direct) as c:
        return int(
            _first(c.execute('SELECT (SELECT count(*) FROM business) + (SELECT count(*) FROM "user")').fetchone())
        )


def clear_cloud(owner_direct: str) -> None:
    import psycopg

    names = ", ".join(f'"{t}"' for t in TABLES)
    with psycopg.connect(owner_direct, autocommit=True) as c:
        c.execute(f"TRUNCATE {names} RESTART IDENTITY CASCADE")  # noqa: S608 - fixed table names


def copy_data(owner_direct: str) -> None:
    """pg_dump the local tables (inside the local container) straight into the cloud database."""
    user, db = LOCAL_DB
    dump = [
        "docker",
        "exec",
        LOCAL_CONTAINER,
        "pg_dump",
        "-U",
        user,
        "-d",
        db,
        "--data-only",
        "--no-owner",
        "--no-privileges",
    ]
    for t in TABLES:
        dump += ["-t", f'public."{t}"']
    load = [
        "docker",
        "run",
        "--rm",
        "-i",
        "postgres:16",
        "psql",
        docker_host(owner_direct),
        "-v",
        "ON_ERROR_STOP=1",
        "-q",
    ]
    p1 = subprocess.Popen(dump, stdout=subprocess.PIPE)  # noqa: S603
    p2 = subprocess.run(load, stdin=p1.stdout, capture_output=True, text=True)  # noqa: S603
    p1.wait()
    if p1.returncode != 0 or p2.returncode != 0:
        msg = (p2.stderr or "").replace(owner_direct, "<cloud url>")[-1500:]
        raise SetupError(f"Copying the data failed. {msg}")
    import psycopg

    with psycopg.connect(owner_direct, autocommit=True) as c:
        for t in TABLES:
            has_serial = c.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s "
                "AND column_name = 'id' AND column_default LIKE 'nextval%%'",
                (t,),
            ).fetchone()
            seq = (
                _first(c.execute("SELECT pg_get_serial_sequence(%s, 'id')", (f'"{t}"',)).fetchone())
                if has_serial
                else None
            )
            if not seq:
                continue  # id is not a number sequence (for example source_registry)
            c.execute(
                f'SELECT setval(%s, coalesce((SELECT max(id) FROM "{t}"), 1), '  # noqa: S608 - fixed names
                f'(SELECT max(id) FROM "{t}") IS NOT NULL)',
                (seq,),
            )


def set_password(owner_direct: str, email: str, password: str) -> bool:
    import psycopg

    from leadbeast.auth import hash_password

    with psycopg.connect(owner_direct, autocommit=True) as c:
        cur = c.execute(
            'UPDATE "user" SET password_hash = %s WHERE lower(email) = lower(%s)', (hash_password(password), email)
        )
        return cur.rowcount == 1


def counts(app_url: str) -> dict[str, int]:
    import psycopg

    with psycopg.connect(app_url, prepare_threshold=None) as c:
        return {
            t: int(_first(c.execute(f'SELECT count(*) FROM "{t}"').fetchone()))  # noqa: S608
            for t in ("business", "evidence", "business360", "user", "campaign")
        }


def ask_secret(prompt: str, env: str) -> str:
    v = os.environ.get(env)
    if v:
        return v
    return getpass.getpass(prompt)


def ask_new_password(label: str, env: str) -> str:
    v = os.environ.get(env)
    if v:
        return v
    while True:
        a = getpass.getpass(f"New password for the {label} account (8+ characters, typing is hidden): ")
        if len(a) < 8:
            print("  Too short.")
            continue
        if getpass.getpass("  Type it again: ") != a:
            print("  The two did not match.")
            continue
        return a


def write_files(urls: CloudUrls, role: str, app_password: str, secret_key: str, spend_cap: str) -> None:
    ENV_CLOUD.write_text(
        "# Cloud settings for the worker on this PC. Secret: never commit or share this file.\n"
        "LB_ENVIRONMENT=prod\n"
        f"LB_DATABASE_URL={urls.app_direct}\n"
        f"LB_MIGRATION_DATABASE_URL={urls.owner_direct}\n"
        f"LB_APP_DB_ROLE={role}\n"
        f"LB_APP_DB_PASSWORD={app_password}\n"
        f"LB_SECRET_KEY={secret_key}\n"
        f"LB_MONTHLY_SPEND_CAP={spend_cap}\n"
        "LB_INLINE_JOBS=false\n",
        encoding="utf-8",
    )
    VERCEL_ENV.parent.mkdir(parents=True, exist_ok=True)
    VERCEL_ENV.write_text(
        "# Paste these into Vercel: Project > Settings > Environment Variables (or the box on the New Project page).\n"
        "# Secret: never commit or share this file.\n"
        "LB_ENVIRONMENT=prod\n"
        f"LB_DATABASE_URL={urls.app_pooled}\n"
        f"LB_APP_DB_ROLE={role}\n"
        f"LB_APP_DB_PASSWORD={app_password}\n"
        f"LB_SECRET_KEY={secret_key}\n"
        f"LB_MONTHLY_SPEND_CAP={spend_cap}\n",
        encoding="utf-8",
    )


def main(replace: bool | None = None) -> None:
    print("LeadBeast Lite: cloud database setup\n")
    owner_url = normalise(
        ask_secret(
            "Paste the cloud database connection string (from Neon or Vercel Storage; typing is hidden): ",
            "LB_CLOUD_URL",
        )
    )
    previous = read_env_file(ENV_CLOUD)
    role = os.environ.get("LB_CLOUD_APP_ROLE") or previous.get("LB_APP_DB_ROLE") or "leadbeast_app"
    app_password = previous.get("LB_APP_DB_PASSWORD") or secrets.token_urlsafe(24)
    secret_key = previous.get("LB_SECRET_KEY") or secrets.token_urlsafe(48)
    urls = build_urls(owner_url, role, app_password)

    import psycopg

    try:
        with psycopg.connect(urls.owner_direct, connect_timeout=15) as c:
            c.execute("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        raise SetupError(f"Could not connect to the cloud database: {type(exc).__name__}. Check the string.") from exc
    print("1/5 Connected.")

    run_migrations(urls.owner_direct, role, app_password)
    print("2/5 Tables, the limited app role and the safety guards are in place.")

    existing = cloud_has_data(urls.owner_direct)
    if existing:
        if replace is None:
            ans = input(
                f"The cloud database already has data ({existing} rows). Replace it with the local data? [y/N] "
            )
            replace = ans.strip().lower().startswith("y")
        if not replace:
            raise SetupError("Stopped. Nothing was copied.")
        clear_cloud(urls.owner_direct)
    copy_data(urls.owner_direct)
    print("3/5 Local data copied (campaigns, businesses, evidence, Business 360, calls, drafts, do-not-contact).")

    owner_pw = ask_new_password("Owner (owner@leadbeast.local)", "LB_CLOUD_OWNER_PASSWORD")
    caller_pw = ask_new_password("Caller (caller@leadbeast.local)", "LB_CLOUD_CALLER_PASSWORD")
    set_password(urls.owner_direct, "owner@leadbeast.local", owner_pw)
    set_password(urls.owner_direct, "caller@leadbeast.local", caller_pw)
    print("4/5 New passwords set for the live site.")

    write_files(urls, role, app_password, secret_key, os.environ.get("LB_MONTHLY_SPEND_CAP", "25"))
    got = counts(urls.app_pooled)
    print(f"5/5 Checked as the app role: {got}")
    print(f"\nDone. Paste the lines in {VERCEL_ENV} into Vercel's Environment Variables, then click Deploy.")
