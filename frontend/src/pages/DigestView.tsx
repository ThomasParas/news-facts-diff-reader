import { ArrowLeft, ArrowRight, ChevronDown } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { api, type Digest, type Status, type StoryCard } from "../api/client";
import { FactList } from "../components/FactList";
import { errorMessage, useAction, useResource } from "../components/hooks";
import { dayName, Loading, plural, Problem } from "../components/ui";

interface Props {
  day: string | undefined;
  status: Status | undefined;
  onChange: () => void;
}

export function DigestView({ day, status, onChange }: Props) {
  const digest = useResource(() => api.digest(day), `digest-${day ?? "latest"}`);
  if (digest.error && !digest.data) return <Problem message={digest.error} retry={digest.reload} />;
  if (!digest.data) return <Loading what="today's stories" />;
  const refresh = async () => {
    await digest.reload();
    onChange();
  };
  if (!digest.data.day) return <Empty onLoaded={refresh} />;
  return <Day digest={digest.data} status={status} refresh={refresh} />;
}

function Empty({ onLoaded }: { onLoaded: () => Promise<void> }) {
  const { busy, error, run } = useAction();
  return (
    <div className="max-w-prose py-16">
      <h1 className="font-serif text-3xl leading-tight font-medium">Nothing to read yet</h1>
      <p className="mt-4 font-serif text-lg leading-relaxed text-soft">
        Stories appear here once at least two outlets have covered the same event. Add some feeds, or load 15 made-up
        sample stories to see how it works offline.
      </p>
      <div className="mt-7 flex flex-wrap gap-3">
        <button className="btn btn-primary" disabled={!!busy} onClick={() => run("sample", async () => { await api.loadSample(); await onLoaded(); })}>
          {busy ? "Loading…" : "Load sample stories"}
        </button>
        <a className="btn" href="#/feeds">Add feeds</a>
      </div>
      {error && <Problem message={error} />}
    </div>
  );
}

function Day({ digest, status, refresh }: { digest: Digest; status: Status | undefined; refresh: () => Promise<void> }) {
  const at = digest.days.findIndex((d) => d.day === digest.day);
  const newer = at > 0 ? digest.days[at - 1] : undefined;
  const older = digest.days[at + 1];
  return (
    <div className="mx-auto max-w-[46rem]">
      <div className="pt-12 pb-8">
        <h1 className="font-serif text-4xl font-medium tracking-tight">{dayName(digest.day!)}</h1>
        <p className="mt-2 text-sm text-soft">
          {plural(digest.stories.length, "story", "stories")} covered by more than one outlet
          {status?.sample_loaded && ". Sample stories and their outlets are made up"}.
        </p>
      </div>
      <Pending
        count={status?.paid ? digest.pending_analysis : digest.stories.filter((s) => !s.analyzed).length}
        stories={digest.stories} status={status} refresh={refresh}
      />
      <ol className="border-t border-rule">
        {digest.stories.map((s) => <Story key={s.id} story={s} />)}
      </ol>
      <footer className="flex flex-wrap items-center justify-between gap-4 border-t border-rule pt-6 text-sm">
        <p className="text-soft">That is everything for {dayName(digest.day!)}.</p>
        <nav aria-label="Other days" className="flex gap-5">
          {older && <a className="link inline-flex items-center gap-1.5" href={`#/day/${older.day}`}><ArrowLeft size={14} aria-hidden />{dayName(older.day)}</a>}
          {newer && <a className="link inline-flex items-center gap-1.5" href={`#/day/${newer.day}`}>{dayName(newer.day)}<ArrowRight size={14} aria-hidden /></a>}
        </nav>
      </footer>
    </div>
  );
}

interface PendingProps {
  count: number;
  stories: StoryCard[];
  status: Status | undefined;
  refresh: () => Promise<void>;
}

function Pending({ count, stories, status, refresh }: PendingProps) {
  const { busy, error, run } = useAction();
  const [note, setNote] = useState<string>();
  const [progress, setProgress] = useState<{ at: number; of: number }>();
  const [stopping, setStopping] = useState(false);
  const stop = useRef(false);
  useEffect(() => {
    stop.current = false;
    return () => {
      stop.current = true;
    };
  }, []);

  // One request for everything, so that one spending cap covers all of it.
  const analyzeTogether = async () => {
    const result = await api.analyzeAll();
    setNote(result.message ?? undefined);
    await refresh();
  };
  // A local model can take minutes per story, so show each result as soon as it is ready.
  const analyzeInTurn = async () => {
    const waiting = stories.filter((s) => !s.analyzed);
    let failuresInARow = 0;
    stop.current = false;
    setNote(undefined);
    for (const [i, s] of waiting.entries()) {
      if (stop.current || failuresInARow === 2) break;
      setProgress({ at: i + 1, of: waiting.length });
      try {
        await api.analyzeStory(s.id, "v2_evidence_locked");
        failuresInARow = 0;
      } catch (e) {
        failuresInARow++;
        setNote(errorMessage(e));
      }
      await refresh();
    }
    setProgress(undefined);
    setStopping(false);
  };

  const problem = status?.problem ?? error ?? note;
  if (count === 0 && !problem) return null;
  return (
    <div className="mb-8 rounded border border-rule bg-sheet p-5">
      {count > 0 && (
        <p className="text-sm">
          {plural(count, "story has", "stories have")} not been compared yet.
          {status?.paid && ` ${status.provider} bills your account for this. It will stop before spending more than $${status.max_cost_per_run_usd.toFixed(2)}.`}
          {status?.provider === "ollama" && ` ${status.model} runs on this computer, so each story can take a minute or more.`}
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-4">
        {progress ? (
          <>
            <button className="btn" disabled={stopping} onClick={() => { stop.current = true; setStopping(true); }}>
              {stopping ? "Stopping after this story…" : "Stop"}
            </button>
            <span role="status" className="text-sm text-soft">Comparing story {progress.at} of {progress.of}</span>
          </>
        ) : count > 0 && (
          <button className="btn" disabled={!!busy || !!status?.problem} onClick={() => run("analyze", status?.paid ? analyzeTogether : analyzeInTurn)}>
            {busy ? "Comparing…" : `Compare ${plural(count, "story", "stories")}`}
          </button>
        )}
      </div>
      {problem && <Problem message={problem} />}
    </div>
  );
}

function Story({ story }: { story: StoryCard }) {
  const [open, setOpen] = useState(false);
  const panel = useId();
  return (
    <li className="border-b border-rule py-7 last:border-b-0">
      <article>
        <h2 className="font-serif text-[1.45rem] leading-snug font-medium">
          <a className="decoration-pencil decoration-1 underline-offset-4 hover:underline" href={`#/story/${story.id}`}>
            {story.neutral_headline ?? story.original_headlines[0]}
          </a>
        </h2>
        {story.neutral_summary ? (
          <p className="mt-2.5 font-serif text-[1.0625rem] leading-relaxed">{story.neutral_summary}</p>
        ) : (
          <p className="mt-2.5 text-sm text-soft">This is one outlet's own headline. The story has not been compared yet.</p>
        )}
        <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
          <span className="rounded-full border border-rule px-2.5 py-0.5 text-[0.8125rem] text-soft" title={story.outlets.join(", ")}>
            {plural(story.outlet_count, "outlet")}
          </span>
          {story.shared_facts.length > 0 && (
            <button type="button" aria-expanded={open} aria-controls={panel} onClick={() => setOpen(!open)}
              className="inline-flex min-h-7 items-center gap-1.5 hover:text-pencil">
              {plural(story.shared_facts.length, "shared fact")}
              <ChevronDown size={15} aria-hidden className={`transition-transform ${open ? "rotate-180" : ""}`} />
            </button>
          )}
          <a className="link" href={`#/story/${story.id}`}>Compare the coverage</a>
        </div>
        <div id={panel}>{open && <div className="mt-4 border-t border-rule"><FactList facts={story.shared_facts} /></div>}</div>
      </article>
    </li>
  );
}
