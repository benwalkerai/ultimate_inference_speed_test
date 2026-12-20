"""Tests for report generation: aggregation, leaders, judge, HTML, and API routes."""

import asyncio
import contextlib
import json
import socket
import threading

import pytest
from aiohttp import web

from models import Endpoint
from report import _extract_json, collect_stats, compute_leaders, generate_report, judge_quality, render_report_html


@pytest.fixture
def sse_server():
    """Local streaming + JSON server on a dedicated thread/event loop.

    The server runs outside the test's thread so benchmark runs (which use
    asyncio.run internally) work from synchronous tests.
    """

    async def sse_handler(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        for token in ["alpha ", "beta ", "gamma ", "delta "]:
            await resp.write(
                f'data: {{"choices":[{{"delta":{{"content":"{token}"}}}}]}}\n\n'.encode()
            )
        await resp.write(
            b'data: {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":4}}\n\n'
        )
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    async def json_handler(request: web.Request) -> web.Response:
        # Non-streaming responses (used by chat_once / judge probes)
        body = await request.json()
        prompt = body.get("messages", [{}])[0].get("content", "")
        if "rate it" in prompt.lower() or "ratings" in prompt.lower():
            content = json.dumps(
                {
                    "ratings": {
                        "fast-server": {"score": 9, "rationale": "Charming and accurate."},
                        "slow-server": {"score": 6, "rationale": "Fine but generic."},
                    }
                }
            )
        else:
            content = "Once upon a time, a database server hummed along steadily for ten years."
        return web.json_response(
            {"choices": [{"message": {"role": "assistant", "content": content}}]}
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", sse_handler)
    app.router.add_post("/json", json_handler)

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

    # Best-effort cleanup: never let teardown hang the suite.
    async def best_effort_cleanup():
        with contextlib.suppress(Exception):
            await asyncio.wait_for(state["runner"].cleanup(), timeout=2)

    with contextlib.suppress(Exception):
        asyncio.run_coroutine_threadsafe(best_effort_cleanup(), loop).result(timeout=3)
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


class TestExtractJson:
    def test_plain(self):
        assert _extract_json('{"a": 1}') == {"a": 1}

    def test_fenced(self):
        assert _extract_json('```json\n{"a": 1}\n```') == {"a": 1}

    def test_prose_around(self):
        assert _extract_json('Sure! {"a": 1} Hope that helps.') == {"a": 1}

    def test_invalid(self):
        assert _extract_json("no json here") is None


class TestReportPipeline:
    """End-to-end: runs -> stats -> leaders -> HTML -> stored report."""

    def test_full_pipeline(self, client, sse_server, test_app):
        with test_app.app_context():
            from database import db

            db.session.add(
                Endpoint(
                    name="fast-server",
                    url=f"http://127.0.0.1:{sse_server}/v1/chat/completions",
                    model_name="test-model",
                    is_active=True,
                )
            )
            db.session.commit()

        # Two real runs against the fake server, different workloads
        for workload in ("chat-quick", "code-function"):
            res = client.post(
                "/api/run-benchmark",
                json={
                    "endpoint_name": "fast-server",
                    "workload": workload,
                    "num_requests": 2,
                    "concurrency": 1,
                },
            )
            assert res.status_code == 200
            assert res.get_json()["summaries"][0]["successful_requests"] == 2

        with test_app.app_context():
            stats = collect_stats(window_days=7)
            assert stats["total_runs"] == 2
            assert "fast-server" in stats["endpoints"]
            assert set(stats["endpoints"]["fast-server"]["workloads"]) == {"chat-quick", "code-function"}

            leaders = compute_leaders(stats)
            assert leaders["fastest_decode"]["endpoint"] == "fast-server"
            assert leaders["best_for_code"] is not None
            assert leaders["most_reliable"]["success_rate"] == 1.0

            report = generate_report(window_days=7, title="Test report")
            assert report.id is not None
            assert report.html and "fast-server" in report.html
            assert "Test report" in report.html
            assert report.summary["total_runs"] == 2

    def test_judge_rankings(self, test_app, monkeypatch):
        import report as report_module

        def fake_chat_once(url, model, prompt, timeout=120.0):
            if "rate it" in prompt.lower() or "ratings" in prompt.lower():
                return json.dumps(
                    {
                        "ratings": {
                            "ep-a": {"score": 9, "rationale": "great"},
                            "ep-b": {"score": 5, "rationale": "meh"},
                        }
                    }
                )
            return "A poem about a steady database server."

        monkeypatch.setattr(report_module, "chat_once", fake_chat_once)

        with test_app.app_context():
            from database import db

            for name in ("ep-a", "ep-b"):
                db.session.add(
                    Endpoint(name=name, url="http://unused", model_name="m", is_active=True)
                )
            db.session.commit()

            # Minimal stats structure with both endpoints
            stats = {
                "endpoints": {
                    "ep-a": {"model": "m", "url": "u", "runs": 1, "failed_runs": 0, "workloads": {}},
                    "ep-b": {"model": "m", "url": "u", "runs": 1, "failed_runs": 0, "workloads": {}},
                }
            }
            judge_ep = Endpoint.query.filter_by(name="ep-a").first()
            result = judge_quality(stats, judge_ep)

        assert result is not None
        assert result["rankings"][0]["endpoint"] == "ep-a"
        assert result["rankings"][0]["score"] == 9
        assert len(result["samples"]) == 2

    def test_judge_needs_two_samples(self, test_app):
        with test_app.app_context():
            result = judge_quality({"endpoints": {"only-one": {}}}, None)
            assert result is None  # no judge endpoint -> skipped

    def test_html_renders_without_data(self):
        stats = {
            "window_days": 7,
            "period_start": "2026-01-01T00:00:00",
            "period_end": "2026-01-08T00:00:00",
            "generated_at": "2026-01-08T00:00:00",
            "total_runs": 0,
            "endpoints": {},
        }
        html = render_report_html("Empty", stats, compute_leaders(stats), None)
        assert "Empty" in html
        assert "no data" in html


class TestReportsAPI:
    def test_list_empty(self, client):
        res = client.get("/api/reports")
        assert res.status_code == 200
        assert res.get_json()["reports"] == []

    def test_generate_and_view(self, client):
        res = client.post("/api/reports/generate", json={"window_days": 7, "title": "API report"})
        assert res.status_code == 201
        report = res.get_json()["report"]
        assert report["title"] == "API report"

        listed = client.get("/api/reports").get_json()["reports"]
        assert any(r["id"] == report["id"] for r in listed)

        page = client.get(f"/reports/{report['id']}")
        assert page.status_code == 200
        assert b"API report" in page.data

    def test_reports_page(self, client):
        res = client.get("/reports")
        assert res.status_code == 200
        assert b"Reports" in res.data

    def test_generate_with_unknown_judge(self, client):
        res = client.post(
            "/api/reports/generate", json={"window_days": 7, "judge_endpoint": "ghost"}
        )
        assert res.status_code == 201
        body = res.get_json()["report"]
        # Judge failure is reported inside the report, not a 500
        assert body["summary"]["judge"]["error"] is not None
