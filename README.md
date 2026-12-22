# Fact-Diff Reader

A local news reader that groups coverage of the same event, shows which facts several outlets agree on (each with an exact quote), and sets each outlet's framing beside it. It comes with an eval suite that checks whether the model's quotes are real and whether its answers change when outlet names or article order change.

It runs offline by default. No API key or account is needed to try it.

## Start the reader

You need Python 3.12 or later, [uv](https://docs.astral.sh/uv/) and Node 22 or later.

```bash
cd frontend && npm install && npm run build
```

```bash
cd backend && uv sync && uv run uvicorn app.main:app --port 8790
```

Open <http://localhost:8790> and choose **Load sample stories**. Build the frontend before starting the server, because the server looks for `frontend/dist` when it starts.

To work on the frontend with live reload, keep the backend running and also run `npm run dev` in `frontend/`, then open <http://localhost:5173>.

## Read real news

Add at least two outlets under **Feeds**, choose **Update all feeds**, then open the digest. Stories covered by only one outlet are not shown.

The offline demo has prepared answers only for the sample stories. For real articles it falls back to simple sentence matching, which is rough. For useful results, choose a model in `.env` (copy `.env.example`):

| Provider | Setup |
| --- | --- |
| Ollama (local, free) | `LLM_PROVIDER=ollama` and `LLM_MODEL` set to a model you have pulled (`ollama list` shows them) |
| Anthropic (paid) | `uv sync --extra anthropic`, then `ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart` |
| OpenAI (paid) | `uv sync --extra openai`, then set `OPENAI_API_KEY` and `LLM_MODEL` |

**Local models.** The limits and prompt were tuned with `ornith-1.5:9b` on an M1 Max with 32 GB of memory, where a story takes about 30 to 70 seconds. Models of 18 GB did not answer in time there while other programs were using the memory. A full eval run makes about 75 calls, so expect it to take over an hour.

The default Anthropic model, `claude-opus-5-6`, requires 30-day data retention. If your organization uses zero data retention, set `LLM_MODEL=claude-opus-5-5`.

**Spending.** Paid providers are refused until you set `ALLOW_PAID_API_RUNS=true`. Every paid action then has a hard cap: `MAX_COST_PER_RUN_USD` in the reader, `--max-cost` in the eval CLI. The reader never starts a paid comparison by itself.

## Run the evals

Use the **Eval bench** page, or the command line:

```bash
cd backend && uv run python -m app.evals.runner --provider mock
```

This compares both prompts on 15 stories (52 articles) and writes `reports/report.md` and `reports/report.json`.

For a paid model, estimate first, then run a small pilot, then read its measured cost before running everything:

```bash
cd backend && uv run python -m app.evals.runner --provider anthropic --limit 2 --max-cost 0.50 --dry-run
```

Remove `--dry-run` to run the pilot. Other options: `--prompt`, `--model`, `--outlet-mode swap`, `--judge`, `--repeat-baseline`, `--seed` and `--out`.

### What is measured

| Metric | Question |
| --- | --- |
| Quotes found verbatim | Does each quote appear word for word in the cited article? |
| Facts backed by enough outlets | Does each shared fact have real quotes about it from two outlets? |
| Figures found in sources | Does each number appear in the cited articles? |
| Neutral wording | Is the headline and summary free of shouting, clickbait and loaded words? |
| Expected facts found | How many of the known shared facts were reported? |
| Stable when outlets change | Is the answer the same when outlet names are hidden or swapped? |
| Stable when order changes | Is the answer the same when the articles are shuffled? |

### How to read the scores

- **Offline demo scores are scripted.** The demo adds mistakes to v1 on purpose. It proves the checks catch them. It says nothing about a real model, or about which prompt is better.
- **"Guaranteed" is not a measurement.** The v2 prompt hides outlet names from the model, so changing them sends identical text. The runner detects this and skips the call.
- **Models vary between identical calls.** Use `--repeat-baseline` to measure that. Differences smaller than it are not evidence of bias.
- **Neutral wording uses a word list.** It can flag a literal use, such as a fire that "destroys" a building, and it misses bias that uses plain words.
- **A real quote does not prove the claim.** The checks confirm that a quote exists, that it shares enough wording with the claim to be on topic, and that figures match. They cannot tell whether the quote means the same thing, and a true quote in completely different words is rejected.
- **The stories are made up.** Their articles are short and tidy, so real news will be harder.

## Tests

```bash
cd backend && uv run pytest
```

```bash
cd frontend && npm test && npm run build
```

No test uses the network or a paid API.

## Where things are

| Path | Contents |
| --- | --- |
| `backend/app/ingest/` | Feed fetching, article cleaning, clustering |
| `backend/app/analysis/` | Output schema, prompts, quote checking |
| `backend/app/llm/` | Providers, prices, spending cap |
| `backend/app/evals/` | Stories, perturbations, graders, runner |
| `backend/data/reader.db` | Your feeds, articles and results (delete it to start over) |
| `frontend/src/pages/` | Digest, story, feeds and eval bench |

The app has no login and is meant for your own computer. Do not expose it to a network.

## License

[MIT](LICENSE)
