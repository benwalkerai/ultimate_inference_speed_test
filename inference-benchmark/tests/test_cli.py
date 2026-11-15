"""Tests for the CLI commands."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

import cli as cli_module
from cli import _format_summary, _load_config, cli
from models import Endpoint, Result
from database import db


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def runner() -> CliRunner:
    """Return a Click test runner."""
    return CliRunner()


@pytest.fixture
def clean_db(test_app):
    """Provide a clean database (no rows) for tests that need isolation.

    Yields the test_app; caller can operate within its app context.
    """
    with test_app.app_context():
        db.session.query(Result).delete(synchronize_session=False)
        db.session.query(Endpoint).delete(synchronize_session=False)
        db.session.commit()
    yield test_app


# ---------------------------------------------------------------------------
# _load_config unit tests — test the function directly
# ---------------------------------------------------------------------------
class TestLoadConfig:
    def test_no_config_returns_empty(self) -> None:
        assert _load_config(None) == {}

    def test_nonexistent_file_returns_empty(self, tmp_path: Path) -> None:
        path = tmp_path / "missing.json"
        assert _load_config(str(path)) == {}

    def test_valid_config_file(self, tmp_path: Path) -> None:
        config_file = tmp_path / "config.json"
        config_file.write_text(json.dumps({"endpoint": "my-ep", "num_requests": 5}), encoding="utf-8")
        result = _load_config(str(config_file))
        assert result["endpoint"] == "my-ep"
        assert result["num_requests"] == 5

    def test_invalid_json_returns_empty(self, tmp_path: Path) -> None:
        config_file = tmp_path / "bad.json"
        config_file.write_text("{ not valid json", encoding="utf-8")
        result = _load_config(str(config_file))
        assert result == {}


# ---------------------------------------------------------------------------
# _format_summary unit tests — no DB needed
# ---------------------------------------------------------------------------
class TestFormatSummary:
    def test_format_summary_with_stats(self) -> None:
        summary = {
            "endpoint_name": "test",
            "model_name": "gpt-2",
            "num_requests": 10,
            "concurrency": 2,
            "successful_requests": 9,
            "failed_requests": 1,
            "success_rate": 0.9,
            "ttft_ms": {"min": 10.0, "max": 50.0, "mean": 30.0, "p50": 25.0, "p95": 45.0, "p99": 49.0},
            "latency_ms": {"min": 100.0, "max": 500.0, "mean": 300.0, "p50": 250.0, "p95": 450.0, "p99": 490.0},
            "tokens_per_second": {"min": 1.0, "max": 5.0, "mean": 3.0, "p50": 2.0, "p95": 4.0, "p99": 4.9},
        }
        output = _format_summary(summary)
        assert "Endpoint: test" in output
        assert "Model: gpt-2" in output
        assert "Requests: 10" in output
        assert "Concurrency: 2" in output
        assert "Successful: 9" in output
        assert "Failed: 1" in output
        assert "Success Rate: 90.0%" in output
        assert "ttft_ms:" in output
        assert "latency_ms:" in output
        assert "tokens_per_second:" in output

    def test_format_summary_without_stats(self) -> None:
        summary = {
            "endpoint_name": "test",
            "model_name": "gpt-2",
            "num_requests": 0,
            "concurrency": 1,
            "successful_requests": 0,
            "failed_requests": 0,
            "success_rate": 0,
        }
        output = _format_summary(summary)
        assert "Success Rate: 0.0%" in output


# ---------------------------------------------------------------------------
# list-results command
# ---------------------------------------------------------------------------
class TestListResults:
    @patch.object(cli_module, "_get_app")
    def test_list_no_results(self, mock_get_app: MagicMock, runner: CliRunner, clean_db) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            result = runner.invoke(cli, ["list-results"])
        assert result.exit_code == 0
        assert "No results found." in result.output

    @patch.object(cli_module, "_get_app")
    def test_list_with_results(self, mock_get_app: MagicMock, runner: CliRunner, clean_db) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            ep = Endpoint(name="test-endpoint", url="http://localhost:8000", model_name="test-model", is_active=True)
            db.session.add(ep)
            db.session.commit()
            r = Result(endpoint_id=ep.id, ttft_ms=42.0, latency_ms=100.0, tokens_generated=50, success=True)
            db.session.add(r)
            db.session.commit()

        with clean_db.app_context():
            result = runner.invoke(cli, ["list-results"])
        assert result.exit_code == 0
        assert "test-endpoint" in result.output
        assert "test-model" in result.output

    @patch.object(cli_module, "_get_app")
    def test_list_with_endpoint_filter(self, mock_get_app: MagicMock, runner: CliRunner, clean_db) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            ep1 = Endpoint(name="endpoint-1", url="http://localhost:8000", model_name="model-1", is_active=True)
            ep2 = Endpoint(name="endpoint-2", url="http://localhost:8001", model_name="model-2", is_active=True)
            db.session.add(ep1)
            db.session.add(ep2)
            db.session.commit()
            r1 = Result(endpoint_id=ep1.id, ttft_ms=10.0, latency_ms=50.0, success=True)
            r2 = Result(endpoint_id=ep2.id, ttft_ms=20.0, latency_ms=60.0, success=True)
            db.session.add(r1)
            db.session.add(r2)
            db.session.commit()

        with clean_db.app_context():
            result = runner.invoke(cli, ["list-results", "--endpoint", "endpoint-1"])
        assert result.exit_code == 0
        assert "endpoint-1" in result.output
        assert "endpoint-2" not in result.output

    @patch.object(cli_module, "_get_app")
    def test_list_with_limit(self, mock_get_app: MagicMock, runner: CliRunner, clean_db) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            ep = Endpoint(name="limit-test", url="http://localhost:8000", model_name="m1", is_active=True)
            db.session.add(ep)
            db.session.commit()
            for i in range(5):
                r = Result(endpoint_id=ep.id, ttft_ms=float(i), latency_ms=float(i * 10), success=True)
                db.session.add(r)
            db.session.commit()

        with clean_db.app_context():
            result = runner.invoke(cli, ["list-results", "--limit", "3"])
        assert result.exit_code == 0


# ---------------------------------------------------------------------------
# export command
# ---------------------------------------------------------------------------
class TestExport:
    @patch.object(cli_module, "_get_app")
    def test_export_json_to_stdout(self, mock_get_app: MagicMock, runner: CliRunner, clean_db) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            ep = Endpoint(name="test-endpoint", url="http://localhost:8000", model_name="test-model", is_active=True)
            db.session.add(ep)
            db.session.commit()
            r = Result(endpoint_id=ep.id, ttft_ms=42.0, latency_ms=100.0, success=True)
            db.session.add(r)
            db.session.commit()

        with clean_db.app_context():
            result = runner.invoke(cli, ["export"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert isinstance(data, list)
        assert len(data) == 1
        assert data[0]["ttft_ms"] == 42.0

    @patch.object(cli_module, "_get_app")
    def test_export_csv_to_stdout(self, mock_get_app: MagicMock, runner: CliRunner, clean_db) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            ep = Endpoint(name="test-endpoint", url="http://localhost:8000", model_name="test-model", is_active=True)
            db.session.add(ep)
            db.session.commit()
            r = Result(endpoint_id=ep.id, ttft_ms=42.0, latency_ms=100.0, success=True)
            db.session.add(r)
            db.session.commit()

        with clean_db.app_context():
            result = runner.invoke(cli, ["export", "--format", "csv"])
        assert result.exit_code == 0
        assert "id,endpoint_name" in result.output
        assert "42.0" in result.output

    @patch.object(cli_module, "_get_app")
    def test_export_json_to_file(self, mock_get_app: MagicMock, runner: CliRunner, clean_db, tmp_path: Path) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            ep = Endpoint(name="test-endpoint", url="http://localhost:8000", model_name="test-model", is_active=True)
            db.session.add(ep)
            db.session.commit()
            r = Result(endpoint_id=ep.id, ttft_ms=42.0, latency_ms=100.0, success=True)
            db.session.add(r)
            db.session.commit()

        output_file = tmp_path / "results.json"
        with clean_db.app_context():
            result = runner.invoke(cli, ["export", "--format", "json", "--output", str(output_file)])
        assert result.exit_code == 0
        assert "Exported" in result.output
        data = json.loads(output_file.read_text(encoding="utf-8"))
        assert len(data) == 1

    @patch.object(cli_module, "_get_app")
    def test_export_csv_to_file(self, mock_get_app: MagicMock, runner: CliRunner, clean_db, tmp_path: Path) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            ep = Endpoint(name="test-endpoint", url="http://localhost:8000", model_name="test-model", is_active=True)
            db.session.add(ep)
            db.session.commit()
            r = Result(endpoint_id=ep.id, ttft_ms=42.0, latency_ms=100.0, success=True)
            db.session.add(r)
            db.session.commit()

        output_file = tmp_path / "results.csv"
        with clean_db.app_context():
            result = runner.invoke(cli, ["export", "--format", "csv", "--output", str(output_file)])
        assert result.exit_code == 0
        assert output_file.read_text(encoding="utf-8").startswith("id,endpoint_name")

    @patch.object(cli_module, "_get_app")
    def test_export_with_endpoint_filter(self, mock_get_app: MagicMock, runner: CliRunner, clean_db) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            ep1 = Endpoint(name="endpoint-1", url="http://localhost:8000", model_name="m1", is_active=True)
            ep2 = Endpoint(name="endpoint-2", url="http://localhost:8001", model_name="m2", is_active=True)
            db.session.add(ep1)
            db.session.add(ep2)
            db.session.commit()
            r1 = Result(endpoint_id=ep1.id, ttft_ms=10.0, success=True)
            r2 = Result(endpoint_id=ep2.id, ttft_ms=20.0, success=True)
            db.session.add(r1)
            db.session.add(r2)
            db.session.commit()

        with clean_db.app_context():
            result = runner.invoke(cli, ["export", "--endpoint", "endpoint-1"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert len(data) == 1


# ---------------------------------------------------------------------------
# run command
# ---------------------------------------------------------------------------
class TestRun:
    @patch.object(cli_module, "BenchmarkEngine")
    @patch.object(cli_module, "_get_app")
    def test_run_with_named_endpoint(
        self,
        mock_get_app: MagicMock,
        mock_engine_cls: MagicMock,
        runner: CliRunner,
        clean_db,
    ) -> None:
        mock_get_app.side_effect = lambda: None

        mock_result = MagicMock()
        mock_result.num_requests = 1
        mock_result.ttft_ms = [42.0]
        mock_result.latency_ms = [100.0]
        mock_result.tokens_generated = [50]
        mock_result.input_tokens = [10]
        mock_result.output_tokens = [40]
        mock_result.success = [True]
        mock_result.errors = [""]
        mock_result.summary.return_value = {
            "endpoint_name": "test-endpoint",
            "model_name": "test-model",
            "num_requests": 1,
            "concurrency": 1,
            "successful_requests": 1,
            "failed_requests": 0,
            "success_rate": 1.0,
        }
        mock_engine_cls.return_value.run_sync.return_value = mock_result

        with clean_db.app_context():
            ep = Endpoint(name="test-endpoint", url="http://localhost:8000", model_name="test-model", is_active=True)
            db.session.add(ep)
            db.session.commit()

        result = runner.invoke(cli, ["run", "--endpoint", "test-endpoint", "--num-requests", "1"])
        assert result.exit_code == 0
        assert "Running benchmark" in result.output
        assert "Benchmark complete" in result.output

    @patch.object(cli_module, "BenchmarkEngine")
    @patch.object(cli_module, "_get_app")
    def test_run_with_adhoc_url(
        self,
        mock_get_app: MagicMock,
        mock_engine_cls: MagicMock,
        runner: CliRunner,
        clean_db,
    ) -> None:
        mock_get_app.side_effect = lambda: None

        mock_result = MagicMock()
        mock_result.num_requests = 1
        mock_result.ttft_ms = [42.0]
        mock_result.latency_ms = [100.0]
        mock_result.tokens_generated = [50]
        mock_result.input_tokens = [10]
        mock_result.output_tokens = [40]
        mock_result.success = [True]
        mock_result.errors = [""]
        mock_result.summary.return_value = {
            "endpoint_name": "http://test:8080",
            "model_name": "my-model",
            "num_requests": 1,
            "concurrency": 1,
            "successful_requests": 1,
            "failed_requests": 0,
            "success_rate": 1.0,
        }
        mock_engine_cls.return_value.run_sync.return_value = mock_result

        result = runner.invoke(cli, ["run", "--url", "http://test:8080/v1/chat", "--model", "my-model", "--num-requests", "1"])
        assert result.exit_code == 0
        assert "Benchmark complete" in result.output

    @patch.object(cli_module, "_get_app")
    def test_run_endpoint_not_found(self, mock_get_app: MagicMock, runner: CliRunner, clean_db) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            result = runner.invoke(cli, ["run", "--endpoint", "nonexistent"])
        assert result.exit_code == 1
        assert "not found in database" in result.output

    @patch.object(cli_module, "_get_app")
    def test_run_missing_all_options(self, mock_get_app: MagicMock, runner: CliRunner, clean_db) -> None:
        mock_get_app.side_effect = lambda: None
        with clean_db.app_context():
            result = runner.invoke(cli, ["run"])
        assert result.exit_code == 1
