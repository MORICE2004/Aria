"""ARIA API entry point.

Run locally with:  uvicorn src.main:app --reload --port 8000
Interactive API docs are auto-generated at http://localhost:8000/docs
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from fastapi import Depends

from src.core.config import get_settings
from src.core.logging import configure_logging
from src.core.security import require_auth
from src.db import init_db
from src.routers import (
    actions,
    auth,
    briefing,
    browser,
    chat,
    communication,
    computer,
    connect,
    costs,
    documents,
    events,
    health,
    jobs,
    learning,
    mcp,
    memory,
    notifications,
    proactive,
    research,
    style,
    system,
    tasks,
    telegram,
    trading,
    voice,
    webhooks,
    whatsapp,
    instagram,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup/shutdown hooks.

    Before serving requests: ensure DB tables exist, then start the WhatsApp
    queue drain. Starting the worker here is what makes restart recovery
    automatic — messages left `pending` or abandoned mid-`processing` by the
    previous process are picked up as soon as ARIA is back, with no manual step.
    """
    await init_db()

    settings = get_settings()
    started: list = []

    if settings.whatsapp_worker_enabled:
        from src.db import SessionMaker
        from src.llm import get_router
        from src.whatsapp.worker import start_worker, stop_worker

        start_worker(
            SessionMaker,
            get_router(),
            poll_seconds=settings.whatsapp_worker_poll_seconds,
        )
        started.append(stop_worker)

    if settings.proactive_enabled:
        from src.proactive.scheduler import start_scheduler, stop_scheduler

        start_scheduler(interval_seconds=settings.proactive_interval_seconds)
        started.append(stop_scheduler)

    if settings.email_auto_ingest_enabled:
        from src.integrations.email_worker import start_email_worker, stop_email_worker

        start_email_worker(poll_seconds=settings.email_poll_interval_seconds)
        started.append(stop_email_worker)

    if settings.trading_poller_enabled:
        # Reads the three bots' status files. It may start a dead bot, but only
        # one with an enabled recovery command in the local registry.
        from src.db import SessionMaker
        from src.trading.store import start_poller, stop_poller

        start_poller(SessionMaker, interval=settings.trading_poll_seconds)
        started.append(stop_poller)

    from src.phone.gateway import start_phone_line, stop_phone_line

    if await start_phone_line():
        started.append(stop_phone_line)

    from src.core.events import AriaEventType, emit_event

    emit_event(
        AriaEventType.SYSTEM_ONLINE,
        source="SYSTEM",
        summary="ARIA Core online and operational",
        status="success",
    )

    try:
        yield
    finally:
        emit_event(
            AriaEventType.SYSTEM_OFFLINE,
            source="SYSTEM",
            summary="ARIA Core shutting down",
            status="warning",
        )
        for stop in started:
            await stop()

configure_logging()
logger = logging.getLogger(__name__)


async def rate_limit_middleware(request, call_next):
    """Bound how fast any one caller can hit the API.

    Deliberately generous and deliberately not applied to /auth/login, which
    has its own much tighter limit plus lockout — a shared budget would let
    someone exhaust the dashboard's polling allowance to mask a password
    attack, or exhaust it by accident and lock MORICE out of his own UI.
    """
    from fastapi.responses import JSONResponse

    from src.core.ratelimit import api_limiter, client_key, ingest_limiter

    path = request.url.path
    if (
        path.startswith("/auth/login")
        or path in ("/health", "/docs", "/openapi.json")
        or path.startswith("/events")
        # A heartbeat every second, and what delivers an emergency stop.
        or path == "/computer/device/beat"
        or path.startswith("/telegram/webhook")
        or path.startswith("/instagram/webhook")
    ):
        return await call_next(request)

    # Ingest gets its own budget: after an outage the bridge delivers a whole
    # spooled backlog at once, and that burst must not be mistaken for abuse.
    limiter = ingest_limiter if (path.startswith("/whatsapp/ingest") or path.startswith("/telegram/webhook") or path.startswith("/instagram/webhook")) else api_limiter
    allowed, retry_after = limiter.check(client_key(request))
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={"detail": "Rate limit exceeded"},
            headers={"Retry-After": str(int(retry_after) or 1)},
        )
    return await call_next(request)


def create_app() -> FastAPI:
    """Application factory.

    Building the app inside a function (instead of at import time) keeps tests
    clean — each test can create a fresh app — and gives one obvious place
    where middleware and routers are wired together.
    """
    settings = get_settings()

    # Fails the boot rather than starting with security that only looks real.
    # Warnings are logged loudly; an actively misleading configuration raises.
    from src.core.security import check_startup_security

    for warning in check_startup_security():
        logger.warning("SECURITY: %s", warning)

    app = FastAPI(
        title="ARIA API",
        description="Personal AI assistant backend — agents, memory, action gateway.",
        version="0.2.0",
        lifespan=lifespan,
    )

    app.middleware("http")(rate_limit_middleware)

    # CORS: the browser blocks cross-origin requests unless the API allows
    # them. Allowed: the dashboard on localhost, on private-network (LAN)
    # addresses so the phone works over home Wi-Fi, and over Tailscale so it
    # works away from home. Never "*", and public origins stay blocked.
    #
    # Tailscale needs explicit mention because its addresses are NOT private
    # ranges: it uses 100.64.0.0/10, the carrier-grade NAT block. Without this
    # the dashboard loads over the tunnel and every API call fails CORS —
    # which looks like ARIA being broken rather than a policy decision.
    if settings.sentry_dsn:
        try:
            import sentry_sdk
            sentry_sdk.init(
                dsn=settings.sentry_dsn,
                environment=settings.app_env,
                traces_sample_rate=0.1,
            )
            logger.info("Sentry monitoring initialized for %s", settings.app_env)
        except ImportError:
            logger.warning("sentry_dsn configured but sentry_sdk is not installed")

    # CORS: Allow dashboard on localhost, private LAN, Tailscale, Vercel deployments,
    # and any domains explicitly configured in settings.cors_origins.
    allowed_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
    if settings.cors_origins:
        allowed_origins.extend([o.strip() for o in settings.cors_origins.split(",") if o.strip()])

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_origin_regex=(
            r"^https?://("
            r"localhost"
            r"|127\.0\.0\.1"
            r"|192\.168\.\d{1,3}\.\d{1,3}"                      # home Wi-Fi
            r"|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"                  # private
            r"|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"      # private
            r"|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"  # Tailscale
            r"|[a-z0-9-]+\.[a-z0-9-]+\.ts\.net"                # Tailscale MagicDNS
            r"|[a-zA-Z0-9_-]+\.vercel\.app"                    # Vercel preview & production deployments
            r")(:[0-9]+)?$"
        ),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Public: health (monitoring) and auth (you must be able to log in).
    app.include_router(health.router)
    app.include_router(auth.router)
    # Public: exposes only a private-LAN address, so the phone can find ARIA
    # before the user has logged in.
    app.include_router(connect.router)
    # Its own credential: a paired device's token, checked on every route.
    app.include_router(computer.device_router)
    # Protected: everything with personal data requires a valid token
    # (require_auth is a no-op while ARIA_PASSWORD is unset — dev mode).
    protected = [Depends(require_auth)]
    # The event stream carries contact names, message previews and decision
    # timelines, and will carry trading state. It was mounted public, so anyone
    # who could reach port 8000 could read it. The dashboard now reads it with
    # an authenticated fetch stream, because EventSource cannot send a header.
    app.include_router(events.router, dependencies=protected)
    app.include_router(computer.router, dependencies=protected)
    app.include_router(chat.router, dependencies=protected)
    app.include_router(memory.router, dependencies=protected)
    app.include_router(voice.router, dependencies=protected)
    app.include_router(actions.router, dependencies=protected)
    app.include_router(communication.router, dependencies=protected)
    app.include_router(jobs.router, dependencies=protected)
    app.include_router(tasks.router, dependencies=protected)
    app.include_router(learning.router, dependencies=protected)
    app.include_router(notifications.router, dependencies=protected)
    app.include_router(whatsapp.router, dependencies=protected)
    app.include_router(style.router, dependencies=protected)
    app.include_router(costs.router, dependencies=protected)
    app.include_router(proactive.router, dependencies=protected)
    app.include_router(briefing.router, dependencies=protected)
    app.include_router(documents.router, dependencies=protected)
    app.include_router(research.router, dependencies=protected)
    app.include_router(mcp.router, dependencies=protected)
    app.include_router(browser.router, dependencies=protected)
    app.include_router(trading.router, dependencies=protected)
    app.include_router(system.router, dependencies=protected)
    app.include_router(webhooks.router)
    app.include_router(telegram.router)
    app.include_router(instagram.router)
    # Secret-authenticated, called by the local OpenClaw gateway — not JWT.
    app.include_router(whatsapp.ingest_router)

    logger.info("ARIA API started (env=%s)", settings.app_env)
    return app


app = create_app()
