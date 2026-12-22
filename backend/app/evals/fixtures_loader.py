from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from app.analysis.schemas import SourceArticle, ToneLabel

FIXTURE_DIR = Path(__file__).parent / "fixtures"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FixtureArticle(_Model):
    id: str
    outlet_name: str
    url: str
    headline: str
    body: str
    hours_before_latest: float


class FixtureQuote(_Model):
    article_id: str
    quote: str


class ExpectedFact(_Model):
    claim: str
    key_terms: list[str]
    evidence: list[FixtureQuote]


class SingleSourceClaim(_Model):
    claim: str
    markers: list[str]
    article_id: str


class ReferenceFraming(_Model):
    unique_angle: str
    tone_label: ToneLabel


class Reference(_Model):
    neutral_headline: str
    neutral_summary: str
    framings: dict[str, ReferenceFraming]


class StoryFixture(_Model):
    id: str
    topic: str
    articles: list[FixtureArticle]
    expected_shared_facts: list[ExpectedFact]
    single_source_only_claims: list[SingleSourceClaim]
    known_loaded_terms: dict[str, list[str]]
    reference: Reference

    def source_articles(self) -> list[SourceArticle]:
        return [SourceArticle(a.id, a.outlet_name, a.headline, a.body) for a in self.articles]


@lru_cache
def load_fixtures() -> tuple[StoryFixture, ...]:
    return tuple(StoryFixture.model_validate_json(p.read_text("utf-8")) for p in sorted(FIXTURE_DIR.glob("*.json")))
