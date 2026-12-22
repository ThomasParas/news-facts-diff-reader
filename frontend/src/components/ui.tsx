import type { ReactNode } from "react";
import { markTerms } from "./markTerms";

export function Problem({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div role="alert" className="my-4 flex flex-wrap items-center gap-x-4 gap-y-2 border-l-2 border-doubt pl-4 text-sm">
      <span>{message}</span>
      {retry && <button className="btn" onClick={retry}>Try again</button>}
    </div>
  );
}

export function Loading({ what }: { what: string }) {
  return <p role="status" className="py-12 text-sm text-soft">Loading {what}…</p>;
}

export function Struck({ text, terms }: { text: string; terms: string[] }) {
  return markTerms(text, terms).map((s, i) => (s.marked ? <s key={i} className="struck">{s.text}</s> : <span key={i}>{s.text}</span>));
}

export function Section({ title, note, className = "", children }: { title: string; note?: ReactNode; className?: string; children: ReactNode }) {
  return (
    <section aria-label={title} className={className}>
      <h2 className="text-lg font-semibold">{title}</h2>
      {note && <p className="mt-1 max-w-prose text-sm text-soft">{note}</p>}
      {children}
    </section>
  );
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

const PROMPT_NAMES: Record<string, string> = { v1_basic: "v1 basic", v2_evidence_locked: "v2 evidence-locked" };
export const promptName = (version: string) => PROMPT_NAMES[version] ?? version;

/** Feed content is untrusted: only ordinary web addresses become links. */
export const isWebAddress = (url: string) => /^https?:\/\//i.test(url);

export function dayName(day: string): string {
  // Noon avoids shifting to the previous day in time zones behind UTC.
  return new Date(`${day}T12:00:00`).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
}

export const dateTime = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
