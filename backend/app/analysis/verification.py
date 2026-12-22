"""Deterministic citation checking. No model is involved in deciding whether a quote is real."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .schemas import EvidenceSpan, SharedFact, SourceArticle
from .text import normalize, normalize_with_map, shared_wording

MIN_QUOTE_WORDS = 3
# Set from saved answers to real news and the 131 correct quotes in the eval stories. See shared_wording.
MIN_SHARED_WORDING = 0.3
MIN_QUOTE_CHARS_WITHOUT_SPACES = 12  # for scripts that do not separate words


def _is_whole(text: str, start: int, end: int) -> bool:
    """True if text[start:end] does not begin or stop partway through a word or number."""
    first, last = text[start], text[end - 1]
    before, after = text[start - 1 : start], text[end : end + 1]
    if first.isalnum() and before.isalnum():
        return False
    if first.isdigit() and before in {".", ","} and text[start - 2 : start - 1].isdigit():
        return False
    if last.isalnum() and after.isalnum():
        return False
    if last.isdigit() and after in {".", ","} and text[end + 1 : end + 2].isdigit():
        return False
    return True


def locate_quote(body: str, quote: str) -> tuple[int, int] | None:
    """Return the span of `quote` in `body`, or None if it is not there verbatim.

    Case, whitespace, and typographic quotes and dashes are ignored. Quotes too short to be
    evidence of anything are rejected.
    """
    needle = normalize(quote).strip("\"' ").rstrip(".,;:!?").strip("\"' ")
    if not needle:
        return None
    if len(needle.split()) < MIN_QUOTE_WORDS and not (
        " " not in needle and not needle.isascii() and len(needle) >= MIN_QUOTE_CHARS_WITHOUT_SPACES
    ):
        return None
    haystack, index = normalize_with_map(body)
    at = haystack.find(needle)
    while at != -1:
        end = at + len(needle)
        if _is_whole(haystack, at, end):
            return index[at], index[end - 1] + 1
        at = haystack.find(needle, at + 1)
    return None


@dataclass(frozen=True)
class SpanCheck:
    ok: bool
    reason: str | None = None
    start: int | None = None
    end: int | None = None


def check_span(span: EvidenceSpan, articles: dict[str, SourceArticle]) -> SpanCheck:
    article = articles.get(span.article_id)
    if article is None:
        return SpanCheck(False, f"cites unknown article {span.article_id!r}")
    if normalize(span.outlet_name) != normalize(article.outlet_name):
        return SpanCheck(False, f"attributes {span.article_id} to {span.outlet_name!r}, not {article.outlet_name!r}")
    found = locate_quote(article.body, span.verbatim_quote)
    if found is None:
        return SpanCheck(False, f"quote is not in {span.article_id}: {span.verbatim_quote!r}")
    return SpanCheck(True, None, *found)


def check_support(claim: str, span: EvidenceSpan, articles: dict[str, SourceArticle]) -> SpanCheck:
    """A real quote that is also about the claim. This catches quotes that are off topic, not subtle misreadings."""
    check = check_span(span, articles)
    if check.ok and shared_wording(claim, span.verbatim_quote) < MIN_SHARED_WORDING:
        return SpanCheck(False, "The quote is real, but it is about something else.", check.start, check.end)
    return check


def verified_outlets(fact: SharedFact, articles: dict[str, SourceArticle]) -> set[str]:
    """Outlets with at least one real quote about this fact, read from the articles, not the model."""
    return {articles[s.article_id].outlet_name for s in fact.evidence if check_support(fact.claim, s, articles).ok}


def required_outlets(articles: Sequence[SourceArticle]) -> int:
    return min(2, len({a.outlet_name for a in articles}))
