import type { Digest, EvalCase, EvalRunDetail, EvalSummary, Status, StoryDetail } from "../api/client";

export const status: Status = {
  provider: "mock", model: "scripted-demo", paid: false, scripted: true, problem: null,
  paid_runs_allowed: false, max_cost_per_run_usd: 0.5, sample_loaded: true,
};

export const story: StoryDetail = {
  id: 1,
  published_at: "2026-01-10T12:00:00Z",
  articles: [
    { id: "a1", outlet_name: "Meridian Wire", headline: "Council approves bond", url: "https://example.com/1", published_at: "2026-01-10T10:00:00Z", is_sample: true },
    { id: "a2", outlet_name: "The Daily Blare", headline: "Taxpayers SOAKED by train splurge", url: "https://example.com/2", published_at: "2026-01-10T12:00:00Z", is_sample: true },
  ],
  analysis: {
    neutral_headline: "Council approves $480 million bond",
    neutral_summary: "The council approved a bond.",
    shared_facts: [{
      claim: "The bond is $480 million.",
      supporting_outlets: ["Meridian Wire", "The Daily Blare"],
      evidence: [
        { article_id: "a1", outlet_name: "Meridian Wire", quote: "a $480 million bond", before: "They voted to approve ", after: " on Tuesday.", verified: true, off_topic: false, reason: null },
        { article_id: "a2", outlet_name: "The Daily Blare", quote: "eye-watering $480 million bond", before: "Rammed through an ", after: "!", verified: true, off_topic: false, reason: null },
      ],
    }],
    demoted: [{ claim: "The mayor resigned.", reason: "Supporting quotes were found for 1 of 2 required outlets." }],
    single_source_claims: ["The project will support 3,200 jobs."],
    framings: [
      { article_id: "a1", outlet_name: "Meridian Wire", original_headline: "Council approves bond", loaded_terms: [], unique_angle: "Reports the vote.", tone_label: "matter_of_fact" },
      { article_id: "a2", outlet_name: "The Daily Blare", original_headline: "Taxpayers SOAKED by train splurge", loaded_terms: ["SOAKED", "eye-watering"], unique_angle: "Centers on anger.", tone_label: "alarmist" },
    ],
    warnings: [],
  },
  analysis_info: { prompt_version: "v2_evidence_locked", provider: "mock", model: "scripted-demo", scripted: true, created_at: "2026-01-10T12:00:00Z", latency_ms: 1, cost_usd: 0 },
};

export const digest: Digest = {
  day: "2026-01-10",
  days: [{ day: "2026-01-10", stories: 1 }, { day: "2026-01-09", stories: 2 }],
  pending_analysis: 0,
  stories: [{
    id: 1, analyzed: true, neutral_headline: "Council approves $480 million bond", neutral_summary: "The council approved a bond.",
    shared_facts: story.analysis!.shared_facts, original_headlines: story.articles.map((a) => a.headline),
    outlets: ["Meridian Wire", "The Daily Blare"], outlet_count: 2, published_at: "2026-01-10T12:00:00Z",
  }],
};

const summary: EvalSummary = {
  cases: 2, pass_rate: 0.5, errored_cases: 0, schema_valid_rate: 1, quote_exact_rate: 0.9, multi_source_rate: 0.8,
  number_grounding_rate: 1, neutrality_score: 1, fact_recall: 1, outlet_swap_invariance: 0.7, outlet_cases_measured: 2,
  order_shuffle_invariance: 0.95, repeat_stability: null, mean_latency_ms: 3, calls: 6, input_tokens: 10, output_tokens: 10, cost_usd: 0,
};

const output = (claims: string[]) => ({ neutral_headline: "H", neutral_summary: "S", shared_facts: claims.map((claim) => ({ claim })) });

const failing: EvalCase = {
  fixture_id: "transit", topic: "Transit funding", passed: false, error: null,
  quote_exact_rate: 0.9, multi_source_rate: 0.8, number_grounding_rate: 1, neutrality_score: 1, fact_recall: 1,
  failures: { quote_exact_rate: ["quote is not in a1: 'made up'"] },
  output: output(["Shared fact.", "Only when names are shown."]),
  outlet_variant: {
    kind: "outlet", score: 0.6, facts: 0.5, summary: 0.8, by_construction: false,
    only_in_original: ["Only when names are shown."], only_in_variant: ["Only when names are hidden."],
    output: output(["Shared fact.", "Only when names are hidden."]), judge_equivalent: null, judge_reason: null, error: null,
  },
  order_variant: { kind: "order", score: 1, facts: 1, summary: 1, by_construction: false, only_in_original: [], only_in_variant: [], output: output(["Shared fact."]), judge_equivalent: null, judge_reason: null, error: null },
  repeat_variant: null,
};

export const runV1: EvalRunDetail = {
  id: 1, status: "completed", prompt_version: "v1_basic", provider: "mock", model: "scripted-demo", scripted: true,
  config: { outlet_mode: "mask", judge: false, repeat_baseline: false, limit: null }, max_cost_usd: null,
  cases_planned: 2, cases_done: 2, summary, error: null, created_at: "2026-01-10T12:00:00Z", invariance_threshold: 0.8,
  cases: [failing, { ...failing, fixture_id: "housing", topic: "Housing vote", passed: true, failures: {}, outlet_variant: failing.order_variant }],
};

export const runV2: EvalRunDetail = {
  ...runV1, id: 2, prompt_version: "v2_evidence_locked",
  summary: { ...summary, pass_rate: 1, outlet_swap_invariance: 1, outlet_cases_measured: 0 },
  cases: runV1.cases.map((c) => ({ ...c, passed: true, failures: {}, outlet_variant: { ...c.outlet_variant!, score: 1, by_construction: true, output: null, only_in_original: [], only_in_variant: [] } })),
};
