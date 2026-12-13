"""Benchmark engine for LLM inference speed testing.

Provides async HTTP benchmarking against OpenAI-compatible chat-completions
endpoints. Measures time-to-first-token (TTFT), inter-token latency (ITL),
end-to-end latency, and tokens-per-second with percentile aggregation.

Streaming responses are parsed as Server-Sent Events: TTFT is the first
non-empty content delta (not the first network chunk), and token counts
prefer the server-reported ``usage`` object (requested via
``stream_options.include_usage``) with a whitespace-split fallback.

Retries are OFF by default (``max_retries=0``): benchmark runs should report
the endpoint's raw failure rate, not retry through transient errors.
"""

from __future__ import annotations

import asyncio
import json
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
    itl_ms: list[float] = field(default_factory=list)
    tokens_generated: list[int] = field(default_factory=list)
    input_tokens: list[int] = field(default_factory=list)
    output_tokens: list[int] = field(default_factory=list)
    success: list[bool] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    per_request_errors: list[str | None] = field(default_factory=list)
    wall_time_s: float | None = None
    # Per-request response details (content/tool_calls/finish_reason) for
    # conformance validation; aligned by request index.
    request_details: list[dict[str, Any]] = field(default_factory=list)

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
        itl = [v for v in self.itl_ms if v is not None]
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

        def timed_stats(values: list[float]) -> dict[str, float | None]:
            return {**stats(values), "p50": pct(values, 50), "p95": pct(values, 95), "p99": pct(values, 99)}

        # Hardware-oriented derived rates, computed per successful request:
        # - decode rate:  output tokens generated after the first token
        #                 (memory-bandwidth bound, the classic "tok/s" figure)
        # - prefill rate: input tokens processed during time-to-first-token
        #                 (compute bound; includes network round trip)
        decode_values: list[float] = []
        prefill_values: list[float] = []
        for ok, lat, t, out_tok, in_tok in zip(
            self.success, self.latency_ms, self.ttft_ms, self.output_tokens, self.input_tokens, strict=False
        ):
            if not ok or lat is None or t is None or out_tok is None or in_tok is None:
                continue
            if lat > t > 0 and out_tok > 0:
                decode_values.append(out_tok / ((lat - t) / 1000.0))
            if t > 0 and in_tok > 0:
                prefill_values.append(in_tok / (t / 1000.0))

        total_output = sum(t for t in self.output_tokens if t)
        aggregate_output_tps = (
            total_output / self.wall_time_s if self.wall_time_s and self.wall_time_s > 0 else None
        )

        return {
            "endpoint_name": self.endpoint_name,
            "endpoint_url": self.endpoint_url,
            "model_name": self.model_name,
            "num_requests": self.num_requests,
            "concurrency": self.concurrency,
            "successful_requests": len(successes),
            "failed_requests": fail_count,
            "success_rate": len(successes) / self.num_requests if self.num_requests else 0.0,
            "ttft_ms": timed_stats(ttft),
            "latency_ms": timed_stats(latency),
            "inter_token_latency_ms": timed_stats(itl),
            "tokens_per_second": timed_stats(tps_values),
            "decode_tps": timed_stats(decode_values),
            "prefill_tps": timed_stats(prefill_values),
            "aggregate_output_tps": aggregate_output_tps,
            "wall_time_s": self.wall_time_s,
            "total_tokens_generated": sum(t for t in self.tokens_generated if t),
            "total_input_tokens": sum(t for t in self.input_tokens if t),
            "total_output_tokens": total_output,
            "errors": self.errors[:10],
        }


class BenchmarkEngine:
    """Runs concurrent inference benchmarks against LLM endpoints."""

    def __init__(self, timeout: float = 120.0, max_retries: int = 0) -> None:
        self.timeout = timeout
        self.max_retries = max_retries

    @staticmethod
    def _build_payload(
        model: str,
        prompt: str,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
    ) -> dict[str, Any]:
        """Build an OpenAI-compatible streaming chat-completions request body."""
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        return payload

    async def _single_request(
        self,
        session: aiohttp.ClientSession,
        url: str,
        model: str,
        prompt: str,
        request_id: int,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
    ) -> dict[str, Any]:
        """Send a single streaming chat request and measure TTFT, ITL, latency."""
        start_time = time.perf_counter()
        ttft: float | None = None
        last_token_time: float | None = None
        itl: list[float] = []
        content_parts: list[str] = []
        tool_calls_acc: dict[int, dict[str, Any]] = {}
        finish_reason: str | None = None
        usage: dict[str, Any] | None = None
        error: str | None = None

        def mark_token() -> None:
            """Record a generated-output token for TTFT/ITL timing."""
            nonlocal ttft, last_token_time
            now = time.perf_counter()
            if ttft is None:
                ttft = (now - start_time) * 1000.0
            elif last_token_time is not None:
                itl.append((now - last_token_time) * 1000.0)
            last_token_time = now

        def process_line(raw: bytes) -> None:
            """Parse one SSE line; update TTFT/ITL/content/tool-calls/usage state."""
            nonlocal usage, finish_reason
            line = raw.strip()
            if not line.startswith(b"data:"):
                return  # comments, event/id/retry fields, blank lines
            data = line[len(b"data:"):].strip()
            if not data or data == b"[DONE]":
                return
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                return
            chunk_usage = obj.get("usage")
            if isinstance(chunk_usage, dict) and chunk_usage:
                usage = chunk_usage
            for choice in obj.get("choices") or []:
                if not isinstance(choice, dict):
                    continue
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
                delta = choice.get("delta") or choice.get("message") or {}
                content = delta.get("content")
                if content:
                    mark_token()
                    content_parts.append(content)
                for tc_delta in delta.get("tool_calls") or []:
                    if not isinstance(tc_delta, dict):
                        continue
                    idx = tc_delta.get("index", 0)
                    acc = tool_calls_acc.setdefault(
                        idx, {"id": None, "name": None, "arguments": ""}
                    )
                    if tc_delta.get("id"):
                        acc["id"] = tc_delta["id"]
                    fn = tc_delta.get("function") or {}
                    if fn.get("name"):
                        acc["name"] = fn["name"]
                    if fn.get("arguments"):
                        acc["arguments"] += fn["arguments"]
                    mark_token()

        try:
            async with session.post(
                url,
                json=self._build_payload(model, prompt, temperature, max_tokens, tools, tool_choice),
            ) as resp:
                if resp.status != 200:
                    error = f"HTTP {resp.status}: {await resp.text()}"
                else:
                    content_type = resp.headers.get("Content-Type", "").lower()
                    if "json" in content_type:
                        # Server ignored stream=true and returned a JSON body.
                        try:
                            body = json.loads(await resp.text())
                        except (json.JSONDecodeError, ValueError):
                            body = None
                        if isinstance(body, dict):
                            body_usage = body.get("usage")
                            if isinstance(body_usage, dict):
                                usage = body_usage
                            choices = body.get("choices") or []
                            if choices and isinstance(choices[0], dict):
                                message = choices[0].get("message") or {}
                                finish_reason = choices[0].get("finish_reason") or finish_reason
                                content = message.get("content")
                                if content:
                                    ttft = (time.perf_counter() - start_time) * 1000.0
                                    content_parts.append(content)
                                for tc in message.get("tool_calls") or []:
                                    if isinstance(tc, dict):
                                        fn = tc.get("function") or {}
                                        tool_calls_acc[len(tool_calls_acc)] = {
                                            "id": tc.get("id"),
                                            "name": fn.get("name"),
                                            "arguments": fn.get("arguments") or "",
                                        }
                                if (content or tool_calls_acc) and ttft is None:
                                    ttft = (time.perf_counter() - start_time) * 1000.0
                    else:
                        buffer = b""
                        async for chunk in resp.content:
                            if not chunk:
                                continue
                            buffer += chunk
                            while b"\n" in buffer:
                                line, buffer = buffer.split(b"\n", 1)
                                process_line(line)
                        if buffer.strip():
                            process_line(buffer)
        except asyncio.TimeoutError:
            error = "Request timed out"
        except aiohttp.ClientError as exc:
            error = f"Client error: {exc}"
        except Exception as exc:  # noqa: BLE001
            error = f"Unexpected error: {exc}"

        tool_calls = [tool_calls_acc[i] for i in sorted(tool_calls_acc)]
        content = "".join(content_parts)

        if error is None and ttft is None:
            error = "No content received in stream"

        # Token accounting: prefer server-reported usage, fall back to estimates.
        tokens_generated = 0
        input_tokens = 0
        output_tokens = 0
        if isinstance(usage, dict):
            if usage.get("completion_tokens"):
                tokens_generated = int(usage["completion_tokens"])
            if usage.get("prompt_tokens"):
                input_tokens = int(usage["prompt_tokens"])
        if not tokens_generated:
            arg_text = " ".join(tc.get("arguments") or "" for tc in tool_calls)
            text = f"{content} {arg_text}".strip()
            tokens_generated = len(text.split()) if text else 0
        output_tokens = tokens_generated
        if not input_tokens:
            input_tokens = len(prompt.split())

        latency_ms = (time.perf_counter() - start_time) * 1000.0
        success = error is None

        return {
            "request_id": request_id,
            "success": success,
            "error": error,
            "ttft_ms": ttft,
            "latency_ms": latency_ms,
            "itl_ms": itl,
            "tokens_generated": tokens_generated,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "content": content[:4000],
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
        }

    async def run_single_benchmark(
        self,
        endpoint_name: str,
        endpoint_url: str,
        model_name: str,
        prompt: str,
        num_requests: int = 10,
        concurrency: int = 5,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
    ) -> BenchmarkResult:
        """Run a benchmark with N concurrent requests against an endpoint.

        Args:
            endpoint_name: Name of the endpoint being benchmarked.
            endpoint_url: URL of the LLM endpoint (OpenAI-compatible
                ``/v1/chat/completions``).
            model_name: Name of the model to use.
            prompt: The prompt to send for inference.
            num_requests: Number of requests to make.
            concurrency: Maximum number of concurrent requests.
            temperature: Optional sampling temperature.
            max_tokens: Optional generation cap.
            tools: Optional OpenAI-style tool definitions (function calling).
            tool_choice: Optional tool-choice control ("auto"/"required"/named).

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
                attempts = max(1, self.max_retries)
                r: dict[str, Any] | None = None
                for attempt in range(attempts):
                    r = await self._single_request(
                        session,
                        endpoint_url,
                        model_name,
                        prompt,
                        idx,
                        temperature,
                        max_tokens,
                        tools,
                        tool_choice,
                    )
                    if r["success"]:
                        break
                    if attempt < attempts - 1:
                        await asyncio.sleep(0.5 * (attempt + 1))
                assert r is not None
                return r

        timeout = aiohttp.ClientTimeout(total=self.timeout)
        wall_start = time.perf_counter()
        async with aiohttp.ClientSession(timeout=timeout) as session:
            tasks = [bounded_request(session, i) for i in range(num_requests)]
            responses = await asyncio.gather(*tasks)
        result.wall_time_s = time.perf_counter() - wall_start

        for r in responses:
            result.ttft_ms.append(r["ttft_ms"])
            result.latency_ms.append(r["latency_ms"])
            result.itl_ms.extend(r["itl_ms"])
            result.tokens_generated.append(r["tokens_generated"])
            result.input_tokens.append(r["input_tokens"])
            result.output_tokens.append(r["output_tokens"])
            result.success.append(r["success"])
            result.request_details.append(
                {
                    "content": r.get("content"),
                    "tool_calls": r.get("tool_calls"),
                    "finish_reason": r.get("finish_reason"),
                }
            )
            if r["error"]:
                result.errors.append(f"req-{r['request_id']}: {r['error']}")
                result.per_request_errors.append(r["error"])
            else:
                result.per_request_errors.append(None)

        return result

    def run_sync(
        self,
        endpoint_name: str,
        endpoint_url: str,
        model_name: str,
        prompt: str,
        num_requests: int = 10,
        concurrency: int = 5,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
    ) -> BenchmarkResult:
        """Synchronous wrapper around run_single_benchmark.

        Args:
            endpoint_name: Name of the endpoint being benchmarked.
            endpoint_url: URL of the LLM endpoint.
            model_name: Name of the model to use.
            prompt: The prompt to send for inference.
            num_requests: Number of requests to make.
            concurrency: Maximum number of concurrent requests.
            temperature: Optional sampling temperature.
            max_tokens: Optional generation cap.
            tools: Optional OpenAI-style tool definitions (function calling).
            tool_choice: Optional tool-choice control.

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
                temperature=temperature,
                max_tokens=max_tokens,
                tools=tools,
                tool_choice=tool_choice,
            )
        )


async def _chat_once_async(
    url: str, model: str, prompt: str, timeout: float
) -> str | None:
    """One non-streaming chat-completions call; returns assistant text."""
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout)
        ) as session, session.post(url, json=payload) as resp:
            if resp.status != 200:
                return None
            body = await resp.json()
        choices = body.get("choices") or []
        if choices and isinstance(choices[0], dict):
            message = choices[0].get("message") or {}
            content = message.get("content")
            if content:
                return str(content)
        return None
    except Exception:  # noqa: BLE001
        return None


def chat_once(url: str, model: str, prompt: str, timeout: float = 120.0) -> str | None:
    """Synchronous single-shot chat call used by report generation.

    Returns the assistant's text, or None on any failure (callers treat
    None as 'no sample available').
    """
    return asyncio.run(_chat_once_async(url, model, prompt, timeout))
