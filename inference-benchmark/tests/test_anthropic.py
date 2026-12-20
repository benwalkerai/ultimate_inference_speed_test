"""Tests for native Anthropic Messages API support.

A fake Anthropic SSE server (thread-based, like the other integration
fixtures) exercises payload building, headers, stream parsing, tool-use
reassembly, truncation classification, and the non-streaming fallback.
"""

import asyncio
import json
import socket
import threading

import pytest
from aiohttp import web

from benchmark import BenchmarkEngine


def _sse(obj: dict) -> bytes:
    return f"data: {json.dumps(obj)}\n\n".encode()


async def anthropic_chat(request: web.Request) -> web.StreamResponse:
    """Fake Anthropic /v1/messages: text stream, tool_use, truncation modes."""
    body = await request.json()
    request.app["last_request"] = body
    request.app["last_headers"] = dict(request.headers)
    prompt = body.get("messages", [{}])[0].get("content", "")

    if "jsonmode" in prompt.lower() or not body.get("stream", True):
        # Non-streaming JSON response (server ignores stream=true in jsonmode).
        payload = {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": "Hello from Anthropic."}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 12, "output_tokens": 5},
        }
        return web.json_response(payload)

    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await resp.prepare(request)

    await resp.write(
        _sse(
            {
                "type": "message_start",
                "message": {"id": "msg_test", "role": "assistant", "usage": {"input_tokens": 12}},
            }
        )
    )
    await resp.write(
        _sse({"type": "content_block_start", "index": 0, "content_block": {"type": "text"}})
    )

    if "tool" in prompt.lower():
        await resp.write(
            _sse(
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "get_weather",
                    },
                }
            )
        )
        for fragment in ['{"loc', 'ation": "Os', 'lo"}']:
            await resp.write(
                _sse(
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "input_json_delta", "partial_json": fragment},
                    }
                )
            )
        stop_reason = "tool_use"
    elif "truncate" in prompt.lower():
        for token in ["alpha", "beta"]:
            await resp.write(
                _sse(
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": token + " "},
                    }
                )
            )
        stop_reason = "max_tokens"
    else:
        for token in ["alpha", "beta", "gamma"]:
            await resp.write(
                _sse(
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": token + " "},
                    }
                )
            )
        stop_reason = "end_turn"

    await resp.write(
        _sse({"type": "content_block_stop", "index": 0})
    )
    await resp.write(
        _sse(
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason},
                "usage": {"output_tokens": 30},
            }
        )
    )
    await resp.write(_sse({"type": "message_stop"}))
    await resp.write_eof()
    return resp


@pytest.fixture
def anthropic_server():
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    state: dict = {}

    def run_loop():
        asyncio.set_event_loop(loop)

        async def setup():
            app = web.Application()
            app.router.add_post("/v1/messages", anthropic_chat)
            runner = web.AppRunner(app)
            await runner.setup()
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            site = web.TCPSite(runner, "127.0.0.1", port)
            await site.start()
            state.update(runner=runner, port=port, app=app)
            ready.set()

        loop.run_until_complete(setup())
        loop.run_forever()

    thread = threading.Thread(target=run_loop, daemon=True)
    thread.start()
    assert ready.wait(timeout=10)
    yield state
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


class TestPayloadAndHeaders:
    def test_anthropic_payload_defaults(self):
        payload = BenchmarkEngine._build_anthropic_payload("claude-x", "hi")
        assert payload["max_tokens"] == BenchmarkEngine.ANTHROPIC_DEFAULT_MAX_TOKENS
        assert payload["stream"] is True
        assert payload["messages"] == [{"role": "user", "content": "hi"}]
        assert "stream_options" not in payload

    def test_anthropic_tool_conversion(self):
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get weather",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]
        payload = BenchmarkEngine._build_anthropic_payload(
            "claude-x", "hi", tools=tools, tool_choice="required"
        )
        assert payload["tools"] == [
            {
                "name": "get_weather",
                "description": "Get weather",
                "input_schema": {"type": "object", "properties": {}},
            }
        ]
        assert payload["tool_choice"] == {"type": "any"}

    def test_anthropic_named_tool_choice(self):
        choice = BenchmarkEngine._to_anthropic_tool_choice("get_weather")
        assert choice == {"type": "tool", "name": "get_weather"}

    def test_headers(self):
        h = BenchmarkEngine._request_headers("anthropic", "unit-test-key")
        assert h["x-api-key"] == "unit-test-key"
        assert h["anthropic-version"] == "2023-06-01"
        h = BenchmarkEngine._request_headers("openai", "sk-test")
        assert h["Authorization"] == "Bearer sk-test"
        h = BenchmarkEngine._request_headers("openai", None)
        assert "Authorization" not in h


class TestAnthropicRuns:
    def _run(self, url, prompt, **kwargs):
        engine = BenchmarkEngine()
        return engine.run_sync(
            endpoint_name="anthropic-test",
            endpoint_url=url,
            model_name="claude-test",
            prompt=prompt,
            num_requests=1,
            concurrency=1,
            warmup=0,
            provider="anthropic",
            api_key="***" + "-ant-key",
            **kwargs,
        )

    def test_stream_text_metrics(self, anthropic_server):
        url = f"http://127.0.0.1:{anthropic_server['port']}/v1/messages"
        result = self._run(url, "hello")
        assert result.success == [True]
        assert result.outcomes == ["success"]
        assert result.request_details[0]["content"].startswith("alpha beta gamma")
        # usage from message_start/message_delta
        assert result.input_tokens == [12]
        assert result.output_tokens == [30]
        assert result.ttft_ms[0] is not None and result.ttft_ms[0] > 0
        # server saw the anthropic payload + headers
        last = anthropic_server["app"]["last_request"]
        assert last["max_tokens"] == BenchmarkEngine.ANTHROPIC_DEFAULT_MAX_TOKENS
        assert anthropic_server["app"]["last_headers"]["x-api-key"] == "***" + "-ant-key"

    def test_tool_use_reassembly(self, anthropic_server):
        url = f"http://127.0.0.1:{anthropic_server['port']}/v1/messages"
        tools = [
            {
                "type": "function",
                "function": {"name": "get_weather", "parameters": {"type": "object"}},
            }
        ]
        result = self._run(url, "call the tool", tools=tools)
        details = result.request_details[0]
        assert details["tool_calls"], "expected reassembled tool call"
        tc = details["tool_calls"][0]
        assert tc["name"] == "get_weather"
        assert tc["id"] == "toolu_1"
        assert json.loads(tc["arguments"]) == {"location": "Oslo"}
        assert details["finish_reason"] == "tool_calls"

    def test_truncation_classification(self, anthropic_server):
        url = f"http://127.0.0.1:{anthropic_server['port']}/v1/messages"
        result = self._run(url, "truncate please")
        assert result.outcomes == ["truncated"]
        assert result.request_details[0]["finish_reason"] == "length"

    def test_non_streaming_fallback(self, anthropic_server):
        # Server returns a plain JSON body even though the engine asked for
        # stream=true — exercises the JSON-response branch.
        url = f"http://127.0.0.1:{anthropic_server['port']}/v1/messages"
        result = self._run(url, "jsonmode please")
        assert result.success == [True]
        assert result.request_details[0]["content"] == "Hello from Anthropic."
        assert result.input_tokens == [12]
        assert result.output_tokens == [5]
        assert result.outcomes == ["success"]

    def test_http_error_outcome(self, anthropic_server):
        url = f"http://127.0.0.1:{anthropic_server['port']}/v1/messages"
        engine = BenchmarkEngine()

        async def go():
            import aiohttp

            async with aiohttp.ClientSession() as session:
                # Wrong path -> 404 from aiohttp
                return await engine._single_request(
                    session,
                    url.replace("/v1/messages", "/v1/nope"),
                    "claude-test",
                    "hi",
                    0,
                    provider="anthropic",
                )

        r = asyncio.run(go())
        assert r["success"] is False
        assert "HTTP 404" in (r["error"] or "")


class TestAnthropicAPI:
    def test_endpoint_roundtrip_with_provider(self, client, anthropic_server):
        res = client.post(
            "/api/endpoints",
            json={
                "name": "claude-ep",
                "url": f"http://127.0.0.1:{anthropic_server['port']}/v1/messages",
                "model_name": "claude-test",
                "provider": "anthropic",
                "api_key": "secret-key",
            },
        )
        assert res.status_code == 201
        data = res.get_json()
        assert data["provider"] == "anthropic"
        assert data["has_api_key"] is True
        assert "api_key" not in data  # never leak the raw key

        run_res = client.post(
            "/api/run-benchmark",
            json={
                "endpoint_name": "claude-ep",
                "workload": "chat-quick",
                "num_requests": 1,
                "concurrency": 1,
                "warmup": 0,
            },
        )
        assert run_res.status_code == 200
        summary = run_res.get_json()["summaries"][0]
        assert "error" not in summary
        assert summary["successful_requests"] == 1

    def test_invalid_provider_rejected(self, client):
        res = client.post(
            "/api/endpoints",
            json={"name": "bad-prov", "url": "http://x/v1/chat/completions", "model_name": "m", "provider": "gemini"},
        )
        assert res.status_code == 400
