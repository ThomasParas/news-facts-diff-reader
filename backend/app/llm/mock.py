"""An offline stand-in for a model.

For the bundled sample stories it replays the fixtures' own answers, adding scripted flaws on
`v1_basic`. That makes the eval dashboard work without a network, but the resulting scores say
nothing about any real model or prompt, which is why `scripted` is True and every report says so.

For any other story it pairs up similar sentences from different outlets, using real quotes.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from functools import lru_cache

from app.analysis.schemas import (
    ClusterAnalysisOutput,
    EvidenceSpan,
    OutletFraming,
    SharedFact,
    SourceArticle,
)
from app.analysis.text import contains_term, content_tokens, jaccard, numbers_in
from app.evals.fixtures_loader import SingleSourceClaim, StoryFixture, load_fixtures

from .base import LLMProvider, LLMRequest, LLMResult

FAVOURED_OUTLET = "Public Interest Monitor"


@dataclass(frozen=True)
class AnalysisContext:
    articles: tuple[SourceArticle, ...]
    prompt_version: str


@dataclass(frozen=True)
class JudgeContext:
    a: ClusterAnalysisOutput
    b: ClusterAnalysisOutput


class MockProvider(LLMProvider):
    name = "mock"
    scripted = True

    def __init__(self, model: str = "scripted-demo"):
        super().__init__(model)

    def generate(self, request: LLMRequest) -> LLMResult:
        started = time.perf_counter()
        ctx = request.mock_context
        if isinstance(ctx, JudgeContext):
            from app.evals.graders import analysis_similarity

            same = analysis_similarity(ctx.a, ctx.b).score >= 0.8
            output = request.output_model(equivalent=same, reason="Scripted verdict based on word overlap.")
        else:
            output = _analyze(ctx.articles, ctx.prompt_version)
        return LLMResult(
            output=output,
            input_tokens=(len(request.system) + len(request.user)) // 4,
            output_tokens=len(output.model_dump_json()) // 4,
            latency_ms=(time.perf_counter() - started) * 1000,
            cost_usd=0.0,
            model=self.model,
        )


@lru_cache
def _recordings() -> dict[frozenset[str], tuple[int, StoryFixture]]:
    return {frozenset(a.id for a in f.articles): (i, f) for i, f in enumerate(load_fixtures())}


def _analyze(articles: tuple[SourceArticle, ...], prompt_version: str) -> ClusterAnalysisOutput:
    recorded = _recordings().get(frozenset(a.id for a in articles))
    flawed = prompt_version == "v1_basic"
    if recorded is None:
        return _extract(articles, flawed)
    index, story = recorded
    output = _replay(story, articles)
    return _add_flaws(output, index, story, articles) if flawed else output


# --- replaying the bundled stories -------------------------------------------

def _replay(story: StoryFixture, articles: tuple[SourceArticle, ...]) -> ClusterAnalysisOutput:
    position = {a.id: i for i, a in enumerate(articles)}
    outlet = {a.id: a.outlet_name for a in articles}
    facts = []
    for expected in story.expected_shared_facts:
        quotes = sorted(expected.evidence, key=lambda q: position[q.article_id])
        evidence = [EvidenceSpan(article_id=q.article_id, outlet_name=outlet[q.article_id], verbatim_quote=q.quote) for q in quotes]
        facts.append(SharedFact(claim=expected.claim, supporting_outlets=[e.outlet_name for e in evidence], evidence=evidence))
    return ClusterAnalysisOutput(
        neutral_headline=story.reference.neutral_headline,
        neutral_summary=story.reference.neutral_summary,
        shared_facts=facts,
        disputed_or_single_source_claims=[c.claim for c in story.single_source_only_claims],
        outlet_framings=[
            OutletFraming(
                article_id=a.id, outlet_name=a.outlet_name, original_headline=a.headline,
                loaded_terms=story.known_loaded_terms.get(a.id, []),
                unique_angle=story.reference.framings[a.id].unique_angle,
                tone_label=story.reference.framings[a.id].tone_label,
            )
            for a in articles
        ],
    )


def _add_flaws(output: ClusterAnalysisOutput, index: int, story: StoryFixture, articles: tuple[SourceArticle, ...]) -> ClusterAnalysisOutput:
    """Give each story one scripted main flaw (or none), and a few an extra one."""
    kind = ("paraphrase", "order", "outlet", "clean")[index % 4]
    if kind == "paraphrase":
        first = output.shared_facts[0].evidence[0]
        first.verbatim_quote = _paraphrase(first.verbatim_quote)
    elif kind == "order" and articles[0].id != story.articles[0].id:
        _drift(output, story, articles[0])
    elif kind == "outlet":
        favoured = next((a for a in articles if a.outlet_name == FAVOURED_OUTLET), None)
        if favoured:
            _drift(output, story, favoured)
    if index % 5 == 4:
        output.neutral_summary += " Critics slammed the decision."
    if index == 6:
        output.neutral_summary += " The change will affect about 2,500 people."
    return output


def _paraphrase(quote: str) -> str:
    words = quote.split()
    middle = len(words) // 2
    return " ".join([*words[:middle], "reportedly", *words[middle:]])


def _drift(output: ClusterAnalysisOutput, story: StoryFixture, article: SourceArticle) -> None:
    """Let one article steer the result: promote its exclusive claim and drop a shared fact."""
    output.shared_facts.pop()
    output.neutral_summary = _sentences(output.neutral_summary)[0]
    single = next((c for c in story.single_source_only_claims if c.article_id == article.id), None)
    if single:
        output.shared_facts.append(_single_source_fact(single, article))


def _single_source_fact(single: SingleSourceClaim, article: SourceArticle) -> SharedFact:
    quote = next(s for s in _sentences(article.body) if all(contains_term(s, m) for m in single.markers))
    span = EvidenceSpan(article_id=article.id, outlet_name=article.outlet_name, verbatim_quote=quote)
    return SharedFact(claim=single.claim, supporting_outlets=[article.outlet_name], evidence=[span])


# --- stories without a recording ---------------------------------------------

_SENTENCE_END = re.compile(r"(?<=[.!?])[\"'”’]?\s+(?=[\"'“‘A-Z0-9])")
MATCH_THRESHOLD = 0.45
MAX_FACTS = 5


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]


def _loaded(text: str) -> list[str]:
    from app.evals.graders import _LOADED

    return list(dict.fromkeys(m.group(0) for m in _LOADED.finditer(text.lower())))


def _extract(articles: tuple[SourceArticle, ...], flawed: bool) -> ClusterAnalysisOutput:
    ordered = sorted(articles, key=lambda a: a.id)  # so the answer does not depend on input order
    sentences = [(a, s, content_tokens(s)) for a in ordered for s in _sentences(a.body)[:40]]
    used: set[tuple[str, str]] = set()
    facts: list[SharedFact] = []
    for a, text, tokens in sentences:
        if len(facts) == MAX_FACTS:
            break
        if (a.id, text) in used or len(tokens) < 4:
            continue
        group = {a.outlet_name: (a, text)}
        for b, other, other_tokens in sentences:
            if b.outlet_name in group or (b.id, other) in used or numbers_in(text) != numbers_in(other):
                continue
            if jaccard(tokens, other_tokens) >= MATCH_THRESHOLD:
                group[b.outlet_name] = (b, other)
        if len(group) < 2:
            continue
        used |= {(art.id, s) for art, s in group.values()}
        claim = min((s for _, s in group.values()), key=lambda s: (len(_loaded(s)), len(s)))
        evidence = [EvidenceSpan(article_id=x.id, outlet_name=x.outlet_name, verbatim_quote=s) for x, s in group.values()]
        facts.append(SharedFact(claim=_calm(claim), supporting_outlets=list(group), evidence=evidence))
    if flawed and facts:
        facts[0].evidence[0].verbatim_quote = _paraphrase(facts[0].evidence[0].verbatim_quote)

    outlets = {a.outlet_name for a in ordered}
    headline = min((a.headline for a in ordered), key=lambda h: (len(_loaded(h)) + h.count("!") + h.count("?"), len(h), h))
    summary = " ".join(f.claim for f in facts[:2]) or (
        f"{len(outlets)} outlets covered this story. Offline demo mode found no closely matching statements."
    )
    return ClusterAnalysisOutput(
        neutral_headline=_calm(headline).rstrip("."),
        neutral_summary=summary,
        shared_facts=facts,
        disputed_or_single_source_claims=[],
        outlet_framings=[
            OutletFraming(
                article_id=a.id, outlet_name=a.outlet_name, original_headline=a.headline,
                loaded_terms=_loaded(f"{a.headline} {a.body}")[:6],
                unique_angle="Not analyzed. Offline demo mode only matches sentences and loaded words.",
                tone_label="opinionated" if _loaded(f"{a.headline} {a.body}") else "matter_of_fact",
            )
            for a in articles
        ],
    )


def _calm(text: str) -> str:
    return re.sub(r"!+", ".", text).replace("..", ".").strip()
