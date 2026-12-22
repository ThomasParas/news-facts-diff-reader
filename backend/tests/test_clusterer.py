from datetime import UTC, datetime, timedelta

from app.evals.fixtures_loader import load_fixtures
from app.ingest.clusterer import ClusterItem, cluster_articles

NOW = datetime(2026, 1, 10, 12, tzinfo=UTC)


def items_from(fixtures):
    return [
        ClusterItem(a.id, a.outlet_name, a.headline, a.body, NOW - timedelta(hours=a.hours_before_latest))
        for f in fixtures for a in f.articles
    ]


def test_every_sample_story_is_recovered_exactly():
    fixtures = load_fixtures()
    got = {frozenset(c) for c in cluster_articles(items_from(fixtures))}
    assert got == {frozenset(a.id for a in f.articles) for f in fixtures}


def test_a_small_feed_still_clusters():
    fixtures = load_fixtures()[:2]
    assert len(cluster_articles(items_from(fixtures))) == 2


def test_unrelated_articles_stay_separate():
    one_each = [f.articles[0] for f in load_fixtures()]
    items = [ClusterItem(a.id, f"Outlet {i}", a.headline, a.body, NOW) for i, a in enumerate(one_each)]
    assert cluster_articles(items) == []


def test_same_story_outside_the_time_window_is_not_merged():
    f = load_fixtures()[0]
    a, b = items_from([f])[:2]
    late = ClusterItem(b.id, b.outlet_name, b.headline, b.body, NOW + timedelta(days=30))
    assert cluster_articles([a, late]) == []


def test_one_outlet_repeating_itself_is_not_a_multi_outlet_story():
    f = load_fixtures()[0]
    items = [ClusterItem(i.id, "Same Paper", i.headline, i.body, i.published_at) for i in items_from([f])]
    assert cluster_articles(items) == []


def test_empty_and_single_inputs():
    assert cluster_articles([]) == []
    assert cluster_articles(items_from(load_fixtures()[:1])[:1]) == []


def test_articles_with_no_usable_words_do_not_crash():
    items = [ClusterItem("1", "A", "the", "of", NOW), ClusterItem("2", "B", "and", "it", NOW)]
    assert cluster_articles(items) == []


def test_two_different_events_with_the_same_vocabulary_stay_separate():
    """Same beat, same week, same kind of vote: still two stories."""
    def item(id_, outlet, headline, body):
        return ClusterItem(id_, outlet, headline, body, NOW)

    items = [
        item("f1", "A", "Fairmont school board approves phone pouches",
             "The Fairmont school board voted 5-2 to require students to lock phones in pouches during the school day."),
        item("f2", "B", "Fairmont students must lock up phones",
             "Students in Fairmont must lock phones in pouches during the school day after a 5-2 school board vote."),
        item("o1", "A", "Oakdale school board closes two elementary schools",
             "The Oakdale school board voted 6-1 to close two elementary schools because of falling enrollment and a budget gap."),
        item("o2", "B", "Oakdale to shut two elementary schools",
             "Two elementary schools in Oakdale will close after a 6-1 school board vote prompted by falling enrollment."),
    ]
    assert {frozenset(c) for c in cluster_articles(items)} == {frozenset({"f1", "f2"}), frozenset({"o1", "o2"})}


def test_a_news_roundup_is_not_merged_with_a_story_it_mentions_in_passing():
    """Seen with real feeds: a daily roundup touches a topic far down and was matched on that."""
    fixture = load_fixtures()[0]
    story = items_from([fixture])[:2]
    roundup = ClusterItem(
        "roundup", "Morning Radio", "Good morning: museum reopens, and a new ferry timetable",
        "The national museum reopens today after two years of repairs to its roof and galleries. Visitors can book free tickets. "
        * 8 + story[0].body, story[0].published_at)
    assert [set(c) for c in cluster_articles([*story, roundup])] == [{i.id for i in story}]
