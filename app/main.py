"""The FastAPI app: one backend instance. Run two or more behind Nginx (see docker-compose.yml)."""
import logging
from contextlib import asynccontextmanager

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers, MutableHeaders
from websockets import http11

from app import auth, chat, inboxes, limits, staff, users
from app.config import settings as load_settings
from app.db import get_session, make_engine, make_sessionmaker
from app.hub import Hub
from app.models import User

MAX_BODY = 64 * 1024

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("livechat")

# Browsers send every "localhost" cookie, including ones from other projects. The WebSocket
# library refuses header lines over 8 KB (error 431), so allow as much as normal requests get.
http11.MAX_LINE_LENGTH = 16 * 1024

DASHBOARD_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                 "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
DOCS_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'")


class Protect:
    """Body size limits, security headers, and a clean 500 for unexpected errors.

    Plain ASGI rather than @app.middleware("http"): cheaper per request. Catching the error here
    matters behind a load balancer: if it escaped, uvicorn would close the keep-alive connection
    and Nginx's next request on that connection would fail with "connection reset by peer".
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        length = headers.get("content-length")
        if "chunked" in headers.get("transfer-encoding", "").lower():
            return await JSONResponse({"detail": "Content-Length required"}, 411)(scope, receive, send)
        if length and (not length.isdigit() or int(length) > MAX_BODY):
            return await JSONResponse({"detail": "Request is too large"}, 413)(scope, receive, send)
        path = scope["path"]
        started = False

        async def send_with_headers(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                h = MutableHeaders(scope=message)
                h["X-Content-Type-Options"] = "nosniff"
                h["Referrer-Policy"] = "no-referrer"
                h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                h["Cross-Origin-Opener-Policy"] = "same-origin"
                if path.startswith("/api/"):
                    h["Cache-Control"] = "no-store"
                if path in ("/docs", "/redoc"):
                    h["Content-Security-Policy"] = DOCS_CSP
                else:
                    h.setdefault("Content-Security-Policy", DASHBOARD_CSP)
                    h["X-Frame-Options"] = "DENY"
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            log.exception("unhandled error on %s %s", scope.get("method"), path)
            if started:
                raise
            await JSONResponse({"detail": "Internal error"}, 500)(scope, receive, send_with_headers)


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


def create_app(settings=None, start_background=True):
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app):
        app.state.settings = settings
        app.state.engine = make_engine(settings.database_url, settings.pool_size)
        app.state.sessionmaker = make_sessionmaker(app.state.engine)
        app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True, health_check_interval=10,
                                         socket_connect_timeout=2, socket_timeout=5, retry_on_timeout=True)
        app.state.arq = await create_pool(RedisSettings.from_dsn(settings.redis_url))
        app.state.hub = Hub(app.state.redis, app.state.sessionmaker)
        if start_background:
            app.state.hub.start()
        yield
        await app.state.hub.stop()
        await app.state.arq.aclose()
        await app.state.redis.aclose()
        await app.state.engine.dispose()

    app = FastAPI(title="Live Chat", version="2.0", lifespan=lifespan,
                  description="Staff and widget API. WebSocket events: see docs/websocket-events.md.")
    app.include_router(inboxes.router)
    app.include_router(users.router)
    app.include_router(chat.router)
    app.include_router(staff.router)
    # The widget runs on other people's websites. Access is decided by tokens and the server-side
    # origin check on every widget request, not by CORS, and no cookies are used.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type"], max_age=600)

    app.add_middleware(Protect)

    # Huge numbers and half characters are bad input, not server errors.
    @app.exception_handler(OverflowError)
    @app.exception_handler(UnicodeError)
    async def bad_value(request: Request, error: Exception):
        return JSONResponse({"detail": "Invalid value"}, 422)

    @app.post("/api/login", tags=["auth"])
    async def login(body: LoginIn, request: Request, session: AsyncSession = Depends(get_session)):
        redis, ip = request.app.state.redis, auth.client_ip(request)
        await limits.check(redis, f"login:{ip}", settings.rate_login_per_min, 60)
        email = body.email.strip().lower()
        if await limits.login_locked(redis, email, ip):
            raise HTTPException(429, "Too many wrong passwords. Try again in 15 minutes.")
        user = (await session.execute(select(User.id, User.password_hash, User.token_version)
                                      .where(User.email == email, User.active.is_(True)))).first()
        stored = user.password_hash if user else auth.UNKNOWN_USER_HASH
        if not await auth.password_matches(stored, body.password) or user is None:
            await limits.login_failed(redis, email, ip)
            raise HTTPException(401, "Wrong email or password")
        await limits.login_succeeded(redis, email, ip)
        return {"token": auth.create_token(request.app, user.id, user.token_version)}

    @app.get("/api/me", tags=["auth"])
    async def me(user=Depends(auth.current_user)):
        return user

    @app.get("/api/settings", tags=["auth"])
    async def public_settings(user=Depends(auth.current_user)):
        return {"demo_url": settings.demo_url}

    @app.get("/health", include_in_schema=False)
    async def health(request: Request):
        async with request.app.state.sessionmaker() as session:
            await session.execute(text("SELECT 1"))
        redis_ok = True
        try:
            await request.app.state.redis.ping()
        except Exception:
            redis_ok = False  # degraded, not down: the app keeps serving without Redis
        return {"ok": True, "redis": redis_ok, "instance": settings.instance}

    return app

