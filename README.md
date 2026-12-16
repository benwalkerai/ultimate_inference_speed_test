# Ultimate Inference Speed Test

Benchmark and compare LLM inference endpoints. Measure time-to-first-token (TTFT), end-to-end latency, and tokens-per-second across multiple models and providers through a Flask web API plus a command-line interface.

## Features

- **Benchmark runner** — concurrent requests against any OpenAI-compatible `/v1/chat/completions` endpoint or native **Anthropic Messages API** endpoint (`provider: anthropic`), with TTFT, inter-token latency, and tokens/sec per request.
- **Workload profiles** — built-in work types (chat, prose, code, reasoning, summarization, structured JSON, long-context, shared-prefix) with distinct input/output profiles; add your own via API or CLI.
- **Conformance suites** — deterministic validation of what models actually *produce*: JSON-schema conformance, tool selection + argument validity, negative tool-call tests, format constraints. Scores per run and per request.
- **Goodput & SLOs** — requests-per-second that meet configured TTFT/ITL targets, concurrency sweeps that find the saturation point and best operating point.
- **Hardware-oriented metrics** — decode tok/s (generation speed), prefill tok/s (prompt-processing speed), aggregate throughput under concurrency, all with p50/p95/p99.
- **Hardware profiles & smart lookup** — attach GPU *or full-system* specs (CPU, RAM, SSD, VRAM, bandwidth, TDP, price) to endpoints; curated profiles (incl. NVIDIA DGX Spark), keyless web lookup (`POST /api/hardware/lookup`, Wikipedia-grounded), LLM-grounded enrichment, and manual entry for your own machines — every machine-generated profile is JSON-schema-validated before storage.
- **API-key auth** — optional gate for the whole app (`INFERENCE_BENCHMARK_API_KEY`); per-endpoint API keys for authenticated upstreams (Anthropic `x-api-key`, OpenAI `Authorization: Bearer`). Keys are never echoed back by the API.
- **Cost estimates** — auto-built pricing table (OpenRouter primary, LiteLLM fallback) gives every run an estimated USD cost.
- **Run history** — every benchmark is a stored `BenchmarkRun` grouping its per-request results; compare the latest run per endpoint × workload.
- **Web UI** — configure endpoints, pick a workload, run benchmarks, and explore runs, comparisons, and charts.
- **Reports** — deterministic periodic reports (fastest decode, lowest TTFT, most reliable, best for code, highest throughput) with an optional LLM judge for the intelligence ranking; viewable in the browser and storable as standalone HTML.
- **REST API** — create endpoints/workloads, run benchmarks, list/fetch runs and results, generate reports.
- **CLI** — `run`, `sweep`, `workloads`, `list-results`, `export`, `price`, `hardware`, and `report generate/list` commands for scripting and CI.
- **Persistence** — SQLite (or any SQLAlchemy-backed DB) stores endpoints, workloads, runs, per-request results, hardware profiles, pricing, and reports.
- **Tests + CI** — 205 tests (unit + integration, incl. SSE-parsing, Anthropic-streaming, auth, hardware lookup, and report-pipeline tests against real local servers) run on every push via GitHub Actions.

## Install

```bash
# Clone the repo
git clone <repo>
cd ultimate_inference_speed_test

# Create the virtualenv and install dependencies
cd inference-benchmark
uv sync

# Activate the environment
source .venv/bin/activate
```

`uv` is required. Install it from https://github.com/astral-sh/uv if you don't have it.

## Docker

A production-shaped image (uv-frozen deps, gunicorn, non-root user, healthcheck) is included:

```bash
cd inference-benchmark
docker compose up -d --build     # serves on http://localhost:5000
```

- Data persists in the `benchmark-data` volume at `/data/benchmark.db`.
- `extra_hosts` maps `host.docker.internal` to the Docker host, so endpoints running on the same machine can be benchmarked via `http://host.docker.internal:<port>`.
- To gate the app behind an API key, set `INFERENCE_BENCHMARK_API_KEY` in the compose environment (see the commented entry).
- Plain `docker build`/`docker run -p 5000:5000 .` works too; `DATABASE_URL` defaults to `sqlite:////data/benchmark.db` inside the image.

## Configuration

Configuration is read from environment variables and, for the CLI, an optional JSON config file.

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `sqlite:///benchmark.db` | SQLAlchemy database URI |
| `INFERENCE_BENCHMARK_CONFIG` | — | Path to a JSON config file used by the CLI |
| `INFERENCE_BENCHMARK_API_KEY` | — (auth off) | When set, every request must present this key (`X-API-Key` header, `Authorization: Bearer`, or the `/login` page form) |
| `INFERENCE_BENCHMARK_SECRET_KEY` | random per boot | Flask session signing key (only needed to keep login sessions across restarts) |
| `ANTHROPIC_API_KEY` | — | Fallback key for `--provider anthropic` CLI runs when no `--api-key` is given |

A CLI config file (`benchmark.config.json`) can set defaults so you don't repeat flags:

```json
{
  "endpoint": "local-llama",
  "url": "http://localhost:8080/v1/chat/completions",
  "model": "llama-3.1-8b",
  "prompt": "Explain quantum computing in simple terms.",
  "num_requests": 20,
  "concurrency": 5
}
```

## Quick start

Create an endpoint:

```bash
curl -X POST http://localhost:5000/api/endpoints \
  -H "Content-Type: application/json" \
  -d '{"name":"local-llama","url":"http://localhost:8080/v1/chat/completions","model":"llama-3.1-8b"}'
```

Run a benchmark (web):

```
GET  http://localhost:5000/        # configuration page
GET  http://localhost:5000/results # results dashboard
```

Run a benchmark (API):

```bash
curl -X POST http://localhost:5000/api/run-benchmark \
  -H "Content-Type: application/json" \
  -d '{"endpoint_name":"local-llama","num_requests":20,"concurrency":5}'
```

Run the server:

```bash
uv run python app.py
# or
flask --app app run --debug
```

## CLI

The CLI lives in `inference-benchmark/cli.py` and is invoked with `uv run python cli.py`.

### `run`

Run a benchmark and persist results.

```bash
# By endpoint name (must already exist in the DB)
uv run python cli.py run --endpoint local-llama --num-requests 20 --concurrency 5

# Ad-hoc URL/model
uv run python cli.py run --url http://localhost:8080/v1/chat/completions \
  --model llama-3.1-8b --num-requests 10 --concurrency 3

# With a config file
uv run python cli.py run --config benchmark.config.json
```

Options: `--endpoint`, `--url`, `--model`, `--prompt`, `--workload`, `--suite`, `--num-requests`, `--concurrency`, `--temperature`, `--max-tokens`, `--warmup`, `--slo-ttft-ms`, `--slo-itl-ms`, `--provider (openai|anthropic)`, `--api-key`, `--config`.

### `list-results`

List stored results, newest first.

```bash
uv run python cli.py list-results --endpoint local-llama --limit 20
```

Options: `--endpoint`, `--limit`.

### `export`

Export results to JSON or CSV.

```bash
uv run python cli.py export --format json --output results.json
uv run python cli.py export --format csv --output results.csv --endpoint local-llama
```

Options: `--endpoint`, `--limit`, `--format (json\|csv)`, `--output`.

### `workloads`

List available workload profiles (built-in + custom).

```bash
uv run python cli.py workloads
```

### `sweep`

Concurrency sweep: run the same workload at ascending concurrency levels,
report where throughput saturates (and, with SLOs, the best goodput operating
point). Every level is stored as its own run.

```bash
uv run python cli.py sweep --endpoint local-llama --workload chat-quick --levels 1,2,4,8
uv run python cli.py sweep --endpoint local-llama --workload prose-essay --levels 2,4,8,16 --slo-ttft-ms 500 --slo-itl-ms 50
```

Options: `--endpoint`/`--url`/`--model`, `--workload`/`--prompt`, `--levels`,
`--num-requests`, `--warmup`, `--slo-ttft-ms`, `--slo-itl-ms`.

### `price`

Manage the auto-built model pricing table (see [Pricing](#pricing--cost-estimates)).

```bash
uv run python cli.py price refresh
uv run python cli.py price lookup gpt-4o
uv run python cli.py price list --filter claude
```

### `hardware`

List stored hardware profiles and enrich them via an LLM endpoint (see [Providers & hardware](#providers-hardware--auth)).

```bash
uv run python cli.py hardware list

# Smart lookup: keyless web search, optionally grounded through an LLM endpoint
uv run python cli.py hardware lookup "NVIDIA DGX Spark"
uv run python cli.py hardware lookup "Ryzen AI Max+ 395" --llm-endpoint my-judge --save

# Ask a configured LLM endpoint for specs/price (web-grounded, schema-validated)
uv run python cli.py hardware enrich "NVIDIA H200 141GB" --llm-endpoint my-judge

# Manual entry — e.g. your own laptop
uv run python cli.py hardware add --name "My laptop" --device-type laptop \
  --cpu-model "Intel Core i9-14900HX" --cpu-cores 24 --ram-gb 64 --ram-type DDR5-5600 \
  --storage-gb 2000 --storage-type "NVMe SSD" --vram-gb 16 --bandwidth-gbps 720 --tdp-w 150
```

### `report`

Generate and list analysis reports.

```bash
# Deterministic leaders over the last 7 days of runs
uv run python cli.py report generate --window-days 7

# With an LLM judge endpoint (adds the qualitative quality spot-check)
uv run python cli.py report generate --window-days 7 --judge-endpoint my-judge

# Also write a standalone HTML file (publishable anywhere)
uv run python cli.py report generate --output weekly.html

uv run python cli.py report list
```

## REST API

Base path: `/api`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/health` | Health check (`{"status": "ok"}`) |
| `GET` | `/api/endpoints` | List all configured endpoints |
| `POST` | `/api/endpoints` | Create an endpoint (`name`, `url`, `model_name`, optional `provider`, `api_key`, `hardware_profile_id`) |
| `GET` | `/api/hardware` | List hardware profiles (built-in + LLM-enriched) |
| `POST` | `/api/hardware` | Create/update a hardware profile from user-supplied specs (`name` + any of device_type/cpu/ram/storage/vram/bandwidth/tdp/price/notes) |
| `POST` | `/api/hardware/lookup` | Smart lookup: keyless web search (`query`), optionally grounded through an LLM endpoint (`llm_endpoint_name`); returns snippets + schema-validated draft (not stored) |
| `POST` | `/api/hardware/enrich` | Fetch specs/price for a device via web-lookup + LLM grounding (`name`, `llm_endpoint_name`); schema-validated before storage |
| `GET` | `/api/workloads` | List workload profiles (built-in + custom) |
| `POST` | `/api/workloads` | Create a custom workload (`name`, `prompt`, `category`) |
| `GET` | `/api/conformance/suites` | List built-in conformance suites |
| `POST` | `/api/run-benchmark` | Run a benchmark (`endpoint_name`/`endpoints`, `workload`/`prompt`/`suite`, `num_requests`, `concurrency`, `temperature`, `max_tokens`, `warmup`, `slo_ttft_ms`/`slo_itl_ms` or `slo`) |
| `POST` | `/api/run-sweep` | Concurrency sweep (`endpoint_name`, `levels`, `num_requests`, `warmup`, `slo`) — runs each level as its own stored run, returns saturation analysis |
| `GET` | `/api/pricing` | Pricing table status (`models`, `source`, `refreshed_at`, `stale`) |
| `POST` | `/api/pricing/refresh` | Rebuild the pricing table from public price lists (`source`: `auto`/`openrouter`/`litellm`) |
| `GET` | `/api/pricing/lookup?model=` | Best-effort price lookup for a model name |
| `GET` | `/api/runs` | List runs (`?endpoint_name=`, `?workload=`, `?limit=`) |
| `GET` | `/api/runs/<id>` | One run + its per-request results |
| `GET` | `/api/results` | List per-request results (`?endpoint_name=`, `?limit=`, paginated) |
| `GET` | `/api/results/<id>` | Get a single result by ID |
| `GET` | `/api/summary` | Aggregate summary across all results |
| `GET` | `/api/reports` | List generated reports |
| `POST` | `/api/reports/generate` | Generate a report (`window_days`, `judge_endpoint`, `title`) |

### Web pages

| Page | Description |
|------|-------------|
| `/` | Console: pick workload + endpoints, set parameters, run, see inline stats |
| `/results` | Run history, per-run detail with charts, workload comparison view |
| `/reports` | Generate and browse reports; `/reports/<id>` renders a report |

### Request / response shapes

**Create endpoint** — `POST /api/endpoints`

Request:
```json
{ "name": "local-llama", "url": "http://localhost:8080/v1/chat/completions", "model_name": "llama-3.1-8b" }
```
For an Anthropic endpoint set `"provider": "anthropic"` (URL is the Messages endpoint, e.g. `https://api.anthropic.com/v1/messages`) and optionally `"api_key": "***"` — the key is stored with the endpoint and sent as `x-api-key`, but is never returned by the API (responses include `has_api_key: true/false` instead).
Optional `"hardware_profile_id"` links the endpoint to a hardware profile so runs carry hardware context and cost estimates.

Response (201): the created endpoint object.

**Run benchmark** — `POST /api/run-benchmark`

Request:
```json
{
  "endpoint_name": "local-llama",
  "num_requests": 20,
  "concurrency": 5,
  "warmup": 2,
  "slo_ttft_ms": 500,
  "slo_itl_ms": 50,
  "prompt": "Explain quantum computing in one paragraph."
}
```
Response: `{ "summaries": [ <BenchmarkResult.summary()> ] }`

Each summary includes `endpoint_name`, `model_name`, `num_requests`, `concurrency`, `successful_requests`, `failed_requests`, `success_rate`, `ttft_ms` / `latency_ms` / `tokens_per_second` stats (`min`, `max`, `mean`, `p50`, `p95`, `p99`), token totals, `outcomes` (per-category request counts), `good_request_fraction`, and — when SLOs are configured — a `slo` block with `slo_attainment`, `slo_meeting_requests`, and `goodput`.

**List results** — `GET /api/results?endpoint_name=&limit=`

Response: `{ "results": [ { id, endpoint_name, ttft_ms, latency_ms, tokens_generated, input_tokens, output_tokens, success, error_message, created_at } ] }`

## Workloads

Workloads describe *types* of inference work. Ten are built in (seeded automatically):

| Workload | Category | Profile |
|----------|----------|---------|
| `chat-quick` | chat | Tiny input, tiny output — baseline latency |
| `prose-explain` | prose | Short explanatory writing |
| `prose-essay` | prose | ~600-word essay — decode-heavy |
| `code-function` | code | Algorithm implementation |
| `code-debug` | code | Bug explanation + fix |
| `reasoning-math` | reasoning | Multi-step word problem |
| `summarize` | summarization | Long input → 3 bullets — prefill-heavy |
| `extract-json` | structured | Strict JSON extraction |
| `long-context` | context | ~10k-token input / ~256-token output — prefill at production-like context sizes |
| `shared-prefix` | context | ~2.4k-token shared prefix (identical across requests) + short question — prefix-cache behaviour after warmup |

Different workloads stress different parts of the stack: decode-heavy workloads measure
generation throughput (memory-bandwidth bound), while `summarize` stresses prefill
(compute bound). Comparing an endpoint across workloads tells you how the model +
hardware behave under different load shapes.

Add your own:

```bash
curl -X POST http://localhost:5000/api/workloads \
  -H "Content-Type: application/json" \
  -d '{"name":"my-task","prompt":"...","category":"custom","description":"my workload"}'
```

## Conformance

Performance numbers tell you how *fast* an endpoint is. Conformance tells you
whether it is *usable* — the checks real AI engineers care about before
deploying a model behind an agent or a structured API:

| Suite | What it tests | Checks |
|-------|---------------|--------|
| `structured-output` | Returns valid JSON matching an exact schema | `valid_json`, `schema_match`, `not_truncated` |
| `tool-calling` | Picks the right tool and emits schema-valid arguments (streamed tool-call deltas are reassembled) | `correct_tool`, `valid_arguments` |
| `no-tool-call` | Negative test: does NOT call tools when none are needed (over-calling wastes tokens and breaks agent loops) | `no_tool_call`, `has_content`, `word_count` |
| `format-constraints` | Follows strict formatting instructions (exact bullet count, length bounds) | `three_bullets`, `bounded_length` |

Run a suite instead of (or alongside) a workload — the suite brings its own
prompt, tools, and checks:

```bash
curl -X POST http://localhost:5000/api/run-benchmark \
  -H "Content-Type: application/json" \
  -d '{"endpoint_name": "my-endpoint", "suite": "tool-calling", "num_requests": 10, "concurrency": 4}'
```

```bash
uv run python cli.py suites                          # list suites
uv run python cli.py run --endpoint my-llm --suite structured-output
```

Each run stores a conformance score (fraction of requests passing *all* checks)
plus a per-check breakdown showing *where* models fail — e.g. "valid JSON 10/10
but schema match 6/10" means the model produces JSON but ignores field
constraints. Per-request rows carry their own pass/fail with the failing check
details, and the run list / run detail / comparison views show the scores.
Weekly reports include a **best conformance** leader.

Available check kinds for custom validation: `json_valid`, `json_schema`,
`tool_called`, `tool_args_valid`, `no_tool_call`, `regex`, `contains`,
`not_contains`, `word_count`, `bullet_count`, `not_truncated`.

## Pricing & cost estimates

Runs carry an estimated USD cost when the model has published per-token
pricing. The price table is **auto-built from public price lists** — no API
keys, no manual curation:

| Source | Used for | Coverage |
|--------|----------|----------|
| OpenRouter `/api/v1/models` | primary | ~470 chat models, per-token `prompt`/`completion` pricing |
| LiteLLM `model_prices_and_context_window.json` | fallback | 7k+ entries incl. bedrock/vertex/azure variants |

```bash
uv run python cli.py price refresh                    # rebuild the table (auto source)
uv run python cli.py price refresh --source litellm   # force a specific source
uv run python cli.py price lookup gpt-4o              # $2.50/M in · $10.00/M out
uv run python cli.py price list --filter claude       # browse stored prices
```

Matching is best-effort by normalized model name: exact id → alias (last
segment) → suffix. Every run summary gains a `cost` block (`estimated_cost_usd`,
per-million rates, matched model + source) whenever the model is priced; the
console, run detail pages, and report comparison tables show it. The console
shows a "Refresh prices" banner when the table is empty or older than 7 days.

```bash
curl -X POST http://localhost:5000/api/pricing/refresh   # rebuild
curl http://localhost:5000/api/pricing                   # table status
curl "http://localhost:5000/api/pricing/lookup?model=gpt-4o"
```

Costs are estimates from list prices at refresh time — not billing truth.
Batch/cache/discounted tiers are not modelled.

## Providers, hardware & auth

**Anthropic support.** Endpoints carry a `provider` field (`openai` — the default — or `anthropic`). Anthropic endpoints speak the native Messages API: `x-api-key` + `anthropic-version` headers, `max_tokens` required (defaults to 1024), OpenAI-style tools converted to Anthropic `input_schema` tools, and SSE events (`content_block_delta`, `message_delta` usage, `stop_reason`) parsed natively — including `tool_use` blocks (reassembled into the same `tool_calls` shape as OpenAI) and `max_tokens` stop reasons classified as `truncated`. Servers that ignore `stream: true` and return a JSON body are handled too.

**Hardware profiles.** `HardwareProfile` rows store specs for GPUs *and whole machines* — `device_type` (`gpu`/`system`/`laptop`/`workstation`), CPU model/cores, RAM size/type, storage, VRAM, memory bandwidth, TDP, and price — with a provenance tag (`curated-*`, `manual`, `web+llm:<endpoint>`, `llm:<endpoint>`). Link a profile to an endpoint with `hardware_profile_id`; every run of that endpoint then carries a `hardware` block in its stored summary, so reports and comparisons can attribute throughput to the box underneath.

Getting specs in, three ways:
- **Curated seeds** — 12 built-in profiles (datacenter GPUs plus the NVIDIA DGX Spark, sourced from NVIDIA's spec page).
- **Smart lookup** — `POST /api/hardware/lookup` (or `cli.py hardware lookup`) runs a keyless web search (Wikipedia search API) and, when you supply an LLM endpoint, grounds the answer through it; the result is a JSON-schema-validated *draft* you review before saving. `POST /api/hardware/enrich` / `cli.py hardware enrich` do the same and store directly. Garbage output is rejected (502), never stored.
- **Manual** — `POST /api/hardware` (console form, CLI `hardware add`) for machines you know best, e.g. your own laptop: fill CPU/RAM/SSD/GPU fields and save as `source='manual'`, `verified=True`.

**Auth.** Two independent layers:
- *App auth (optional):* set `INFERENCE_BENCHMARK_API_KEY` and the whole app is gated — API clients send `X-API-Key` or `Authorization: Bearer <key>`; browsers get a `/login` form (constant-time comparison, session cookie, open-redirect guard). `/health` and static assets stay exempt. Unset = open app (previous behaviour).
- *Endpoint keys:* each endpoint may store an `api_key` used when benchmarking it (Anthropic `x-api-key`, OpenAI `Authorization: Bearer`). Keys are write-only: the API never returns them, only `has_api_key: true/false`.

## Reports

Reports aggregate stored runs over a window and pick deterministic leaders:
**fastest decode**, **lowest TTFT**, **most reliable**, **best for code**,
**highest aggregate throughput**, **best conformance**, and **best goodput**
(when SLOs were configured). An optional **LLM judge** layer probes every
tested endpoint with a shared prompt and scores the responses — but only as a
**qualitative spot-check**: single-sample judge scores carry position and
verbosity biases and are *not* an "intelligence ranking". For defensible
quality claims, rely on the verifiable conformance suites above.

Generate from the web UI (`/reports`), the API, or the CLI:

```bash
uv run python cli.py report generate --window-days 7
uv run python cli.py report generate --window-days 7 --judge-endpoint my-judge-model
uv run python cli.py report generate --window-days 7 --output weekly.html  # standalone HTML
```

For a weekly schedule, add a cron entry (Mondays 09:00):

```cron
0 9 * * 1 cd /path/to/ultimate_inference_speed_test/inference-benchmark && \
  DATABASE_URL=sqlite:///benchmark.db uv run python cli.py report generate --window-days 7 --judge-endpoint my-judge-model >> /var/log/inference-report.log 2>&1
```

Reports are stored in the database and viewable at `/reports/<id>`; `--output`
additionally writes a self-contained HTML file you can publish anywhere.

## Methodology

Requests are sent as OpenAI-compatible **chat completions** (`messages` payload, `stream: true`, `stream_options.include_usage`) and responses are parsed as Server-Sent Events. For each request the benchmark measures:

- **TTFT (ms)** — time from sending the request to the first non-empty content delta (not the first network chunk; role-only deltas and keep-alive comments are ignored).
- **Inter-token latency (ms)** — gap between consecutive content deltas.
- **Latency (ms)** — total wall-clock time for the request to complete.
- **Decode tok/s** — output tokens generated after the first token, i.e. `output_tokens / (latency − ttft)`. The classic generation-speed figure (memory-bandwidth bound).
- **Prefill tok/s** — `input_tokens / ttft`. Prompt-processing speed (compute bound; includes network round trip).
- **Aggregate tok/s** — total output tokens across the run divided by wall time: system throughput under the configured concurrency.
- **Tokens per second (e2e)** — `tokens_generated / (latency_ms / 1000)` for reference.
- **Goodput (req/s)** — requests per wall-second that met the configured TTFT and ITL SLOs, plus `slo_attainment` (fraction meeting them). High throughput ≠ high goodput: a shedding or overloaded backend can peak on tok/s while violating latency targets. ITL SLO is checked per request against its p95 ITL (robust to single spikes; single-token requests pass).
- **Outcome classification** — every request is classified `success` / `truncated` (`finish_reason=length`) / `timeout` / `http_error` / `client_error` / `empty_stream` / `unexpected_error`. `good_request_fraction` counts success + truncated over *all* requests (errors stay in the denominator — a shedding backend must score poorly).
- **Warmup** — N requests (default 2) are sent before the profiling window and excluded from every metric, so cold-start and cache-priming effects don't pollute measurements.

Token counts prefer the server-reported `usage` object (`prompt_tokens` / `completion_tokens`); when a server omits it, output tokens fall back to a whitespace-split estimate of the streamed content. A 200 response with no content is recorded as a failure ("No content received in stream"). Servers that ignore `stream: true` and return a plain JSON body are also handled.

Requests are sent concurrently up to the configured concurrency limit. **Retries are off by default** so runs report the endpoint's raw failure rate; pass retries explicitly if you want them. Failed requests are recorded with `success=false` and an `error_message`; they are excluded from per-metric averages but counted in the success rate.

Percentiles (P50/P95/P99) use NumPy linear interpolation. Requests with missing TTFT/latency are excluded from those metrics.

**Concurrency sweeps** (`/api/run-sweep`, `cli.py sweep`) repeat the same workload at ascending concurrency levels, each as an independent warm run, and report where throughput stops scaling (relative gain per level below threshold) plus the best goodput operating point under SLOs. This is the "max useful throughput" view: the operating point an endpoint can actually sustain, not its peak.

## Development

Run the test suite (205 tests, all must pass):

```bash
uv run pytest
```

Run a single file:

```bash
uv run pytest tests/test_benchmark.py tests/test_api.py -q
```

Run with coverage:

```bash
uv run pytest --cov=. --cov-report=term
```

Lint with ruff:

```bash
uv run ruff check .
uv run ruff format --check .
```

Type-check with mypy:

```bash
uv run mypy .
```

CI (GitHub Actions, `.github/workflows/ci.yml`) runs ruff, mypy, and pytest with coverage on every push and pull request.

### Test structure

| File | Tests | Description |
|------|-------|-------------|
| `tests/test_benchmark.py` | 20 | Unit tests for TTFT, percentiles, aggregation, error handling + SSE-parsing integration tests against a local aiohttp server |
| `tests/test_api.py` | 23 | Integration tests for API endpoints via Flask test client |
| `tests/test_database.py` | 9 | Tests for database models, factory, and ORM relationships |
| `tests/test_workloads_runs.py` | 20 | Workload CRUD/seeding, run lifecycle, runs API, derived hardware metrics |
| `tests/test_report.py` | 12 | Report aggregation, leaders, judge, HTML rendering, full pipeline against a local server |
| `tests/test_conformance.py` | 25 | Check validators, suite application, suite runs end-to-end against a local server |
| `tests/test_metrics.py` | 23 | Outcome classification, goodput/SLO math, saturation detection, warmup exclusion, sweep API, context workloads |
| `tests/test_pricing.py` | 19 | Price-list parsers, refresh/fallback, lookup matching, cost estimates, pricing API (no network) |
| `tests/test_anthropic.py` | 11 | Anthropic payload/headers, SSE stream parsing, tool-use reassembly, truncation, non-streaming fallback, provider API roundtrip |
| `tests/test_auth.py` | 13 | API-key gate (headers, Bearer, login form, session, open-redirect guard, exempt paths) |
| `tests/test_hardware.py` | 30 | Hardware seeding (incl. DGX Spark), web-search parsing, smart lookup grounding, manual/lookup APIs, enrichment validation, endpoint linking |

Coverage target: **80%+** on `benchmark.py` (achieved: **87%**).

## Project structure

```
inference-benchmark/
├── app.py              # Flask app + REST API routes (runs, sweeps, reports)
├── benchmark.py        # BenchmarkEngine, BenchmarkResult, sweep + saturation analysis
├── conformance.py      # Conformance suites + deterministic check validators
├── report.py           # Report aggregation, leaders, LLM judge spot-check, HTML
├── workloads.py        # Built-in workload profiles (10)
├── cli.py              # Click CLI (run, sweep, workloads, suites, report, export)
├── database.py         # SQLAlchemy db + create_app factory (idempotent migrations)
├── models.py           # Endpoint, Result, Workload, BenchmarkRun, Report, ModelPricing, HardwareProfile
├── hardware.py         # Hardware profiles: built-in curations + LLM enrichment (schema-validated)
├── pricing.py          # Auto-built price table (OpenRouter/LiteLLM) + cost estimates
├── main.py             # Dev server entrypoint
├── pyproject.toml      # Project config + dependencies
├── uv.lock             # Locked dependency versions
├── static/             # CSS + JS assets
│   ├── style.css
│   ├── index.js        # Console (run, sweep, conformance, hardware)
│   ├── results.js      # Run history + detail + comparison
│   └── reports.js      # Report browser
├── templates/
│   ├── index.html      # Console page
│   ├── results.html    # Results dashboard
│   └── reports.html    # Report page
└── tests/
    ├── conftest.py     # Shared fixtures (in-memory SQLite)
    ├── test_benchmark.py      # Engine + summary unit/integration tests
    ├── test_api.py            # API integration tests (real Flask app)
    ├── test_database.py       # Models, factory, relationships
    ├── test_workloads_runs.py # Workload CRUD/seeding, run lifecycle
    ├── test_report.py         # Report pipeline against a local server
    ├── test_conformance.py    # Validators + suite runs end-to-end
    ├── test_metrics.py        # Goodput/SLO, outcomes, warmup, sweeps
    ├── test_pricing.py        # Parsers, refresh, lookup, cost estimates
    ├── test_anthropic.py      # Anthropic Messages API streaming/payload tests
    ├── test_auth.py           # Optional API-key authentication
    └── test_hardware.py       # Hardware profiles + LLM enrichment
```

## Troubleshooting

**`uv: command not found`**
Install uv: `curl -LsSf https://astral.sh/uv/install.sh | sh`

**Tests fail to import the app**
Run pytest from within `inference-benchmark/` with the activated venv: `uv run pytest`.

**Database is locked (SQLite)**
Concurrent writes to the same SQLite file can lock. Use `DATABASE_URL=postgresql://...` for multi-writer setups, or serialize benchmark runs.

**No results appear**
Ensure the endpoint is active (`is_active=true`) and that the benchmark actually completed successfully. Check `GET /api/summary` for total/successful counts.

**CORS errors from the browser**
`flask-cors` is enabled on the app. If you proxy the API, ensure the `Origin` header is forwarded.

## License

MIT