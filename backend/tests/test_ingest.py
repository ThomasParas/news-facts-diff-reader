import threading
import time
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from app.config import Settings
from app.db import Database
from app.ingest import feeds as feeds_module
from app.ingest.cleaner import extract_article, html_to_text
from app.ingest.feeds import PoliteFetcher, sync_feeds
from app.models import Article, FeedSource

LONG = "The council voted 9-2 to approve the plan on Tuesday after a long hearing. " * 12


def rss(items):
    now = format_datetime(datetime.now(UTC))
    body = "".join(
        f"<item><title>{t}</title><link>{link}</link><description><![CDATA[{d}]]></description><pubDate>{now}</pubDate></item>"
        for t, link, d in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>Test Paper</title>{body}</channel></rss>'


@pytest.fixture
def db(tmp_path):
    database = Database(f"sqlite:///{tmp_path / 't.db'}")
    database.create_all()
    return database


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """Resolve test names without a network. *.internal is private; everything else is public."""
    def resolve(host, *_args, **_kw):
        ip = "10.0.0.5" if host.endswith(".internal") else host if host[0].isdigit() else "93.184.216.34"
        return [(2, 1, 6, "", (ip, 0))]
    monkeypatch.setattr(feeds_module.socket, "getaddrinfo", resolve)


def fetcher(handler, **overrides):
    settings = Settings(feed_host_delay_seconds=0, **overrides)
    return PoliteFetcher(settings, transport=httpx.MockTransport(handler)), settings


def add_feed(session, url="https://paper.example/rss", name="Test Paper"):
    feed = FeedSource(name=name, url=url)
    session.add(feed)
    session.commit()
    return feed


def test_new_articles_are_stored_once(db):
    def handler(request):
        return httpx.Response(200, text=rss([("Vote", "https://paper.example/1", LONG)]))
    fetch, settings = fetcher(handler, feed_min_interval_minutes=0)
    with db.session() as s:
        add_feed(s)
        assert sync_feeds(s, settings, fetch)[0].new_articles == 1
        assert sync_feeds(s, settings, fetch)[0].new_articles == 0
        article = s.query(Article).one()
        assert article.outlet_name == "Test Paper" and "9-2" in article.body


def test_dead_and_broken_feeds_do_not_stop_the_others(db):
    def handler(request):
        host = request.url.host
        if host == "dead.example":
            raise httpx.ConnectTimeout("timed out")
        if host == "html.example":
            return httpx.Response(200, text="<html><body>Not a feed</body></html>")
        if host == "gone.example":
            return httpx.Response(404)
        return httpx.Response(200, text=rss([("Vote", "https://ok.example/1", LONG)]))
    fetch, settings = fetcher(handler)
    with db.session() as s:
        for host in ("dead", "html", "gone", "ok"):
            add_feed(s, f"https://{host}.example/rss", host)
        results = {r.feed_name: r for r in sync_feeds(s, settings, fetch)}
        assert [results[n].status for n in ("dead", "html", "gone", "ok")] == ["error", "error", "error", "ok"]
        assert s.query(FeedSource).filter_by(name="dead").one().last_error


def test_requests_are_polite(db):
    seen = []

    def handler(request):
        seen.append(request)
        if request.headers.get("if-none-match") == '"abc"':
            return httpx.Response(304)
        return httpx.Response(200, text=rss([]) , headers={"etag": '"abc"'})
    fetch, settings = fetcher(handler, feed_min_interval_minutes=0)
    with db.session() as s:
        add_feed(s)
        sync_feeds(s, settings, fetch)
        assert sync_feeds(s, settings, fetch)[0].status == "not_modified"
    assert "NewsFactDiffReader" in seen[0].headers["user-agent"]


def test_recently_fetched_feed_is_left_alone(db):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, text=rss([]))
    fetch, settings = fetcher(handler, feed_min_interval_minutes=15)
    with db.session() as s:
        add_feed(s)
        sync_feeds(s, settings, fetch)
        assert sync_feeds(s, settings, fetch)[0].status == "fresh"
    assert len(calls) == 1


def test_short_entries_are_completed_from_the_article_page(db):
    def handler(request):
        if request.url.path == "/rss":
            return httpx.Response(200, text=rss([("Vote", "https://paper.example/1", "Short teaser for the story today.")]))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=f"<html><body><nav>Menu</nav><article><h1>Vote</h1><p>{LONG}</p></article></body></html>")
    fetch, settings = fetcher(handler)
    with db.session() as s:
        add_feed(s)
        sync_feeds(s, settings, fetch)
        assert len(s.query(Article).one().body) > 500


def test_robots_txt_is_respected_for_article_pages(db):
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path == "/rss":
            return httpx.Response(200, text=rss([("Vote", "https://paper.example/1", "Short teaser for the story, nothing more to see here.")]))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /")
        return httpx.Response(200, text="should not be fetched")
    fetch, settings = fetcher(handler)
    with db.session() as s:
        add_feed(s)
        sync_feeds(s, settings, fetch)
        assert "Short teaser" in s.query(Article).one().body
    assert "/1" not in paths


@pytest.mark.parametrize("link", ["http://router.internal/admin", "http://127.0.0.1:8000/x", "file:///etc/passwd", "http://169.254.169.254/meta"])
def test_feed_links_cannot_reach_private_addresses(db, link):
    fetched = []

    def handler(request):
        fetched.append(request.url.host)
        return httpx.Response(200, text=rss([("Vote", link, "Short teaser for the story, nothing more to see here.")]))
    fetch, settings = fetcher(handler)
    with db.session() as s:
        add_feed(s)
        sync_feeds(s, settings, fetch)
    assert set(fetched) == {"paper.example"}


def test_redirect_to_a_private_address_is_refused():
    fetch, _ = fetcher(lambda r: httpx.Response(302, headers={"location": "http://router.internal/"}))
    with pytest.raises(ValueError, match="private"):
        fetch.get("https://paper.example/1")


def test_oversized_responses_are_refused():
    fetch, _ = fetcher(lambda r: httpx.Response(200, content=b"x" * (6 * 1024 * 1024)))
    with pytest.raises(ValueError, match="large"):
        fetch.get("https://paper.example/1")


def test_old_and_future_entries(db):
    old = format_datetime(datetime.now(UTC) - timedelta(days=60))
    future = format_datetime(datetime.now(UTC) + timedelta(days=60))
    feed_text = rss([]).replace("</channel>", "".join(
        f"<item><title>{t}</title><link>https://paper.example/{t}</link><description>{LONG}</description><pubDate>{d}</pubDate></item>"
        for t, d in (("old", old), ("future", future))) + "</channel>")
    fetch, settings = fetcher(lambda r: httpx.Response(200, text=feed_text))
    with db.session() as s:
        add_feed(s)
        sync_feeds(s, settings, fetch)
        article = s.query(Article).one()
        assert article.headline == "future"
        assert article.published_at <= datetime.now(UTC)


def test_html_to_text_separates_blocks_and_drops_boilerplate():
    text = html_to_text("<p>First &amp; foremost.</p><p>Second.</p><script>x()</script><p>The post Vote appeared first on Paper.</p>")
    assert text == "First & foremost.\n\nSecond."


def test_extract_article_returns_none_for_empty_pages():
    assert extract_article("") is None
    assert extract_article("<html></html>") is None


def test_different_sites_are_fetched_at_the_same_time(db):
    both_waiting = threading.Barrier(2, timeout=3)  # breaks unless two requests are in flight together

    def handler(request):
        try:
            both_waiting.wait()
        except threading.BrokenBarrierError:
            raise httpx.ConnectTimeout("requests were not concurrent") from None
        return httpx.Response(200, text=rss([("Vote", f"https://{request.url.host}/1", LONG)]))
    fetch, settings = fetcher(handler)
    with db.session() as s:
        add_feed(s, "https://a.example/rss", "A")
        add_feed(s, "https://b.example/rss", "B")
        assert [(r.feed_name, r.new_articles) for r in sync_feeds(s, settings, fetch)] == [("A", 1), ("B", 1)]


def test_one_site_is_never_asked_faster_than_the_delay_allows(db):
    times = []

    def handler(request):
        times.append(time.monotonic())
        return httpx.Response(200, text=rss([("Vote", f"https://a.example{request.url.path}/1", LONG)]))
    settings = Settings(feed_host_delay_seconds=0.1)
    fetch = PoliteFetcher(settings, transport=httpx.MockTransport(handler))
    with db.session() as s:
        for i in range(3):
            add_feed(s, f"https://a.example/{i}", f"Section {i}")
        sync_feeds(s, settings, fetch)
    assert len(times) == 3 and all(b - a >= 0.09 for a, b in zip(times, times[1:]))


def test_an_article_listed_by_two_feeds_is_stored_once(db):
    fetch, settings = fetcher(lambda r: httpx.Response(200, text=rss([("Vote", "https://a.example/same", LONG)])))
    with db.session() as s:
        add_feed(s, "https://a.example/rss", "A")
        add_feed(s, "https://b.example/rss", "B")
        assert sum(r.new_articles for r in sync_feeds(s, settings, fetch)) == 1
