from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ToneLabel = Literal["matter_of_fact", "alarmist", "promotional", "opinionated"]


@dataclass(frozen=True)
class SourceArticle:
    """An article as the analyzer sees it, independent of where it is stored."""

    id: str
    outlet_name: str
    headline: str
    body: str


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceSpan(_Strict):
    article_id: str
    outlet_name: str
    verbatim_quote: str = Field(description="Copied character for character from the body of that article")


class SharedFact(_Strict):
    claim: str = Field(description="One plain, neutral sentence")
    supporting_outlets: list[str]
    evidence: list[EvidenceSpan] = Field(description="Quotes from at least 2 distinct outlets when available")


class OutletFraming(_Strict):
    article_id: str
    outlet_name: str
    original_headline: str
    loaded_terms: list[str] = Field(description="Sensational or editorialized phrases quoted from the article")
    unique_angle: str = Field(description="What this outlet emphasizes or omits compared with the others")
    tone_label: ToneLabel


class ClusterAnalysisOutput(_Strict):
    neutral_headline: str = Field(description="Plain, non-clickbait headline")
    neutral_summary: str = Field(description="2 to 3 calm sentences")
    shared_facts: list[SharedFact]
    disputed_or_single_source_claims: list[str]
    outlet_framings: list[OutletFraming]
