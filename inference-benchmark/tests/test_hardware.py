"""Tests for hardware profiles: seeding, LLM enrichment (validated), API."""

import asyncio
import json
import socket
import threading

import pytest
from aiohttp import web

import hardware
from hardware import HardwareEnrichError, enrich_from_llm


class TestSeeding:
    def test_builtin_profiles_seeded(self, client):
        res = client.get("/api/hardware")
        assert res.status_code == 200
        rows = res.get_json()["hardware"]
        names = {r["name"] for r in rows}
        assert "NVIDIA H100 SXM 80GB" in names
        assert "AMD Instinct MI300X 192GB" in names
        h100 = next(r for r in rows if r["name"] == "NVIDIA H100 SXM 80GB")
        assert h100["vram_gb"] == 80
        assert h100["memory_bandwidth_gbps"] == 3350
        assert h100["verified"] is False  # curated approximations
        assert h100["source"].startswith("curated")

    def test_seed_idempotent(self, test_app):
        from database import seed_hardware

        with test_app.app_context():
            before = len(hardware.BUILTIN_HARDWARE)
            seed_hardware()
            from models import HardwareProfile

            assert HardwareProfile.query.count() == before


class FakeLLMServer:
    """OpenAI-compatible (and Anthropic) fake for enrichment tests."""

    def __init__(self, reply_text: str, provider: str = "openai"):
        self.reply_text = reply_text
        self.provider = provider

    async def handler(self, request: web.Request) -> web.Response:
        body = await request.json()
        request.app["last_request"] = body
        if self.provider == "anthropic":
            return web.json_response(
                {
                    "content": [{"type": "text", "text": self.reply_text}],
                    "stop_reason": "end_turn",
                }
            )
        return web.json_response(
            {"choices": [{"message": {"role": "assistant", "content": self.reply_text}}]}
        )


@pytest.fixture
def llm_server():
    """Factory fixture: llm_server(reply_text, provider) -> state dict."""
    created: list[dict] = []

    def _make(reply_text: str, provider: str = "openai"):
        handler = FakeLLMServer(reply_text, provider)

        async def route(request: web.Request) -> web.Response:
            return await handler.handler(request)

        app = web.Application()
        app.router.add_post("/v1/chat/completions", route)
        app.router.add_post("/v1/messages", route)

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
                state.update(runner=runner, port=port, app=app)
                ready.set()

            loop.run_until_complete(setup())
            loop.run_forever()

        thread = threading.Thread(target=run_loop, daemon=True)
        thread.start()
        assert ready.wait(timeout=10)
        state["handler"] = handler

        def stop():
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=5)
            loop.close()

        state["stop"] = stop
        created.append(state)
        return state

    yield _make

    for state in created:
        state["stop"]()

    return None


VALID_PROFILE_JSON = json.dumps(
    {
        "name": "NVIDIA H200 141GB",
        "vram_gb": 141,
        "memory_bandwidth_gbps": 4800,
        "tdp_w": 700,
        "price_usd": 35000,
        "notes": "Hopper refresh.",
    }
)


class TestEnrichFromLLM:
    def test_valid_json_openai(self, llm_server):
        srv = llm_server(VALID_PROFILE_JSON)
        url = f"http://127.0.0.1:{srv['port']}/v1/chat/completions"
        data = enrich_from_llm("NVIDIA H200 141GB", url, "judge-model")
        assert data["vram_gb"] == 141
        assert data["price_usd"] == 35000

    def test_valid_json_anthropic(self, llm_server):
        srv = llm_server(VALID_PROFILE_JSON, provider="anthropic")
        url = f"http://127.0.0.1:{srv['port']}"  # base; engine appends /v1/messages
        data = enrich_from_llm("NVIDIA H200 141GB", url, "claude-judge", provider="anthropic")
        assert data["vram_gb"] == 141
        # anthropic path appends /v1/messages and sends the version header
        assert srv["app"]["last_request"]["max_tokens"] == 700

    def test_markdown_fences_stripped(self, llm_server):
        srv = llm_server(f"```json\n{VALID_PROFILE_JSON}\n```")
        url = f"http://127.0.0.1:{srv['port']}/v1/chat/completions"
        data = enrich_from_llm("X", url, "m")
        assert data["name"] == "NVIDIA H200 141GB"

    def test_non_json_rejected(self, llm_server):
        srv = llm_server("Sorry, I cannot help with that.")
        url = f"http://127.0.0.1:{srv['port']}/v1/chat/completions"
        with pytest.raises(HardwareEnrichError, match="non-JSON"):
            enrich_from_llm("X", url, "m")

    def test_schema_violation_rejected(self, llm_server):
        srv = llm_server(json.dumps({"name": "X", "vram_gb": "lots"}))
        url = f"http://127.0.0.1:{srv['port']}/v1/chat/completions"
        with pytest.raises(HardwareEnrichError, match="schema validation"):
            enrich_from_llm("X", url, "m")

    def test_missing_name_rejected(self, llm_server):
        srv = llm_server(json.dumps({"vram_gb": 80}))
        url = f"http://127.0.0.1:{srv['port']}/v1/chat/completions"
        with pytest.raises(HardwareEnrichError):
            enrich_from_llm("X", url, "m")

    def test_transport_failure(self):
        with pytest.raises(HardwareEnrichError, match="LLM call failed"):
            enrich_from_llm("X", "http://127.0.0.1:1/v1/chat/completions", "m")


class TestHardwareAPI:
    def test_enrich_endpoint_creates_profile(self, client, llm_server, test_app, monkeypatch):
        monkeypatch.setattr(hardware, "web_search_hardware", lambda q, **kw: [])
        srv = llm_server(VALID_PROFILE_JSON)
        with test_app.app_context():
            from database import db
            from models import Endpoint

            db.session.add(
                Endpoint(
                    name="judge-ep",
                    url=f"http://127.0.0.1:{srv['port']}/v1/chat/completions",
                    model_name="judge",
                    is_active=True,
                )
            )
            db.session.commit()

        res = client.post(
            "/api/hardware/enrich",
            json={"name": "NVIDIA H200 141GB", "llm_endpoint_name": "judge-ep"},
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["verified"] is True
        assert data["source"] == "llm:judge-ep"
        assert data["price_usd"] == 35000

        # And it shows up in the list.
        listed = client.get("/api/hardware").get_json()["hardware"]
        assert any(h["name"] == "NVIDIA H200 141GB" for h in listed)

    def test_enrich_unknown_llm_endpoint(self, client):
        res = client.post(
            "/api/hardware/enrich",
            json={"name": "X", "llm_endpoint_name": "ghost"},
        )
        assert res.status_code == 404

    def test_enrich_invalid_llm_output_502(self, client, llm_server, test_app, monkeypatch):
        monkeypatch.setattr(hardware, "web_search_hardware", lambda q, **kw: [])
        srv = llm_server("not json at all")
        with test_app.app_context():
            from database import db
            from models import Endpoint

            db.session.add(
                Endpoint(
                    name="bad-judge",
                    url=f"http://127.0.0.1:{srv['port']}/v1/chat/completions",
                    model_name="judge",
                    is_active=True,
                )
            )
            db.session.commit()

        res = client.post(
            "/api/hardware/enrich",
            json={"name": "X", "llm_endpoint_name": "bad-judge"},
        )
        assert res.status_code == 502

    def test_endpoint_hardware_link(self, client, test_app):
        # Link an endpoint to a seeded hardware profile.
        listed = client.get("/api/hardware").get_json()["hardware"]
        h100 = next(h for h in listed if h["name"] == "NVIDIA H100 SXM 80GB")
        res = client.post(
            "/api/endpoints",
            json={
                "name": "h100-ep",
                "url": "http://x/v1/chat/completions",
                "model_name": "m",
                "hardware_profile_id": h100["id"],
            },
        )
        assert res.status_code == 201
        assert res.get_json()["hardware_profile"]["name"] == "NVIDIA H100 SXM 80GB"

    def test_invalid_hardware_profile_id(self, client):
        res = client.post(
            "/api/endpoints",
            json={
                "name": "bad-hw",
                "url": "http://x/v1/chat/completions",
                "model_name": "m",
                "hardware_profile_id": 99999,
            },
        )
        assert res.status_code == 400


class TestSmartLookup:
    def test_seed_includes_dgx_spark(self, client):
        rows = client.get("/api/hardware").get_json()["hardware"]
        spark = next(r for r in rows if r["name"] == "NVIDIA DGX Spark")
        assert spark["device_type"] == "system"
        assert spark["cpu_cores"] == 20
        assert spark["ram_gb"] == 128
        assert spark["memory_bandwidth_gbps"] == 273
        assert spark["tdp_w"] == 140
        assert spark["verified"] is True
        assert spark["source"] == "curated-nvidia-specs-2026-12"

    def test_web_search_parses_wikipedia(self, monkeypatch):
        payload = json.dumps(
            {
                "query": {
                    "pages": {
                        "1": {
                            "index": 1,
                            "title": "DGX Spark",
                            "extract": "The DGX Spark is a personal AI supercomputer.",
                        }
                    }
                }
            }
        ).encode()

        class FakeResp:
            def read(self):
                return payload

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        monkeypatch.setattr(hardware.urllib.request, "urlopen", lambda req, timeout=None: FakeResp())
        results = hardware.web_search_hardware("DGX Spark")
        assert results == [{"title": "DGX Spark", "extract": "The DGX Spark is a personal AI supercomputer."}]

    def test_web_search_failure_returns_empty(self, monkeypatch):
        def boom(req, timeout=None):
            raise OSError("network down")

        monkeypatch.setattr(hardware.urllib.request, "urlopen", boom)
        assert hardware.web_search_hardware("anything") == []

    def test_lookup_without_llm_returns_snippets_only(self, monkeypatch):
        monkeypatch.setattr(
            hardware,
            "web_search_hardware",
            lambda q, **kw: [{"title": "X", "extract": "snippet"}],
        )
        result = hardware.lookup_smart("X")
        assert result["snippets"]
        assert result["draft"] is None
        assert result["draft_error"] is None

    def test_lookup_with_llm_grounds_on_web(self, llm_server, monkeypatch):
        monkeypatch.setattr(
            hardware,
            "web_search_hardware",
            lambda q, **kw: [{"title": "X", "extract": "UNIQUE-SNIPPET-MARKER 273 GB/s"}],
        )
        srv = llm_server(VALID_PROFILE_JSON)
        result = hardware.lookup_smart(
            "X", f"http://127.0.0.1:{srv['port']}/v1/chat/completions", "judge"
        )
        assert result["draft"] is not None
        assert result["draft_source"] == "web+llm"
        # the web excerpt was included in the LLM prompt
        messages = srv["app"]["last_request"]["messages"]
        assert "UNIQUE-SNIPPET-MARKER" in messages[-1]["content"]

    def test_lookup_llm_error_keeps_snippets(self, llm_server, monkeypatch):
        monkeypatch.setattr(
            hardware, "web_search_hardware", lambda q, **kw: [{"title": "X", "extract": "s"}]
        )
        srv = llm_server("definitely not json")
        result = hardware.lookup_smart(
            "X", f"http://127.0.0.1:{srv['port']}/v1/chat/completions", "judge"
        )
        assert result["draft"] is None
        assert result["draft_error"]
        assert result["snippets"]


class TestManualApi:
    def test_create_laptop_profile(self, client):
        res = client.post(
            "/api/hardware",
            json={
                "name": "Ben's laptop",
                "device_type": "laptop",
                "cpu_model": "Intel Core i9-14900HX",
                "cpu_cores": 24,
                "ram_gb": 64,
                "ram_type": "DDR5-5600",
                "storage_gb": 2000,
                "storage_type": "NVMe SSD",
                "vram_gb": 16,
                "memory_bandwidth_gbps": 720,
                "tdp_w": 150,
                "notes": "daily driver",
            },
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["device_type"] == "laptop"
        assert data["cpu_cores"] == 24
        assert data["ram_gb"] == 64
        assert data["source"] == "manual"
        assert data["verified"] is True

    def test_partial_update_preserves_fields(self, client):
        client.post("/api/hardware", json={"name": "upd-test", "device_type": "gpu", "vram_gb": 24})
        res = client.post("/api/hardware", json={"name": "upd-test", "price_usd": 1234})
        assert res.status_code == 200
        data = res.get_json()
        assert data["price_usd"] == 1234
        assert data["vram_gb"] == 24  # not wiped by the partial update

    def test_requires_name(self, client):
        assert client.post("/api/hardware", json={"device_type": "gpu"}).status_code == 400

    def test_rejects_non_numeric(self, client):
        res = client.post("/api/hardware", json={"name": "bad-num", "ram_gb": "lots"})
        assert res.status_code == 400

    def test_rejects_unknown_fields(self, client):
        res = client.post("/api/hardware", json={"name": "bad-field", "evil": 1})
        assert res.status_code == 400
        assert "unknown fields" in res.get_json()["error"]

    def test_allows_source_tag(self, client):
        res = client.post(
            "/api/hardware",
            json={"name": "tagged", "device_type": "system", "source": "web+llm"},
        )
        assert res.status_code == 200
        assert res.get_json()["source"] == "web+llm"


class TestLookupApi:
    def test_requires_query(self, client):
        assert client.post("/api/hardware/lookup", json={}).status_code == 400

    def test_unknown_llm_endpoint(self, client, monkeypatch):
        monkeypatch.setattr(hardware, "web_search_hardware", lambda q, **kw: [])
        res = client.post(
            "/api/hardware/lookup", json={"query": "X", "llm_endpoint_name": "ghost"}
        )
        assert res.status_code == 404

    def test_web_only_lookup(self, client, monkeypatch):
        monkeypatch.setattr(
            hardware,
            "web_search_hardware",
            lambda q, **kw: [{"title": "DGX Spark", "extract": "personal AI supercomputer"}],
        )
        res = client.post("/api/hardware/lookup", json={"query": "NVIDIA DGX Spark"})
        assert res.status_code == 200
        data = res.get_json()
        assert data["snippets"][0]["title"] == "DGX Spark"
        assert data["draft"] is None

    def test_grounded_lookup_then_save(self, client, llm_server, test_app, monkeypatch):
        monkeypatch.setattr(
            hardware, "web_search_hardware", lambda q, **kw: [{"title": "X", "extract": "marker"}]
        )
        srv = llm_server(VALID_PROFILE_JSON)
        with test_app.app_context():
            from database import db
            from models import Endpoint

            db.session.add(
                Endpoint(
                    name="hw-judge",
                    url=f"http://127.0.0.1:{srv['port']}/v1/chat/completions",
                    model_name="judge",
                    is_active=True,
                )
            )
            db.session.commit()

        res = client.post(
            "/api/hardware/lookup",
            json={"query": "NVIDIA H200 141GB", "llm_endpoint_name": "hw-judge"},
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["draft"] is not None
        assert data["draft_source"] == "web+llm"

        # Not stored yet — save it through the manual route with the source tag.
        save_res = client.post(
            "/api/hardware",
            json={**data["draft"], "source": data["draft_source"]},
        )
        assert save_res.status_code == 200
        assert save_res.get_json()["source"] == "web+llm"
        assert save_res.get_json()["verified"] is True
