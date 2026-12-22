import { ArrowLeft } from "lucide-react";
import { useState } from "react";
import { api, type Framing, type Status, type StoryDetail, type ToneLabel, type VerifiedAnalysis } from "../api/client";
import { FactList } from "../components/FactList";
import { useAction, useResource } from "../components/hooks";
import { dateTime, isWebAddress, Loading, plural, Problem, promptName, Section, Struck } from "../components/ui";

const TONES: Record<ToneLabel, string> = {
  matter_of_fact: "Matter of fact",
  alarmist: "Alarmist",
  promotional: "Promotional",
  opinionated: "Opinionated",
};

export function StoryDiffView({ id, status }: { id: number; status: Status | undefined }) {
  const story = useResource(() => api.story(id), `story-${id}`);
  return (
    <div className="pt-7">
      <a className="link inline-flex items-center gap-1.5 text-sm" href="#/"><ArrowLeft size={14} aria-hidden />Digest</a>
      {story.error && !story.data && <Problem message={story.error} retry={story.reload} />}
      {!story.data && !story.error && <Loading what="the story" />}
      {story.data && <Story story={story.data} status={status} onUpdate={story.set} />}
    </div>
  );
}

function Story({ story, status, onUpdate }: { story: StoryDetail; status: Status | undefined; onUpdate: (s: StoryDetail) => void }) {
  const { analysis } = story;
  const termsFor = (articleId: string) => analysis?.framings.find((f) => f.article_id === articleId)?.loaded_terms ?? [];
  return (
    <>
      <div className="mt-8 grid gap-x-14 gap-y-10 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        <section aria-label="Original headlines" className="order-2 lg:order-1">
          <p className="text-sm text-soft">What the outlets wrote</p>
          <ul className="mt-3 space-y-4">
            {story.articles.map((a) => (
              <li key={a.id}>
                <p className="font-serif text-lg leading-snug"><Struck text={a.headline} terms={termsFor(a.id)} /></p>
                <p className="mt-0.5 text-[0.8125rem] text-soft">{a.outlet_name}</p>
              </li>
            ))}
          </ul>
        </section>
        <div className="order-1 lg:order-2">
          <p className="text-sm text-soft">What happened</p>
          <h1 className="mt-3 font-serif text-3xl leading-tight font-medium tracking-tight sm:text-[2.5rem]">
            {analysis?.neutral_headline ?? "This story has not been compared yet"}
          </h1>
          {analysis && <p className="mt-5 max-w-prose font-serif text-lg leading-relaxed">{analysis.neutral_summary}</p>}
          {analysis?.warnings.map((w) => <p key={w} className="mt-3 border-l-2 border-doubt pl-4 text-sm">{w}</p>)}
        </div>
      </div>
      {analysis && <Comparison story={story} analysis={analysis} />}
      <Provenance story={story} status={status} onUpdate={onUpdate} />
    </>
  );
}

function Comparison({ story, analysis }: { story: StoryDetail; analysis: VerifiedAnalysis }) {
  const { shared_facts, demoted, single_source_claims } = analysis;
  return (
    <>
      <div className="mt-14 grid gap-x-14 gap-y-12 border-t border-ink pt-8 lg:grid-cols-2">
        <Section title="Shared facts" note="At least two outlets state each of these. Select an outlet to see its exact words.">
          {shared_facts.length > 0
            ? <div className="mt-2"><FactList facts={shared_facts} /></div>
            : <p className="mt-4 text-sm">No statement could be confirmed in two outlets. These articles may be about different events.</p>}
        </Section>
        <Section title="How each outlet frames it" note="Loaded words are quoted from each article.">
          <ul className="mt-2 divide-y divide-rule">
            {analysis.framings.map((f) => <FramingItem key={f.article_id} framing={f} story={story} />)}
          </ul>
        </Section>
      </div>
      {(single_source_claims.length > 0 || demoted.length > 0) && (
        <Section title="Not shared facts" className="mt-14 border-t border-rule pt-8">
          <div className="mt-5 grid gap-x-14 gap-y-8 lg:grid-cols-2">
            {single_source_claims.length > 0 && (
              <div>
                <h3 className="text-sm text-soft">Disputed, or stated by only one outlet</h3>
                <ul className="mt-3 space-y-3 font-serif leading-relaxed">{single_source_claims.map((c) => <li key={c}>{c}</li>)}</ul>
              </div>
            )}
            {demoted.length > 0 && (
              <div>
                <h3 className="text-sm text-doubt">Offered as shared, but failed the check</h3>
                <ul className="mt-3 space-y-3">
                  {demoted.map((d) => (
                    <li key={d.claim}>
                      <p className="font-serif leading-relaxed">{d.claim}</p>
                      <p className="mt-0.5 text-sm text-soft">{d.reason}</p>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </Section>
      )}
    </>
  );
}

function FramingItem({ framing, story }: { framing: Framing; story: StoryDetail }) {
  const article = story.articles.find((a) => a.id === framing.article_id);
  return (
    <li className="py-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <h3 className="font-medium">{framing.outlet_name}</h3>
        <span className="text-[0.8125rem] text-soft">{TONES[framing.tone_label]}</span>
      </div>
      <p className="mt-1.5 text-[0.9375rem] leading-relaxed first-letter:uppercase">{framing.unique_angle}</p>
      {framing.loaded_terms.length > 0 ? (
        <p className="mt-2 font-serif leading-relaxed text-pencil">{framing.loaded_terms.map((t) => `“${t}”`).join(", ")}</p>
      ) : (
        <p className="mt-2 text-sm text-soft">No loaded words found.</p>
      )}
      {article && !article.is_sample && isWebAddress(article.url) && (
        <a className="link mt-2 inline-block text-sm" href={article.url} target="_blank" rel="noreferrer">Read the original</a>
      )}
    </li>
  );
}

function Provenance({ story, status, onUpdate }: { story: StoryDetail; status: Status | undefined; onUpdate: (s: StoryDetail) => void }) {
  const info = story.analysis_info;
  const [version, setVersion] = useState(info?.prompt_version ?? "v2_evidence_locked");
  const { busy, error, run } = useAction();
  return (
    <footer className="mt-14 border-t border-rule pt-6 text-sm text-soft">
      {info && (
        <p className="max-w-prose">
          {info.scripted
            ? "Compared in offline demo mode, which uses prepared answers for sample stories and simple sentence matching for everything else. No model was used."
            : `Compared by ${info.model} on ${dateTime(info.created_at)}${info.cost_usd > 0 ? ` for $${info.cost_usd.toFixed(4)}` : ""}.`}{" "}
          Quotes were checked against {plural(story.articles.length, "stored article")}.
        </p>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <label htmlFor="prompt">Prompt</label>
        <select id="prompt" className="field w-auto" value={version} onChange={(e) => setVersion(e.target.value)}>
          <option value="v2_evidence_locked">{promptName("v2_evidence_locked")}</option>
          <option value="v1_basic">{promptName("v1_basic")}</option>
        </select>
        <button className="btn" disabled={!!busy || !!status?.problem} onClick={() => run("analyze", async () => onUpdate(await api.analyzeStory(story.id, version)))}>
          {busy ? "Comparing…" : info ? "Compare again" : "Compare"}
        </button>
        {status?.paid && <span>Bills your {status.provider} account.</span>}
      </div>
      {(status?.problem ?? error) && <Problem message={(status?.problem ?? error)!} />}
    </footer>
  );
}
