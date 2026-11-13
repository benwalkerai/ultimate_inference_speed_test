Implement Phase 4: Testing & CI for the Ultimate Inference Speed Test project.

Project root: /home/ben/.hermes/cache/scratch/ultimate_inference_speed_test/
App code lives in: inference-benchmark/

Phase 4 has 4 sub-tasks:

### 4.1 Unit Tests — tests/test_benchmark.py
- Test TTFT calculation
- Test latency percentile calculations (p50, p95, p99)
- Test result aggregation (summary method)
- Test error handling
- Use pytest
- Target: 80%+ code coverage on benchmark.py

### 4.2 Integration Tests — tests/test_api.py
- Test /api/run-benchmark endpoint (POST)
- Test /api/results endpoint (GET)
- Test database persistence (results saved to DB)
- Test concurrent requests
- Use pytest with Flask test client
- Use in-memory SQLite for test database

### 4.3 CI Pipeline — .github/workflows/ci.yml
- Setup Python 3.12
- Install dependencies with uv
- Run linter (ruff)
- Run type checker (mypy)
- Run tests
- Upload coverage report
- Trigger on push and PR to main/feature branches

### 4.4 Type Checking
- Add type hints to all functions in inference-benchmark/*.py (benchmark.py, database.py, models.py, app.py)
- Install mypy
- Configure mypy.ini (or pyproject.toml mypy section)
- Fix type errors so mypy passes cleanly

Key details:
- The app factory is `database.create_app()` and `app = create_app()` in app.py
- Models: Endpoint and Result in models.py, BenchmarkResult in database.py
- Benchmark engine: BenchmarkEngine in benchmark.py with run_sync() and run_single_benchmark()
- Flask API routes in app.py: /health, /api/endpoints, /api/run-benchmark, /api/results, /api/results/<id>, /api/summary, /, /results
- Tests directory should be at the repo root: /tests/
- Install pytest, pytest-asyncio, ruff, mypy as dev dependencies
- After implementing, run pytest and verify all tests pass
- Report back what files were created/modified and any issues

Python 3.14 is available at /home/ben/.hermes/tools/python-3.14.9+202****1021-linux-arm64/bin/python3.14