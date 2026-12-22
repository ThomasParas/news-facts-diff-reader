from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

from app.evals.perturbations import unmask_quote, unmask_text
from app.llm.base import LLMRequest, LLMResult
from app.llm.mock import AnalysisContext

from .prompts import build_prompt
from .schemas import ClusterAnalysisOutput, SharedFact, SourceArticle, ToneLabel
from .text import canonical, normalize, numbers_in
from .verification import check_support, required_outlets, verified_outlets

CONTEXT_CHARS = 280

MAX_CLAIM_CHARS = 300
# Speech in double quotation marks, within one paragraph so that a stray mark cannot swallow the article.
_QUOTED = re.compile(r'“(?:(?!\n\n)[^”])*”|"(?:(?!\n\n)[^"])*"')


class Generator(Protocol):
    """An LLMProvider or a CostGuard around one."""

    def generate(self, request: LLMRequest) -> LLMResult: ...


@dataclass(frozen=True)
class Synthesis:
    output: ClusterAnalysisOutput
    result: LLMResult
    fingerprint: str


def synthesize(llm: Generator, articles: Sequence[SourceArticle], prompt_version: str) -> Synthesis:
    """Ask the model to compare the articles. Nothing in the answer has been checked yet."""
    prompt = build_prompt(prompt_version, articles)
    result = llm.generate(LLMRequest(
        system=prompt.system, user=prompt.user, output_model=ClusterAnalysisOutput,
        mock_context=AnalysisContext(prompt.articles, prompt_version),
    ))
    return Synthesis(restore_names(result.output, prompt.aliases, articles), result, prompt.fingerprint)


def restore_names(output: ClusterAnalysisOutput, aliases: dict[str, str], articles: Sequence[SourceArticle]) -> ClusterAnalysisOutput:
    """Turn labels such as `Outlet A` back into the names used in `articles`."""
    if not aliases:
        return output
    by_id = {a.id: a for a in articles}
    out = output.model_copy(deep=True)

    def name(text: str) -> str:
        return unmask_text(text, aliases)

    out.neutral_headline, out.neutral_summary = name(out.neutral_headline), name(out.neutral_summary)
    out.disputed_or_single_source_claims = [name(c) for c in out.disputed_or_single_source_claims]
    for fact in out.shared_facts:
        fact.claim = name(fact.claim)
        fact.supporting_outlets = [name(o) for o in fact.supporting_outlets]
        for span in fact.evidence:
            span.outlet_name = name(span.outlet_name)
            if span.article_id in by_id:
                span.verbatim_quote = unmask_quote(span.verbatim_quote, aliases, by_id[span.article_id].body)
    for framing in out.outlet_framings:
        framing.outlet_name, framing.unique_angle = name(framing.outlet_name), name(framing.unique_angle)
        framing.original_headline = (
            by_id[framing.article_id].headline if framing.article_id in by_id else name(framing.original_headline)
        )
    return out


# --- what the reader sees ----------------------------------------------------

class CheckedEvidence(BaseModel):
    article_id: str
    outlet_name: str
    quote: str
    before: str = ""
    after: str = ""
    verified: bool
    off_topic: bool = False  # the quote is real but does not support the claim
    reason: str | None = None


class CheckedFact(BaseModel):
    claim: str
    supporting_outlets: list[str]
    evidence: list[CheckedEvidence]


class DemotedFact(BaseModel):
    claim: str
    reason: str


class CheckedFraming(BaseModel):
    article_id: str
    outlet_name: str
    original_headline: str
    loaded_terms: list[str]
    unique_angle: str
    tone_label: ToneLabel


class VerifiedAnalysis(BaseModel):
    neutral_headline: str
    neutral_summary: str
    shared_facts: list[CheckedFact]
    demoted: list[DemotedFact]
    single_source_claims: list[str]
    framings: list[CheckedFraming]
    warnings: list[str]


def _context(body: str, start: int, end: int) -> tuple[str, str]:
    before, after = body[:start], body[end:]
    if len(before) > CONTEXT_CHARS:
        before = "…" + before[-CONTEXT_CHARS:].partition(" ")[2]
    if len(after) > CONTEXT_CHARS:
        after = after[:CONTEXT_CHARS].rpartition(" ")[0] + "…"
    return before, after


def _concise(claim: str) -> str:
    """Cut a claim that runs on, at the end of a sentence if there is one."""
    if len(claim) < MAX_CLAIM_CHARS:
        return claim
    head = claim[:MAX_CLAIM_CHARS]
    end = max(head.rfind(mark) for mark in (". ", "! ", "? "))
    return head[: end + 1] if end > 0 else head.rstrip() + "…"


def _merge_repeats(facts: Sequence[SharedFact]) -> list[SharedFact]:
    """A small model may state one fact several times, each with different quotes. Show it once with all of them."""
    merged: dict[str, SharedFact] = {}
    for fact in facts:
        kept = merged.setdefault(canonical(fact.claim).rstrip(". "), fact.model_copy(update={"evidence": []}))
        seen = {(s.article_id, normalize(s.verbatim_quote)) for s in kept.evidence}
        for span in fact.evidence:
            key = (span.article_id, normalize(span.verbatim_quote))
            if key not in seen:
                seen.add(key)
                kept.evidence.append(span)
    return list(merged.values())


def verify(output: ClusterAnalysisOutput, articles: Sequence[SourceArticle]) -> VerifiedAnalysis:
    """Keep as shared facts only the claims whose quotes really come from enough outlets.

    Everything shown about a source (its name, headline and quote) is read from the stored article,
    not from the model's answer.
    """
    by_id = {a.id: a for a in articles}
    need = required_outlets(articles)
    shared, demoted = [], []
    for fact in _merge_repeats(output.shared_facts):
        evidence, cited_numbers = [], set()
        for span in fact.evidence:
            check = check_support(fact.claim, span, by_id)
            if check.ok:
                article = by_id[span.article_id]
                before, after = _context(article.body, check.start, check.end)
                evidence.append(CheckedEvidence(
                    article_id=article.id, outlet_name=article.outlet_name, quote=article.body[check.start:check.end],
                    before=before, after=after, verified=True))
                cited_numbers |= numbers_in(f"{article.headline}\n{article.body}")
            else:
                evidence.append(CheckedEvidence(article_id=span.article_id, outlet_name=span.outlet_name,
                                                quote=span.verbatim_quote, verified=False,
                                                off_topic=check.start is not None, reason=check.reason))
        outlets = verified_outlets(fact, by_id)
        invented = sorted(numbers_in(fact.claim) - cited_numbers)
        if len(outlets) < need:
            demoted.append(DemotedFact(claim=fact.claim, reason=f"Supporting quotes were found for {len(outlets)} of {need} required outlets."))
        elif invented:
            demoted.append(DemotedFact(claim=fact.claim, reason=f"The cited articles do not contain {', '.join(invented)}."))
        else:
            shared.append(CheckedFact(claim=fact.claim, supporting_outlets=sorted(outlets), evidence=evidence))

    framings = []
    for f in output.outlet_framings:
        article = by_id.get(f.article_id)
        if article is None:
            continue
        own_words = normalize(f"{article.headline}\n{_QUOTED.sub(' | ', article.body)}")
        framings.append(CheckedFraming(
            article_id=article.id, outlet_name=article.outlet_name, original_headline=article.headline,
            loaded_terms=[t for t in f.loaded_terms if normalize(t) and normalize(t) in own_words],
            unique_angle=f.unique_angle, tone_label=f.tone_label))

    all_numbers = set().union(*(numbers_in(f"{a.headline}\n{a.body}") for a in articles)) if articles else set()
    warnings = [
        f"The {label} contains {n}, which is not in any of the articles."
        for label, text in (("headline", output.neutral_headline), ("summary", output.neutral_summary))
        for n in sorted(numbers_in(text) - all_numbers)
    ]
    described = {f.article_id for f in framings}
    skipped = sorted({a.outlet_name for a in articles if a.id not in described} - {f.outlet_name for f in framings})
    if skipped:
        warnings.append(f"The model did not describe how {', '.join(skipped)} framed the story.")
    return VerifiedAnalysis(
        neutral_headline=output.neutral_headline, neutral_summary=output.neutral_summary, shared_facts=shared,
        demoted=demoted, single_source_claims=[_concise(c) for c in output.disputed_or_single_source_claims], framings=framings, warnings=warnings)
