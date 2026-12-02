# Mosaic Drishti

AI-assisted equity research for NSE-listed stocks.

## Data ingestion

Ingestion pulls data for the research universe (20 Nifty 50 stocks, defined in
`data/universe.py`) from Yahoo Finance via yfinance, validates it, and stores it
in Postgres:

- **Stock master data:** name, sector, industry and exchange (`stocks`)
- **Daily prices:** 5 years of open, high, low, close, adjusted close and volume (`price_history`)
- **Financials:** annual and quarterly revenue, net income, EPS, EBIT, debt, equity,
  assets and current liabilities, plus derived ratios (ROE, D/E, ROCE, P/E, P/B) for
  annual periods (`financial_data`)

Every run is idempotent: re-running updates existing rows instead of duplicating them.
A stored figure is never replaced with an empty one just because Yahoo stopped
reporting it: it's kept, with the date it was last reported, and the run's summary
counts these. Every ticker is fetched before any is written, and if one field would
be emptied or changed for more than 25% of the universe at once
(`INGEST_MASS_CHANGE_THRESHOLD`), that field isn't written in that run; the summary
lists it and the run exits 1.

### Running it

Start Postgres and apply the migrations once:

```bash
docker compose up -d
poetry run alembic upgrade head
```

Then:

```bash
make ingest                              # the whole universe
make ingest SYMBOLS="TCS.NS INFY.NS"     # just these symbols
```

`make ingest` first snapshots the database into `backups/` (git-ignored; the last 5
are kept), then runs `python -m data.ingestion`. To go back to a snapshot:

```bash
make restore SNAPSHOT=backups/mosaic_drishti_<timestamp>.dump
```

A restore snapshots the current state first (`..._pre-restore.dump`), so it can be
undone, and runs in one transaction.

`make ingest` It finishes with a summary such as
`20 tickers: 19 ok, 1 partial, 0 failed`, and exits non-zero if any ticker failed,
so a scheduler can tell when a run needs attention.

### What the statuses mean

| Status | Meaning |
|---|---|
| `ok` | Stock, prices and financials all written. |
| `partial` | Stock and prices written; financials failed and were skipped (the reason is logged). Ratios are still recalculated from previously stored financials. Exit code stays 0. |
| `failed` | Nothing written for that ticker, e.g. an unknown symbol, no price data, or too many invalid price rows. Exit code 1. |

Each ticker is written in a single transaction, so a ticker is never half-written.
Systemic problems (a code bug, yfinance changing its output, or a rate limit that
outlasts the retries) stop the whole run instead of failing every ticker one by one.

### Known data issues

Yahoo's data has quirks (inconsistent EPS restatements, banks with no EBIT,
dividend-adjusted prices that change over time, and more). They're documented,
with how ingestion handles each one, in
[docs/data_known_issues.md](docs/data_known_issues.md).

### Tests

```bash
make test               # unit tests: fast, no network, no database
make test-integration   # integration tests against a separate mosaic_drishti_test database
```

## Tracing (self-hosted Langfuse)

Every Agent 1 run is a trace you can open in Langfuse: the question and answer
at the root, then one **generation** per model call (the exact input the model
saw, its output, tokens) and one **tool** observation per tool call (arguments,
result, error code). Each trace is tagged with `stopped_reason`, `steps`, the
`model`, the git commit (`git_sha`, `+dirty` for uncommitted changes) and a
`prompt_version`: a hash of the system prompt and the tool definitions, so
traces from different prompt versions can be compared.

```bash
make langfuse-up     # first run creates secrets and API keys; UI at http://localhost:3000
make ask Q="Should I buy Infosys?"   # prints a link to the trace
make langfuse-down   # stops it; traces are kept in Docker volumes
```

**Self-hosted, not Langfuse Cloud:** traces hold every question and every
financial figure, so they stay on this machine (the same reason the agent calls
OpenAI with `store=False`). Telemetry to Langfuse is off, and the UI and storage
listen on localhost only. The price is weight: six containers (web, worker,
Postgres, ClickHouse, Redis, MinIO), about 3 GB of RAM when idle.

**Versions are pinned as a pair.** Python SDK v5 needs Langfuse server v4
(≥ 4.59.0); a v3 server would need SDK v4. We run server **4.90.0** (images
pinned in `infra/langfuse/docker-compose.override.yml`) with `langfuse`
**5.2.x** (`>=5.2.0,<6` in pyproject). Upgrade both together.

**How it's set up** (`infra/langfuse/`):
- `docker-compose.yml` is Langfuse's official file for v4.90.0, unchanged;
  `docker-compose.override.yml` holds our changes: pinned images, no host ports
  for Langfuse's own Postgres, Redis and ClickHouse (ours already uses 5432, and
  a local Redis uses 6379), localhost-only UI and MinIO, and no AI gateway.
- It runs as its own Compose project (`mosaic-langfuse`) with its own
  `infra/langfuse/.env` (git-ignored), so it never reads the app's `POSTGRES_*`.
- `scripts/langfuse_setup.py` generates that file once, including a project and
  API key pair created on first start, and adds `LANGFUSE_PUBLIC_KEY`,
  `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` to `.env`. The UI login is
  `LANGFUSE_INIT_USER_EMAIL` / `LANGFUSE_INIT_USER_PASSWORD` in that file.

**Tracing never breaks a run.** If Langfuse is down, the run completes and
the trace is dropped with a warning. Tracing is off when the keys aren't set,
with `LANGFUSE_TRACING_ENABLED=false`, and always in the unit tests.

## How we evaluate Agent 1

The unit tests check the agent loop's behaviour. The evaluation set checks its
**answers**, against the real model: `evals/fundamental/cases.yaml`.

```bash
make eval                       # every case 3 times; pass rate per case and per check
make eval CASE=q3_vague_bank    # one case
make eval-baseline              # run, then save evals/fundamental/baseline.json
```

- **Behaviour and facts.** Each case states what a good run looks like: the
  `stopped_reason`, tools that must or must not be called (with an expected error
  code or arguments), phrases the answer must or must not contain, and **facts**:
  numbers with a tolerance and a source. One check runs on every answer: every
  number must appear in the run's tool outputs, allowing for ₹ formatting,
  rounding and fraction ↔ %.
- **Facts come from outside the pipeline** (an annual report, not our database),
  or a data bug would be checked against itself.
- **Every case runs 3 times**, because the same question can get different
  answers: 3/3 is a result, 1/1 is luck.
- **All checks are code** (no LLM grading): cheap, repeatable, and they never
  disagree with themselves. Checks get unit tests too, so a false positive is
  fixed once and stays fixed.
- **Every run is compared with the committed baseline**, case by case. Each check
  is a score on the run's Langfuse trace, so a failure links to the trace that
  shows why. Run it after every prompt, tool-description or data change.
  `evals/fundamental/HISTORY.md` records each baseline and each change to the
  cases or checks.

### What it caught: HDFC Bank's equity

The first baseline asked "What was HDFC Bank's shareholders' equity at the end of
FY2026?" and checked the answer against the **HDFC Bank Integrated Report FY2026,
Consolidated Balance Sheet, p. 476**: ₹5,81,514.36 crore (Capital + Reserves and
surplus).

| | Agent's answer | Fact check |
|---|---|---|
| Before | ₹8,16,739.56 crore, stated confidently, 40% too high | **0/3** |
| After | no figure, and the reason: our source has HDFC Bank's US GAAP figures | **3/3** |

Every behaviour check had passed: the agent called the right tools and quoted
exactly what they returned. The data was wrong. Yahoo's HDFC Bank figures turned
out to be the US GAAP ones from its SEC filing (matching it to the paisa), which
include the merger goodwill and aren't comparable with Indian GAAP figures. Only a
fact from outside the pipeline could catch that. Those figures are now withheld
until an Indian GAAP source is added, and the annual-report fact is kept, inactive,
for when it is (`docs/data_known_issues.md`).
