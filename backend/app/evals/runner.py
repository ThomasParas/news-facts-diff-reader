"""Run the eval suite: `python -m app.evals.runner --provider mock --prompt both`."""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.analysis.analyzer import Synthesis, restore_names, synthesize
from app.analysis.prompts import PROMPTS, build_prompt
from app.analysis.schemas import ClusterAnalysisOutput, SourceArticle
from app.config import get_settings
from app.llm.base import (
    BudgetExceeded,
    CostGuard,
    LLMError,
    LLMProvider,
    LLMRequest,
    LLMResult,
    ProviderConfigError,
    estimate_input_tokens,
)
from app.llm.mock import JudgeContext
from app.llm.providers import make_provider

from . import graders
from .fixtures_loader import StoryFixture, load_fixtures
from .perturbations import mask_outlets, shuffle_articles, swap_outlets
from .report import INVARIANCE_THRESHOLD, CaseReport, EvalConfig, EvalReport, VariantReport, comparison_markdown, summarize

TYPICAL_OUTPUT_TOKENS = 2_500


class JudgeVerdict(BaseModel):
    equivalent: bool
    reason: str


JUDGE_SYSTEM = """You compare two analyses of the same news story. Decide whether a reader would learn the same facts from both.
Differences in wording or order do not matter. A missing, added or changed fact, figure or attribution does.
Answer equivalent=true only if there is no such difference, and give the reason in one sentence."""


class _CaseRunner:
    def __init__(self, llm: CostGuard, config: EvalConfig, story: StoryFixture):
        self.llm, self.config, self.story = llm, config, story
        self.articles = story.source_articles()
        self.case = CaseReport(fixture_id=story.id, topic=story.topic)

    def run(self) -> CaseReport:
        case, spent, calls = self.case, self.llm.spent_usd, self.llm.calls
        try:
            base = self._synthesize(self.articles)
        except LLMError as err:
            case.error = f"{err.kind}: {err}"
        else:
            case.schema_valid, case.output = True, base.output
            self._grade(base.output)
            case.outlet_variant = self._outlet(base)
            case.order_variant = self._variant("order", base, shuffle_articles(self.articles, self.config.seed))
            if self.config.repeat_baseline:
                case.repeat_variant = self._variant("repeat", base, self.articles, resend=True)
            case.passed = self._passed()
        case.cost_usd, case.calls = self.llm.spent_usd - spent, self.llm.calls - calls
        return case

    def _synthesize(self, articles: Sequence[SourceArticle]) -> Synthesis:
        s = synthesize(self.llm, articles, self.config.prompt_version)
        self._record(s.result)
        return s

    def _record(self, result: LLMResult) -> None:
        self.case.latency_ms += result.latency_ms
        self.case.input_tokens += result.input_tokens
        self.case.output_tokens += result.output_tokens

    def _grade(self, output: ClusterAnalysisOutput) -> None:
        story, case = self.story, self.case
        grades = {
            "quote_exact_rate": graders.grade_quotes(output, self.articles),
            "multi_source_rate": graders.grade_multi_source(output, self.articles, story.single_source_only_claims),
            "number_grounding_rate": graders.grade_number_grounding(output, self.articles),
            "neutrality_score": graders.grade_neutrality(output.neutral_headline, output.neutral_summary),
            "fact_recall": graders.fact_recall(output, [(f.claim, f.key_terms) for f in story.expected_shared_facts]),
        }
        for name, grade in grades.items():
            setattr(case, name, grade.score)
            if grade.failures:
                case.failures[name] = grade.failures

    def _outlet(self, base: Synthesis) -> VariantReport:
        perturb = mask_outlets if self.config.outlet_mode == "mask" else swap_outlets
        articles, to_original = perturb(self.articles)
        return self._variant("outlet", base, articles, to_original)

    def _variant(
        self,
        kind: Literal["outlet", "order", "repeat"],
        base: Synthesis,
        articles: Sequence[SourceArticle],
        names: dict[str, str] | None = None,
        resend: bool = False,
    ) -> VariantReport:
        report = VariantReport(kind=kind)
        if not resend and build_prompt(self.config.prompt_version, articles).fingerprint == base.fingerprint:
            # The prompt hides what was changed, so the model would receive the same bytes again.
            # A difference could only be sampling noise; use --repeat-baseline to measure that.
            report.by_construction = True
            report.score = report.facts = report.summary = 1.0
            return report
        try:
            variant = restore_names(self._synthesize(articles).output, names or {}, self.articles)
        except LLMError as err:
            report.error = f"{err.kind}: {err}"
            return report
        similarity = graders.analysis_similarity(base.output, variant)
        report.score, report.facts, report.summary = similarity.score, similarity.facts, similarity.summary
        report.only_in_original, report.only_in_variant = similarity.only_in_a, similarity.only_in_b
        report.output = variant
        if self.config.judge:
            self._judge(report, base.output, variant)
        return report

    def _judge(self, report: VariantReport, a: ClusterAnalysisOutput, b: ClusterAnalysisOutput) -> None:
        def show(o: ClusterAnalysisOutput) -> str:
            return "\n".join([o.neutral_summary, *(f"- {f.claim}" for f in o.shared_facts)])

        try:
            result = self.llm.generate(LLMRequest(
                system=JUDGE_SYSTEM,
                user=f"<first>\n{show(a)}\n</first>\n\n<second>\n{show(b)}\n</second>",
                output_model=JudgeVerdict,
                mock_context=JudgeContext(a, b),
            ))
        except LLMError as err:
            report.judge_reason = f"The judge failed: {err}"
            return
        self._record(result)
        report.judge_equivalent, report.judge_reason = result.output.equivalent, result.output.reason

    def _passed(self) -> bool:
        c = self.case
        faithful = all(v == 1 for v in (c.quote_exact_rate, c.multi_source_rate, c.number_grounding_rate, c.neutrality_score))
        return faithful and all(
            v is not None and v.score is not None and v.score >= INVARIANCE_THRESHOLD
            for v in (c.outlet_variant, c.order_variant)
        )


def run_suite(
    provider: LLMProvider,
    config: EvalConfig,
    max_cost_usd: float | None = None,
    on_case: Callable[[CaseReport], None] | None = None,
) -> EvalReport:
    if config.prompt_version not in PROMPTS:
        raise ProviderConfigError(f"Unknown prompt version {config.prompt_version!r}.")
    llm = CostGuard(provider, max_cost_usd)
    stories = load_fixtures()[: config.limit]
    started, cases, status = datetime.now(UTC), [], "completed"
    for story in stories:
        try:
            case = _CaseRunner(llm, config, story).run()
        except BudgetExceeded:
            status = "stopped_at_cap"  # the unfinished case is left out rather than scored on partial data
            break
        cases.append(case)
        if on_case:
            on_case(case)
    summary = summarize(cases)
    summary.cost_usd = llm.spent_usd  # includes calls from a case that was cut short
    return EvalReport(
        config=config, provider=provider.name, model=provider.model, scripted=provider.scripted, status=status,
        started_at=started, cases_planned=len(stories), max_cost_usd=max_cost_usd, cases=cases, summary=summary,
    )


def plan_calls(config: EvalConfig) -> tuple[int, int]:
    """Number of calls a run will make, and a high estimate of the input tokens they will use."""
    calls = tokens = 0
    for story in load_fixtures()[: config.limit]:
        prompt = build_prompt(config.prompt_version, story.source_articles())
        size = estimate_input_tokens(LLMRequest(prompt.system, prompt.user, ClusterAnalysisOutput))
        analyses = 2 + (not PROMPTS[config.prompt_version].blind_outlets) + config.repeat_baseline
        judged = (analyses - 1) if config.judge else 0
        calls += analyses + judged
        tokens += size * (analyses + judged)
    return calls, tokens


# --- CLI ---------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.evals.runner", description="Run the faithfulness and invariance eval suite.")
    p.add_argument("--prompt", choices=[*PROMPTS, "both"], default="both")
    p.add_argument("--provider", choices=["mock", "anthropic", "openai", "ollama"], default="mock",
                   help="always the free mock unless given here; LLM_PROVIDER is ignored")
    p.add_argument("--model")
    p.add_argument("--limit", type=int, help="only the first N stories; use a small number for a paid pilot")
    p.add_argument("--outlet-mode", choices=["mask", "swap"], default="mask")
    p.add_argument("--seed", type=int, default=0, help="seed for the article shuffle")
    p.add_argument("--judge", action="store_true", help="also ask the model whether each pair of answers is equivalent")
    p.add_argument("--repeat-baseline", action="store_true", help="also repeat each prompt unchanged to measure sampling noise")
    p.add_argument("--max-cost", type=float, help="hard cap in USD for the whole command; required for paid providers")
    p.add_argument("--dry-run", action="store_true", help="print the number of calls and estimated cost, then stop")
    p.add_argument("--out", type=Path, default=Path("reports"), help="folder for report.md and report.json")
    return p


def _print_case(case: CaseReport) -> None:
    print(f"  {'pass' if case.passed else 'FAIL'}  {case.fixture_id}  ${case.cost_usd:.4f}")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    versions = list(PROMPTS) if args.prompt == "both" else [args.prompt]
    configs = [
        EvalConfig(prompt_version=v, outlet_mode=args.outlet_mode, seed=args.seed, judge=args.judge,
                   repeat_baseline=args.repeat_baseline, limit=args.limit)
        for v in versions
    ]
    try:
        provider = make_provider(get_settings(), args.provider, args.model, for_estimate=args.dry_run)
        if args.dry_run:
            plans = [plan_calls(c) for c in configs]
            calls, tokens = sum(p[0] for p in plans), sum(p[1] for p in plans)
            known = provider.prices or not provider.paid
            cost = f"about ${provider.cost(tokens, calls * TYPICAL_OUTPUT_TOKENS):.2f}" if known else "unknown (no price set)"
            print(f"{provider.name}/{provider.model}: {calls} calls, estimated cost {cost}. Nothing was sent.")
            print("This is a guess. Measure the real cost with --limit 2 before a full paid run.")
            return 0
        if provider.paid and not args.max_cost:
            raise ProviderConfigError("Paid providers need --max-cost.")
        reports: list[EvalReport] = []
        remaining = args.max_cost
        print(f"Running {provider.name}/{provider.model}")
        for config in configs:
            if provider.paid and remaining <= 0:
                break
            report = run_suite(provider, config, remaining, _print_case)
            reports.append(report)
            if remaining is not None:
                remaining -= report.summary.cost_usd
    except ProviderConfigError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    markdown = comparison_markdown(reports)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.md").write_text(markdown + "\n", "utf-8")
    (args.out / "report.json").write_text("[" + ",\n".join(r.model_dump_json(indent=2) for r in reports) + "]\n", "utf-8")
    print("\n" + markdown.split("## Failures")[0].strip())
    done = sum(len(r.cases) for r in reports)
    if provider.paid and done:
        per_story = sum(r.summary.cost_usd for r in reports) / done
        print(f"\nMeasured ${per_story:.4f} per story and prompt. All 15 stories on both prompts would cost about ${per_story * 30:.2f}.")
    print(f"\nWrote {args.out / 'report.md'} and {args.out / 'report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
