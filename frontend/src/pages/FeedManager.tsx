import { RefreshCw } from "lucide-react";
import { type FormEvent, useState } from "react";
import { api, type Feed, type Status, type SyncResult } from "../api/client";
import { useAction, useResource } from "../components/hooks";
import { dateTime, Loading, plural, Problem, Section } from "../components/ui";

export function FeedManager({ status, onChange }: { status: Status | undefined; onChange: () => void }) {
  const feeds = useResource(api.feeds, "feeds");
  const { busy, error, run } = useAction();
  const [synced, setSynced] = useState<SyncResult>();
  const sync = () => run("sync", async () => {
    setSynced(await api.syncFeeds());
    await feeds.reload();
  });
  const remove = (feed: Feed) => {
    if (!window.confirm(`Remove ${feed.name} and its ${plural(feed.article_count, "stored article")}?`)) return;
    void run("remove", async () => {
      await api.deleteFeed(feed.id);
      await feeds.reload();
    });
  };
  return (
    <div className="mx-auto max-w-[46rem] pt-12">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <h1 className="font-serif text-4xl font-medium tracking-tight">Feeds</h1>
        <button className="btn btn-primary" disabled={!!busy || !feeds.data?.length} onClick={sync}>
          <RefreshCw size={15} aria-hidden className={busy === "sync" ? "animate-spin" : ""} />
          {busy === "sync" ? "Updating…" : "Update all feeds"}
        </button>
      </div>
      {error && <Problem message={error} />}
      {synced && !busy && <SyncNote result={synced} />}

      <div className="mt-8 border-t border-rule">
        {feeds.error && !feeds.data && <Problem message={feeds.error} retry={feeds.reload} />}
        {!feeds.data && !feeds.error && <Loading what="feeds" />}
        {feeds.data?.length === 0 && (
          <p className="max-w-prose py-6 text-soft">No feeds yet. Add at least two outlets that cover the same news, because a story needs two sources to be compared.</p>
        )}
        <ul className="divide-y divide-rule">
          {feeds.data?.map((f) => (
            <li key={f.id} className="flex items-start justify-between gap-6 py-4">
              <div className="min-w-0">
                <p className="font-medium">{f.name}</p>
                <p className="truncate text-sm text-soft">{f.url}</p>
                <p className={`mt-1 text-sm ${f.last_error ? "text-doubt" : "text-soft"}`}>
                  {f.last_error
                    ? `Last update failed: ${f.last_error}`
                    : f.last_fetched_at
                      ? `${plural(f.article_count, "article")}, updated ${dateTime(f.last_fetched_at)}`
                      : "Not updated yet"}
                </p>
              </div>
              <button className="btn" disabled={!!busy} onClick={() => remove(f)} aria-label={`Remove ${f.name}`}>Remove</button>
            </li>
          ))}
        </ul>
      </div>

      <AddFeed onAdded={feeds.reload} />
      <Sample loaded={status?.sample_loaded ?? false} onChange={onChange} />
    </div>
  );
}

function SyncNote({ result }: { result: SyncResult }) {
  const added = result.feeds.reduce((n, f) => n + f.new_articles, 0);
  const failed = result.feeds.filter((f) => f.status === "error").length;
  const fresh = result.feeds.filter((f) => f.status === "fresh").length;
  return (
    <p role="status" className="mt-4 text-sm">
      {plural(added, "new article")}.
      {failed > 0 && ` ${plural(failed, "feed")} could not be updated.`}
      {fresh > 0 && ` ${plural(fresh, "feed")} skipped because of a recent update.`}
      {result.pending_analysis > 0 && ` ${plural(result.pending_analysis, "story is", "stories are")} ready to compare in the digest.`}
    </p>
  );
}

function AddFeed({ onAdded }: { onAdded: () => Promise<void> }) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const { busy, error, run } = useAction();
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const ok = await run("add", async () => {
      await api.addFeed(name.trim(), url.trim());
      await onAdded();
    });
    if (ok) {
      setName("");
      setUrl("");
    }
  };
  return (
    <Section title="Add a feed" className="mt-10">
      <form onSubmit={submit} className="mt-4 grid items-end gap-4 sm:grid-cols-[1fr_2fr_auto]">
        <div>
          <label className="label" htmlFor="feed-name">Outlet name</label>
          <input id="feed-name" className="field" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="feed-url">Feed address</label>
          <input id="feed-url" className="field" type="url" required placeholder="https://" value={url} onChange={(e) => setUrl(e.target.value)} />
        </div>
        <button className="btn" disabled={!!busy}>Add feed</button>
      </form>
      {error && <Problem message={error} />}
    </Section>
  );
}

function Sample({ loaded, onChange }: { loaded: boolean; onChange: () => void }) {
  const { busy, error, run } = useAction();
  const toggle = () => run("sample", async () => {
    await (loaded ? api.removeSample() : api.loadSample());
    onChange();
  });
  return (
    <Section title="Sample stories" className="mt-12 border-t border-rule pt-8"
      note="15 made-up stories from four fictional outlets. They work offline and are also what the eval bench runs on.">
      <button className="btn mt-4" disabled={!!busy} onClick={toggle}>
        {busy ? "Working…" : loaded ? "Remove sample stories" : "Load sample stories"}
      </button>
      {error && <Problem message={error} />}
    </Section>
  );
}
