from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Table, Text, TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """SQLite drops time zones, so convert to UTC on the way in and label as UTC on the way out."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        return value.astimezone(UTC).replace(tzinfo=None) if value else None

    def process_result_value(self, value: datetime | None, dialect):
        return value.replace(tzinfo=UTC) if value else None


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime, dict[str, Any]: JSON}


class FeedSource(Base):
    __tablename__ = "feed_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    url: Mapped[str] = mapped_column(unique=True)
    etag: Mapped[str | None]
    last_modified: Mapped[str | None]
    last_fetched_at: Mapped[datetime | None]
    last_error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    articles: Mapped[list[Article]] = relationship(back_populates="feed", cascade="all, delete-orphan")


cluster_articles_table = Table(
    "cluster_articles",
    Base.metadata,
    Column("cluster_id", ForeignKey("story_clusters.id", ondelete="CASCADE"), primary_key=True),
    Column("article_id", ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True),
)


class Article(Base):
    __tablename__ = "articles"

    id: Mapped[str] = mapped_column(primary_key=True)
    feed_id: Mapped[int | None] = mapped_column(ForeignKey("feed_sources.id", ondelete="CASCADE"), index=True)
    outlet_name: Mapped[str]
    url: Mapped[str] = mapped_column(unique=True)
    headline: Mapped[str]
    body: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(index=True)
    is_sample: Mapped[bool] = mapped_column(default=False)
    feed: Mapped[FeedSource | None] = relationship(back_populates="articles")


class StoryCluster(Base):
    __tablename__ = "story_clusters"

    id: Mapped[int] = mapped_column(primary_key=True)
    last_published_at: Mapped[datetime] = mapped_column(index=True)
    articles: Mapped[list[Article]] = relationship(secondary=cluster_articles_table, order_by=Article.published_at)
    analyses: Mapped[list[ClusterAnalysis]] = relationship(
        back_populates="cluster", cascade="all, delete-orphan", order_by="ClusterAnalysis.id"
    )


class ClusterAnalysis(Base):
    __tablename__ = "cluster_analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(ForeignKey("story_clusters.id", ondelete="CASCADE"), index=True)
    prompt_version: Mapped[str]
    provider: Mapped[str]
    model: Mapped[str]
    scripted: Mapped[bool]
    output: Mapped[dict[str, Any]]  # the model's answer, unchecked
    verified: Mapped[dict[str, Any]]  # what the reader shows
    latency_ms: Mapped[float]
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cost_usd: Mapped[float]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    cluster: Mapped[StoryCluster] = relationship(back_populates="analyses")


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(default="queued")  # queued, running, completed, stopped_at_cap, failed
    prompt_version: Mapped[str]
    provider: Mapped[str]
    model: Mapped[str]
    scripted: Mapped[bool]
    config: Mapped[dict[str, Any]]
    max_cost_usd: Mapped[float | None]
    cases_planned: Mapped[int]
    report: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # everything except the cases
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    results: Mapped[list[EvalCaseResult]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="EvalCaseResult.id"
    )


class EvalCaseResult(Base):
    __tablename__ = "eval_case_results"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), index=True)
    fixture_id: Mapped[str]
    passed: Mapped[bool]
    report: Mapped[dict[str, Any]]
    run: Mapped[EvalRun] = relationship(back_populates="results")
