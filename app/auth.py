"""Passwords, staff login tokens and permission checks."""
import asyncio
import secrets
import time

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import User

TOKEN_HOURS = 8
ALGORITHM = "HS256"

hasher = PasswordHasher()
# Checked when the email is unknown, so both cases take the same time.
UNKNOWN_USER_HASH = hasher.hash(secrets.token_hex(16))


async def hash_password(password):
    # argon2 is deliberately slow: run it off the event loop so other requests keep flowing.
    return await asyncio.to_thread(hasher.hash, password)


async def password_matches(password_hash, password):
    def verify():
        try:
            return hasher.verify(password_hash, password)
        except VerificationError:
            return False
    return await asyncio.to_thread(verify)


def staff_secret(app):
    return app.state.settings.jwt_secret + ":staff"


def visitor_secret(app):
    # A different key, so a visitor token can never pass as a staff token or the other way round.
    return app.state.settings.jwt_secret + ":visitor"


def create_token(app, user_id, version):
    # "ver" goes up when the password changes or the account is deactivated, which ends older logins.
    claims = {"sub": str(user_id), "ver": version, "exp": int(time.time()) + TOKEN_HOURS * 3600}
    return jwt.encode(claims, staff_secret(app), algorithm=ALGORITHM)


async def user_from_token(app, session, token):
    """The active user a staff token belongs to, or None."""
    try:
        claims = jwt.decode(token, staff_secret(app), algorithms=[ALGORITHM])
        user_id = int(claims["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError):
        return None
    # Role and access are read from the database, never from the token, so they can't be edited by the caller.
    row = (await session.execute(
        select(User.id, User.email, User.name, User.role, User.status, User.all_inboxes)
        .where(User.id == user_id, User.active.is_(True), User.token_version == claims.get("ver")))).first()
    return dict(row._mapping) if row else None


async def current_user(request: Request, session: AsyncSession = Depends(get_session)):
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    user = await user_from_token(request.app, session, token) if scheme == "Bearer" else None
    if user is None:
        raise HTTPException(401, "Not logged in")
    return user


async def require_admin(user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Admins only")
    return user


def client_ip(request_or_socket):
    """The caller's address. Behind Nginx, uvicorn's --proxy-headers puts the real address here."""
    client = request_or_socket.client
    return client.host if client else "unknown"
