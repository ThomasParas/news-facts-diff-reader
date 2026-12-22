import { expect, test } from "vitest";
import { markTerms } from "../components/markTerms";

const marked = (text: string, terms: string[]) => markTerms(text, terms).filter((s) => s.marked).map((s) => s.text);

test("marks terms without regard to case and keeps the full text", () => {
  const segments = markTerms("Taxpayers SOAKED by splurge", ["soaked"]);
  expect(segments.map((s) => s.text).join("")).toBe("Taxpayers SOAKED by splurge");
  expect(segments.filter((s) => s.marked).map((s) => s.text)).toEqual(["SOAKED"]);
});

test("does not mark a term inside a longer word", () => {
  expect(marked("Warden warns of war", ["war"])).toEqual(["war"]);
});

test("prefers the longest of two overlapping terms", () => {
  expect(marked("A miracle brew works", ["miracle", "miracle brew"])).toEqual(["miracle brew"]);
});

test("treats punctuation in terms literally", () => {
  expect(marked("Is it (really) over?", ["(really)"])).toEqual(["(really)"]);
});

test("returns the text unmarked when there are no usable terms", () => {
  expect(markTerms("Plain", ["", "absent"])).toEqual([{ text: "Plain", marked: false }]);
});
