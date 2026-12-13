# Ultimate Inference Speed Test

Benchmark and compare LLM inference endpoints. Measure time-to-first-token (TTFT), end-to-end latency, and tokens-per-second across multiple models and providers through a Flask web API plus a command-line interface.

## Features

- **Benchmark runner** — concurrent requests against any OpenAI-compatible `/v1/chat/completions` endpoint, with TTFT, latency, and tokens/sec per request.
- **Web UI** — configure endpoints, run benchmarks, and explore results with per-endpoint stats, comparison tables, and Chart.js time-series.
- **REST API** — create endpoints, run benchmarks, list/fetch results, and get aggregate summaries.
- **CLI** — `run`, `list-results`, and `export` commands for scripting and CI.
- **Persistence** — SQLite (or any SQLAlchemy-backed DB) stores endpoints and per-request results.
- **Tests + CI** — 52 tests (unit + integration, incl. SSE-parsing tests against a real local server) run on every push via GitHub Actions.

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

## Configuration

Configuration is read from environment variables and, for the CLI, an optional JSON config file.

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `sqlite:///benchmark.db` | SQLAlchemy database URI |
| `INFERENCE_BENCHMARK_CONFIG` | — | Path to a JSON config file used by the CLI |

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

Options: `--endpoint`, `--url`, `--model`, `--prompt`, `--num-requests`, `--concurrency`, `--config`.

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

## REST API

Base path: `/api`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/health` | Health check (`{"status": "ok"}`) |
| `GET` | `/api/endpoints` | List all configured endpoints |
| `POST` | `/api/endpoints` | Create an endpoint (`name`, `url`, `model_name`) |
| `POST` | `/api/run-benchmark` | Run a benchmark (`endpoint_name`/`endpoints`, `num_requests`, `concurrency`, `prompt`) |
| `GET` | `/api/results` | List results (`?endpoint_name=`, `?limit=`) |
| `GET` | `/api/results/<id>` | Get a single result by ID |
| `GET` | `/api/summary` | Aggregate summary across all results |

### Request / response shapes

**Create endpoint** — `POST /api/endpoints`

Request:
```json
{ "name": "local-llama", "url": "http://localhost:8080/v1/chat/completions", "model_name": "llama-3.1-8b" }
```
Response (201): the created endpoint object.

**Run benchmark** — `POST /api/run-benchmark`

Request:
```json
{
  "endpoint_name": "local-llama",
  "num_requests": 20,
  "concurrency": 5,
  "prompt": "Explain quantum computing in one paragraph."
}
```
Response: `{ "summaries": [ <BenchmarkResult.summary()> ] }`

Each summary includes `endpoint_name`, `model_name`, `num_requests`, `concurrency`, `successful_requests`, `failed_requests`, `success_rate`, `ttft_ms` / `latency_ms` / `tokens_per_second` stats (`min`, `max`, `mean`, `p50`, `p95`, `p99`), and token totals.

**List results** — `GET /api/results?endpoint_name=&limit=`

Response: `{ "results": [ { id, endpoint_name, ttft_ms, latency_ms, tokens_generated, input_tokens, output_tokens, success, error_message, created_at } ] }`

## Methodology

Requests are sent as OpenAI-compatible **chat completions** (`messages` payload, `stream: true`, `stream_options.include_usage`) and responses are parsed as Server-Sent Events. For each request the benchmark measures:

- **TTFT (ms)** — time from sending the request to the first non-empty content delta (not the first network chunk; role-only deltas and keep-alive comments are ignored).
- **Inter-token latency (ms)** — gap between consecutive content deltas.
- **Latency (ms)** — total wall-clock time for the request to complete.
- **Tokens per second** — `tokens_generated / (latency_ms / 1000)`.

Token counts prefer the server-reported `usage` object (`prompt_tokens` / `completion_tokens`); when a server omits it, output tokens fall back to a whitespace-split estimate of the streamed content. A 200 response with no content is recorded as a failure ("No content received in stream"). Servers that ignore `stream: true` and return a plain JSON body are also handled.

Requests are sent concurrently up to the configured concurrency limit. **Retries are off by default** so runs report the endpoint's raw failure rate; pass retries explicitly if you want them. Failed requests are recorded with `success=false` and an `error_message`; they are excluded from per-metric averages but counted in the success rate.

Percentiles (P50/P95/P99) use NumPy linear interpolation. Requests with missing TTFT/latency are excluded from those metrics.

## Development

Run the test suite (52 tests, all must pass):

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

Coverage target: **80%+** on `benchmark.py` (achieved: **87%**).

## Project structure

```
inference-benchmark/
├── app.py              # Flask app + REST API routes
├── benchmark.py        # BenchmarkEngine + BenchmarkResult
├── cli.py              # Click CLI (run, list-results, export)
├── database.py         # SQLAlchemy db + create_app factory
├── models.py           # Endpoint + Result ORM models
├── main.py             # Dev server entrypoint
├── pyproject.toml      # Project config + dependencies
├── uv.lock             # Locked dependency versions
├── static/             # CSS + JS assets
│   ├── style.css
│   └── charts.js
├── templates/
│   ├── index.html      # Configuration page
│   └── results.html    # Results dashboard
└── tests/
    ├── __init__.py
    ├── conftest.py          # Shared fixtures (in-memory SQLite)
    ├── test_benchmark.py    # 14 unit tests (engine + summary)
    ├── test_api.py          # 23 integration tests (real Flask app)
    └── test_database.py     # 11 tests (models, factory, relationships)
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