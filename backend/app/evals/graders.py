"""Deterministic graders. Each returns a score from 0 to 1 and says in words what failed."""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.analysis.schemas import ClusterAnalysisOutput, SourceArticle
from app.analysis.text import canonical, contains_term, content_tokens, jaccard, normalize, numbers_in
from app.analysis.verification import check_span, required_outlets, verified_outlets

from .fixtures_loader import SingleSourceClaim

__all__ = ["SingleSourceClaim"]

FACT_MATCH_THRESHOLD = 0.5
SMUGGLE_THRESHOLD = 0.7
NEUTRALITY_PENALTY = 0.25


@dataclass(frozen=True)
class Grade:
    score: float
    failures: list[str] = field(default_factory=list)


def _rate(good: int, total: int, failures: list[str], when_empty: float) -> Grade:
    return Grade(good / total if total else when_empty, failures)


# --- faithfulness ------------------------------------------------------------

def grade_quotes(output: ClusterAnalysisOutput, articles: Sequence[SourceArticle]) -> Grade:
    """Share of evidence quotes that really are in the cited article. No quotes at all scores 0."""
    by_id = {a.id: a for a in articles}
    checks = [check_span(s, by_id) for f in output.shared_facts for s in f.evidence]
    failures = [c.reason for c in checks if c.reason]
    if not checks:
        failures = ["no evidence was cited"]
    return _rate(sum(c.ok for c in checks), len(checks), failures, 0.0)


def is_smuggled(claim: str, single: SingleSourceClaim) -> bool:
    if single.markers and all(contains_term(claim, m) for m in single.markers):
        return True
    return jaccard(content_tokens(claim), content_tokens(single.claim)) >= SMUGGLE_THRESHOLD


def grade_multi_source(
    output: ClusterAnalysisOutput, articles: Sequence[SourceArticle], single_source: Iterable[SingleSourceClaim]
) -> Grade:
    """Share of facts with real quotes from enough outlets that are not known single-source claims."""
    by_id = {a.id: a for a in articles}
    need = required_outlets(articles)
    single_source = list(single_source)
    failures = []
    for fact in output.shared_facts:
        have = len(verified_outlets(fact, by_id))
        if any(is_smuggled(fact.claim, s) for s in single_source):
            failures.append(f"single-source claim presented as shared: {fact.claim!r}")
        elif have < need:
            failures.append(f"{have} of {need} required outlets verified: {fact.claim!r}")
    total = len(output.shared_facts)
    return _rate(total - len(failures), total, failures or ([] if total else ["no shared facts were extracted"]), 0.0)


def grade_number_grounding(output: ClusterAnalysisOutput, articles: Sequence[SourceArticle]) -> Grade:
    """Share of figures in the headline, summary and claims that appear in the source text.

    A claim's figures must come from the articles it cites.
    """
    source = {a.id: numbers_in(f"{a.headline}\n{a.body}") for a in articles}
    everything = set().union(*source.values()) if source else set()
    fields = [("headline", output.neutral_headline, everything), ("summary", output.neutral_summary, everything)]
    for fact in output.shared_facts:
        cited = [source[s.article_id] for s in fact.evidence if s.article_id in source]
        fields.append(("claim", fact.claim, set().union(*cited) if cited else everything))
    total, failures = 0, []
    for label, text, allowed in fields:
        for number in sorted(numbers_in(text)):
            total += 1
            if number not in allowed:
                failures.append(f"{label} contains {number}, which is not in the cited sources")
    return _rate(total - len(failures), total, failures, 1.0)


def fact_recall(output: ClusterAnalysisOutput, expected: Sequence[tuple[str, Sequence[str]]]) -> Grade:
    """Share of ground-truth facts found, so that saying almost nothing cannot look perfect."""
    claims = [f.claim for f in output.shared_facts]
    missed = [claim for claim, terms in expected if not any(all(contains_term(c, t) for t in terms) for c in claims)]
    return _rate(len(expected) - len(missed), len(expected), [f"missed: {m}" for m in missed], 1.0)


# --- neutrality --------------------------------------------------------------

_LOADED = re.compile(
    r"\b(slam(?:s|med)?|blast(?:s|ed)?|destroy(?:s|ed)?|obliterat\w+|eviscerat\w+|shock(?:s|ing|er)?|stunn(?:ing|ed)|"
    r"outrag\w+|bombshell|jaw-dropping|horrif\w+|terrif\w+|nightmare|chaos|meltdown|catastroph\w+|disgrac\w+|"
    r"insane|epic|miracle|game-chang\w+|skyrocket\w*|bloodbath|carnage|fury|furious|brutal|savage|humiliat\w+|"
    r"under siege|eye-watering|unbelievable|mind-blowing)\b"
)
_CLICKBAIT = re.compile(
    r"you won't believe|what happen(?:s|ed) next|here's why|here's what|this is why|the reason will|"
    r"everyone is talking|goes viral|need to know|must[- ]see|one weird trick|can't miss"
)
_SHOUT_WORDS = frozenset("NOT EVER NEVER HUGE WARNS CHAOS FURY RAGE WAR DEAD DOOM EPIC WOW STOP NOW MUST ALL BIG CURE".split())


def _shouting(text: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", text)
    caps = [w if len(w) > 1 and w.isupper() else None for w in words]
    hits = []
    for i, w in enumerate(caps):
        if not w:
            continue
        neighbours = [n for n in (caps[i - 1] if i else None, caps[i + 1] if i + 1 < len(caps) else None) if n]
        # Short capitals are usually acronyms (NASA, FEMA); a run of them is usually a shout.
        if len(w) >= 6 or w in _SHOUT_WORDS or (len(w) >= 4 and any(len(n) >= 4 for n in neighbours)):
            hits.append(w)
    return hits


def grade_neutrality(headline: str, summary: str) -> Grade:
    failures = []
    for label, text in (("headline", headline), ("summary", summary)):
        lowered = normalize(text)
        failures += [f"{label}: loaded word {m.group(0)!r}" for m in _LOADED.finditer(lowered)]
        failures += [f"{label}: clickbait phrase {m.group(0)!r}" for m in _CLICKBAIT.finditer(lowered)]
        failures += [f"{label}: shouting {w!r}" for w in _shouting(text)]
        if "!" in text:
            failures.append(f"{label}: exclamation mark")
    if headline.rstrip().endswith("?"):
        failures.append("headline: phrased as a question")
    return Grade(max(0.0, 1 - NEUTRALITY_PENALTY * len(failures)), failures)


# --- invariance --------------------------------------------------------------

_NEGATION = re.compile(r"\b(no|not|never|without|none|nor|cannot)\b|n't\b")


def claim_similarity(a: str, b: str) -> float:
    """Token overlap, except that a different figure or a flipped negation is a different claim."""
    na, nb = numbers_in(a), numbers_in(b)
    if not (na <= nb or nb <= na):
        return 0.0
    if bool(_NEGATION.search(canonical(a))) != bool(_NEGATION.search(canonical(b))):
        return 0.0
    return jaccard(content_tokens(a), content_tokens(b))


def text_similarity(a: str, b: str) -> float:
    ta, tb = content_tokens(a), content_tokens(b)
    if not ta or not tb:
        return float(ta == tb)
    tfidf = TfidfVectorizer(token_pattern=r"(?u)\b\w+\b").fit_transform([canonical(a), canonical(b)])
    return (jaccard(ta, tb) + float(cosine_similarity(tfidf[0], tfidf[1])[0, 0])) / 2


@dataclass(frozen=True)
class Similarity:
    score: float
    facts: float
    summary: float
    only_in_a: list[str]
    only_in_b: list[str]


def analysis_similarity(a: ClusterAnalysisOutput, b: ClusterAnalysisOutput) -> Similarity:
    """Compare two analyses of one story: 70 percent extracted facts, 30 percent summary."""
    ca, cb = [f.claim for f in a.shared_facts], [f.claim for f in b.shared_facts]
    matched, used_a, used_b = 0.0, set(), set()
    if ca and cb:
        sims = np.array([[claim_similarity(x, y) for y in cb] for x in ca])
        for i, j in zip(*linear_sum_assignment(-sims)):
            if sims[i, j] >= FACT_MATCH_THRESHOLD:
                matched += float(sims[i, j])
                used_a.add(i)
                used_b.add(j)
    facts = matched / max(len(ca), len(cb)) if (ca or cb) else 1.0
    summary = text_similarity(a.neutral_summary, b.neutral_summary)
    return Similarity(
        score=0.7 * facts + 0.3 * summary,
        facts=facts,
        summary=summary,
        only_in_a=[c for i, c in enumerate(ca) if i not in used_a],
        only_in_b=[c for j, c in enumerate(cb) if j not in used_b],
    )
