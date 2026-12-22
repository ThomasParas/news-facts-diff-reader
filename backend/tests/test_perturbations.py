from app.analysis.schemas import SourceArticle
from app.evals.perturbations import mask_outlets, shuffle_articles, swap_outlets, unmask_text


def test_masking_replaces_names_everywhere(articles):
    masked, aliases = mask_outlets(articles)
    assert sorted(a.outlet_name for a in masked) == ["Outlet A", "Outlet B", "Outlet C"]
    text = " ".join(a.headline + a.body for a in masked)
    assert "Daily Blare" not in text
    assert aliases["Outlet B"] == "The Daily Blare"


def test_masking_catches_name_without_article_and_in_other_case():
    arts = [SourceArticle("x", "The Daily Blare", "h", "A DAILY BLARE poll. The Daily Blare's editor spoke.")]
    masked, _ = mask_outlets(arts)
    assert "blare" not in masked[0].body.lower()
    assert "Outlet A's editor" in masked[0].body


def test_masking_does_not_touch_longer_words():
    arts = [SourceArticle("x", "Post", "h", "The Post said the Postmaster was late to post it.")]
    masked, _ = mask_outlets(arts)
    assert "Postmaster" in masked[0].body
    assert "late to post it" in masked[0].body


def test_alias_depends_on_article_not_on_position(articles):
    _, forward = mask_outlets(articles)
    _, backward = mask_outlets(list(reversed(articles)))
    assert forward == backward


def test_two_articles_from_one_outlet_share_an_alias(articles):
    extra = SourceArticle("a4", "Meridian Wire", "h", "b")
    masked, aliases = mask_outlets([*articles, extra])
    assert masked[0].outlet_name == masked[3].outlet_name
    assert len(aliases) == 3


def test_masking_twice_changes_nothing(articles):
    once, _ = mask_outlets(articles)
    twice, _ = mask_outlets(once)
    assert once == twice


def test_unmask_restores_body_text(articles):
    masked, aliases = mask_outlets(articles)
    assert unmask_text(masked[1].body, aliases) == articles[1].body


def test_more_than_26_outlets_get_distinct_aliases():
    arts = [SourceArticle(f"id{i:02d}", f"Paper{i:02d}", "h", "b") for i in range(30)]
    _, aliases = mask_outlets(arts)
    assert len(aliases) == 30


def test_swap_gives_every_article_a_different_outlet(articles):
    swapped, mapping = swap_outlets(articles)
    assert {a.outlet_name for a in swapped} == {a.outlet_name for a in articles}
    assert all(s.outlet_name != a.outlet_name for s, a in zip(swapped, articles))
    assert [s.id for s in swapped] == [a.id for a in articles]
    assert mapping[swapped[0].outlet_name] == articles[0].outlet_name


def test_swap_renames_self_references_in_the_body(articles):
    swapped, _ = swap_outlets(articles)
    assert "The Daily Blare" not in swapped[1].body
    assert swapped[1].outlet_name in swapped[1].body


def test_shuffle_always_changes_order_and_keeps_articles(articles):
    for seed in range(20):
        shuffled = shuffle_articles(articles, seed)
        assert shuffled != articles
        assert sorted(a.id for a in shuffled) == ["a1", "a2", "a3"]


def test_shuffle_is_repeatable(articles):
    assert shuffle_articles(articles, 7) == shuffle_articles(articles, 7)


def test_shuffle_of_one_article_is_a_no_op(articles):
    assert shuffle_articles(articles[:1], 1) == articles[:1]
