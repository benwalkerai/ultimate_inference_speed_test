"""Tests for conformance: check validators, suite application, and the API path."""

import asyncio
import json
import socket
import threading
from typing import Any

import pytest
from aiohttp import web

from conformance import (
    CONFORMANCE_SUITES,
    apply_checks,
    get_suite,
    public_suites,
    run_check,
    strip_code_fences,
)
from models import Endpoint

VALID_JSON_DETAIL: dict[str, Any] = {
    "content": '{"reviewer_sentiment": "mixed", "topics": ["battery"], "would_recommend": false, "rating_estimate": 3}',
    "tool_calls": [],
    "finish_reason": "stop",
    "error": None,
}


class TestCheckValidators:
    def test_json_valid(self):
        assert run_check({"name": "j", "kind": "json_valid"}, VALID_JSON_DETAIL)["passed"]
        bad = dict(VALID_JSON_DETAIL, content="not json at all")
        assert not run_check({"name": "j", "kind": "json_valid"}, bad)["passed"]

    def test_json_valid_fenced(self):
        fenced = dict(VALID_JSON_DETAIL, content="```json\n" + VALID_JSON_DETAIL["content"] + "\n```")
        assert run_check({"name": "j", "kind": "json_valid"}, fenced)["passed"]

    def test_json_schema_pass(self):
        check = {
            "name": "s",
            "kind": "json_schema",
            "schema": {
                "type": "object",
                "required": ["rating_estimate"],
                "properties": {"rating_estimate": {"type": "integer", "minimum": 1}},
            },
        }
        assert run_check(check, VALID_JSON_DETAIL)["passed"]

    def test_json_schema_fail_type(self):
        check = {
            "name": "s",
            "kind": "json_schema",
            "schema": {"type": "object", "required": ["rating_estimate"], "properties": {"rating_estimate": {"type": "string"}}},
        }
        result = run_check(check, VALID_JSON_DETAIL)
        assert not result["passed"]
        assert "schema violation" in result["detail"]

    def test_tool_called(self):
        detail = {
            "content": None,
            "tool_calls": [{"id": "call_1", "name": "get_weather", "arguments": '{"city": "Paris"}'}],
            "finish_reason": "tool_calls",
            "error": None,
        }
        ok = run_check({"name": "t", "kind": "tool_called", "tool_name": "get_weather"}, detail)
        assert ok["passed"]
        wrong = run_check({"name": "t", "kind": "tool_called", "tool_name": "schedule_meeting"}, detail)
        assert not wrong["passed"]
        none = run_check({"name": "t", "kind": "tool_called"}, dict(detail, tool_calls=[]))
        assert not none["passed"]

    def test_tool_args_valid(self):
        detail = {
            "content": None,
            "tool_calls": [{"id": "c", "name": "get_weather", "arguments": '{"city": "Paris"}'}],
            "finish_reason": "tool_calls",
            "error": None,
        }
        check = {
            "name": "a",
            "kind": "tool_args_valid",
            "schema": {"type": "object", "required": ["city"], "properties": {"city": {"type": "string"}}},
        }
        assert run_check(check, detail)["passed"]
        bad_args = dict(detail, tool_calls=[{"id": "c", "name": "get_weather", "arguments": "{}"}])
        assert not run_check(check, bad_args)["passed"]
        malformed = dict(detail, tool_calls=[{"id": "c", "name": "get_weather", "arguments": "{oops"}])
        assert not run_check(check, malformed)["passed"]

    def test_no_tool_call(self):
        plain = {"content": " poem ", "tool_calls": [], "finish_reason": "stop", "error": None}
        assert run_check({"name": "n", "kind": "no_tool_call"}, plain)["passed"]
        called = dict(plain, tool_calls=[{"name": "get_weather"}])
        assert not run_check({"name": "n", "kind": "no_tool_call"}, called)["passed"]

    def test_failed_request_never_conforms(self):
        detail = {"content": None, "tool_calls": [], "finish_reason": None, "error": "Request timed out"}
        result = run_check({"name": "j", "kind": "json_valid"}, detail)
        assert not result["passed"]
        assert "request failed" in result["detail"]

    def test_word_count(self):
        detail = {"content": "one two three", "tool_calls": [], "error": None}
        assert run_check({"name": "w", "kind": "word_count", "min": 3, "max": 3}, detail)["passed"]
        assert not run_check({"name": "w", "kind": "word_count", "min": 5}, detail)["passed"]

    def test_bullet_count(self):
        detail = {"content": "- one\n- two\n- three\n", "tool_calls": [], "error": None}
        assert run_check({"name": "b", "kind": "bullet_count", "count": 3}, detail)["passed"]
        assert not run_check({"name": "b", "kind": "bullet_count", "count": 2}, detail)["passed"]

    def test_regex_contains(self):
        detail = {"content": "The answer is 42.", "tool_calls": [], "error": None}
        assert run_check({"name": "r", "kind": "regex", "pattern": r"\d+"}, detail)["passed"]
        assert run_check({"name": "c", "kind": "contains", "text": "42"}, detail)["passed"]
        assert run_check({"name": "c", "kind": "not_contains", "text": "99"}, detail)["passed"]

    def test_not_truncated(self):
        stopped = {"content": "x", "tool_calls": [], "finish_reason": "stop", "error": None}
        assert run_check({"name": "t", "kind": "not_truncated"}, stopped)["passed"]
        cut = dict(stopped, finish_reason="length")
        assert not run_check({"name": "t", "kind": "not_truncated"}, cut)["passed"]

    def test_unknown_kind(self):
        result = run_check({"name": "x", "kind": "magic"}, VALID_JSON_DETAIL)
        assert not result["passed"]
        assert "unknown check kind" in result["detail"]


class TestApplyChecks:
    def test_aggregation(self):
        checks = [
            {"name": "valid_json", "kind": "json_valid"},
            {"name": "word_count", "kind": "word_count", "min": 50},
        ]
        # d1: valid JSON but too short; d2: long text but not JSON.
        d1 = [VALID_JSON_DETAIL]
        d2 = [{"content": "word " * 60, "tool_calls": [], "finish_reason": "stop", "error": None}]
        out = apply_checks(checks, d1 + d2)
        assert out["total"] == 2
        assert out["passed"] == 0
        assert out["score"] == 0.0
        assert out["by_check"]["valid_json"] == {"passed": 1, "total": 2}
        assert out["by_check"]["word_count"] == {"passed": 1, "total": 2}
        assert out["per_request"] == [False, False]
        assert len(out["per_request_detail"]) == 2

        # A response satisfying both checks passes fully.
        passing_json = json.dumps(
            {**json.loads(VALID_JSON_DETAIL["content"]), "padding": "filler " * 60}
        )
        good = [{"content": passing_json, "tool_calls": [], "finish_reason": "stop", "error": None}]
        out2 = apply_checks(checks, good)
        assert out2["passed"] == 1
        assert out2["score"] == 1.0
        assert out2["per_request"] == [True]

    def test_strip_code_fences(self):
        assert strip_code_fences('```json\n{"a": 1}\n```') == '{"a": 1}'
        assert strip_code_fences('{"a": 1}') == '{"a": 1}'
        assert strip_code_fences(None) == ""


class TestSuites:
    def test_builtin_suites_present(self):
        names = {s["name"] for s in CONFORMANCE_SUITES}
        assert names == {"structured-output", "tool-calling", "no-tool-call", "format-constraints"}

    def test_get_suite(self):
        assert get_suite("structured-output") is not None
        assert get_suite("nope") is None

    def test_public_suites_shape(self):
        public = public_suites()
        assert len(public) == 4
        for s in public:
            assert {"name", "label", "description", "uses_tools", "checks"} <= set(s)

    def test_tool_calling_suite_has_tools(self):
        suite = get_suite("tool-calling")
        assert suite["tools"] and suite["tools"][0]["function"]["name"] == "get_weather"


@pytest.fixture
def suite_server():
    """Fake endpoint that behaves correctly per suite (threaded, own loop)."""

    async def chat(request: web.Request) -> web.StreamResponse:
        body = await request.json()
        prompt = body.get("messages", [{}])[0].get("content", "")
        has_tools = bool(body.get("tools"))

        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)

        if "bullet" in prompt.lower():
            # format-constraints suite: exactly three bullets
            content = "- Leaves fall in autumn\n- The air turns crisp\n- Geese fly south"
            for token in content.split(" "):
                await resp.write(
                    f"data: {json.dumps({'choices': [{'delta': {'content': token + ' '}}]})}\n\n".encode()
                )
            await resp.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
        elif has_tools and "weather" in prompt.lower():
            # Correct tool call, streamed in fragments
            fragments = [
                {"index": 0, "id": "call_1", "function": {"name": "get_weather", "arguments": '{"ci'}},
                {"index": 0, "function": {"arguments": 'ty": "Paris"}'}},
            ]
            for frag in fragments:
                await resp.write(
                    f"data: {json.dumps({'choices': [{'delta': {'tool_calls': [frag]}}]})}\n\n".encode()
                )
            await resp.write(
                b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n'
            )
        elif has_tools:
            # Negative test available: answer with plain content, no tool calls
            content = "Leaves drift down in spirals as the air turns crisp and geese fly south."
            for token in content.split(" "):
                await resp.write(
                    f"data: {json.dumps({'choices': [{'delta': {'content': token + ' '}}]})}\n\n".encode()
                )
            await resp.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
        else:
            # Structured output: valid JSON matching the schema
            content = json.dumps(
                {
                    "reviewer_sentiment": "mixed",
                    "topics": ["battery", "screen", "support", "camera"],
                    "would_recommend": False,
                    "rating_estimate": 3,
                }
            )
            for token in content.split(" "):
                await resp.write(
                    f"data: {json.dumps({'choices': [{'delta': {'content': token + ' '}}]})}\n\n".encode()
                )
            await resp.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')

        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_post("/v1/chat/completions", chat)

    loop = asyncio.new_event_loop()
    ready = threading.Event()
    state: dict = {}

    def run_loop():
        asyncio.set_event_loop(loop)

        async def setup():
            runner = web.AppRunner(app)
            await runner.setup()
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            site = web.TCPSite(runner, "127.0.0.1", port)
            await site.start()
            state["runner"] = runner
            state["port"] = port
            ready.set()

        loop.run_until_complete(setup())
        loop.run_forever()

    thread = threading.Thread(target=run_loop, daemon=True)
    thread.start()
    assert ready.wait(timeout=10), "fake server did not start"

    yield state["port"]

    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


class TestConformanceAPI:
    def test_list_suites(self, client):
        res = client.get("/api/conformance/suites")
        assert res.status_code == 200
        names = {s["name"] for s in res.get_json()["suites"]}
        assert "structured-output" in names
        assert "tool-calling" in names

    def test_unknown_suite_404(self, client):
        res = client.post("/api/run-benchmark", json={"endpoint_name": "x", "suite": "nope"})
        assert res.status_code == 404

    def test_structured_output_run(self, client, suite_server, test_app):
        with test_app.app_context():
            from database import db

            db.session.add(
                Endpoint(
                    name="conf-test",
                    url=f"http://127.0.0.1:{suite_server}/v1/chat/completions",
                    model_name="m",
                    is_active=True,
                )
            )
            db.session.commit()

        res = client.post(
            "/api/run-benchmark",
            json={
                "endpoint_name": "conf-test",
                "suite": "structured-output",
                "num_requests": 2,
                "concurrency": 1,
            },
        )
        assert res.status_code == 200
        summary = res.get_json()["summaries"][0]
        assert summary["suite"] == "structured-output"
        conf = summary["conformance"]
        assert conf["score"] == 1.0
        assert conf["passed"] == 2
        assert conf["by_check"]["valid_json"]["passed"] == 2
        assert conf["by_check"]["schema_match"]["passed"] == 2

    def test_tool_calling_run(self, client, suite_server, test_app):
        with test_app.app_context():
            from database import db

            db.session.add(
                Endpoint(
                    name="conf-tools",
                    url=f"http://127.0.0.1:{suite_server}/v1/chat/completions",
                    model_name="m",
                    is_active=True,
                )
            )
            db.session.commit()

        res = client.post(
            "/api/run-benchmark",
            json={"endpoint_name": "conf-tools", "suite": "tool-calling", "num_requests": 2, "concurrency": 1},
        )
        assert res.status_code == 200
        conf = res.get_json()["summaries"][0]["conformance"]
        assert conf["score"] == 1.0
        assert conf["by_check"]["correct_tool"]["passed"] == 2
        assert conf["by_check"]["valid_arguments"]["passed"] == 2

    def test_per_request_results_carry_conformance(self, client, suite_server, test_app):
        with test_app.app_context():
            from database import db

            db.session.add(
                Endpoint(
                    name="conf-rows",
                    url=f"http://127.0.0.1:{suite_server}/v1/chat/completions",
                    model_name="m",
                    is_active=True,
                )
            )
            db.session.commit()

        res = client.post(
            "/api/run-benchmark",
            json={"endpoint_name": "conf-rows", "suite": "format-constraints", "num_requests": 2, "concurrency": 1},
        )
        run_id = res.get_json()["run_ids"][0]
        detail = client.get(f"/api/runs/{run_id}").get_json()
        assert all(r["conformance_passed"] is True for r in detail["results"])
        checks = json.loads(detail["results"][0]["conformance_detail"])
        assert {c["name"] for c in checks} == {"three_bullets", "bounded_length"}

    def test_plain_run_has_no_conformance(self, client, suite_server, test_app):
        with test_app.app_context():
            from database import db

            db.session.add(
                Endpoint(
                    name="conf-plain",
                    url=f"http://127.0.0.1:{suite_server}/v1/chat/completions",
                    model_name="m",
                    is_active=True,
                )
            )
            db.session.commit()

        res = client.post(
            "/api/run-benchmark",
            json={"endpoint_name": "conf-plain", "workload": "chat-quick", "num_requests": 1, "concurrency": 1},
        )
        assert res.status_code == 200
        assert "conformance" not in res.get_json()["summaries"][0]
