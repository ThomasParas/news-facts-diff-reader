"""Fetch RSS and Atom feeds politely: identified, rate limited, cached, and never fatal."""
from __future__ import annotations

import calendar
import hashlib
import ipaddress
import logging
import socket
import threading
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import feedparser
import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Article, FeedSource, utcnow

from .cleaner import extract_article, html_to_text

log = logging.getLogger(__name__)

MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_AGE = timedelta(days=7)
TEASER_CHARS = 600  # shorter entries are treated as teasers and completed from the article page
MIN_BODY_CHARS = 40
MAX_PARALLEL_SITES = 8


class FeedSyncResult(BaseModel):
    feed_id: int
    feed_name: str
    status: Literal["ok", "not_modified", "fresh", "error"]
    new_articles: int = 0
    error: str | None = None


@dataclass(frozen=True)
class Page:
    status: int
    content: bytes
    headers: Mapping[str, str]
    encoding: str

    @property
    def text(self) -> str:
        return self.content.decode(self.encoding, errors="replace")


def _is_public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(info[4][0].split("%")[0]).is_global for info in infos)


class PoliteFetcher:
    """HTTP GET with a user agent, timeout, size limit and a pause between requests to one host.

    Safe to share between threads: the pause holds for a host no matter which thread asks.

    Links found inside feeds are untrusted, so by default private addresses are refused, including
    after a redirect. Feed URLs the user typed in may be private: people do self-host feed bridges.
    """

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self._delay = settings.feed_host_delay_seconds
        self._agent = settings.feed_user_agent
        self._next_slot: dict[str, float] = {}
        self._lock = threading.Lock()
        self._robots: dict[str, RobotFileParser | None] = {}
        self._client = httpx.Client(
            headers={"User-Agent": self._agent}, timeout=settings.feed_timeout_seconds, transport=transport
        )

    def close(self) -> None:
        self._client.close()

    def get(self, url: str, headers: dict[str, str] | None = None, *, allow_private: bool = False) -> Page:
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.hostname:
                raise ValueError(f"unsupported address: {url}")
            if not allow_private and not _is_public(parts.hostname):
                raise ValueError(f"refusing to fetch a private or unknown address: {parts.hostname}")
            self._wait(parts.hostname)
            with self._client.stream("GET", url, headers=headers) as response:
                if response.is_redirect and "location" in response.headers:
                    url = urljoin(url, response.headers["location"])
                    # A public site must not be able to bounce the request onto the local network.
                    allow_private = allow_private and not _is_public(parts.hostname)
                    continue
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("response is too large")
                    chunks.append(chunk)
                return Page(response.status_code, b"".join(chunks), response.headers, response.encoding or "utf-8")
        raise ValueError("too many redirects")

    def allowed_by_robots(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser: RobotFileParser | None = None
            page = self.get(f"{origin}/robots.txt")
            if page.status == 200:
                parser = RobotFileParser()
                parser.parse(page.text.splitlines())
            self._robots[origin] = parser
        parser = self._robots[origin]
        return parser is None or parser.can_fetch(self._agent, url)

    def _wait(self, host: str) -> None:
        with self._lock:  # reserve a time slot, then sleep without holding up other hosts
            now = time.monotonic()
            slot = max(now, self._next_slot.get(host, now))
            self._next_slot[host] = slot + self._delay
        time.sleep(slot - now)


def article_id(url: str) -> str:
    return "art_" + hashlib.sha256(url.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class FeedState:
    """What a worker thread needs to know about a feed. Database objects stay on the main thread."""
    id: int
    name: str
    url: str
    etag: str | None
    last_modified: str | None


@dataclass
class Fetched:
    status: Literal["ok", "not_modified", "fresh", "error"]
    articles: list[dict]
    etag: str | None = None
    last_modified: str | None = None
    error: str | None = None


def sync_feeds(session: Session, settings: Settings, fetcher: PoliteFetcher) -> list[FeedSyncResult]:
    """Update every feed: different sites in parallel, feeds of one site one after another."""
    feeds = session.query(FeedSource).order_by(FeedSource.id).all()
    known = {id_ for (id_,) in session.query(Article.id)}
    due_before = utcnow() - timedelta(minutes=settings.feed_min_interval_minutes)
    fetched: dict[int, Fetched] = {}
    by_site: dict[str, list[FeedState]] = {}
    for f in feeds:
        if f.last_fetched_at and not f.last_error and f.last_fetched_at > due_before:
            fetched[f.id] = Fetched("fresh", [])
        else:
            by_site.setdefault(urlsplit(f.url).hostname or "", []).append(FeedState(f.id, f.name, f.url, f.etag, f.last_modified))

    def fetch_site(site: list[FeedState]) -> dict[int, Fetched]:
        return {feed.id: _fetch(settings, fetcher, feed, known) for feed in site}

    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_SITES) as pool:
        for site_results in pool.map(fetch_site, by_site.values()):
            fetched.update(site_results)

    results = []
    for feed in feeds:
        got, added = fetched[feed.id], 0
        for article in got.articles:
            if article["id"] not in known:  # another feed may have brought it in this same update
                known.add(article["id"])
                session.add(Article(feed_id=feed.id, outlet_name=feed.name, **article))
                added += 1
        if got.status != "fresh":
            feed.last_error, feed.last_fetched_at = got.error, utcnow()
        if got.status == "ok":
            feed.etag, feed.last_modified = got.etag, got.last_modified
        results.append(FeedSyncResult(feed_id=feed.id, feed_name=feed.name, status=got.status, new_articles=added, error=got.error))
    session.commit()
    return results


def _fetch(settings: Settings, fetcher: PoliteFetcher, feed: FeedState, known: set[str]) -> Fetched:
    try:
        return _fetch_or_raise(settings, fetcher, feed, known)
    except Exception as err:  # one broken feed must never stop the rest
        if not isinstance(err, (httpx.HTTPError, ValueError)):
            log.exception("Unexpected error while syncing %s", feed.url)
        return Fetched("error", [], error=str(err) or type(err).__name__)


def _fetch_or_raise(settings: Settings, fetcher: PoliteFetcher, feed: FeedState, known: set[str]) -> Fetched:
    headers = {}
    if feed.etag:
        headers["If-None-Match"] = feed.etag
    if feed.last_modified:
        headers["If-Modified-Since"] = feed.last_modified
    page = fetcher.get(feed.url, headers, allow_private=True)
    if page.status == 304:
        return Fetched("not_modified", [])
    if page.status != 200:
        raise ValueError(f"the server answered {page.status}")
    parsed = feedparser.parse(page.content, response_headers={"content-type": page.headers.get("content-type", "")})
    if not parsed.version and not parsed.entries:
        raise ValueError("this address is not an RSS or Atom feed")
    articles = [a for entry in parsed.entries[: settings.feed_max_entries] if (a := _to_article(fetcher, entry, known))]
    return Fetched("ok", articles, page.headers.get("etag"), page.headers.get("last-modified"))


def _to_article(fetcher: PoliteFetcher, entry, known: set[str]) -> dict | None:
    url, headline = entry.get("link"), html_to_text(entry.get("title", ""))
    if not url or not headline:
        return None
    id_ = article_id(url)
    if id_ in known:
        return None
    now = datetime.now(UTC)
    stamp = entry.get("published_parsed") or entry.get("updated_parsed")
    published = min(datetime.fromtimestamp(calendar.timegm(stamp), UTC), now) if stamp else now
    if now - published > MAX_AGE:
        return None
    content = entry.get("content") or [{}]
    body = max((html_to_text(content[0].get("value", "")), html_to_text(entry.get("summary", ""))), key=len)
    if len(body) < TEASER_CHARS:
        body = max(body, _full_text(fetcher, url) or "", key=len)
    if len(body) < MIN_BODY_CHARS:
        return None
    return {"id": id_, "url": url, "headline": headline, "body": body, "published_at": published}


def _full_text(fetcher: PoliteFetcher, url: str) -> str | None:
    """Best effort: if the page cannot be fetched, the feed's own teaser is used."""
    try:
        if not fetcher.allowed_by_robots(url):
            return None
        page = fetcher.get(url)
        return extract_article(page.text) if page.status == 200 else None
    except (httpx.HTTPError, ValueError, LookupError) as err:
        log.info("Could not fetch %s: %s", url, err)
        return None
