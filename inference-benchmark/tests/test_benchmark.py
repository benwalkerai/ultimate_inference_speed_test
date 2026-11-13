"""Unit tests for benchmark.py - TTFT calculation, latency percentiles, aggregation, and error handling."""

import pytest
import numpy as np

from benchmark import BenchmarkResult, BenchmarkEngine


class TestBenchmarkResult:
    """Tests for BenchmarkResult dataclass."""

    def test_summary_empty_result(self):
        """Test summary with no results."""
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test.com",
            model_name="test-model",
            prompt="test prompt",
            num_requests=0,
            concurrency=1,
        )
        summary = result.summary()

        assert summary["endpoint_name"] == "test"
        assert summary["num_requests"] == 0
        assert summary["successful_requests"] == 0
        assert summary["failed_requests"] == 0
        assert summary["success_rate"] == 0.0
        assert summary["ttft_ms"]["min"] is None
        assert summary["ttft_ms"]["max"] is None
        assert summary["ttft_ms"]["mean"] is None
        assert summary["ttft_ms"]["p50"] is None
        assert summary["ttft_ms"]["p95"] is None
        assert summary["ttft_ms"]["p99"] is None
        assert summary["latency_ms"]["min"] is None
        assert summary["latency_ms"]["max"] is None
        assert summary["latency_ms"]["mean"] is None

    def test_summary_single_request(self):
        """Test summary with a single successful request."""
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test.com",
            model_name="test-model",
            prompt="test prompt",
            num_requests=1,
            concurrency=1,
            ttft_ms=[100.0],
            latency_ms=[500.0],
            tokens_generated=[100],
            input_tokens=[20],
            output_tokens=[80],
            success=[True],
        )
        summary = result.summary()

        assert summary["successful_requests"] == 1
        assert summary["failed_requests"] == 0
        assert summary["success_rate"] == 1.0
        assert summary["ttft_ms"]["min"] == 100.0
        assert summary["ttft_ms"]["max"] == 100.0
        assert summary["ttft_ms"]["mean"] == 100.0
        assert summary["latency_ms"]["min"] == 500.0
        assert summary["latency_ms"]["max"] == 500.0
        assert summary["total_tokens_generated"] == 100
        assert summary["total_input_tokens"] == 20
        assert summary["total_output_tokens"] == 80

    def test_summary_multiple_requests_percentiles(self):
        """Test percentile calculations with multiple requests."""
        ttft_values = [50.0, 100.0, 150.0, 200.0, 250.0, 300.0, 350.0, 400.0, 450.0, 500.0]
        latency_values = [100.0, 200.0, 300.0, 400.0, 500.0, 600.0, 700.0, 800.0, 900.0, 1000.0]

        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test.com",
            model_name="test-model",
            prompt="test prompt",
            num_requests=10,
            concurrency=5,
            ttft_ms=ttft_values,
            latency_ms=latency_values,
            tokens_generated=[100] * 10,
            input_tokens=[20] * 10,
            output_tokens=[80] * 10,
            success=[True] * 10,
        )
        summary = result.summary()

        assert summary["ttft_ms"]["p50"] == pytest.approx(275.0, rel=1e-1)
        assert summary["latency_ms"]["p50"] == pytest.approx(550.0, rel=1e-1)
        assert summary["ttft_ms"]["p95"] is not None
        assert summary["ttft_ms"]["p99"] is not None
        assert summary["ttft_ms"]["p99"] == pytest.approx(500.0, rel=1e-1)

    def test_summary_mixed_success(self):
        """Test summary with mixed success/failure."""
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test.com",
            model_name="test-model",
            prompt="test prompt",
            num_requests=5,
            concurrency=2,
            ttft_ms=[100.0, None, 150.0, None, 200.0],
            latency_ms=[500.0, 100.0, 600.0, 50.0, 700.0],
            tokens_generated=[100, None, 150, None, 200],
            input_tokens=[20, None, 30, None, 40],
            output_tokens=[80, None, 120, None, 160],
            success=[True, False, True, False, True],
            errors=["Connection failed", "Timeout"],
        )
        summary = result.summary()

        assert summary["successful_requests"] == 3
        assert summary["failed_requests"] == 2
        assert summary["success_rate"] == 0.6
        assert summary["ttft_ms"]["min"] == 100.0
        assert summary["ttft_ms"]["max"] == 200.0
        assert summary["errors"] == ["Connection failed", "Timeout"]

    def test_summary_tokens_per_second(self):
        """Test tokens-per-second calculation."""
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test.com",
            model_name="test-model",
            prompt="test prompt",
            num_requests=2,
            concurrency=1,
            ttft_ms=[100.0, 150.0],
            latency_ms=[500.0, 1000.0],
            tokens_generated=[100, 200],
            input_tokens=[20, 40],
            output_tokens=[80, 160],
            success=[True, True],
        )
        summary = result.summary()

        assert summary["tokens_per_second"]["min"] == pytest.approx(200.0, rel=1e-1)
        assert summary["tokens_per_second"]["max"] == pytest.approx(200.0, rel=1e-1)
        assert summary["tokens_per_second"]["mean"] == pytest.approx(200.0, rel=1e-1)

    def test_summary_with_none_values(self):
        """Test summary handles None values gracefully."""
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test.com",
            model_name="test-model",
            prompt="test prompt",
            num_requests=3,
            concurrency=1,
            ttft_ms=[100.0, None, 200.0],
            latency_ms=[None, 500.0, None],
            tokens_generated=[100, None, None],
            input_tokens=[None, 20, None],
            output_tokens=[None, None, 30],
            success=[True, False, False],
        )
        summary = result.summary()

        assert summary["ttft_ms"]["min"] == 100.0
        assert summary["ttft_ms"]["max"] == 200.0
        assert summary["ttft_ms"]["mean"] == pytest.approx(150.0)
        assert summary["latency_ms"]["min"] == 500.0
        assert summary["latency_ms"]["max"] == 500.0
        assert summary["latency_ms"]["mean"] == 500.0

    def test_summary_errors_truncated(self):
        """Test that errors list is truncated to 10."""
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test.com",
            model_name="test-model",
            prompt="test prompt",
            num_requests=15,
            concurrency=1,
            success=[False] * 15,
            errors=[f"Error {i}" for i in range(15)],
        )
        summary = result.summary()

        assert len(summary["errors"]) == 10
        assert summary["errors"][0] == "Error 0"
        assert summary["errors"][9] == "Error 9"


class TestBenchmarkEngine:
    """Tests for BenchmarkEngine class."""

    def test_engine_init(self):
        """Test BenchmarkEngine initialization."""
        engine = BenchmarkEngine(timeout=60.0, max_retries=5)
        assert engine.timeout == 60.0
        assert engine.max_retries == 5

        engine_default = BenchmarkEngine()
        assert engine_default.timeout == 120.0
        assert engine_default.max_retries == 3

    @pytest.mark.asyncio
    async def test_run_single_benchmark_invalid_url(self):
        """Test benchmark with invalid URL (connection error)."""
        engine = BenchmarkEngine(timeout=5.0, max_retries=1)

        result = await engine.run_single_benchmark(
            endpoint_name="test",
            endpoint_url="http://invalid-url-that-does-not-exist.com",
            model_name="test-model",
            prompt="test prompt",
            num_requests=2,
            concurrency=1,
        )

        assert result.num_requests == 2
        assert all(not s for s in result.success)
        assert len(result.errors) > 0
        assert all(t is None for t in result.ttft_ms)

    @pytest.mark.asyncio
    async def test_run_single_benchmark_empty_prompt(self):
        """Test benchmark with empty prompt."""
        engine = BenchmarkEngine(timeout=5.0, max_retries=1)

        result = await engine.run_single_benchmark(
            endpoint_name="test",
            endpoint_url="http://invalid-url.com",
            model_name="test-model",
            prompt="",
            num_requests=1,
            concurrency=1,
        )

        assert result.num_requests == 1
        assert result.prompt == ""

    @pytest.mark.asyncio
    async def test_run_single_benchmark_concurrency(self):
        """Test benchmark respects concurrency limit."""
        engine = BenchmarkEngine(timeout=5.0, max_retries=1)

        result = await engine.run_single_benchmark(
            endpoint_name="test",
            endpoint_url="http://invalid-url.com",
            model_name="test-model",
            prompt="test",
            num_requests=5,
            concurrency=2,
        )

        assert result.num_requests == 5
        assert result.concurrency == 2
        assert len(result.ttft_ms) == 5
        assert len(result.latency_ms) == 5
        assert len(result.success) == 5

    def test_run_sync(self):
        """Test synchronous wrapper."""
        engine = BenchmarkEngine(timeout=5.0, max_retries=1)

        result = engine.run_sync(
            endpoint_name="test",
            endpoint_url="http://invalid-url.com",
            model_name="test-model",
            prompt="test prompt",
            num_requests=1,
            concurrency=1,
        )

        assert isinstance(result, BenchmarkResult)
        assert result.endpoint_name == "test"
        assert result.num_requests == 1


class TestEdgeCases:
    """Edge case tests."""

    def test_summary_with_zero_latency(self):
        """Test handling of zero latency values."""
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test.com",
            model_name="test-model",
            prompt="test",
            num_requests=1,
            concurrency=1,
            ttft_ms=[100.0],
            latency_ms=[0.0],
            tokens_generated=[100],
            input_tokens=[20],
            output_tokens=[80],
            success=[True],
        )
        summary = result.summary()

        assert summary["latency_ms"]["min"] == 0.0
        assert summary["tokens_per_second"]["min"] is None or summary["tokens_per_second"]["min"] == 0.0

    def test_summary_with_all_failures(self):
        """Test summary when all requests fail."""
        result = BenchmarkResult(
            endpoint_name="test",
            endpoint_url="http://test.com",
            model_name="test-model",
            prompt="test",
            num_requests=3,
            concurrency=1,
            ttft_ms=[None, None, None],
            latency_ms=[100.0, 200.0, 300.0],
            tokens_generated=[None, None, None],
            input_tokens=[None, None, None],
            output_tokens=[None, None, None],
            success=[False, False, False],
            errors=["Error 1", "Error 2", "Error 3"],
        )
        summary = result.summary()

        assert summary["successful_requests"] == 0
        assert summary["failed_requests"] == 3
        assert summary["success_rate"] == 0.0
        assert summary["ttft_ms"]["min"] is None
        assert summary["tokens_per_second"]["min"] is None
        assert len(summary["errors"]) == 3
