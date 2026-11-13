"""Benchmark engine for LLM inference speed testing.

Provides async HTTP benchmarking with TTFT, latency percentiles, and
tokens-per-second metrics. Designed to be used both programmatically
and via the Flask API routes.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp
import numpy as np


@dataclass
class BenchmarkResult:
    """Result of a single benchmark run."""

    endpoint_name: str
    endpoint_url: str
    model_name: str
    prompt: str
    num_requests: int
    concurrency: int

    ttft_ms: list[float] = field(default_factory=list)
    latency_ms: list[float] = field(default_factory=list)
    tokens_generated: list[int] = field(default_factory=list)
    input_tokens: list[int] = field(default_factory=list)
    output_tokens: list[int] = field(default_factory=list)
    success: list[bool] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        """Aggregate all measurements into summary statistics."""
        def pct(values: list[float], q: float) -> float | None:
            if not values:
                return None
            return float(np.percentile(values, q))

        successes = [s for s in self.success if s]
        fail_count = len(self.success) - len(successes)

        ttft = [t for t in self.ttft_ms if t is not None]
        latency = [lat for lat in self.latency_ms if lat is not None]
        tps_values = [
            (tokens / (lat / 1000.0))
            for tokens, lat in zip(self.tokens_generated, self.latency_ms, strict=False)
            if tokens is not None and lat is not None and tokens > 0 and lat > 0
        ]

        def stats(values: list[float]) -> dict[str, float | None]:
            if not values:
                return {"min": None, "max": None, "mean": None}
            return {
                "min": min(values),
                "max": max(values),
                "mean": float(np.mean(values)),
            }

        return {
            "endpoint_name": self.endpoint_name,
            "endpoint_url": self.endpoint_url,
            "model_name": self.model_name,
            "num_requests": self.num_requests,
            "concurrency": self.concurrency,
            "successful_requests": len(successes),
            "failed_requests": fail_count,
            "success_rate": len(successes) / self.num_requests if self.num_requests else 0.0,
            "ttft_ms": {**stats(ttft), "p50": pct(ttft, 50), "p95": pct(ttft, 95), "p99": pct(ttft, 99)},
            "latency_ms": {**stats(latency), "p50": pct(latency, 50), "p95": pct(latency, 95), "p99": pct(latency, 99)},
            "tokens_per_second": stats(tps_values),
            "total_tokens_generated": sum(t for t in self.tokens_generated if t),
            "total_input_tokens": sum(t for t in self.input_tokens if t),
            "total_output_tokens": sum(t for t in self.output_tokens if t),
            "errors": self.errors[:10],
        }


class BenchmarkEngine:
    """Runs concurrent inference benchmarks against LLM endpoints."""

    def __init__(self, timeout: float = 120.0, max_retries: int = 3) -> None:
        self.timeout = timeout
        self.max_retries = max_retries

    async def _single_request(
        self,
        session: aiohttp.ClientSession,
        url: str,
        model: str,
        prompt: str,
        request_id: int,
    ) -> dict[str, Any]:
        """Send a single inference request and measure TTFT + latency."""
        start_time = time.perf_counter()
        ttft: float | None = None
        tokens_generated = 0
        input_tokens = 0
        output_tokens = 0
        success = False
        error: str | None = None

        payload = {
            "model": model,
            "prompt": prompt,
            "stream": True,
        }

        try:
            async with session.post(url, json=payload) as resp:
                if resp.status != 200:
                    error = f"HTTP {resp.status}: {await resp.text()}"
                    return {
                        "request_id": request_id,
                        "success": False,
                        "error": error,
                        "ttft_ms": None,
                        "latency_ms": None,
                        "tokens_generated": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                    }

                first_byte = True
                async for chunk in resp.content:
                    if not chunk:
                        continue
                    now = time.perf_counter()
                    if first_byte:
                        ttft = (now - start_time) * 1000.0
                        first_byte = False
                    tokens_generated += len(chunk.decode("utf-8", errors="replace").split())

        except asyncio.TimeoutError:
            error = "Request timed out"
        except aiohttp.ClientError as exc:
            error = f"Client error: {exc}"
        except Exception as exc:  # noqa: BLE001
            error = f"Unexpected error: {exc}"

        latency_ms = (time.perf_counter() - start_time) * 1000.0
        success = error is None

        return {
            "request_id": request_id,
            "success": success,
            "error": error,
            "ttft_ms": ttft,
            "latency_ms": latency_ms,
            "tokens_generated": tokens_generated,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }

    async def run_single_benchmark(
        self,
        endpoint_name: str,
        endpoint_url: str,
        model_name: str,
        prompt: str,
        num_requests: int = 10,
        concurrency: int = 5,
    ) -> BenchmarkResult:
        """Run a benchmark with N concurrent requests against an endpoint.

        Args:
            endpoint_name: Name of the endpoint being benchmarked.
            endpoint_url: URL of the LLM endpoint.
            model_name: Name of the model to use.
            prompt: The prompt to send for inference.
            num_requests: Number of requests to make.
            concurrency: Maximum number of concurrent requests.

        Returns:
            BenchmarkResult containing all measurements.
        """
        result = BenchmarkResult(
            endpoint_name=endpoint_name,
            endpoint_url=endpoint_url,
            model_name=model_name,
            prompt=prompt,
            num_requests=num_requests,
            concurrency=concurrency,
        )

        semaphore = asyncio.Semaphore(concurrency)

        async def bounded_request(session: aiohttp.ClientSession, idx: int) -> dict[str, Any]:
            async with semaphore:
                for attempt in range(self.max_retries):
                    r = await self._single_request(session, endpoint_url, model_name, prompt, idx)
                    if r["success"]:
                        break
                    await asyncio.sleep(0.5 * (attempt + 1))
                return r

        timeout = aiohttp.ClientTimeout(total=self.timeout)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            tasks = [bounded_request(session, i) for i in range(num_requests)]
            responses = await asyncio.gather(*tasks)

        for r in responses:
            result.ttft_ms.append(r["ttft_ms"])
            result.latency_ms.append(r["latency_ms"])
            result.tokens_generated.append(r["tokens_generated"])
            result.input_tokens.append(r["input_tokens"])
            result.output_tokens.append(r["output_tokens"])
            result.success.append(r["success"])
            if r["error"]:
                result.errors.append(f"req-{r['request_id']}: {r['error']}")

        return result

    def run_sync(
        self,
        endpoint_name: str,
        endpoint_url: str,
        model_name: str,
        prompt: str,
        num_requests: int = 10,
        concurrency: int = 5,
    ) -> BenchmarkResult:
        """Synchronous wrapper around run_single_benchmark.

        Args:
            endpoint_name: Name of the endpoint being benchmarked.
            endpoint_url: URL of the LLM endpoint.
            model_name: Name of the model to use.
            prompt: The prompt to send for inference.
            num_requests: Number of requests to make.
            concurrency: Maximum number of concurrent requests.

        Returns:
            BenchmarkResult containing all measurements.
        """
        return asyncio.run(
            self.run_single_benchmark(
                endpoint_name=endpoint_name,
                endpoint_url=endpoint_url,
                model_name=model_name,
                prompt=prompt,
                num_requests=num_requests,
                concurrency=concurrency,
            )
        )
