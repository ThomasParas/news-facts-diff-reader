from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.analysis.prompts import PROMPTS
from app.db import Database
from app.evals.fixtures_loader import load_fixtures
from app.evals.report import INVARIANCE_THRESHOLD, CaseReport, EvalConfig, EvalReport, comparison_markdown
from app.evals.runner import run_suite
from app.llm.base import CostGuard, LLMProvider, ProviderConfigError
from app.llm.providers import make_provider
from app.models import EvalCaseResult, EvalRun

from .deps import SessionDep, SettingsDep

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/evals", tags=["evals"])

PromptVersion = Literal["v1_basic", "v2_evidence_locked"]


class RunIn(BaseModel):
    prompt_versions: list[PromptVersion] = Field(min_length=1)
    provider: str = "mock"
    model: str | None = None
    outlet_mode: Literal["mask", "swap"] = "mask"
    judge: bool = False
    repeat_baseline: bool = False
    limit: int | None = Field(None, ge=1)
    max_cost_usd: float | None = Field(None, gt=0)


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    prompt_version: str
    provider: str
    model: str
    scripted: bool
    config: dict[str, Any]
    max_cost_usd: float | None
    cases_planned: int
    cases_done: int = 0
    summary: dict[str, Any] | None = None
    error: str | None
    created_at: datetime


class RunDetail(RunOut):
    invariance_threshold: float = INVARIANCE_THRESHOLD
    cases: list[CaseReport]


class PromptOut(BaseModel):
    version: str
    description: str
    blind_outlets: bool


def _run_out(run: EvalRun) -> dict[str, Any]:
    return RunOut.model_validate(run).model_dump() | {
        "cases_done": len(run.results), "summary": run.report["summary"] if run.report else None}


def _get(session, run_id: int) -> EvalRun:
    run = session.get(EvalRun, run_id)
    if run is None:
        raise HTTPException(404, "There is no such eval run.")
    return run


@router.get("/prompts")
def prompts() -> list[PromptOut]:
    return [PromptOut(version=p.version, description=p.description, blind_outlets=p.blind_outlets) for p in PROMPTS.values()]


@router.get("/runs")
def list_runs(session: SessionDep) -> list[RunOut]:
    return [RunOut(**_run_out(r)) for r in session.scalars(select(EvalRun).order_by(EvalRun.id.desc()).limit(50))]


@router.post("/runs", status_code=202)
def start_runs(body: RunIn, tasks: BackgroundTasks, request: Request, session: SessionDep, settings: SettingsDep) -> list[RunOut]:
    try:
        provider = make_provider(settings, body.provider, body.model)
        CostGuard(provider, body.max_cost_usd)  # refuse an uncapped paid run now, not in the background
    except ProviderConfigError as err:
        raise HTTPException(400, str(err)) from err
    planned = len(load_fixtures()[: body.limit])
    runs = []
    for version in dict.fromkeys(body.prompt_versions):
        config = EvalConfig(prompt_version=version, outlet_mode=body.outlet_mode, judge=body.judge,
                            repeat_baseline=body.repeat_baseline, limit=body.limit)
        runs.append(EvalRun(status="queued", prompt_version=version, provider=provider.name, model=provider.model,
                            scripted=provider.scripted, config=config.model_dump(), max_cost_usd=body.max_cost_usd, cases_planned=planned))
    session.add_all(runs)
    session.commit()
    tasks.add_task(_execute, request.app.state.db, provider, [r.id for r in runs], body.max_cost_usd)
    return [RunOut(**_run_out(r)) for r in runs]


def _execute(db: Database, provider: LLMProvider, run_ids: list[int], cap: float | None) -> None:
    """Run the suites one after another. They share one cap, so choosing two prompts cannot double it."""
    remaining = cap
    for run_id in run_ids:
        with db.session() as session:
            run = session.get(EvalRun, run_id)
            if provider.paid and remaining is not None and remaining <= 0:
                run.status = "stopped_at_cap"
                session.commit()
                continue
            run.status = "running"
            session.commit()

            def save(case: CaseReport) -> None:
                run.results.append(EvalCaseResult(fixture_id=case.fixture_id, passed=case.passed, report=case.model_dump(mode="json")))
                session.commit()

            try:
                report = run_suite(provider, EvalConfig.model_validate(run.config), remaining, save)
            except Exception as err:
                log.exception("Eval run %s failed", run_id)
                session.rollback()
                run.status, run.error = "failed", str(err)
                session.commit()
                if provider.paid:
                    return  # how much was spent is unknown, so do not start the next suite
                continue
            run.status = report.status
            run.report = report.model_dump(mode="json", exclude={"cases"})
            session.commit()
            if remaining is not None:
                remaining -= report.summary.cost_usd


@router.get("/runs/{run_id}")
def get_run(run_id: int, session: SessionDep) -> RunDetail:
    run = _get(session, run_id)
    return RunDetail(**_run_out(run), cases=[CaseReport.model_validate(r.report) for r in run.results])


@router.get("/runs/{run_id}/report.md", response_class=PlainTextResponse)
def get_report(run_id: int, session: SessionDep) -> str:
    run = _get(session, run_id)
    if not run.report:
        raise HTTPException(409, "This run has no report yet.")
    return comparison_markdown([EvalReport.model_validate(run.report | {"cases": [r.report for r in run.results]})])
