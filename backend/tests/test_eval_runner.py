import json

import pytest

from app.config import Settings
from app.evals import runner
from app.evals.fixtures_loader import load_fixtures
from app.evals.report import EvalConfig, comparison_markdown
from app.evals.runner import run_suite
from app.llm.base import LLMError
from app.llm.providers import MockProvider


class CountingMock(MockProvider):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def generate(self, request):
        self.calls += 1
        return super().generate(request)


@pytest.fixture(scope="module")
def reports():
    return {v: run_suite(MockProvider(), EvalConfig(prompt_version=v)) for v in ("v1_basic", "v2_evidence_locked")}


def test_ground_truth_passes_its_own_graders(reports):
    """v2's mock replays the fixtures' answers, so any failure here is a fixture or grader bug."""
    v2 = reports["v2_evidence_locked"]
    assert len(v2.cases) == 15
    assert [c.failures for c in v2.cases if not c.passed] == []
    assert v2.summary.fact_recall == 1


def test_v1_shows_every_kind_of_flaw(reports):
    s = reports["v1_basic"].summary
    assert s.pass_rate < 1
    for metric in ("quote_exact_rate", "multi_source_rate", "neutrality_score", "number_grounding_rate",
                   "outlet_swap_invariance", "order_shuffle_invariance"):
        assert getattr(s, metric) < 1, metric
    assert s.pass_rate > 0


def test_v2_outlet_invariance_is_labelled_as_guaranteed_not_measured(reports):
    v2 = reports["v2_evidence_locked"]
    assert all(c.outlet_variant.by_construction for c in v2.cases)
    assert v2.summary.outlet_cases_measured == 0
    v1 = reports["v1_basic"]
    assert not any(c.outlet_variant.by_construction for c in v1.cases)
    assert v1.summary.outlet_cases_measured == 15


def test_identical_prompts_are_not_sent_twice():
    mock = CountingMock()
    run_suite(mock, EvalConfig(prompt_version="v2_evidence_locked", limit=2))
    assert mock.calls == 4  # base and shuffled order; the masked prompt is the base prompt
    mock = CountingMock()
    run_suite(mock, EvalConfig(prompt_version="v1_basic", limit=2))
    assert mock.calls == 6


def test_repeat_baseline_adds_one_call_per_case():
    mock = CountingMock()
    report = run_suite(mock, EvalConfig(prompt_version="v2_evidence_locked", limit=2, repeat_baseline=True))
    assert mock.calls == 6
    assert report.summary.repeat_stability == 1


def test_swap_mode_and_judge_run_offline():
    report = run_suite(MockProvider(), EvalConfig(prompt_version="v1_basic", outlet_mode="swap", judge=True, limit=3))
    assert all(c.outlet_variant.judge_equivalent is not None for c in report.cases)


def test_a_failing_case_does_not_stop_the_run_or_vanish_from_the_pass_rate():
    class Flaky(MockProvider):
        n = 0

        def generate(self, request):
            Flaky.n += 1
            if Flaky.n == 1:
                raise LLMError("bad json", kind="schema", cost_usd=0)
            return super().generate(request)

    report = run_suite(Flaky(), EvalConfig(prompt_version="v2_evidence_locked", limit=2))
    assert report.cases[0].error and not report.cases[0].schema_valid
    assert report.summary.pass_rate == 0.5
    assert report.summary.schema_valid_rate == 0.5
    assert report.summary.errored_cases == 1


def test_mock_reports_are_marked_as_scripted(reports):
    report = reports["v1_basic"]
    assert report.scripted
    assert "scripted" in comparison_markdown(list(reports.values())).lower()


def test_report_survives_a_json_round_trip(reports):
    r = reports["v1_basic"]
    assert type(r).model_validate_json(r.model_dump_json()) == r


# --- CLI ---------------------------------------------------------------------

def test_cli_writes_a_comparison(tmp_path, capsys):
    assert runner.main(["--prompt", "both", "--out", str(tmp_path)]) == 0
    assert "v1_basic" in capsys.readouterr().out
    assert len(json.loads((tmp_path / "report.json").read_text())) == 2
    assert "v2_evidence_locked" in (tmp_path / "report.md").read_text()


def test_cli_refuses_paid_provider_when_locked(capsys, tmp_path):
    assert runner.main(["--provider", "anthropic", "--max-cost", "1", "--out", str(tmp_path)]) == 2
    assert "ALLOW_PAID_API_RUNS" in capsys.readouterr().err


def test_cli_refuses_paid_provider_without_a_cap(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "get_settings", lambda: Settings(allow_paid_api_runs=True, anthropic_api_key="x"))
    assert runner.main(["--provider", "anthropic", "--out", str(tmp_path)]) == 2
    assert "--max-cost" in capsys.readouterr().err


def test_cli_ignores_paid_provider_from_the_environment(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(runner, "get_settings", lambda: Settings(llm_provider="anthropic", allow_paid_api_runs=True))
    assert runner.main(["--limit", "1", "--out", str(tmp_path)]) == 0
    assert "mock" in capsys.readouterr().out


def test_dry_run_makes_no_calls(monkeypatch, capsys):
    monkeypatch.setattr(runner, "run_suite", lambda *a, **k: pytest.fail("called"))
    assert runner.main(["--provider", "anthropic", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "75 calls" in out and "$" in out


def test_fixture_corpus_meets_the_spec():
    stories = load_fixtures()
    assert len(stories) == 15
    for s in stories:
        assert 3 <= len(s.articles) <= 4
        assert len({a.outlet_name for a in s.articles}) == len(s.articles)
        assert s.expected_shared_facts and s.single_source_only_claims and any(s.known_loaded_terms.values())
