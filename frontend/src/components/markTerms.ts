export interface Segment {
  text: string;
  marked: boolean;
}

/** Split text so that whole-word occurrences of `terms` can be styled. Longer terms win. */
export function markTerms(text: string, terms: string[]): Segment[] {
  const usable = terms.filter((t) => t.trim() !== "").sort((a, b) => b.length - a.length);
  if (usable.length === 0) return [{ text, marked: false }];
  const escaped = usable.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const pattern = new RegExp(`(?<![\\p{L}\\p{N}])(?:${escaped.join("|")})(?![\\p{L}\\p{N}])`, "giu");
  const segments: Segment[] = [];
  let at = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > at) segments.push({ text: text.slice(at, match.index), marked: false });
    segments.push({ text: match[0], marked: true });
    at = match.index + match[0].length;
  }
  if (at < text.length) segments.push({ text: text.slice(at), marked: false });
  return segments;
}
