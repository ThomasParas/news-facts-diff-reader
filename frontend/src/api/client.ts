export type ToneLabel = "matter_of_fact" | "alarmist" | "promotional" | "opinionated";

export interface CheckedEvidence {
  article_id: string;
  outlet_name: string;
  quote: string;
  before: string;
  after: string;
  verified: boolean;
  /** The quote is real but does not support the claim. */
  off_topic: boolean;
  reason: string | null;
}

export interface CheckedFact {
  claim: string;
  supporting_outlets: string[];
  evidence: CheckedEvidence[];
}

export interface Framing {
  article_id: string;
  outlet_name: string;
  original_headline: string;
  loaded_terms: string[];
  unique_angle: string;
  tone_label: ToneLabel;
}

export interface VerifiedAnalysis {
  neutral_headline: string;
  neutral_summary: string;
  shared_facts: CheckedFact[];
  demoted: { claim: string; reason: string }[];
  single_source_claims: string[];
  framings: Framing[];
  warnings: string[];
}

export interface StoryCard {
  id: number;
  analyzed: boolean;
  neutral_headline: string | null;
  neutral_summary: string | null;
  shared_facts: CheckedFact[];
  original_headlines: string[];
  outlets: string[];
  outlet_count: number;
  published_at: string;
}

export interface Digest {
  day: string | null;
  days: { day: string; stories: number }[];
  stories: StoryCard[];
  pending_analysis: number;
}

export interface Article {
  id: string;
  outlet_name: string;
  headline: string;
  url: string;
  published_at: string;
  is_sample: boolean;
}

export interface StoryDetail {
  id: number;
  published_at: string;
  articles: Article[];
  analysis: VerifiedAnalysis | null;
  analysis_info: {
    prompt_version: string;
    provider: string;
    model: string;
    scripted: boolean;
    created_at: string;
    latency_ms: number;
    cost_usd: number;
  } | null;
}

export interface Status {
  provider: string;
  model: string | null;
  paid: boolean;
  scripted: boolean;
  problem: string | null;
  paid_runs_allowed: boolean;
  max_cost_per_run_usd: number;
  sample_loaded: boolean;
}

export interface Feed {
  id: number;
  name: string;
  url: string;
  last_fetched_at: string | null;
  last_error: string | null;
  article_count: number;
}

export interface SyncResult {
  feeds: {
    feed_id: number;
    feed_name: string;
    status: "ok" | "not_modified" | "fresh" | "error";
    new_articles: number;
    error: string | null;
  }[];
  pending_analysis: number;
}

export interface AnalyzeAllResult {
  analyzed: number;
  remaining: number;
  cost_usd: number;
  message: string | null;
}

export interface EvalSummary {
  cases: number;
  pass_rate: number;
  errored_cases: number;
  schema_valid_rate: number;
  quote_exact_rate: number | null;
  multi_source_rate: number | null;
  number_grounding_rate: number | null;
  neutrality_score: number | null;
  fact_recall: number | null;
  outlet_swap_invariance: number | null;
  outlet_cases_measured: number;
  order_shuffle_invariance: number | null;
  repeat_stability: number | null;
  mean_latency_ms: number;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
}

export type RunStatus = "queued" | "running" | "completed" | "stopped_at_cap" | "failed";

export interface EvalRun {
  id: number;
  status: RunStatus;
  prompt_version: string;
  provider: string;
  model: string;
  scripted: boolean;
  config: { outlet_mode: "mask" | "swap"; judge: boolean; repeat_baseline: boolean; limit: number | null };
  max_cost_usd: number | null;
  cases_planned: number;
  cases_done: number;
  summary: EvalSummary | null;
  error: string | null;
  created_at: string;
}

export interface AnalysisOutput {
  neutral_headline: string;
  neutral_summary: string;
  shared_facts: { claim: string }[];
}

export interface Variant {
  kind: "outlet" | "order" | "repeat";
  score: number | null;
  facts: number | null;
  summary: number | null;
  by_construction: boolean;
  only_in_original: string[];
  only_in_variant: string[];
  output: AnalysisOutput | null;
  judge_equivalent: boolean | null;
  judge_reason: string | null;
  error: string | null;
}

export interface EvalCase {
  fixture_id: string;
  topic: string;
  passed: boolean;
  error: string | null;
  quote_exact_rate: number | null;
  multi_source_rate: number | null;
  number_grounding_rate: number | null;
  neutrality_score: number | null;
  fact_recall: number | null;
  failures: Record<string, string[]>;
  output: AnalysisOutput | null;
  outlet_variant: Variant | null;
  order_variant: Variant | null;
  repeat_variant: Variant | null;
}

export interface EvalRunDetail extends EvalRun {
  invariance_threshold: number;
  cases: EvalCase[];
}

export interface PromptInfo {
  version: string;
  description: string;
  blind_outlets: boolean;
}

export interface StartRuns {
  prompt_versions: string[];
  provider: string;
  model: string | null;
  outlet_mode: "mask" | "swap";
  judge: boolean;
  repeat_baseline: boolean;
  limit: number | null;
  max_cost_usd: number | null;
}

export class ApiError extends Error {}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("The reader's server is not responding. Check that the backend is running.");
  }
  if (response.status === 204) return undefined as T;
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(errorText(data, response.status));
  return data as T;
}

function errorText(data: unknown, status: number): string {
  const detail = (data as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail.map((d: { msg?: string }) => d.msg).filter(Boolean);
    if (messages.length > 0) return messages.join(". ");
  }
  // The dev proxy answers 5xx without JSON when the backend is down.
  return status >= 500 ? "The reader's server is not responding. Check that the backend is running." : `Request failed (${status}).`;
}

export const api = {
  status: () => request<Status>("GET", "/status"),
  digest: (day?: string) => request<Digest>("GET", `/digest${day ? `?day=${encodeURIComponent(day)}` : ""}`),
  analyzeAll: () => request<AnalyzeAllResult>("POST", "/digest/analyze"),
  story: (id: number) => request<StoryDetail>("GET", `/stories/${id}`),
  analyzeStory: (id: number, prompt_version: string) => request<StoryDetail>("POST", `/stories/${id}/analyze`, { prompt_version }),
  feeds: () => request<Feed[]>("GET", "/feeds"),
  addFeed: (name: string, url: string) => request<Feed>("POST", "/feeds", { name, url }),
  deleteFeed: (id: number) => request<void>("DELETE", `/feeds/${id}`),
  syncFeeds: () => request<SyncResult>("POST", "/feeds/sync"),
  loadSample: () => request<{ articles: number; pending_analysis: number }>("POST", "/feeds/sample"),
  removeSample: () => request<void>("DELETE", "/feeds/sample"),
  prompts: () => request<PromptInfo[]>("GET", "/evals/prompts"),
  evalRuns: () => request<EvalRun[]>("GET", "/evals/runs"),
  evalRun: (id: number) => request<EvalRunDetail>("GET", `/evals/runs/${id}`),
  startRuns: (body: StartRuns) => request<EvalRun[]>("POST", "/evals/runs", body),
};
