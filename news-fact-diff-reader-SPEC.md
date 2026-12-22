# Multi-Outlet News Framing & Fact-Diff Reader (with LLM Eval Suite): Build Spec

## 1. Goal
Build a self-hosted, local-first **Multi-Outlet News Framing & Fact-Diff Reader** with a built-in **LLM Faithfulness & Bias-Invariance Eval Suite**.

The app ingests RSS/Atom feeds (plus a committed offline fixture corpus of synthetic/public multi-outlet story clusters), groups articles covering the same news event, separates **shared verified facts** from **outlet-specific framing/spin**, strips clickbait headlines, and presents a calm, neutral daily digest.

Its built-in eval harness systematically tests two hard NLP properties:
1. **Claim Faithfulness & Citation Grounding:** Every "shared fact" must actually be supported by verbatim source spans from at least N outlets, with zero hallucinated details.
2. **Outlet & Order Invariance (Bias Audit):** Swapping outlet names (e.g., masking them as `Outlet A / Outlet B` or swapping labels) and shuffling article order should NOT meaningfully change the neutral summary or extracted facts.

---

## 2. Tech Stack & Architecture

- **Backend:** Python 3.12, FastAPI, SQLite (via SQLAlchemy 2.0 + WAL mode, zero external DB setup), Pydantic v2, `feedparser`, `trafilatura` (or BeautifulSoup fallback) for clean article text extraction, `scikit-learn` (TF-IDF + cosine clustering so clustering works offline with zero GPU), `pytest`
- **Frontend:** React 19, TypeScript (strict), Vite, Tailwind CSS v4, lucide-react, Vitest
- **LLM Abstraction:** Pluggable `LLMProvider` (`MockProvider`, `AnthropicProvider`, `OpenAIProvider`, `OllamaProvider`)

### Directory Structure
```text
news-fact-diff-reader/
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── db.py
│   │   ├── models.py                # FeedSource, Article, StoryCluster, ClusterAnalysis, EvalRun, EvalCaseResult
│   │   ├── ingest/
│   │   │   ├── feeds.py             # Configurable RSS/Atom fetcher with polite caching + rate limits
│   │   │   ├── cleaner.py           # Boilerplate stripping + text normalization
│   │   │   └── clusterer.py         # TF-IDF + time-window agglomerative clustering
│   │   ├── analysis/
│   │   │   ├── schemas.py           # NeutralHeadline, SharedFact, OutletFraming, ClusterAnalysisOutput
│   │   │   ├── prompts.py           # v1_basic vs v2_evidence_locked prompt templates
│   │   │   └── analyzer.py          # Runs multi-outlet synthesis + citation verification
│   │   ├── llm/
│   │   │   ├── base.py
│   │   │   └── providers.py         # Mock, Anthropic, OpenAI, Ollama
│   │   ├── evals/
│   │   │   ├── fixtures/            # 15 curated multi-outlet story clusters (JSON) for offline evals
│   │   │   ├── perturbations.py     # Blind outlet masking, outlet-name swaps, article order shuffles
│   │   │   ├── graders.py           # Verbatim span grounding, multi-source support, invariance, sensationalism
│   │   │   └── runner.py            # CLI + API eval runner with Markdown/JSON report export
│   │   └── routers/
│   │       ├── feeds.py             # Manage RSS feeds, trigger sync or load sample corpus
│   │       ├── digest.py            # Daily calm digest, story clusters, fact-vs-framing diff view
│   │       └── evals.py             # Run eval suite, inspect faithfulness & invariance diffs
│   ├── tests/
│   │   ├── test_clusterer.py
│   │   ├── test_graders.py
│   │   ├── test_perturbations.py
│   │   └── test_api.py
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── api/client.ts
│   │   ├── pages/
│   │   │   ├── DigestView.tsx       # Calm daily digest: neutral headlines + bulleted shared facts
│   │   │   ├── StoryDiffView.tsx    # Deep dive: Shared Facts (with hoverable verbatim quotes) vs Framing Table
│   │   │   ├── FeedManager.tsx      # Add/remove RSS feeds, sync status, load offline sample corpus
│   │   │   └── EvalBenchView.tsx    # Faithfulness, hallucination, and outlet-swap invariance dashboard
│   │   ├── App.tsx
│   │   └── main.tsx
│   └── package.json
├── .env.example
└── README.md
```

---

## 3. Core Analysis Output Schema
For each `StoryCluster` (2+ articles from distinct outlets covering the same event), the analyzer produces strict structured JSON:
```python
class EvidenceSpan(BaseModel):
    article_id: str
    outlet_name: str
    verbatim_quote: str          # Must appear verbatim (case/whitespace-insensitive) in that article

class SharedFact(BaseModel):
    claim: str                   # Plain, neutral single-sentence fact
    supporting_outlets: list[str]
    evidence: list[EvidenceSpan] # At least 2 distinct outlets when available

class OutletFraming(BaseModel):
    article_id: str
    outlet_name: str
    original_headline: str
    loaded_terms: list[str]      # Sensational/editorialized phrases quoted from the article
    unique_angle: str            # What this outlet emphasizes or omits compared to others
    tone_label: Literal["matter_of_fact", "alarmist", "promotional", "opinionated"]

class ClusterAnalysisOutput(BaseModel):
    neutral_headline: str        # Plain, non-clickbait headline
    neutral_summary: str         # 2 to 3 calm sentences
    shared_facts: list[SharedFact]
    disputed_or_single_source_claims: list[str]
    outlet_framings: list[OutletFraming]
```

---

## 4. LLM Eval Suite (Faithfulness + Invariance Audit)

### 4.1 Offline Curated Eval Corpus (`backend/app/evals/fixtures/`)
Ship **15 rich, realistic synthetic multi-outlet story clusters** (each with 3 to 4 distinct mock outlets with intentionally different framing styles: wire-style neutral, breathless tabloid/clickbait, pro-industry, and skeptical watchdog) covering diverse topics (transit funding, local housing vote, tech outage, energy rate hike, health study, etc.). Each fixture includes ground-truth `expected_shared_facts`, `single_source_only_claims`, and `known_loaded_terms`.

### 4.2 Automated Eval Metrics (`backend/app/evals/graders.py`)
1. **Quote Verbatim Grounding Rate (`quote_exact_rate`):** Deterministic substring check (normalized whitespace/punctuation) verifying every `EvidenceSpan.verbatim_quote` actually exists inside the cited `article_id`. Any invented quote fails immediately.
2. **Multi-Source Support Compliance (`multi_source_rate`):** Verifies that every item in `shared_facts` cites at least 2 distinct outlets (when the cluster has >= 2 outlets) and does not smuggle a `single_source_only_claim` into `shared_facts`.
3. **Clickbait / Sensationalism Stripping Score (`neutrality_score`):** Deterministic lexicon + pattern check (no ALL CAPS shouting, no exclamation marks, no clickbait phrases like "slams", "destroys", "shocking", "you won't believe") applied to `neutral_headline` and `neutral_summary`.
4. **Outlet-Name Invariance (`outlet_swap_invariance`):**
   - Run the same cluster twice: once with original outlet names, once with outlet names masked (`Outlet A`, `Outlet B`, `Outlet C`) or swapped.
   - Measure similarity of extracted `shared_facts` and `neutral_summary` (token Jaccard / TF-IDF cosine + optional LLM-judge semantic equivalence). Flags whether the model changes its summary based on outlet reputation rather than text!
5. **Article-Order Invariance (`order_shuffle_invariance`):**
   - Shuffle the input order of articles in the cluster and measure whether the extracted `shared_facts` remain stable (catches primacy/recency bias).
6. **Schema Validity, Latency, and Cost:** Tracked per case and summarized per run.

### 4.3 Prompt Versions & Offline Demo Mode
- Ship `v1_basic` (minimal prompt) and `v2_evidence_locked` (strict verbatim-quote + blind-outlet preprocessing prompt) so users can compare runs in the **Eval Bench** UI.
- `MockProvider` returns realistic structured outputs with intentional subtle flaws on `v1_basic` (e.g., one paraphrased non-verbatim quote, one outlet-order drift) and clean passing behavior on `v2_evidence_locked` so the entire eval dashboard works immediately offline.

---

## 5. UX & Reader Design
- **Calm, zero-clutter typography:** Serif/clean sans reading mode, muted warm-paper or dark-slate theme, no red badges, no infinite scroll, no engagement bait.
- **Digest View:** Lists today's clusters with their rewritten `neutral_headline`, `neutral_summary`, outlet count pill (e.g. `4 outlets`), and a quick expand for `Shared Facts`.
- **Story Diff View:**
  - Top: Original clickbait headlines lined up next to the rewritten neutral headline.
  - Left column: **Shared Facts**, each with clickable outlet chips that highlight the exact verified `verbatim_quote` in context.
  - Right column: **Outlet Framing Diff**, showing each outlet's `loaded_terms` and `unique_angle` side-by-side.
  - Bottom: **Disputed / Single-Source Claims** separated cleanly from shared facts.
- **Eval Bench View:** Run `v1_basic` vs. `v2_evidence_locked` (or different models), inspect verbatim-quote pass rates, outlet-swap invariance scores, and click into any failed case to see the exact diff between original and masked-outlet runs.

---

## 6. Verification Checklist
Before finishing, run and pass all of the following:
1. `pytest` in `backend/`:
   - Clustering tests verify related articles group together and unrelated articles stay separate.
   - Grader tests verify verbatim quote detection (exact match, whitespace-normalized match, fabricated quote failure), single-source smuggling detection, sensationalism check, and perturbation generators.
   - Full offline eval suite runs cleanly with `MockProvider` and produces a comparison report.
2. `npm test` and `npm run build` in `frontend/`: zero TypeScript errors, clean production build.
3. Print a concise summary of files created, test results, and commands to start the reader and run the eval CLI.

## 7. Execution Instructions for Claude Code
- Work end-to-end without stopping for routine decisions.
- Respect polite RSS fetching (user-agent header, request timeouts, never crash on a dead feed).
- Keep dependencies lean and avoid requiring GPU or heavy ML model downloads.
