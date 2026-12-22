from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app import services
from app.analysis.analyzer import CheckedFact, VerifiedAnalysis
from app.analysis.prompts import PROMPTS
from app.llm.base import BudgetExceeded, LLMError, ProviderConfigError
from app.models import ClusterAnalysis, StoryCluster

from .deps import SessionDep, SettingsDep, reader_llm

router = APIRouter(prefix="/api", tags=["digest"])


class DayCount(BaseModel):
    day: date
    stories: int


class StoryCard(BaseModel):
    id: int
    analyzed: bool
    neutral_headline: str | None
    neutral_summary: str | None
    shared_facts: list[CheckedFact]
    original_headlines: list[str]
    outlets: list[str]
    outlet_count: int
    published_at: datetime


class Digest(BaseModel):
    day: date | None
    days: list[DayCount]
    stories: list[StoryCard]
    pending_analysis: int


class ArticleOut(BaseModel):
    id: str
    outlet_name: str
    headline: str
    url: str
    published_at: datetime
    is_sample: bool


class AnalysisInfo(BaseModel):
    prompt_version: str
    provider: str
    model: str
    scripted: bool
    created_at: datetime
    latency_ms: float
    cost_usd: float


class StoryDetail(BaseModel):
    id: int
    published_at: datetime
    articles: list[ArticleOut]
    analysis: VerifiedAnalysis | None
    analysis_info: AnalysisInfo | None


class AnalyzeIn(BaseModel):
    prompt_version: str = services.DEFAULT_PROMPT


class AnalyzeAllOut(BaseModel):
    analyzed: int
    remaining: int
    cost_usd: float
    message: str | None = None


def _outlets(cluster: StoryCluster) -> list[str]:
    return list(dict.fromkeys(a.outlet_name for a in cluster.articles))


def _latest(cluster: StoryCluster) -> ClusterAnalysis | None:
    return cluster.analyses[-1] if cluster.analyses else None


def _local_day(moment: datetime) -> date:
    return moment.astimezone().date()


def _card(cluster: StoryCluster) -> StoryCard:
    latest = _latest(cluster)
    checked = VerifiedAnalysis.model_validate(latest.verified) if latest else None
    outlets = _outlets(cluster)
    return StoryCard(
        id=cluster.id, analyzed=checked is not None,
        neutral_headline=checked.neutral_headline if checked else None,
        neutral_summary=checked.neutral_summary if checked else None,
        shared_facts=checked.shared_facts if checked else [],
        original_headlines=[a.headline for a in cluster.articles],
        outlets=outlets, outlet_count=len(outlets), published_at=cluster.last_published_at,
    )


def _detail(cluster: StoryCluster) -> StoryDetail:
    latest = _latest(cluster)
    return StoryDetail(
        id=cluster.id, published_at=cluster.last_published_at,
        articles=[ArticleOut.model_validate(a, from_attributes=True) for a in cluster.articles],
        analysis=VerifiedAnalysis.model_validate(latest.verified) if latest else None,
        analysis_info=AnalysisInfo.model_validate(latest, from_attributes=True) if latest else None,
    )


@router.get("/digest")
def get_digest(session: SessionDep, day: date | None = None) -> Digest:
    """One day's stories; the most recent day that has any unless a day is given."""
    by_day: dict[date, list[StoryCluster]] = {}
    for cluster in session.scalars(select(StoryCluster).order_by(StoryCluster.last_published_at.desc())):
        by_day.setdefault(_local_day(cluster.last_published_at), []).append(cluster)
    day = day or next(iter(by_day), None)
    # The most widely covered stories come first, newest first among equals.
    stories = sorted(by_day.get(day, []), key=lambda c: len(_outlets(c)), reverse=True)
    return Digest(
        day=day, days=[DayCount(day=d, stories=len(c)) for d, c in by_day.items()],
        stories=[_card(c) for c in stories], pending_analysis=len(services.pending_clusters(session)),
    )


@router.post("/digest/analyze")
def analyze_all(session: SessionDep, settings: SettingsDep) -> AnalyzeAllOut:
    llm, message, done = reader_llm(settings), None, 0
    for cluster in services.pending_clusters(session):
        try:
            services.analyze_cluster(session, cluster, llm)
            done += 1
        except BudgetExceeded as err:
            message = str(err)
            break
        except LLMError as err:
            message = str(err)
            if err.kind == "api":  # the next story would fail the same way
                break
        except ProviderConfigError as err:
            raise HTTPException(400, str(err)) from err
    return AnalyzeAllOut(analyzed=done, remaining=len(services.pending_clusters(session)), cost_usd=llm.spent_usd, message=message)


@router.get("/stories/{story_id}")
def get_story(story_id: int, session: SessionDep) -> StoryDetail:
    cluster = session.get(StoryCluster, story_id)
    if cluster is None:
        raise HTTPException(404, "This story is no longer available.")
    return _detail(cluster)


@router.post("/stories/{story_id}/analyze")
def analyze_story(story_id: int, body: AnalyzeIn, session: SessionDep, settings: SettingsDep) -> StoryDetail:
    if body.prompt_version not in PROMPTS:
        raise HTTPException(422, "Unknown prompt version.")
    cluster = session.get(StoryCluster, story_id)
    if cluster is None:
        raise HTTPException(404, "This story is no longer available.")
    try:
        services.analyze_cluster(session, cluster, reader_llm(settings), body.prompt_version)
    except (BudgetExceeded, LLMError) as err:
        raise HTTPException(502, str(err)) from err
    except ProviderConfigError as err:
        raise HTTPException(400, str(err)) from err
    return _detail(cluster)
