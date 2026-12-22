"""Text helpers shared by the citation verifier and the eval graders."""
from __future__ import annotations

import re
import unicodedata

_CHAR_MAP = {
    **dict.fromkeys("‘’‚‛′`´", "'"),
    **dict.fromkeys("“”„‟″«»", '"'),
    **dict.fromkeys("‐‑‒–—―−", "-"),
}
_ZERO_WIDTH = set("\u200b\u200c\u200d\u2060\ufeff\u00ad")

# "one" is left out: it is far more often a pronoun than a quantity.
_NUMBER_WORDS = {
    "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
}
_NUMBER_WORD_RE = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\b")
_NUMBER_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")

# Negations are deliberately absent: "no deaths" and "deaths" are different facts.
STOPWORDS = frozenset(
    "a an the and or of to in on at by for from with as is are was were be been being it its this that "
    "these those their his her they he she will would has have had about said says than which who".split()
)


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Normalize case, whitespace, quotes and dashes.

    Also returns, for every output character, the index it came from, so a match in the
    normalized text can be reported as a span of the original.
    """
    out: list[str] = []
    index: list[int] = []
    for i, raw in enumerate(text):
        if raw in _ZERO_WIDTH:
            continue
        if raw.isspace():
            if out and out[-1] != " ":
                out.append(" ")
                index.append(i)
            continue
        mapped = _CHAR_MAP.get(raw) or unicodedata.normalize("NFKC", raw).casefold()
        for ch in mapped:
            if ch.isspace():
                continue
            out.append(ch)
            index.append(i)
    return "".join(out), index


def normalize(text: str) -> str:
    return normalize_with_map(text)[0].strip()


def canonical(text: str) -> str:
    """Normalize further for comparing claims: digits for number words, no thousands separators."""
    text = normalize(text).replace("%", " percent")
    text = _NUMBER_WORD_RE.sub(lambda m: _NUMBER_WORDS[m.group(1)], text)
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    return re.sub(r"\s+", " ", text)


def numbers_in(text: str) -> set[str]:
    return {f"{float(n.replace(',', '')):g}" if len(n) < 7 else n.replace(",", "")
            for n in _NUMBER_RE.findall(canonical(text))}


def content_tokens(text: str) -> set[str]:
    words = re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+", canonical(text))
    return {w for w in words if w not in STOPWORDS}


def shared_wording(claim: str, quote: str) -> float:
    """How much wording the claim and the quote share, from 0 to 1.

    Measured against the shorter of the two, because a short quote cannot repeat a long claim. Words
    match on their first five letters, so "restrict" and "restrictions" count as the same.
    """
    claim_words, quote_words = ({w[:5] for w in content_tokens(text) if len(w) > 1 or w.isdigit()} for text in (claim, quote))
    return len(claim_words & quote_words) / min(len(claim_words), len(quote_words)) if claim_words and quote_words else 0.0


def jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def contains_term(text: str, term: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(canonical(term))}(?!\w)", canonical(text)) is not None
