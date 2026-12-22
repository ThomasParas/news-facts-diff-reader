from __future__ import annotations

import re

import trafilatura
from lxml import etree
from lxml import html as lxml_html

_BLOCKS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "tr", "section", "article", "ul", "ol"}
_DROP = {"script", "style", "noscript", "iframe", "form", "nav", "footer", "aside", "figure", "svg", "button"}
_BOILERPLATE = re.compile(
    r"^(?:advertisement|share this.*|read (?:more|also).*|continue reading.*|related(?: articles)?:?.*|"
    r"(?:sign up|subscribe) (?:for|to) .*|the post .* appeared first on .*|all rights reserved.*|©.*|follow us on .*)$",
    re.I,
)


def normalize_text(text: str) -> str:
    """Tidy whitespace and drop boilerplate lines, keeping paragraphs apart."""
    lines = (re.sub(r"[^\S\n]+", " ", line).strip() for line in text.replace("\r", "\n").split("\n"))
    return "\n\n".join(line for line in lines if line and not _BOILERPLATE.match(line))


def html_to_text(fragment: str) -> str:
    """Convert a feed entry's HTML snippet to plain text."""
    if not fragment.strip():
        return ""
    try:
        root = lxml_html.fromstring(f"<div>{fragment}</div>")
    except (etree.ParserError, ValueError):
        return normalize_text(re.sub(r"<[^>]+>", " ", fragment))
    parts: list[str] = []

    def walk(node) -> None:
        if isinstance(node.tag, str) and node.tag not in _DROP:
            if node.tag in _BLOCKS:
                parts.append("\n")
            parts.append(node.text or "")
            for child in node:
                walk(child)
            if node.tag in _BLOCKS:
                parts.append("\n")
        parts.append(node.tail or "")

    walk(root)
    return normalize_text("".join(parts))


def extract_article(page: str) -> str | None:
    """Pull the main text out of a full article page."""
    if not page.strip():
        return None
    text = trafilatura.extract(page, include_comments=False, include_tables=False, favor_precision=True)
    return normalize_text(text) or None if text else None
