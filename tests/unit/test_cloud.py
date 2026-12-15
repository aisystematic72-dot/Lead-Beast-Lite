"""Cloud setup helpers: Neon pooled/direct addresses and the app-role connection string."""

from __future__ import annotations

import pytest

from leadbeast.cloud import SetupError, build_urls, docker_host, normalise


def test_neon_urls():
    u = build_urls(
        "postgres://neondb_owner:s3cr3t@ep-cool-1234-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require",
        "leadbeast_app",
        "app-pw/+",
    )
    assert u.owner_direct.startswith("postgresql://neondb_owner:s3cr3t@ep-cool-1234.us-east-2.aws.neon.tech/neondb")
    assert "-pooler." in u.owner_pooled
    assert u.app_pooled == (
        "postgresql://leadbeast_app:app-pw%2F%2B@ep-cool-1234-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require"
    )
    assert u.app_direct.startswith("postgresql://leadbeast_app:app-pw%2F%2B@ep-cool-1234.us-east-2")


def test_direct_neon_url_gets_a_pooled_twin():
    u = build_urls("postgresql://o:p@ep-x-1.eu-central-1.aws.neon.tech/db?sslmode=require", "r", "pw")
    assert "ep-x-1-pooler.eu-central-1" in u.app_pooled and "ep-x-1.eu-central-1" in u.app_direct


def test_other_hosts_are_left_alone():
    u = build_urls("postgresql://o:p@db.example.com:6543/app", "r", "pw")
    assert u.app_pooled == u.app_direct == "postgresql://r:pw@db.example.com:6543/app"


def test_bad_string_is_refused():
    with pytest.raises(SetupError):
        normalise("mysql://x")


def test_local_host_is_reachable_from_a_container():
    assert docker_host("postgresql://a:b@localhost:5433/x") == "postgresql://a:b@host.docker.internal:5433/x"
    assert docker_host("postgresql://a:b@db.neon.tech/x") == "postgresql://a:b@db.neon.tech/x"


def test_serverless_never_runs_jobs_inline(monkeypatch):
    from leadbeast import jobs
    from leadbeast.config import get_settings, reset_settings_cache

    monkeypatch.setenv("VERCEL", "1")
    reset_settings_cache()
    try:
        assert get_settings().inline_jobs is True  # the test settings ask for inline jobs...
        assert jobs.inline() is False  # ...but a serverless host never runs them in the request
    finally:
        monkeypatch.delenv("VERCEL")
        reset_settings_cache()
