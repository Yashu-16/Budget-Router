"""App factory. Run with: uvicorn app.main:create_app --factory"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.staticfiles import StaticFiles

from app.api import admin, openai_compat
from app.api.errors import ApiError
from app.auth import RateLimiter
from app.budget import BudgetGuard
from app.cache import ResponseCache
from app.db.session import make_engine, make_session_factory, upgrade_to_head
from app.events import EventBus
from app.ledger import Ledger
from app.pricing import Pricing
from app.router_engine import RouterEngine
from app.settings import REPO_ROOT, SERVER_DIR, Settings, get_settings
from app.upstream import UpstreamClient

log = logging.getLogger("budget_router")


@dataclass
class Services:
    settings: Settings
    pricing: Pricing
    db_engine: Engine
    session_factory: sessionmaker[Session]
    ledger: Ledger
    events: EventBus
    budget: BudgetGuard
    upstream: UpstreamClient
    cache: ResponseCache
    engine: RouterEngine
    limiter: RateLimiter


def build_services(settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> Services:
    pricing = Pricing.load(settings.pricing_file)
    pricing.require(settings.configured_models)  # refuse to start without a real price for every model
    db_engine = make_engine(settings.db_url)
    sf = make_session_factory(db_engine)
    ledger = Ledger(sf)
    events = EventBus()
    budget = BudgetGuard(ledger, pricing, settings, events)
    upstream = UpstreamClient(
        settings.meta_base_url, settings.meta_api_key.get_secret_value(),
        timeout=settings.upstream_timeout_seconds, max_retries=settings.upstream_max_retries, transport=transport,
    )
    cache = ResponseCache(sf, settings.cache_ttl_seconds)
    engine = RouterEngine(settings=settings, pricing=pricing, upstream=upstream, budget=budget,
                          ledger=ledger, cache=cache, events=events)
    return Services(settings, pricing, db_engine, sf, ledger, events, budget, upstream, cache, engine,
                    RateLimiter(settings.rate_limit_per_minute))


def create_app(settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if settings.demo_mode:
        from app.demo import SimulatedUpstream

        transport = transport or SimulatedUpstream()
        log.warning("DEMO MODE: simulated upstream, no real API calls; database %s", settings.db_url)
    elif not settings.meta_api_key.get_secret_value():
        if settings.app_env == "production":
            raise RuntimeError("META_API_KEY is not set")
        log.warning("META_API_KEY is not set; upstream calls will fail")
    if not settings.router_keys:
        log.warning("ROUTER_API_KEYS is empty; /v1 endpoints will reject every request")

    if settings.auto_migrate:
        upgrade_to_head(settings.db_url)
    svc = build_services(settings, transport)
    svc.budget.init_warning_state()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        log.info("budget router up: ember=%s escalation=%s strategy=%s limit=$%.2f (%s)",
                 settings.ember_model, settings.escalation_target, settings.escalation_strategy,
                 settings.spend_limit_usd, settings.app_env)
        yield
        await svc.upstream.aclose()
        svc.db_engine.dispose()

    app = FastAPI(title="Budget Router", lifespan=lifespan, docs_url="/api-docs", redoc_url=None)
    app.state.services = svc

    if settings.dashboard_origin:
        app.add_middleware(CORSMiddleware, allow_origins=[settings.dashboard_origin],
                           allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> Response:
        return exc.response()

    app.include_router(openai_compat.router)
    app.include_router(admin.router)
    app.include_router(admin.protected)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        try:
            svc.ledger.ping()
            budget = svc.budget.status().as_dict()
        except Exception:  # noqa: BLE001
            return JSONResponse({"status": "error", "db": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok", "db": "ok", "budget": budget})

    # Built dashboard: server/app/static in the Docker image, web/dist when running from a checkout.
    static_dir = next((p for p in (SERVER_DIR / "app" / "static", REPO_ROOT / "web" / "dist")
                       if (p / "index.html").exists()), None)
    if static_dir is not None:
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="dashboard")
    else:
        log.info("dashboard not built (run `npm run build` in web/); serving API only")

    return app
