import { ChevronDown } from "lucide-react";
import { type FormEvent, useEffect, useId, useState } from "react";
import {
  api, type EvalCase, type EvalRun, type EvalRunDetail, type EvalSummary, type PromptInfo, type StartRuns, type Status, type Variant,
} from "../api/client";
import { useAction, useResource } from "../components/hooks";
import { dateTime, Loading, plural, Problem, promptName, Section } from "../components/ui";

const PAID = new Set(["anthropic", "openai"]);
const PILOT_STORIES = 2;
const active = (r: EvalRun) => r.status === "queued" || r.status === "running";

export function EvalBenchView({ status }: { status: Status | undefined }) {
  const runs = useResource(api.evalRuns, "runs");
  const prompts = useResource(api.prompts, "prompts");
  const [picked, setPicked] = useState<number[]>();
  const { reload } = runs;
  const isActive = runs.data?.some(active) ?? false;
  useEffect(() => {
    if (!isActive) return;
    const timer = setInterval(() => void reload(), 1000);
    return () => clearInterval(timer);
  }, [isActive, reload]);

  const shown = (picked ?? latestPair(runs.data ?? [])).filter((id) => runs.data?.some((r) => r.id === id));
  const pick = (id: number) => setPicked(shown.includes(id) ? shown.filter((x) => x !== id) : [...shown.slice(-1), id]);
  return (
    <div className="pt-12">
      <h1 className="font-serif text-4xl font-medium tracking-tight">Eval bench</h1>
      <p className="mt-3 max-w-prose font-serif text-lg leading-relaxed text-soft">
        Does every shared fact rest on a real quote, and does the answer stay the same when outlet names are hidden or the articles are shuffled?
      </p>
      <div className="mt-10 grid gap-x-14 gap-y-12 lg:grid-cols-[17rem_minmax(0,1fr)]">
        <div className="space-y-10">
          <RunForm status={status} prompts={prompts.data ?? []} disabled={isActive}
            onStarted={async () => { setPicked(undefined); await reload(); }} />
          {runs.data && runs.data.length > 0 && <History runs={runs.data} shown={shown} pick={pick} />}
        </div>
        <div className="min-w-0">
          {runs.error && !runs.data && <Problem message={runs.error} retry={reload} />}
          {!runs.data && !runs.error && <Loading what="eval runs" />}
          {runs.data?.length === 0 && <p className="max-w-prose text-soft">No runs yet. Run both prompts to compare them. The offline demo is free and takes a few seconds.</p>}
          {shown.length > 0 && <Results key={shown.join()} runs={runs.data!.filter((r) => shown.includes(r.id)).sort((a, b) => a.prompt_version.localeCompare(b.prompt_version) || a.id - b.id)} prompts={prompts.data ?? []} />}
          {runs.data && runs.data.length > 0 && shown.length === 0 && <p className="text-soft">Choose one or two runs to see their results.</p>}
        </div>
      </div>
    </div>
  );
}

/** The newest run, next to the newest run of the other prompt on the same model if there is one. */
function latestPair(runs: EvalRun[]): number[] {
  const first = runs[0];
  if (!first) return [];
  const other = runs.find((r) => r.prompt_version !== first.prompt_version && r.model === first.model);
  return other ? [first.id, other.id] : [first.id];
}

function RunForm({ status, prompts, disabled, onStarted }: { status: Status | undefined; prompts: PromptInfo[]; disabled: boolean; onStarted: () => Promise<void> }) {
  const [form, setForm] = useState<StartRuns>({
    prompt_versions: ["v1_basic", "v2_evidence_locked"], provider: "mock", model: null, outlet_mode: "mask",
    judge: false, repeat_baseline: false, limit: null, max_cost_usd: null,
  });
  const { busy, error, run } = useAction();
  const set = (patch: Partial<StartRuns>) => setForm((f) => ({ ...f, ...patch }));
  const paid = PAID.has(form.provider);
  const number = (value: string) => (value === "" ? null : Number(value));
  const ready = form.prompt_versions.length > 0 && (!paid || (form.max_cost_usd ?? 0) > 0);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void run("start", async () => { await api.startRuns(form); await onStarted(); });
  };
  return (
    <form onSubmit={submit} className="space-y-5" aria-label="New run">
      <fieldset>
        <legend className="label">Prompts</legend>
        {prompts.map((p) => (
          <label key={p.version} className="flex gap-2.5 py-1 text-sm">
            <input type="checkbox" className="mt-0.5 size-4 shrink-0 accent-pencil" checked={form.prompt_versions.includes(p.version)}
              onChange={(e) => set({ prompt_versions: prompts.map((x) => x.version).filter((v) => (v === p.version ? e.target.checked : form.prompt_versions.includes(v))) })} />
            <span>{promptName(p.version)}<span className="block text-[0.8125rem] text-soft">{p.description}</span></span>
          </label>
        ))}
      </fieldset>
      <div>
        <label className="label" htmlFor="provider">Provider</label>
        <select id="provider" className="field" value={form.provider}
          onChange={(e) => set({ provider: e.target.value, model: null, max_cost_usd: null, limit: PAID.has(e.target.value) ? PILOT_STORIES : null })}>
          <option value="mock">Offline demo (scripted)</option>
          <option value="ollama">Ollama (local)</option>
          <option value="anthropic" disabled={!status?.paid_runs_allowed}>Anthropic (paid)</option>
          <option value="openai" disabled={!status?.paid_runs_allowed}>OpenAI (paid)</option>
        </select>
        {status && !status.paid_runs_allowed && <p className="mt-1.5 text-[0.8125rem] text-soft">Paid providers are off. Set ALLOW_PAID_API_RUNS=true in .env to use them.</p>}
      </div>
      {form.provider !== "mock" && (
        <div>
          <label className="label" htmlFor="model">Model</label>
          <input id="model" className="field" placeholder="Default" value={form.model ?? ""} onChange={(e) => set({ model: e.target.value.trim() || null })} />
        </div>
      )}
      {paid && (
        <div>
          <label className="label" htmlFor="cap">Spending cap (USD)</label>
          <input id="cap" className="field" type="number" min="0.01" step="0.01" value={form.max_cost_usd ?? ""} onChange={(e) => set({ max_cost_usd: number(e.target.value) })} />
          <p className="mt-1.5 text-[0.8125rem] text-soft">Shared by all prompts in this run. Start with {PILOT_STORIES} stories to measure the real cost.</p>
        </div>
      )}
      <div>
        <label className="label" htmlFor="limit">Stories</label>
        <input id="limit" className="field" type="number" min="1" max="15" placeholder="All 15" value={form.limit ?? ""} onChange={(e) => set({ limit: number(e.target.value) })} />
      </div>
      <details>
        <summary className="text-sm font-medium">More options</summary>
        <div className="mt-3 space-y-3 text-sm">
          <div>
            <label className="label" htmlFor="mode">Outlet names</label>
            <select id="mode" className="field" value={form.outlet_mode} onChange={(e) => set({ outlet_mode: e.target.value as "mask" | "swap" })}>
              <option value="mask">Hide them</option>
              <option value="swap">Swap them between articles</option>
            </select>
          </div>
          <label className="flex gap-2.5"><input type="checkbox" className="mt-0.5 size-4 shrink-0 accent-pencil" checked={form.judge} onChange={(e) => set({ judge: e.target.checked })} />Also ask the model whether each pair of answers matches</label>
          <label className="flex gap-2.5"><input type="checkbox" className="mt-0.5 size-4 shrink-0 accent-pencil" checked={form.repeat_baseline} onChange={(e) => set({ repeat_baseline: e.target.checked })} />Also repeat each prompt unchanged, to measure random variation</label>
        </div>
      </details>
      <button className="btn btn-primary w-full" disabled={!ready || !!busy || disabled}>{disabled ? "Running…" : "Run evals"}</button>
      {error && <Problem message={error} />}
    </form>
  );
}

function History({ runs, shown, pick }: { runs: EvalRun[]; shown: number[]; pick: (id: number) => void }) {
  return (
    <Section title="Runs" note="Choose up to two.">
      <ul className="mt-3 max-h-80 space-y-1 overflow-y-auto">
        {runs.map((r) => (
          <li key={r.id}>
            <label className="flex gap-2.5 py-1 text-sm">
              <input type="checkbox" className="mt-0.5 size-4 shrink-0 accent-pencil" checked={shown.includes(r.id)} onChange={() => pick(r.id)} />
              <span>{promptName(r.prompt_version)}<span className="block text-[0.8125rem] text-soft">{r.model}, {dateTime(r.created_at)}{active(r) && `, ${r.cases_done} of ${r.cases_planned}`}</span></span>
            </label>
          </li>
        ))}
      </ul>
    </Section>
  );
}

type RateKey = "quote_exact_rate" | "multi_source_rate" | "number_grounding_rate" | "neutrality_score" | "fact_recall" | "outlet_swap_invariance" | "order_shuffle_invariance" | "repeat_stability" | "schema_valid_rate";

const RATES: { key: RateKey; label: string; help: string }[] = [
  { key: "quote_exact_rate", label: "Quotes found verbatim", help: "Quotes that appear word for word in the cited article" },
  { key: "multi_source_rate", label: "Facts backed by enough outlets", help: "Shared facts with real quotes from two outlets, excluding known single-source claims" },
  { key: "number_grounding_rate", label: "Figures found in sources", help: "Numbers in the output that appear in the cited articles" },
  { key: "neutrality_score", label: "Neutral wording", help: "No shouting, clickbait or loaded words in the headline and summary" },
  { key: "fact_recall", label: "Expected facts found", help: "Known shared facts that were reported. Does not affect pass or fail" },
  { key: "outlet_swap_invariance", label: "Stable when outlets change", help: "Similarity of the answers with and without real outlet names" },
  { key: "order_shuffle_invariance", label: "Stable when order changes", help: "Similarity of the answers after shuffling the articles" },
  { key: "repeat_stability", label: "Stable on an exact repeat", help: "Similarity when nothing changes. Differences here are random variation" },
  { key: "schema_valid_rate", label: "Valid output", help: "Answers that matched the required format" },
];

const FAILURE_LABELS: Record<string, string> = Object.fromEntries(RATES.map((r) => [r.key, r.label]));
const percent = (v: number | null) => (v === null ? "Not run" : `${Math.round(v * 100)}%`);

function Results({ runs, prompts }: { runs: EvalRun[]; prompts: PromptInfo[] }) {
  const done = runs.filter((r) => r.summary);
  const guaranteed = done.some((r) => r.summary!.outlet_cases_measured === 0 && r.summary!.cases > 0);
  const rates = RATES.filter((m) => m.key !== "repeat_stability" || done.some((r) => r.summary!.repeat_stability !== null));
  return (
    <>
      {runs.some((r) => r.scripted) && (
        <p className="mb-6 max-w-prose border-l-2 border-doubt pl-4 text-sm leading-relaxed">
          <strong className="font-semibold">These scores are scripted.</strong> The offline demo replays prepared answers, with mistakes added to v1 on purpose.
          They show that the checks work, not how well a model or prompt performs.
        </p>
      )}
      {runs.filter((r) => !r.summary).map((r) => (
        <p key={r.id} role="status" className="mb-4 text-sm">
          {promptName(r.prompt_version)}: {r.status === "failed" ? `failed. ${r.error ?? ""}` : r.status === "stopped_at_cap" ? "not started, because the spending cap was reached." : `${r.cases_done} of ${r.cases_planned} stories done.`}
        </p>
      ))}
      {done.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-ink text-left align-bottom">
                <th className="py-2 pr-4 font-normal text-soft">Average over stories</th>
                {done.map((r) => <th key={r.id} className="w-[30%] py-2 pl-4 font-semibold">{promptName(r.prompt_version)}<span className="block text-[0.8125rem] font-normal text-soft">{r.model}</span></th>)}
              </tr>
            </thead>
            <tbody>
              <Row label="Stories passed" values={done.map((r) => `${Math.round(r.summary!.pass_rate * r.summary!.cases)} of ${r.summary!.cases}`)} strong />
              {rates.map((m) => (
                <tr key={m.key} className="border-b border-rule" title={m.help}>
                  <th scope="row" className="py-2.5 pr-4 text-left font-normal">{m.label}</th>
                  {done.map((r) => <td key={r.id} className="py-2.5 pl-4"><Rate value={r.summary![m.key]} guaranteed={m.key === "outlet_swap_invariance" && isGuaranteed(r.summary!)} /></td>)}
                </tr>
              ))}
              <Row label="Time per call" values={done.map((r) => (r.summary!.mean_latency_ms < 1000 ? `${Math.round(r.summary!.mean_latency_ms)} ms` : `${(r.summary!.mean_latency_ms / 1000).toFixed(1)} s`))} />
              <Row label="Cost" values={done.map((r) => `$${r.summary!.cost_usd.toFixed(4)} for ${plural(r.summary!.calls, "call")}`)} />
            </tbody>
          </table>
        </div>
      )}
      {done.filter((r) => r.status === "stopped_at_cap").map((r) => (
        <p key={r.id} className="mt-4 border-l-2 border-doubt pl-4 text-sm">{promptName(r.prompt_version)} stopped at its spending cap after {r.summary!.cases} of {r.cases_planned} stories.</p>
      ))}
      {guaranteed && (
        <p className="mt-4 max-w-prose text-sm text-soft">
          “Guaranteed” means the prompt already hides outlet names, so changing them sends the model identical text. That is a property of the design, not a measurement of the model.
        </p>
      )}
      {done.map((r) => <Cases key={r.id} run={r} blind={prompts.find((p) => p.version === r.prompt_version)?.blind_outlets ?? false} />)}
    </>
  );
}

const isGuaranteed = (s: EvalSummary) => s.outlet_swap_invariance !== null && s.outlet_cases_measured === 0;

function Row({ label, values, strong = false }: { label: string; values: string[]; strong?: boolean }) {
  return (
    <tr className="border-b border-rule">
      <th scope="row" className={`py-2.5 pr-4 text-left ${strong ? "font-semibold" : "font-normal"}`}>{label}</th>
      {values.map((v, i) => <td key={i} className={`py-2.5 pl-4 tabular-nums ${strong ? "font-semibold" : ""}`}>{v}</td>)}
    </tr>
  );
}

function Rate({ value, guaranteed = false }: { value: number | null; guaranteed?: boolean }) {
  if (guaranteed) return <span className="text-soft">Guaranteed</span>;
  return (
    <span className="flex items-center gap-3">
      <span className="w-12 shrink-0 tabular-nums">{percent(value)}</span>
      {value !== null && (
        <span aria-hidden className="hidden h-1.5 w-full max-w-28 overflow-hidden sm:block rounded-sm bg-rule/60">
          <span className="block h-full rounded-r-sm bg-pencil" style={{ width: `${value * 100}%` }} />
        </span>
      )}
    </span>
  );
}

function Cases({ run, blind }: { run: EvalRun; blind: boolean }) {
  const detail = useResource(() => api.evalRun(run.id), `run-${run.id}-${run.status}`);
  if (detail.error && !detail.data) return <Problem message={detail.error} retry={detail.reload} />;
  if (!detail.data) return <Loading what="stories" />;
  const failed = detail.data.cases.filter((c) => !c.passed);
  const passed = detail.data.cases.length - failed.length;
  return (
    <section aria-label={`Failures in ${promptName(run.prompt_version)}`} className="mt-12">
      <h2 className="text-lg font-semibold">{failed.length === 0 ? `Every story passed on ${promptName(run.prompt_version)}` : `${plural(failed.length, "story", "stories")} failed on ${promptName(run.prompt_version)}`}</h2>
      {failed.length > 0 && passed > 0 && <p className="mt-1 text-sm text-soft">The other {passed} passed every check.</p>}
      {failed.length > 0 && <ul className="mt-3 border-t border-rule">{failed.map((c) => <Case key={c.fixture_id} item={c} detail={detail.data!} blind={blind} />)}</ul>}
    </section>
  );
}

function Case({ item, detail, blind }: { item: EvalCase; detail: EvalRunDetail; blind: boolean }) {
  const [open, setOpen] = useState(false);
  const panel = useId();
  const unstable = (v: Variant | null) => !!v && (v.error !== null || (v.score !== null && v.score < detail.invariance_threshold));
  const reasons = [
    ...(item.error ? ["No usable output"] : []),
    ...Object.keys(item.failures).filter((k) => k !== "fact_recall").map((k) => FAILURE_LABELS[k] ?? k),
    ...(unstable(item.outlet_variant) ? ["Stable when outlets change"] : []),
    ...(unstable(item.order_variant) ? ["Stable when order changes"] : []),
  ];
  const changed = detail.config.outlet_mode === "mask" ? "Names hidden" : "Names swapped";
  return (
    <li className="border-b border-rule">
      <button type="button" aria-expanded={open} aria-controls={panel} onClick={() => setOpen(!open)} className="flex w-full items-start justify-between gap-4 py-3 text-left hover:text-pencil">
        <span><span className="font-medium">{item.topic}</span><span className="block text-[0.8125rem] text-soft">Failed: {reasons.join(", ")}</span></span>
        <ChevronDown size={16} aria-hidden className={`mt-1 shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      <div id={panel}>
        {open && (
          <section aria-label={item.topic} className="space-y-6 pt-1 pb-6">
            {item.error && <p className="text-sm">{item.error}</p>}
            {Object.keys(item.failures).length > 0 && (
              <dl className="space-y-3 text-sm">
                {Object.entries(item.failures).map(([metric, messages]) => (
                  <div key={metric}><dt className="text-soft">{FAILURE_LABELS[metric] ?? metric}</dt>{messages.map((m) => <dd key={m} className="mt-0.5 break-words">{m}</dd>)}</div>
                ))}
              </dl>
            )}
            {item.outlet_variant && !blind && <Diff title="Outlet names" base={item} variant={item.outlet_variant} left="Real names" right={changed} />}
            {item.order_variant && <Diff title="Article order" base={item} variant={item.order_variant} left="Original order" right="Shuffled" />}
            {item.repeat_variant && <Diff title="Exact repeat" base={item} variant={item.repeat_variant} left="First answer" right="Second answer" />}
          </section>
        )}
      </div>
    </li>
  );
}

function Diff({ title, base, variant, left, right }: { title: string; base: EvalCase; variant: Variant; left: string; right: string }) {
  if (variant.by_construction) return null;
  const same = variant.error === null && variant.score === 1;
  return (
    <div>
      <h3 className="text-sm font-semibold">{title}<span className="ml-2 font-normal text-soft">{variant.error ?? (same ? "Same answer" : `${percent(variant.score)} similar (facts ${percent(variant.facts)}, summary ${percent(variant.summary)})`)}</span></h3>
      {variant.judge_reason && <p className="mt-1 text-sm text-soft">Model's verdict: {variant.judge_equivalent === null ? "" : variant.judge_equivalent ? "same. " : "different. "}{variant.judge_reason}</p>}
      {!same && base.output && variant.output && (
        <div className="mt-3 grid gap-6 sm:grid-cols-2">
          <Side label={left} output={base.output} unique={variant.only_in_original} other={variant.output.neutral_summary} />
          <Side label={right} output={variant.output} unique={variant.only_in_variant} other={base.output.neutral_summary} />
        </div>
      )}
    </div>
  );
}

const sentences = (text: string) => text.split(/(?<=[.!?])\s+/);

function Side({ label, output, unique, other }: { label: string; output: NonNullable<EvalCase["output"]>; unique: string[]; other: string }) {
  return (
    <div className="rounded border border-rule bg-sheet p-4 text-sm leading-relaxed">
      <p className="text-soft">{label}</p>
      <p className="mt-2">
        {sentences(output.neutral_summary).map((text, i) => <span key={i}>{i > 0 && " "}{sentences(other).includes(text) ? text : <mark>{text}</mark>}</span>)}
      </p>
      <ul className="mt-3 list-disc space-y-1.5 pl-4">
        {output.shared_facts.map((f, i) => <li key={i}>{unique.includes(f.claim) ? <mark>{f.claim}</mark> : f.claim}</li>)}
      </ul>
    </div>
  );
}
