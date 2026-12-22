"""Operations that combine ingest, clustering, analysis and storage."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.analysis.analyzer import synthesize, verify
from app.analysis.schemas import SourceArticle
from app.evals.fixtures_loader import load_fixtures
from app.ingest.clusterer import ClusterItem, cluster_articles
from app.llm.base import CostGuard
from app.models import Article, ClusterAnalysis, StoryCluster, utcnow

DEFAULT_PROMPT = "v2_evidence_locked"
ACTIVE_DAYS = 7


def recluster(session: Session) -> None:
    """Regroup recent articles. Stories that did not change keep their id and their analysis."""
    since = utcnow() - timedelta(days=ACTIVE_DAYS)
    clusters = list(session.scalars(select(StoryCluster)))
    settled, active = [], []
    for c in clusters:
        (active if all(a.published_at >= since for a in c.articles) else settled).append(c)
    taken = {a.id for c in settled for a in c.articles}
    articles = {a.id: a for a in session.scalars(select(Article).where(Article.published_at >= since)) if a.id not in taken}
    groups = cluster_articles([ClusterItem(a.id, a.outlet_name, a.headline, a.body, a.published_at) for a in articles.values()])

    for group in sorted(groups, key=len, reverse=True):
        members = set(group)
        # A story that gained an article is still the same story, so links to it keep working.
        match = max(active, key=lambda c: len(members & {a.id for a in c.articles}), default=None)
        if match is None or not members & {a.id for a in match.articles}:
            match = StoryCluster(articles=[], analyses=[])
            session.add(match)
        else:
            active.remove(match)
        if {a.id for a in match.articles} != members:
            match.articles = [articles[i] for i in group]
            match.analyses.clear()
        match.last_published_at = max(articles[i].published_at for i in group)
    for leftover in active:
        session.delete(leftover)
    session.commit()


def analyze_cluster(session: Session, cluster: StoryCluster, llm: CostGuard, prompt_version: str = DEFAULT_PROMPT) -> ClusterAnalysis:
    sources = [SourceArticle(a.id, a.outlet_name, a.headline, a.body) for a in cluster.articles]
    synthesis = synthesize(llm, sources, prompt_version)
    result = synthesis.result
    analysis = ClusterAnalysis(
        prompt_version=prompt_version, provider=llm.provider.name, model=result.model, scripted=llm.provider.scripted,
        output=synthesis.output.model_dump(), verified=verify(synthesis.output, sources).model_dump(),
        latency_ms=result.latency_ms, input_tokens=result.input_tokens, output_tokens=result.output_tokens, cost_usd=result.cost_usd,
    )
    cluster.analyses.append(analysis)
    session.commit()
    return analysis


def pending_clusters(session: Session) -> list[StoryCluster]:
    query = select(StoryCluster).where(~StoryCluster.analyses.any()).order_by(StoryCluster.last_published_at.desc())
    return list(session.scalars(query))


def analyze_pending(session: Session, clusters: Iterable[StoryCluster], llm: CostGuard) -> int:
    done = 0
    for cluster in clusters:
        analyze_cluster(session, cluster, llm)
        done += 1
    return done


def load_sample(session: Session) -> int:
    """Store the bundled stories as if they had just been published."""
    now, count = utcnow(), 0
    for i, story in enumerate(load_fixtures()):
        for a in story.articles:
            published = now - timedelta(minutes=i, hours=a.hours_before_latest)
            session.merge(Article(id=a.id, outlet_name=a.outlet_name, url=a.url, headline=a.headline, body=a.body,
                                  published_at=published, is_sample=True))
            count += 1
    session.commit()
    recluster(session)
    return count


def remove_sample(session: Session) -> None:
    for cluster in session.scalars(select(StoryCluster).where(StoryCluster.articles.any(Article.is_sample))).all():
        session.delete(cluster)
    session.flush()
    for article in session.scalars(select(Article).where(Article.is_sample)).all():
        session.delete(article)
    session.commit()
    recluster(session)


def sample_loaded(session: Session) -> bool:
    return bool(session.scalar(select(exists().where(Article.is_sample))))
