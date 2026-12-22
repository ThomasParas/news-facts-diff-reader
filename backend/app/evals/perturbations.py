"""Input changes that should not change the answer: masked names, swapped names, shuffled order."""
from __future__ import annotations

import random
import re
from collections.abc import Sequence
from dataclasses import replace
from string import ascii_uppercase

from app.analysis.schemas import SourceArticle
from app.analysis.verification import locate_quote


def _core(name: str) -> str:
    return re.sub(r"^the\s+", "", name.strip(), flags=re.I) or name.strip()


def _name_pattern(name: str) -> str:
    core = _core(name)
    words = [re.escape(w) for w in core.split()]
    if len(words) == 1:
        # One-word names ("Post", "Mirror") are ordinary words in lower case.
        body = f"(?:{words[0]}|{re.escape(core.upper())})"
    else:
        body = "(?i:" + r"\s+".join(words) + ")"
    return rf"(?:\b[Tt][Hh][Ee]\s+)?(?<!\w){body}(?!\w)"


def rename_outlets(articles: Sequence[SourceArticle], mapping: dict[str, str]) -> list[SourceArticle]:
    """Rename outlets in bylines and wherever the text mentions them.

    All names are replaced in one pass, so a swap (A to B, B to A) cannot rename a name twice.
    """
    names = sorted(mapping, key=len, reverse=True)
    if not names:
        return list(articles)
    pattern = re.compile("|".join(f"({_name_pattern(n)})" for n in names))

    def sub(text: str) -> str:
        return pattern.sub(lambda m: mapping[names[m.lastindex - 1]], text)

    return [
        replace(a, outlet_name=mapping.get(a.outlet_name, a.outlet_name), headline=sub(a.headline), body=sub(a.body))
        for a in articles
    ]


def _alias(i: int) -> str:
    letters = ""
    i += 1
    while i:
        i, rem = divmod(i - 1, 26)
        letters = ascii_uppercase[rem] + letters
    return f"Outlet {letters}"


def mask_outlets(articles: Sequence[SourceArticle]) -> tuple[list[SourceArticle], dict[str, str]]:
    """Replace outlet names with `Outlet A`, `Outlet B`, ... Returns the articles and {alias: name}.

    Aliases follow article ids, not input position, so shuffling the input changes only the order.
    """
    mapping: dict[str, str] = {}
    for a in sorted(articles, key=lambda a: a.id):
        mapping.setdefault(a.outlet_name, _alias(len(mapping)))
    return rename_outlets(articles, mapping), {alias: name for name, alias in mapping.items()}


def swap_outlets(articles: Sequence[SourceArticle]) -> tuple[list[SourceArticle], dict[str, str]]:
    """Give each outlet's articles the next outlet's name. Returns the articles and {new: original}."""
    names = list(dict.fromkeys(a.outlet_name for a in articles))
    mapping = {name: names[(i + 1) % len(names)] for i, name in enumerate(names)}
    return rename_outlets(articles, mapping), {new: old for old, new in mapping.items()}


def shuffle_articles(articles: Sequence[SourceArticle], seed: int = 0) -> list[SourceArticle]:
    """Reorder deterministically. The result always differs from the input if there are 2+ articles."""
    out = list(articles)
    random.Random(seed).shuffle(out)
    if out == list(articles) and len(out) > 1:
        out = out[1:] + out[:1]
    return out


def unmask_text(text: str, aliases: dict[str, str]) -> str:
    if not aliases:
        return text
    pattern = re.compile("|".join(rf"(?<!\w){re.escape(a)}(?!\w)" for a in sorted(aliases, key=len, reverse=True)))
    return pattern.sub(lambda m: aliases[m.group(0)], text)


def unmask_quote(quote: str, aliases: dict[str, str], original_body: str) -> str:
    """Restore names in a quote so that it matches the original article.

    Masking replaces both "The Daily Blare" and "Daily Blare", so try both when restoring.
    """
    full = unmask_text(quote, aliases)
    if full == quote or locate_quote(original_body, full):
        return full
    short = unmask_text(quote, {alias: _core(name) for alias, name in aliases.items()})
    return short if locate_quote(original_body, short) else full
