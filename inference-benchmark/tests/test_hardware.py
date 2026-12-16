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
        assert srv["app"]["last_request"]["max_tokens"] == 512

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
    def test_enrich_endpoint_creates_profile(self, client, llm_server, test_app):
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

    def test_enrich_invalid_llm_output_502(self, client, llm_server, test_app):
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
