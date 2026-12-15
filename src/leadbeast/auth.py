"""Users, password hashing (argon2), sessions, roles and CSRF."""

from __future__ import annotations

import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.audit import record
from leadbeast.models import User

_ph = PasswordHasher()
ROLES = ("owner", "caller")
CSRF_HEADER = "x-csrf-token"
CSRF_FIELD = "csrf_token"


class AuthError(HTTPException):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(status_code=status, detail={"error": code, "message": message})


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, InvalidHashError):
        return False


async def create_user(session: AsyncSession, *, email: str, name: str, role: str, password: str) -> User:
    if role not in ROLES:
        raise ValueError("Role must be owner or caller")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    u = User(email=email.strip().lower(), name=name.strip(), role=role, password_hash=hash_password(password))
    session.add(u)
    await session.flush()
    await record(session, "system", "user.create", f"user:{u.id}", None, {"email": u.email, "role": role})
    return u


async def authenticate(session: AsyncSession, email: str, password: str) -> User | None:
    res = await session.execute(select(User).where(func.lower(User.email) == email.strip().lower()))
    u = res.scalar_one_or_none()
    if u is None or not u.active:
        hash_password("timing-equaliser")  # same work whether or not the user exists
        return None
    return u if verify_password(password, u.password_hash) else None


def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        request.session["csrf"] = tok
    return str(tok)


async def check_csrf(request: Request) -> None:
    """Every state-changing request carries the session's CSRF token (header or form field)."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    expected = request.session.get("csrf")
    sent = request.headers.get(CSRF_HEADER)
    if not sent:
        ctype = request.headers.get("content-type", "")
        if "form" in ctype:
            form = await request.form()
            v = form.get(CSRF_FIELD)
            sent = v if isinstance(v, str) else None
    if not expected or not sent or not hmac.compare_digest(str(expected), str(sent)):
        raise AuthError(403, "csrf", "The form expired. Reload the page and try again.")


async def current_user_or_none(request: Request, session: AsyncSession) -> User | None:
    uid = request.session.get("uid")
    if not uid:
        return None
    u = await session.get(User, int(uid))
    if u is None or not u.active:
        request.session.clear()
        return None
    return u


def require_role(*roles: str):  # type: ignore[no-untyped-def]
    from leadbeast.web.deps import db_session

    async def dep(request: Request, session: AsyncSession = Depends(db_session)) -> User:
        u = await current_user_or_none(request, session)
        if u is None:
            raise AuthError(401, "login_required", "Please log in.")
        if roles and u.role not in roles:
            raise AuthError(403, "forbidden", "Your role cannot do this.")
        return u

    return dep


any_user = require_role()
owner_only = require_role("owner")
