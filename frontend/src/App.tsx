import { Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "./api/client";
import { useHash, useResource } from "./components/hooks";
import { DigestView } from "./pages/DigestView";
import { EvalBenchView } from "./pages/EvalBenchView";
import { FeedManager } from "./pages/FeedManager";
import { StoryDiffView } from "./pages/StoryDiffView";

const NAV = [
  { href: "#/", label: "Digest", match: /^\/($|day|story)/ },
  { href: "#/feeds", label: "Feeds", match: /^\/feeds/ },
  { href: "#/evals", label: "Eval bench", match: /^\/evals/ },
];

export default function App() {
  const path = useHash();
  const status = useResource(api.status, "status");
  useEffect(() => {
    // Braces matter: scrollTo can return a promise, which React would call as a cleanup function.
    window.scrollTo(0, 0);
  }, [path]);

  const story = /^\/story\/(\d+)$/.exec(path)?.[1];
  const day = /^\/day\/(\d{4}-\d{2}-\d{2})$/.exec(path)?.[1];
  let page;
  if (story) page = <StoryDiffView key={story} id={Number(story)} status={status.data} />;
  else if (path === "/feeds") page = <FeedManager status={status.data} onChange={status.reload} />;
  else if (path === "/evals") page = <EvalBenchView status={status.data} />;
  else page = <DigestView key={day} day={day} status={status.data} onChange={status.reload} />;

  return (
    <div className="mx-auto max-w-6xl px-5 pb-24 sm:px-8">
      <header className="flex flex-wrap items-center justify-between gap-x-8 gap-y-3 border-b border-ink py-5">
        <a href="#/" className="font-serif text-xl font-semibold">Fact-Diff Reader</a>
        <div className="flex items-center gap-6">
          <nav aria-label="Main" className="flex gap-5 text-sm">
            {NAV.map((n) => {
              const current = n.match.test(path);
              return (
                <a key={n.href} href={n.href} aria-current={current ? "page" : undefined}
                  className={`border-b-2 py-1.5 transition-colors ${current ? "border-pencil font-medium" : "border-transparent text-soft hover:text-ink"}`}>
                  {n.label}
                </a>
              );
            })}
          </nav>
          <ThemeToggle />
        </div>
      </header>
      <main>{page}</main>
    </div>
  );
}

function ThemeToggle() {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme ?? "paper");
  const next = theme === "slate" ? "paper" : "slate";
  return (
    <button
      type="button"
      className="grid size-9 place-items-center rounded text-soft hover:text-ink"
      aria-label={`Switch to the ${next === "slate" ? "dark" : "light"} theme`}
      onClick={() => {
        document.documentElement.dataset.theme = next;
        localStorage.setItem("theme", next);
        setTheme(next);
      }}
    >
      {theme === "slate" ? <Sun size={17} aria-hidden /> : <Moon size={17} aria-hidden />}
    </button>
  );
}
