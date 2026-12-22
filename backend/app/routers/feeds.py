from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import services
from app.config import Settings
from app.ingest.feeds import FeedSyncResult, PoliteFetcher, sync_feeds
from app.llm.base import CostGuard
from app.llm.mock import MockProvider
from app.models import Article, FeedSource

from .deps import SessionDep, SettingsDep

router = APIRouter(prefix="/api/feeds", tags=["feeds"])


class FeedIn(BaseModel):
    url: AnyHttpUrl
    name: str = Field(min_length=1, max_length=120)


class FeedOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    url: str
    last_fetched_at: datetime | None
    last_error: str | None
    article_count: int = 0


class SyncOut(BaseModel):
    feeds: list[FeedSyncResult]
    pending_analysis: int


class SampleOut(BaseModel):
    articles: int
    pending_analysis: int


def _analyze_if_free(session, settings: Settings) -> int:
    """New stories are analyzed right away only offline. Other providers cost money or time, so the user starts those."""
    pending = services.pending_clusters(session)
    if settings.llm_provider != "mock":
        return len(pending)
    services.analyze_pending(session, pending, CostGuard(MockProvider(), None))
    return 0


@router.get("")
def list_feeds(session: SessionDep) -> list[FeedOut]:
    counts = dict(session.execute(select(Article.feed_id, func.count()).group_by(Article.feed_id)).all())
    feeds = session.scalars(select(FeedSource).order_by(FeedSource.name))
    return [FeedOut.model_validate(f).model_copy(update={"article_count": counts.get(f.id, 0)}) for f in feeds]


@router.post("", status_code=201)
def add_feed(feed: FeedIn, session: SessionDep) -> FeedOut:
    row = FeedSource(name=feed.name.strip(), url=str(feed.url))
    session.add(row)
    try:
        session.commit()
    except IntegrityError as err:
        raise HTTPException(409, "This feed is already in your list.") from err
    return FeedOut.model_validate(row)


@router.post("/sync")
def sync(request: Request, session: SessionDep, settings: SettingsDep) -> SyncOut:
    lock = request.app.state.ingest_lock
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "Feeds are already being updated.")
    try:
        fetcher = PoliteFetcher(settings)
        try:
            results = sync_feeds(session, settings, fetcher)
        finally:
            fetcher.close()
        services.recluster(session)
        return SyncOut(feeds=results, pending_analysis=_analyze_if_free(session, settings))
    finally:
        lock.release()


@router.post("/sample")
def load_sample(request: Request, session: SessionDep, settings: SettingsDep) -> SampleOut:
    with request.app.state.ingest_lock:
        count = services.load_sample(session)
        return SampleOut(articles=count, pending_analysis=_analyze_if_free(session, settings))


@router.delete("/sample", status_code=204)
def remove_sample(request: Request, session: SessionDep) -> None:
    with request.app.state.ingest_lock:
        services.remove_sample(session)


@router.delete("/{feed_id}", status_code=204)
def delete_feed(feed_id: int, request: Request, session: SessionDep) -> None:
    feed = session.get(FeedSource, feed_id)
    if feed is None:
        raise HTTPException(404, "There is no such feed.")
    with request.app.state.ingest_lock:
        session.delete(feed)
        session.commit()
        services.recluster(session)
