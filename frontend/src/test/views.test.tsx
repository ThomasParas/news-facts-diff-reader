import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import App from "../App";
import { digest, runV1, runV2, status, story } from "./data";

type Handler = unknown | ((init?: RequestInit) => unknown);
let routes: Record<string, Handler>;
let calls: { key: string; body: unknown }[];

beforeEach(() => {
  calls = [];
  routes = {
    "GET /api/status": status,
    "GET /api/digest": digest,
    "GET /api/stories/1": story,
    "GET /api/feeds": [],
    "GET /api/evals/prompts": [
      { version: "v1_basic", description: "Minimal.", blind_outlets: false },
      { version: "v2_evidence_locked", description: "Strict.", blind_outlets: true },
    ],
    "GET /api/evals/runs": [runV2, runV1],
    "GET /api/evals/runs/1": runV1,
    "GET /api/evals/runs/2": runV2,
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url}`;
    calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (!(key in routes)) return new Response(JSON.stringify({ detail: `No route ${key}` }), { status: 404 });
    const route = routes[key];
    const value = await (typeof route === "function" ? route(init) : route);
    return value instanceof Response ? value : new Response(value === undefined ? null : JSON.stringify(value), { status: value === undefined ? 204 : 200 });
  }));
});

function open(hash: string) {
  window.location.hash = hash;
  return render(<App />);
}

test("digest lists neutral headlines and reveals shared facts on request", async () => {
  open("#/");
  expect(await screen.findByRole("heading", { name: "Council approves $480 million bond" })).toBeInTheDocument();
  expect(screen.getByText("2 outlets")).toBeInTheDocument();
  expect(screen.queryByText("The bond is $480 million.")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: /1 shared fact/i }));
  expect(screen.getByText("The bond is $480 million.")).toBeInTheDocument();
});

test("digest offers the sample corpus when there is nothing to read", async () => {
  routes["GET /api/digest"] = { day: null, days: [], stories: [], pending_analysis: 0 };
  routes["POST /api/feeds/sample"] = () => {
    routes["GET /api/digest"] = digest;
    return { articles: 52, pending_analysis: 0 };
  };
  open("#/");
  await userEvent.click(await screen.findByRole("button", { name: /load sample stories/i }));
  expect(await screen.findByRole("heading", { name: "Council approves $480 million bond" })).toBeInTheDocument();
});

function threePending(paid = false) {
  const done = new Set<number>();
  routes["GET /api/status"] = { ...status, provider: paid ? "anthropic" : "ollama", scripted: false, paid };
  routes["GET /api/digest"] = () => ({
    ...digest, pending_analysis: 3 - done.size,
    stories: [1, 2, 3].map((id) => ({ ...digest.stories[0]!, id, analyzed: done.has(id), neutral_headline: done.has(id) ? `Plain ${id}` : null })),
  });
  for (const id of [1, 2, 3]) routes[`POST /api/stories/${id}/analyze`] = () => { done.add(id); return story; };
  return done;
}

test("a local model compares stories one at a time and shows each as it finishes", async () => {
  threePending();
  let release = () => {};
  const second = new Promise<void>((resolve) => { release = resolve; });
  const analyze = routes["POST /api/stories/2/analyze"] as () => unknown;
  routes["POST /api/stories/2/analyze"] = async () => { await second; return analyze(); };
  open("#/");
  await userEvent.click(await screen.findByRole("button", { name: "Compare 3 stories" }));
  expect(await screen.findByRole("heading", { name: "Plain 1" })).toBeInTheDocument();
  expect(screen.getByText(/story 2 of 3/i)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: /stop/i }));
  release();
  expect(await screen.findByRole("heading", { name: "Plain 2" })).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("button", { name: "Compare 1 story" })).toBeEnabled());
  expect(calls.some((c) => c.key === "POST /api/stories/3/analyze")).toBe(false);
});

test("one story that fails does not stop the others", async () => {
  threePending();
  routes["POST /api/stories/1/analyze"] = () => new Response(JSON.stringify({ detail: "Output did not match" }), { status: 502 });
  open("#/");
  await userEvent.click(await screen.findByRole("button", { name: "Compare 3 stories" }));
  expect(await screen.findByRole("heading", { name: "Plain 3" })).toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent("Output did not match");
});

test("a paid model compares everything in one request so the spending cap covers all of it", async () => {
  threePending(true);
  routes["POST /api/digest/analyze"] = { analyzed: 3, remaining: 0, cost_usd: 0.1, message: null };
  open("#/");
  await userEvent.click(await screen.findByRole("button", { name: "Compare 3 stories" }));
  await waitFor(() => expect(calls.some((c) => c.key === "POST /api/digest/analyze")).toBe(true));
  expect(calls.some((c) => c.key.startsWith("POST /api/stories"))).toBe(false);
});

test("a server error is explained and can be retried", async () => {
  routes["GET /api/digest"] = () => new Response("bad gateway", { status: 502 });
  open("#/");
  expect(await screen.findByRole("alert")).toHaveTextContent(/not responding/i);
  routes["GET /api/digest"] = digest;
  await userEvent.click(screen.getByRole("button", { name: /try again/i }));
  expect(await screen.findByRole("heading", { name: "Council approves $480 million bond" })).toBeInTheDocument();
});

test("clicking an outlet shows its exact quote highlighted in context", async () => {
  open("#/story/1");
  const facts = await screen.findByRole("region", { name: "Shared facts" });
  const chip = within(facts).getByRole("button", { name: /The Daily Blare/ });
  expect(chip).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(chip);
  expect(chip).toHaveAttribute("aria-expanded", "true");
  expect(facts.querySelector("mark")).toHaveTextContent("eye-watering $480 million bond");
  expect(facts).toHaveTextContent("Rammed through an eye-watering $480 million bond!");
});

test("a real quote about something else is not described as missing from the article", async () => {
  const fact = story.analysis!.shared_facts[0]!;
  const other = { ...fact.evidence[1]!, outlet_name: "Harbor Post", quote: "a new park opened", verified: false, off_topic: true };
  routes["GET /api/stories/1"] = { ...story, analysis: { ...story.analysis, shared_facts: [{ ...fact, evidence: [...fact.evidence, other] }] } };
  open("#/story/1");
  const facts = await screen.findByRole("region", { name: "Shared facts" });
  await userEvent.click(within(facts).getByRole("button", { name: /Harbor Post/ }));
  expect(facts).toHaveTextContent("“a new park opened” is in this article, but it is about something else");
  expect(facts).not.toHaveTextContent("was not found");
});

test("loaded words are marked in the original headline, with a text equivalent", async () => {
  open("#/story/1");
  const originals = await screen.findByRole("region", { name: "Original headlines" });
  expect(originals.querySelector("s")).toHaveTextContent("SOAKED");
});

test("single-source and unverified claims are kept apart from shared facts", async () => {
  open("#/story/1");
  const facts = await screen.findByRole("region", { name: "Shared facts" });
  const others = screen.getByRole("region", { name: "Not shared facts" });
  expect(facts).not.toHaveTextContent("The mayor resigned.");
  expect(others).toHaveTextContent("The mayor resigned.");
  expect(others).toHaveTextContent("1 of 2 required outlets");
  expect(others).toHaveTextContent("3,200 jobs");
});

test("article links that are not web addresses are not rendered as links", async () => {
  routes["GET /api/stories/1"] = { ...story, articles: story.articles.map((a) => ({ ...a, url: "javascript:alert(1)", is_sample: false })) };
  open("#/story/1");
  const framing = await screen.findByRole("region", { name: "How each outlet frames it" });
  expect(within(framing).queryByRole("link")).not.toBeInTheDocument();
});

test("feeds can be added, and server errors appear next to the form", async () => {
  routes["POST /api/feeds"] = () => new Response(JSON.stringify({ detail: "This feed is already in your list." }), { status: 409 });
  open("#/feeds");
  await userEvent.type(await screen.findByLabelText("Outlet name"), "Paper");
  await userEvent.type(screen.getByLabelText("Feed address"), "https://paper.example/rss");
  await userEvent.click(screen.getByRole("button", { name: "Add feed" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("already in your list");
  expect(calls.find((c) => c.key === "POST /api/feeds")?.body).toEqual({ name: "Paper", url: "https://paper.example/rss" });
});

test("eval bench says scripted scores are scripted and guaranteed scores are guaranteed", async () => {
  open("#/evals");
  expect(await screen.findByText(/these scores are scripted/i)).toBeInTheDocument();
  const row = screen.getByRole("row", { name: /stable when outlets change/i });
  expect(row).toHaveTextContent("70%");
  expect(row).toHaveTextContent(/guaranteed/i);
});

test("a failed case shows what changed between the original and masked runs", async () => {
  open("#/evals");
  await userEvent.click(await screen.findByRole("button", { name: /Transit funding/ }));
  const detail = screen.getByRole("region", { name: "Transit funding" });
  expect(detail).toHaveTextContent("quote is not in a1");
  expect(detail).toHaveTextContent("Only when names are shown.");
  expect(detail).toHaveTextContent("Only when names are hidden.");
});

test("only the changed sentences of a summary are highlighted", async () => {
  const base = structuredClone(runV1);
  base.cases[0]!.output!.neutral_summary = "The vote passed. Work starts in March.";
  base.cases[0]!.outlet_variant!.output!.neutral_summary = "The vote passed. Work starts soon.";
  routes["GET /api/evals/runs/1"] = base;
  open("#/evals");
  await userEvent.click(await screen.findByRole("button", { name: /Transit funding/ }));
  const marks = [...screen.getByRole("region", { name: "Transit funding" }).querySelectorAll("mark")].map((m) => m.textContent);
  expect(marks).toContain("Work starts in March.");
  expect(marks).toContain("Work starts soon.");
  expect(marks.join()).not.toContain("The vote passed.");
});

test("identical answers are described once instead of shown side by side", async () => {
  open("#/evals");
  await userEvent.click(await screen.findByRole("button", { name: /Transit funding/ }));
  const detail = screen.getByRole("region", { name: "Transit funding" });
  expect(detail).toHaveTextContent(/Article order\s*Same answer/);
  expect(within(detail).queryByText("Shuffled")).not.toBeInTheDocument();
});

test("paid providers cannot be chosen while paid runs are locked", async () => {
  open("#/evals");
  const provider = await screen.findByLabelText("Provider");
  expect(within(provider).getByRole("option", { name: /anthropic/i })).toBeDisabled();
});

test("a paid run needs a spending cap", async () => {
  routes["GET /api/status"] = { ...status, paid_runs_allowed: true };
  open("#/evals");
  await userEvent.selectOptions(await screen.findByLabelText("Provider"), "anthropic");
  const run = screen.getByRole("button", { name: "Run evals" });
  expect(run).toBeDisabled();
  await userEvent.type(screen.getByLabelText(/spending cap/i), "0.25");
  expect(run).toBeEnabled();
  routes["POST /api/evals/runs"] = [];
  await userEvent.click(run);
  await waitFor(() => expect(calls.find((c) => c.key === "POST /api/evals/runs")?.body).toMatchObject({ provider: "anthropic", max_cost_usd: 0.25, limit: 2 }));
});

test("moving from the digest to a story and back keeps the page working", async () => {
  open("#/");
  await screen.findByRole("heading", { name: "Council approves $480 million bond" });
  window.location.hash = "#/story/1";
  expect(await screen.findByRole("region", { name: "Shared facts" })).toBeInTheDocument();
  window.location.hash = "#/";
  expect(await screen.findByText("2 outlets")).toBeInTheDocument();
});
