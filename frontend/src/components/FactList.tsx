import { Check } from "lucide-react";
import { useId, useState } from "react";
import type { CheckedFact } from "../api/client";

/** Shared facts. Each outlet opens the passage its quote was found in. */
export function FactList({ facts }: { facts: CheckedFact[] }) {
  return (
    <ol className="divide-y divide-rule">
      {facts.map((fact, i) => <FactItem key={i} fact={fact} />)}
    </ol>
  );
}

function FactItem({ fact }: { fact: CheckedFact }) {
  const [open, setOpen] = useState<number>();
  const panel = useId();
  const shown = open === undefined ? undefined : fact.evidence[open];
  return (
    <li className="py-4 first:pt-3">
      <p className="font-serif text-[1.0625rem] leading-relaxed">{fact.claim}</p>
      <div className="mt-2 flex flex-wrap gap-2">
        {fact.evidence.map((e, i) => (
          <button
            key={i}
            type="button"
            title={e.verified ? `“${e.quote}”` : e.off_topic ? "This quote is about something else" : "This quote was not found in the article"}
            aria-expanded={open === i}
            aria-controls={panel}
            onClick={() => setOpen(open === i ? undefined : i)}
            className={`inline-flex min-h-7 items-center gap-1.5 rounded border px-2 text-[0.8125rem] transition-colors ${
              open === i ? "border-pencil bg-wash" : "border-rule hover:border-pencil"
            } ${e.verified ? "" : "text-doubt line-through"}`}
          >
            {e.verified && <Check size={13} strokeWidth={2.5} className="text-pencil" aria-hidden />}
            {e.outlet_name}
          </button>
        ))}
      </div>
      <div id={panel} aria-live="polite">
        {shown && (
          <blockquote className="mt-3 border-l-2 border-pencil pl-4 font-serif text-[0.9375rem] leading-relaxed whitespace-pre-line text-soft">
            {shown.verified ? (
              <>{shown.before}<mark className="text-ink">{shown.quote}</mark>{shown.after}</>
            ) : (
              <>“{shown.quote}” {shown.off_topic ? "is in this article, but it is about something else" : "was not found in this article"}, so it does not count as support.</>
            )}
          </blockquote>
        )}
      </div>
    </li>
  );
}
