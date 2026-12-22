import os

# Tests must never pick up a developer's .env and reach a paid provider.
os.environ["NFD_DISABLE_ENV_FILE"] = "1"
for name in ("LLM_PROVIDER", "LLM_MODEL", "ALLOW_PAID_API_RUNS", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
    os.environ.pop(name, None)

import pytest

from app.analysis.schemas import (
    ClusterAnalysisOutput,
    EvidenceSpan,
    OutletFraming,
    SharedFact,
    SourceArticle,
)


@pytest.fixture
def articles() -> list[SourceArticle]:
    return [
        SourceArticle("a1", "Meridian Wire", "Council approves bond", "The council voted 9-2 to approve a $480 million bond.  Construction begins in March."),
        SourceArticle("a2", "The Daily Blare", "Council SOAKS taxpayers!", "Furious crowds told The Daily Blare the “$480 million bond” is a disgrace. Work begins in March."),
        SourceArticle("a3", "Commerce Ledger", "Bond unlocks growth", "The $480 million bond will support 3,200 jobs, builders said."),
    ]


@pytest.fixture
def make_output():
    def build(facts, headline="Council approves bond", summary="The council approved a bond."):
        """facts: list of (claim, [(article_id, outlet, quote), ...])"""
        return ClusterAnalysisOutput(
            neutral_headline=headline,
            neutral_summary=summary,
            shared_facts=[
                SharedFact(
                    claim=claim,
                    supporting_outlets=sorted({o for _, o, _ in ev}),
                    evidence=[EvidenceSpan(article_id=a, outlet_name=o, verbatim_quote=q) for a, o, q in ev],
                )
                for claim, ev in facts
            ],
            disputed_or_single_source_claims=[],
            outlet_framings=[
                OutletFraming(article_id="a1", outlet_name="Meridian Wire", original_headline="Council approves bond",
                              loaded_terms=[], unique_angle="Plain report.", tone_label="matter_of_fact")
            ],
        )
    return build
