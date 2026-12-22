import pytest

from app.analysis.verification import locate_quote
from app.evals.graders import (
    SingleSourceClaim,
    analysis_similarity,
    fact_recall,
    grade_multi_source,
    grade_neutrality,
    grade_number_grounding,
    grade_quotes,
)

W, T, B = "Meridian Wire", "The Daily Blare", "Commerce Ledger"


# --- verbatim quote matching -------------------------------------------------

def test_exact_quote_is_located_at_its_offsets():
    body = "The council voted 9-2 to approve it."
    start, end = locate_quote(body, "voted 9-2 to approve")
    assert body[start:end] == "voted 9-2 to approve"


def test_match_ignores_case_and_whitespace():
    body = "The council\n  voted   9-2 to approve it."
    start, end = locate_quote(body, "THE COUNCIL VOTED 9-2")
    assert body[start:end] == "The council\n  voted   9-2"


def test_match_ignores_typographic_quotes_and_dashes():
    body = "It’s a “once-in-a-lifetime” deal — truly"
    assert locate_quote(body, 'It\'s a "once-in-a-lifetime" deal - truly') is not None


def test_trailing_sentence_punctuation_on_the_quote_is_ignored():
    assert locate_quote("Work begins in March, officials said", "Work begins in March.") is not None


@pytest.mark.parametrize("quote", [
    "the council agreed to back the bond",  # paraphrase
    "",
    "   ",
    "the",  # present in any article, so it is evidence of nothing
])
def test_unusable_quotes_are_rejected(quote):
    assert locate_quote("The council voted to approve the bond", quote) is None


@pytest.mark.parametrize("quote", ["a cost of $4", "a cost of $4.5", "a cost of $4.5 mill"])
def test_quote_cannot_stop_inside_a_number_or_word(quote):
    assert locate_quote("It has a cost of $4.52 million today", quote) is None


def test_quote_cannot_start_inside_a_number():
    assert locate_quote("It took 1,480 million years", "480 million years") is None


def test_later_valid_occurrence_is_found_after_an_invalid_one():
    body = "It has a cost of $40 now. It had a cost of $4 then."
    start, _ = locate_quote(body, "a cost of $4")
    assert start > 20


# --- quote grounding ---------------------------------------------------------

def test_quote_rate_counts_only_real_quotes(articles, make_output):
    out = make_output([("Bond approved.", [
        ("a1", W, "approve a $480 million bond"),
        ("a2", T, "the council backed a bond worth $480 million"),
    ])])
    grade = grade_quotes(out, articles)
    assert grade.score == 0.5
    assert len(grade.failures) == 1 and "a2" in grade.failures[0]


def test_real_quote_attributed_to_the_wrong_article_fails(articles, make_output):
    out = make_output([("Jobs.", [("a1", W, "will support 3,200 jobs")])])
    assert grade_quotes(out, articles).score == 0


def test_real_quote_attributed_to_the_wrong_outlet_fails(articles, make_output):
    out = make_output([("Jobs.", [("a3", W, "will support 3,200 jobs")])])
    assert grade_quotes(out, articles).score == 0


def test_unknown_article_id_fails(articles, make_output):
    out = make_output([("Jobs.", [("zzz", B, "will support 3,200 jobs")])])
    assert grade_quotes(out, articles).score == 0


def test_output_without_facts_does_not_score_as_perfect(articles, make_output):
    out = make_output([])
    assert grade_quotes(out, articles).score == 0
    assert grade_multi_source(out, articles, []).score == 0


# --- multi-source support ----------------------------------------------------

def test_fact_with_two_verified_outlets_passes(articles, make_output):
    out = make_output([("The bond is $480 million.", [
        ("a1", W, "approve a $480 million bond"), ("a3", B, "The $480 million bond")])])
    assert grade_multi_source(out, articles, []).score == 1


def test_two_quotes_from_one_outlet_are_not_multi_source(articles, make_output):
    out = make_output([("The bond passed.", [
        ("a1", W, "approve a $480 million bond"), ("a1", W, "The council voted 9-2")])])
    assert grade_multi_source(out, articles, []).score == 0


def test_fabricated_quote_does_not_count_as_support(articles, make_output):
    out = make_output([("The bond is $480 million.", [
        ("a1", W, "approve a $480 million bond"), ("a3", B, "a bond that nobody ever described")])])
    assert grade_multi_source(out, articles, []).score == 0


def test_smuggled_single_source_claim_is_caught_even_with_two_citations(articles, make_output):
    single = [SingleSourceClaim(claim="Builders say the bond supports 3,200 jobs.", markers=["3,200"], article_id="a3")]
    out = make_output([("The project will support 3,200 jobs.", [
        ("a1", W, "approve a $480 million bond"), ("a3", B, "will support 3,200 jobs")])])
    grade = grade_multi_source(out, articles, single)
    assert grade.score == 0
    assert "single-source" in grade.failures[0]


def test_single_outlet_cluster_does_not_require_two_outlets(articles, make_output):
    out = make_output([("The council voted on the bond.", [("a1", W, "The council voted 9-2")])])
    assert grade_multi_source(out, articles[:1], []).score == 1


# --- number grounding --------------------------------------------------------

def test_invented_number_in_summary_is_flagged(articles, make_output):
    out = make_output([], summary="The council approved a $520 million bond.")
    grade = grade_number_grounding(out, articles)
    assert grade.score == 0
    assert "520" in grade.failures[0]


def test_numbers_match_across_formats(articles, make_output):
    out = make_output([], headline="Bond to support 3200 jobs", summary="The vote was nine to two on a $480 million bond.")
    assert grade_number_grounding(out, articles).score == 1


# --- neutrality --------------------------------------------------------------

@pytest.mark.parametrize("headline", [
    "Mayor SLAMS rival over budget",
    "Council approves bond!",
    "You won't believe what the council did",
    "SHOCKING VOTE at city hall",
    "Is this the end of the suburbs?",
    "Rival destroys mayor in debate",
])
def test_clickbait_headlines_lose_points(headline):
    assert grade_neutrality(headline, "The council approved a bond.").score < 1


@pytest.mark.parametrize("headline", [
    "NASA and FEMA review flood maps",
    "UK and EU agree fishing limits",
    "Council approves $480 million bond",
])
def test_plain_headlines_keep_full_score(headline):
    assert grade_neutrality(headline, "The vote was 9-2.").score == 1


# --- invariance similarity ---------------------------------------------------

def test_identical_outputs_are_fully_similar(make_output):
    out = make_output([("The bond is $480 million.", [])])
    assert analysis_similarity(out, out).score == pytest.approx(1)


def test_fact_order_does_not_matter(make_output):
    a = make_output([("The bond is $480 million.", []), ("Work begins in March.", [])])
    b = make_output([("Work begins in March.", []), ("The bond is $480 million.", [])])
    assert analysis_similarity(a, b).facts == pytest.approx(1)


def test_changed_number_is_a_different_fact(make_output):
    a = make_output([("The council approved a bond worth $480 million.", [])])
    b = make_output([("The council approved a bond worth $840 million.", [])])
    result = analysis_similarity(a, b)
    assert result.facts == 0
    assert result.only_in_a and result.only_in_b


def test_dropped_fact_lowers_similarity_and_is_reported(make_output):
    a = make_output([("The bond is $480 million.", []), ("Work begins in March.", [])])
    b = make_output([("The bond is $480 million.", [])])
    result = analysis_similarity(a, b)
    assert result.facts == pytest.approx(0.5)
    assert result.only_in_a == ["Work begins in March."]


# --- recall ------------------------------------------------------------------

def test_recall_counts_expected_facts_that_were_found(make_output):
    out = make_output([("The bond totals $480 million.", [])])
    grade = fact_recall(out, [("Bond is $480 million.", ["480 million"]), ("Starts in March.", ["march"])])
    assert grade.score == 0.5
    assert "March" in grade.failures[0]
