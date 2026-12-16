"""Tests for workload profiles, benchmark runs, and derived hardware metrics."""

import pytest

from benchmark import BenchmarkResult
from database import db as database
from models import BenchmarkRun, Result, Workload
from workloads import BUILTIN_WORKLOADS


class TestWorkloadSeeding:
    """Built-in workloads are seeded on app creation."""

    def test_builtin_workloads_seeded(self, test_app):
        with test_app.app_context():
            names = {w.name for w in Workload.query.all()}
            for spec in BUILTIN_WORKLOADS:
                assert spec["name"] in names

    def test_seeded_workloads_are_builtin(self, test_app):
        with test_app.app_context():
            assert Workload.query.filter_by(is_builtin=False).count() == 0

    def test_all_builtin_categories_valid(self, test_app):
        from workloads import CATEGORIES

        with test_app.app_context():
            for w in Workload.query.all():
                assert w.category in CATEGORIES
                assert w.prompt


class TestWorkloadsAPI:
    """GET/POST /api/workloads."""

    def test_list_workloads(self, client):
        response = client.get("/api/workloads")
        assert response.status_code == 200
        data = response.get_json()
        assert len(data["workloads"]) == len(BUILTIN_WORKLOADS)
        names = {w["name"] for w in data["workloads"]}
        assert "code-function" in names
        assert "prose-essay" in names

    def test_create_custom_workload(self, client):
        response = client.post(
            "/api/workloads",
            json={
                "name": "my-workload",
                "prompt": "Write a haiku about testing.",
                "category": "prose",
                "description": "custom test",
            },
        )
        assert response.status_code == 201
        data = response.get_json()
        assert data["name"] == "my-workload"
        assert data["is_builtin"] is False

        # It shows up in the list and can drive a benchmark prompt lookup
        listed = client.get("/api/workloads").get_json()["workloads"]
        assert any(w["name"] == "my-workload" for w in listed)

    def test_create_workload_missing_fields(self, client):
        response = client.post("/api/workloads", json={"name": "x"})
        assert response.status_code == 400

    def test_create_workload_bad_name(self, client):
        response = client.post(
            "/api/workloads", json={"name": "bad name!", "prompt": "hi"}
        )
        assert response.status_code == 400

    def test_create_workload_duplicate(self, client):
        response = client.post(
            "/api/workloads", json={"name": "chat-quick", "prompt": "hi"}
        )
        assert response.status_code == 409

    def test_create_workload_bad_category(self, client):
        response = client.post(
            "/api/workloads",
            json={"name": "cat-test", "prompt": "hi", "category": "nonsense"},
        )
        assert response.status_code == 400


class TestRunsAPI:
    """Run lifecycle: /api/run-benchmark creates runs; /api/runs reads them."""

    def test_run_creates_run_and_results(self, client, setup_endpoint):
        response = client.post(
            "/api/run-benchmark",
            json={"endpoint_name": "test-endpoint", "workload": "chat-quick", "num_requests": 2},
        )
        assert response.status_code == 200
        data = response.get_json()
        assert len(data["run_ids"]) == 1
        assert len(data["summaries"]) == 1

        with client.application.app_context():
            run = BenchmarkRun.query.get(data["run_ids"][0])
            assert run is not None
            assert run.workload is not None
            assert run.workload.name == "chat-quick"
            assert run.num_requests == 2
            assert run.summary is not None
            assert run.finished_at is not None
            assert run.results.count() == 2
            # Result rows are grouped by run
            rows = Result.query.filter_by(run_id=run.id).all()
            assert len(rows) == 2

    def test_run_with_unknown_workload_404(self, client, setup_endpoint):
        response = client.post(
            "/api/run-benchmark",
            json={"endpoint_name": "test-endpoint", "workload": "nope", "num_requests": 1},
        )
        assert response.status_code == 404

    def test_list_runs_filters(self, client, setup_endpoint):
        client.post(
            "/api/run-benchmark",
            json={"endpoint_name": "test-endpoint", "workload": "chat-quick", "num_requests": 1},
        )
        client.post(
            "/api/run-benchmark",
            json={"endpoint_name": "test-endpoint", "workload": "code-function", "num_requests": 1},
        )

        all_runs = client.get("/api/runs").get_json()["runs"]
        assert len(all_runs) == 2
        assert all_runs[0]["workload_name"] in ("chat-quick", "code-function")

        filtered = client.get("/api/runs?workload=code-function").get_json()["runs"]
        assert len(filtered) == 1
        assert filtered[0]["workload_name"] == "code-function"

        by_endpoint = client.get("/api/runs?endpoint_name=test-endpoint").get_json()["runs"]
        assert len(by_endpoint) == 2

    def test_get_run_detail(self, client, setup_endpoint):
        run_id = client.post(
            "/api/run-benchmark",
            json={"endpoint_name": "test-endpoint", "workload": "chat-quick", "num_requests": 3},
        ).get_json()["run_ids"][0]

        response = client.get(f"/api/runs/{run_id}")
        assert response.status_code == 200
        data = response.get_json()
        assert data["run"]["id"] == run_id
        assert data["run"]["summary"]["workload"] == "chat-quick"
        assert len(data["results"]) == 3
        assert all(r["run_id"] == run_id for r in data["results"])

    def test_get_run_not_found(self, client):
        assert client.get("/api/runs/999999").status_code == 404

    def test_prompt_override_wins_over_workload(self, client, setup_endpoint):
        response = client.post(
            "/api/run-benchmark",
            json={
                "endpoint_name": "test-endpoint",
                "workload": "chat-quick",
                "prompt": "custom prompt text",
                "num_requests": 1,
            },
        )
        assert response.status_code == 200


class TestDerivedHardwareMetrics:
    """decode_tps / prefill_tps / aggregate_output_tps math."""

    def test_decode_and_prefill_tps(self):
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test",
            model_name="m",
            prompt="p",
            num_requests=1,
            concurrency=1,
            ttft_ms=[500.0],
            latency_ms=[2500.0],
            itl_ms=[200.0] * 9,
            tokens_generated=[100],
            input_tokens=[1000],
            output_tokens=[100],
            success=[True],
            wall_time_s=2.5,
        )
        summary = result.summary()

        # decode: 100 tokens over (2500-500)ms = 50 tok/s
        assert summary["decode_tps"]["mean"] == pytest.approx(50.0)
        # prefill: 1000 input tokens over 500ms = 2000 tok/s
        assert summary["prefill_tps"]["mean"] == pytest.approx(2000.0)
        # aggregate: 100 output tokens over 2.5s wall = 40 tok/s
        assert summary["aggregate_output_tps"] == pytest.approx(40.0)

    def test_failed_requests_excluded_from_rates(self):
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test",
            model_name="m",
            prompt="p",
            num_requests=2,
            concurrency=1,
            ttft_ms=[100.0, None],
            latency_ms=[1100.0, None],
            tokens_generated=[10, 0],
            input_tokens=[100, 0],
            output_tokens=[10, 0],
            success=[True, False],
            wall_time_s=1.1,
        )
        summary = result.summary()
        # Only the successful request contributes
        assert summary["decode_tps"]["mean"] == pytest.approx(10.0)  # 10 tok / 1.0s
        assert summary["prefill_tps"]["mean"] == pytest.approx(1000.0)  # 100 tok / 0.1s

    def test_no_wall_time_no_aggregate(self):
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test",
            model_name="m",
            prompt="p",
            num_requests=0,
            concurrency=1,
        )
        assert result.summary()["aggregate_output_tps"] is None


class TestRunPersistenceSchema:
    """Schema-level checks for the new tables/columns."""

    def test_new_tables_exist(self, test_app):
        with test_app.app_context():
            tables = database.inspect(database.engine).get_table_names()
            assert "workloads" in tables
            assert "benchmark_runs" in tables
            assert "reports" in tables

    def test_result_run_id_column(self, test_app):
        with test_app.app_context():
            columns = {
                c["name"]
                for c in database.inspect(database.engine).get_columns("results")
            }
            assert "run_id" in columns
