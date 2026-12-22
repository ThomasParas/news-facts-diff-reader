from __future__ import annotations

import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import update

from app.config import BACKEND_DIR, Settings, get_settings
from app.db import Database
from app.llm.base import ProviderConfigError
from app.llm.providers import make_provider
from app.models import EvalRun
from app.routers import digest, evals, feeds
from app.routers.deps import SessionDep, SettingsDep
from app.services import sample_loaded

FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"


class Status(BaseModel):
    provider: str
    model: str | None
    paid: bool
    scripted: bool
    problem: str | None
    paid_runs_allowed: bool
    max_cost_per_run_usd: float
    sample_loaded: bool


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.db = Database(settings.database_url)
        app.state.db.create_all()
        with app.state.db.session() as session:
            session.execute(update(EvalRun).where(EvalRun.status.in_(["queued", "running"]))
                            .values(status="failed", error="The server stopped before this run finished."))
            session.commit()
        yield
        app.state.db.engine.dispose()

    app = FastAPI(title="News Framing & Fact-Diff Reader", lifespan=lifespan)
    app.state.settings = settings
    app.state.ingest_lock = threading.Lock()

    @app.middleware("http")
    async def same_site_only(request: Request, call_next):
        # There is no login, so another website open in the browser must not be able to start actions here.
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin:
            own = f"{request.url.scheme}://{request.headers.get('host')}"
            if origin != own and origin not in settings.frontend_origins:
                return JSONResponse({"detail": "Requests from other websites are not allowed."}, 403)
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    for module in (feeds, digest, evals):
        app.include_router(module.router)

    @app.get("/api/status")
    def status(session: SessionDep, settings: SettingsDep) -> Status:
        provider, problem = None, None
        try:
            provider = make_provider(settings)
        except ProviderConfigError as err:
            problem = str(err)
        return Status(
            provider=settings.llm_provider, model=provider.model if provider else settings.llm_model,
            paid=provider.paid if provider else True, scripted=bool(provider and provider.scripted), problem=problem,
            paid_runs_allowed=settings.allow_paid_api_runs, max_cost_per_run_usd=settings.max_cost_per_run_usd,
            sample_loaded=sample_loaded(session),
        )

    if FRONTEND_DIST.is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
    return app


app = create_app()
