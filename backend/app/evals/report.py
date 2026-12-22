"""What an eval run produces: per-story results, their summary, and a Markdown comparison."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from statistics import fmean
from typing import Literal

from pydantic import BaseModel, Field

from app.analysis.schemas import ClusterAnalysisOutput

INVARIANCE_THRESHOLD = 0.8


class EvalConfig(BaseModel):
    prompt_version: str
    outlet_mode: Literal["mask", "swap"] = "mask"
    seed: int = 0
    judge: bool = False
    repeat_baseline: bool = False
    limit: int | None = Field(None, ge=1)


class VariantReport(BaseModel):
    kind: Literal["outlet", "order", "repeat"]
    score: float | None = None
    facts: float | None = None
    summary: float | None = None
    by_construction: bool = False
    only_in_original: list[str] = []
    only_in_variant: list[str] = []
    output: ClusterAnalysisOutput | None = None
    judge_equivalent: bool | None = None
    judge_reason: str | None = None
    error: str | None = None


class CaseReport(BaseModel):
    fixture_id: str
    topic: str
    passed: bool = False
    schema_valid: bool = False
    error: str | None = None
    quote_exact_rate: float | None = None
    multi_source_rate: float | None = None
    number_grounding_rate: float | None = None
    neutrality_score: float | None = None
    fact_recall: float | None = None
    failures: dict[str, list[str]] = {}
    output: ClusterAnalysisOutput | None = None
    outlet_variant: VariantReport | None = None
    order_variant: VariantReport | None = None
    repeat_variant: VariantReport | None = None
    calls: int = 0
    latency_ms: float = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0


class EvalSummary(BaseModel):
    cases: int
    pass_rate: float
    errored_cases: int
    schema_valid_rate: float
    quote_exact_rate: float | None
    multi_source_rate: float | None
    number_grounding_rate: float | None
    neutrality_score: float | None
    fact_recall: float | None
    outlet_swap_invariance: float | None
    outlet_cases_measured: int
    order_shuffle_invariance: float | None
    repeat_stability: float | None
    mean_latency_ms: float
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


class EvalReport(BaseModel):
    config: EvalConfig
    provider: str
    model: str
    scripted: bool
    status: Literal["completed", "stopped_at_cap"]
    started_at: datetime
    cases_planned: int
    max_cost_usd: float | None
    cases: list[CaseReport]
    summary: EvalSummary


def _mean(values: Iterable[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return fmean(present) if present else None


def summarize(cases: list[CaseReport]) -> EvalSummary:
    """Average the metrics over cases that produced output. Failed cases still count against the pass rate."""
    n = len(cases)
    outlet = [c.outlet_variant for c in cases if c.outlet_variant and c.outlet_variant.score is not None]
    measured = [v for v in outlet if not v.by_construction]
    return EvalSummary(
        cases=n,
        pass_rate=sum(c.passed for c in cases) / n if n else 0,
        errored_cases=sum(c.error is not None for c in cases),
        schema_valid_rate=sum(c.schema_valid for c in cases) / n if n else 0,
        quote_exact_rate=_mean(c.quote_exact_rate for c in cases),
        multi_source_rate=_mean(c.multi_source_rate for c in cases),
        number_grounding_rate=_mean(c.number_grounding_rate for c in cases),
        neutrality_score=_mean(c.neutrality_score for c in cases),
        fact_recall=_mean(c.fact_recall for c in cases),
        outlet_swap_invariance=_mean(v.score for v in (measured or outlet)),
        outlet_cases_measured=len(measured),
        order_shuffle_invariance=_mean(c.order_variant.score for c in cases if c.order_variant),
        repeat_stability=_mean(c.repeat_variant.score for c in cases if c.repeat_variant),
        mean_latency_ms=_mean(c.latency_ms / c.calls for c in cases if c.calls) or 0,
        calls=sum(c.calls for c in cases),
        input_tokens=sum(c.input_tokens for c in cases),
        output_tokens=sum(c.output_tokens for c in cases),
        cost_usd=sum(c.cost_usd for c in cases),
    )


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


ROWS: list[tuple[str, Callable[[EvalSummary], str]]] = [
    ("Stories passed", lambda s: f"{round(s.pass_rate * s.cases)} of {s.cases}"),
    ("Quotes found verbatim", lambda s: _pct(s.quote_exact_rate)),
    ("Facts backed by enough outlets", lambda s: _pct(s.multi_source_rate)),
    ("Figures found in sources", lambda s: _pct(s.number_grounding_rate)),
    ("Neutral wording", lambda s: _pct(s.neutrality_score)),
    ("Expected facts found", lambda s: _pct(s.fact_recall)),
    ("Stable when outlets change", lambda s: _pct(s.outlet_swap_invariance) + ("" if s.outlet_cases_measured else " (guaranteed)")),
    ("Stable when order changes", lambda s: _pct(s.order_shuffle_invariance)),
    ("Stable on an exact repeat", lambda s: _pct(s.repeat_stability)),
    ("Valid output", lambda s: _pct(s.schema_valid_rate)),
    ("Model calls", lambda s: str(s.calls)),
    ("Mean latency per call", lambda s: f"{s.mean_latency_ms:.0f} ms"),
    ("Cost", lambda s: f"${s.cost_usd:.4f}"),
]


def comparison_markdown(reports: Sequence[EvalReport]) -> str:
    lines = ["# Eval report", ""]
    if any(r.scripted for r in reports):
        lines += [
            "> **These scores are scripted.** The mock provider replays prepared answers, with flaws added on purpose "
            "for `v1_basic`. They show that the graders work, not how any model or prompt performs.", "",
        ]
    lines += [
        "| Metric | " + " | ".join(f"{r.config.prompt_version} ({r.model})" for r in reports) + " |",
        "|---|" + "---|" * len(reports),
    ]
    lines += [f"| {label} | " + " | ".join(show(r.summary) for r in reports) + " |" for label, show in ROWS]
    lines.append("")
    if any(r.cases and not r.summary.outlet_cases_measured for r in reports):
        lines += [
            "*Guaranteed* means the prompt hides outlet names, so changing them sends the model the same text. "
            "The score holds by design and is not a measurement of the model.", "",
        ]
    for r in reports:
        if r.status == "stopped_at_cap":
            lines += [f"**{r.config.prompt_version} stopped at its ${r.max_cost_usd:.2f} cap** after {len(r.cases)} of {r.cases_planned} stories.", ""]
        lines += [f"## Failures: {r.config.prompt_version}", ""]
        failed = [c for c in r.cases if not c.passed]
        if not failed:
            lines += ["None.", ""]
        for case in failed:
            lines += [*_failure_lines(case), ""]
    return "\n".join(lines)


def _failure_lines(case: CaseReport) -> list[str]:
    lines = [f"**{case.topic}** (`{case.fixture_id}`)"]
    if case.error:
        lines.append(f"- {case.error}")
    lines += [f"- {metric}: {message}" for metric, messages in case.failures.items() for message in messages]
    for v in (case.outlet_variant, case.order_variant):
        if v and (v.error or (v.score is not None and v.score < INVARIANCE_THRESHOLD)):
            lines.append(f"- {v.kind} change: {v.error or f'similarity {v.score:.2f}'}")
            lines += [f"  - only in original: {x}" for x in v.only_in_original]
            lines += [f"  - only after change: {x}" for x in v.only_in_variant]
    return lines
