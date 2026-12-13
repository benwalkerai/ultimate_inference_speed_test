"""Tests for the SLO/goodput, outcome classification, warmup, and sweep layer."""

import asyncio
import json
import socket
import threading

import pytest
from aiohttp import web

from benchmark import BenchmarkEngine, BenchmarkResult, classify_outcome, detect_saturation


class TestClassifyOutcome:
    def test_success(self):
        assert classify_outcome(None, "stop") == "success"

    def test_truncated(self):
        assert classify_outcome(None, "length") == "truncated"

    def test_timeout(self):
        assert classify_outcome("Request timed out", None) == "timeout"

    def test_http_error(self):
        assert classify_outcome("HTTP 503: service unavailable", None) == "http_error"

    def test_client_error(self):
        assert classify_outcome("Client error: conn reset", None) == "client_error"

    def test_empty_stream(self):
        assert classify_outcome("No content received in stream", None) == "empty_stream"

    def test_unexpected(self):
        assert classify_outcome("Unexpected error: boom", None) == "unexpected_error"


def _make_result(successes, ttfts, itls, wall=1.0, slo=None):
    """Build a BenchmarkResult with aligned per-request data."""
    r = BenchmarkResult(
        endpoint_name="t", endpoint_url="u", model_name="m", prompt="p",
        num_requests=len(successes), concurrency=1, slo=slo,
    )
    for ok, t, itl in zip(successes, ttfts, itls, strict=True):
        r.success.append(ok)
        r.ttft_ms.append(t)
        r.latency_ms.append((t or 0) + 100)
        r.itl_per_request.append(itl)
        r.itl_ms.extend(itl)
        r.output_tokens.append(10)
        r.input_tokens.append(5)
        r.tokens_generated.append(10)
        r.outcomes.append("success" if ok else "timeout")
        r.per_request_errors.append(None if ok else "Request timed out")
    r.wall_time_s = wall
    return r


class TestGoodput:
    def test_no_slo_no_block(self):
        r = _make_result([True, True], [10.0, 20.0], [[1.0], [2.0]])
        assert r.summary()["slo"] is None

    def test_all_meet_slo(self):
        r = _make_result(
            [True, True], [10.0, 20.0], [[1.0], [2.0]], wall=2.0,
            slo={"ttft_ms": 50, "itl_ms": 10},
        )
        slo = r.summary()["slo"]
        assert slo["slo_meeting_requests"] == 2
        assert slo["slo_attainment"] == 1.0
        assert slo["goodput"] == pytest.approx(1.0)  # 2 req / 2 s
        assert r.summary()["good_request_fraction"] == 1.0

    def test_ttft_violation_excluded(self):
        r = _make_result(
            [True, True], [10.0, 500.0], [[1.0], [2.0]], wall=1.0,
            slo={"ttft_ms": 50},
        )
        slo = r.summary()["slo"]
        assert slo["slo_meeting_requests"] == 1
        assert slo["goodput"] == pytest.approx(1.0)

    def test_itl_violation_excluded(self):
        # Per-request ITL p95 above the SLO excludes the request.
        r = _make_result(
            [True, True], [10.0, 10.0], [[1.0], [50.0] * 10], wall=1.0,
            slo={"itl_ms": 10},
        )
        slo = r.summary()["slo"]
        assert slo["slo_meeting_requests"] == 1

    def test_failed_requests_never_meet_slo(self):
        r = _make_result(
            [True, False], [10.0, None], [[1.0], []], wall=1.0,
            slo={"ttft_ms": 50},
        )
        slo = r.summary()["slo"]
        assert slo["slo_meeting_requests"] == 1
        assert r.summary()["good_request_fraction"] == 0.5

    def test_truncated_counts_as_good_request(self):
        r = _make_result([True], [10.0], [[1.0]], wall=1.0)
        r.outcomes[0] = "truncated"
        assert r.summary()["good_request_fraction"] == 1.0


class TestDetectSaturation:
    def test_finds_saturation(self):
        levels = [
            {"concurrency": 1, "aggregate_output_tps": 10},
            {"concurrency": 2, "aggregate_output_tps": 19},  # +90%: scales
            {"concurrency": 4, "aggregate_output_tps": 22},   # +16%: scales
            {"concurrency": 8, "aggregate_output_tps": 22.5}, # +2%: saturated
        ]
        result = detect_saturation(levels, gain_threshold=0.05)
        assert result["saturation_concurrency"] == 4
        assert result["still_scaling"] is False

    def test_still_scaling(self):
        levels = [
            {"concurrency": 1, "aggregate_output_tps": 10},
            {"concurrency": 2, "aggregate_output_tps": 30},
            {"concurrency": 4, "aggregate_output_tps": 90},
        ]
        result = detect_saturation(levels)
        assert result["still_scaling"] is True
        assert result["saturation_concurrency"] == 4

    def test_too_few_levels(self):
        assert detect_saturation([{"concurrency": 1, "aggregate_output_tps": 10}])["levels_analyzed"] == 1
        assert detect_saturation([])["saturation_concurrency"] is None


@pytest.fixture
def counting_server():
    """Fake streaming server that counts every request it receives."""

    async def chat(request: web.Request) -> web.StreamResponse:
        request.app["hits"] = request.app.get("hits", 0) + 1
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        for token in ["alpha", "beta", "gamma"]:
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
            state["app"] = app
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


class TestWarmup:
    def test_warmup_excluded_from_metrics(self, counting_server):
        engine = BenchmarkEngine()
        url = f"http://127.0.0.1:{counting_server['port']}/v1/chat/completions"
        result = engine.run_sync(
            endpoint_name="w", endpoint_url=url, model_name="m", prompt="hi",
            num_requests=3, concurrency=1, warmup=2,
        )
        assert len(result.ttft_ms) == 3          # profiling requests only
        assert result.warmup_requests == 2
        assert counting_server["app"]["hits"] == 5  # 2 warmup + 3 profiled
        assert result.summary()["warmup_requests"] == 2

    def test_warmup_zero(self, counting_server):
        engine = BenchmarkEngine()
        url = f"http://127.0.0.1:{counting_server['port']}/v1/chat/completions"
        engine.run_sync(
            endpoint_name="w", endpoint_url=url, model_name="m", prompt="hi",
            num_requests=2, concurrency=1, warmup=0,
        )
        assert counting_server["app"]["hits"] == 2


class TestSweepAPI:
    def test_sweep_persists_levels(self, client, counting_server, test_app):
        with test_app.app_context():
            from database import db
            from models import Endpoint

            db.session.add(
                Endpoint(
                    name="sweep-ep",
                    url=f"http://127.0.0.1:{counting_server['port']}/v1/chat/completions",
                    model_name="m",
                    is_active=True,
                )
            )
            db.session.commit()

        res = client.post(
            "/api/run-sweep",
            json={
                "endpoint_name": "sweep-ep",
                "workload": "chat-quick",
                "levels": [1, 2],
                "num_requests": 2,
                "warmup": 1,
                "slo_ttft_ms": 5000,
            },
        )
        assert res.status_code == 200
        data = res.get_json()
        assert [lvl["concurrency"] for lvl in data["levels"]] == [1, 2]
        assert "saturation" in data
        assert data["levels"][0]["summary"]["slo"]["slo_meeting_requests"] == 2

        # Each level stored as its own run with per-request rows.
        runs = client.get("/api/runs?endpoint_name=sweep-ep&limit=10").get_json()["runs"]
        assert len(runs) == 2
        detail = client.get(f"/api/runs/{runs[0]['id']}").get_json()
        assert len(detail["results"]) == 2
        assert all(r["outcome"] == "success" for r in detail["results"])

    def test_sweep_validates_levels(self, client):
        res = client.post("/api/run-sweep", json={"endpoint_name": "x", "levels": []})
        assert res.status_code == 400
        res = client.post("/api/run-sweep", json={"endpoint_name": "x", "levels": ["a"]})
        assert res.status_code == 400

    def test_sweep_unknown_endpoint(self, client):
        res = client.post("/api/run-sweep", json={"endpoint_name": "ghost", "levels": [1]})
        assert res.status_code == 404


class TestContextWorkloads:
    def test_new_workloads_seeded(self, client):
        res = client.get("/api/workloads")
        names = {w["name"]: w for w in res.get_json()["workloads"]}
        assert "long-context" in names
        assert "shared-prefix" in names
        # Input-heavy profile: ~10k tokens of input
        assert len(names["long-context"]["prompt"]) > 20000
        assert names["long-context"]["category"] == "context"
        assert names["shared-prefix"]["category"] == "context"

    def test_goodput_flows_into_run_summary(self, client, counting_server, test_app):
        with test_app.app_context():
            from database import db
            from models import Endpoint

            db.session.add(
                Endpoint(
                    name="slo-ep",
                    url=f"http://127.0.0.1:{counting_server['port']}/v1/chat/completions",
                    model_name="m",
                    is_active=True,
                )
            )
            db.session.commit()

        res = client.post(
            "/api/run-benchmark",
            json={
                "endpoint_name": "slo-ep",
                "workload": "chat-quick",
                "num_requests": 2,
                "concurrency": 1,
                "warmup": 0,
                "slo": {"ttft_ms": 5000, "itl_ms": 100},
            },
        )
        assert res.status_code == 200
        s = res.get_json()["summaries"][0]
        assert s["slo"]["slo_meeting_requests"] == 2
        assert s["good_request_fraction"] == 1.0
        assert s["outcomes"] == {"success": 2}
