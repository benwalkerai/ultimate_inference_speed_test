"""Tests for the pricing layer: parsers, refresh, lookup, cost estimates, API.

No network access — ``pricing._fetch_json`` is monkeypatched with fixture
payloads in the shapes of the real OpenRouter and LiteLLM price lists.
"""

import pytest

import pricing
from models import ModelPricing

OPENROUTER_FIXTURE = {
    "data": [
        {
            "id": "openai/gpt-4o",
            "name": "OpenAI: GPT-4o",
            "pricing": {"prompt": "0.0000025", "completion": "0.00001"},
        },
        {
            "id": "anthropic/claude-sonnet-4",
            "name": "Anthropic: Claude Sonnet 4",
            "pricing": {"prompt": "0.000003", "completion": "0.000015"},
        },
        {
            "id": "some/free-model",
            "name": "Free",
            "pricing": {"prompt": None, "completion": None},
        },
        {"id": "broken/model", "name": "Broken", "pricing": {"prompt": "abc"}},
    ]
}

LITELLM_FIXTURE = {
    "openai/gpt-4o": {
        "mode": "chat",
        "input_cost_per_token": 2.5e-6,
        "output_cost_per_token": 1e-5,
    },
    "bedrock/anthropic.claude-3": {
        "mode": "chat",
        "input_cost_per_token": 3e-6,
        "output_cost_per_token": 1.5e-5,
    },
    "openai/text-embedding-3-small": {
        "mode": "embedding",
        "input_cost_per_token": 2e-8,
        "output_cost_per_token": 0.0,
    },
    "some/no-costs": {"mode": "chat"},
}


class TestParsers:
    def test_openrouter_parses_priced_models(self):
        rows = pricing._parse_openrouter(OPENROUTER_FIXTURE)
        assert len(rows) == 2  # None-priced and broken entries skipped
        by_id = {r["model_id"]: r for r in rows}
        assert by_id["openai/gpt-4o"]["input_per_mtok"] == pytest.approx(2.5)
        assert by_id["openai/gpt-4o"]["output_per_mtok"] == pytest.approx(10.0)
        assert by_id["openai/gpt-4o"]["source"] == "openrouter"

    def test_litellm_parses_chat_models_with_costs(self):
        rows = pricing._parse_litellm(LITELLM_FIXTURE)
        ids = {r["model_id"] for r in rows}
        assert ids == {"openai/gpt-4o", "bedrock/anthropic.claude-3"}
        row = next(r for r in rows if r["model_id"] == "bedrock/anthropic.claude-3")
        assert row["input_per_mtok"] == pytest.approx(3.0)
        assert row["output_per_mtok"] == pytest.approx(15.0)
        assert row["source"] == "litellm"


class TestRefresh:
    def test_auto_uses_openrouter_first(self, test_app, monkeypatch):
        calls = []

        def fake_fetch(url, timeout=30):
            calls.append(url)
            return OPENROUTER_FIXTURE

        monkeypatch.setattr(pricing, "_fetch_json", fake_fetch)
        with test_app.app_context():
            stats = pricing.refresh_pricing()
        assert stats["stored"] == 2
        assert stats["source"] == "openrouter"
        assert stats["errors"] == []
        assert len(calls) == 1  # fallback source not needed

        with test_app.app_context():
            row = ModelPricing.query.filter_by(model_id="openai/gpt-4o").first()
            assert row is not None
            assert row.alias == "gpt-4o"
            assert row.input_per_mtok == pytest.approx(2.5)

    def test_falls_back_to_litellm(self, test_app, monkeypatch):
        def fake_fetch(url, timeout=30):
            if "openrouter" in url:
                raise OSError("network down")
            return LITELLM_FIXTURE

        monkeypatch.setattr(pricing, "_fetch_json", fake_fetch)
        with test_app.app_context():
            stats = pricing.refresh_pricing()
        assert stats["source"] == "litellm"
        assert stats["stored"] == 2
        assert len(stats["errors"]) == 1

    def test_all_sources_fail_raises(self, test_app, monkeypatch):
        def fake_fetch(url, timeout=30):
            raise OSError("network down")

        monkeypatch.setattr(pricing, "_fetch_json", fake_fetch)
        with test_app.app_context():
            with pytest.raises(pricing.PricingError):
                pricing.refresh_pricing()
            assert ModelPricing.query.count() == 0  # table untouched

    def test_refresh_replaces_table(self, test_app, monkeypatch):
        payloads = [OPENROUTER_FIXTURE, OPENROUTER_FIXTURE]
        call = {"n": 0}

        def fake_fetch(url, timeout=30):
            call["n"] += 1
            return payloads[min(call["n"] - 1, len(payloads) - 1)]

        monkeypatch.setattr(pricing, "_fetch_json", fake_fetch)
        with test_app.app_context():
            pricing.refresh_pricing()
            first_ids = {r.model_id for r in ModelPricing.query.all()}
            pricing.refresh_pricing()
            second_ids = {r.model_id for r in ModelPricing.query.all()}
        assert first_ids == second_ids
        assert ModelPricing.query.count() == 2  # no duplicates after refresh


class TestLookup:
    @pytest.fixture
    def priced(self, test_app, monkeypatch):
        monkeypatch.setattr(pricing, "_fetch_json", lambda url, timeout=30: OPENROUTER_FIXTURE)
        with test_app.app_context():
            pricing.refresh_pricing()
        return test_app

    def test_exact_id(self, priced):
        with priced.app_context():
            p = pricing.lookup_price("openai/gpt-4o")
            assert p["model_id"] == "openai/gpt-4o"
            assert p["output_per_mtok"] == pytest.approx(10.0)

    def test_case_insensitive(self, priced):
        with priced.app_context():
            assert pricing.lookup_price("OpenAI/GPT-4o") is not None

    def test_alias_match(self, priced):
        with priced.app_context():
            p = pricing.lookup_price("gpt-4o")
            assert p is not None
            assert p["model_id"] == "openai/gpt-4o"

    def test_suffix_match(self, priced):
        with priced.app_context():
            p = pricing.lookup_price("openrouter/openai/gpt-4o")
            assert p is not None
            assert p["model_id"] == "openai/gpt-4o"

    def test_unknown_model(self, priced):
        with priced.app_context():
            assert pricing.lookup_price("totally-unknown-model") is None
            assert pricing.lookup_price("") is None
            assert pricing.lookup_price(None) is None


class TestEstimateCost:
    @pytest.fixture
    def priced(self, test_app, monkeypatch):
        monkeypatch.setattr(pricing, "_fetch_json", lambda url, timeout=30: OPENROUTER_FIXTURE)
        with test_app.app_context():
            pricing.refresh_pricing()
        return test_app

    def test_cost_math(self, priced):
        with priced.app_context():
            cost = pricing.estimate_cost("openai/gpt-4o", 1_000_000, 500_000)
        assert cost is not None
        # 1M input @ $2.5/M + 0.5M output @ $10/M
        assert cost["input_cost_usd"] == pytest.approx(2.5)
        assert cost["output_cost_usd"] == pytest.approx(5.0)
        assert cost["estimated_cost_usd"] == pytest.approx(7.5)
        assert cost["matched_model"] == "openai/gpt-4o"
        assert cost["pricing_source"] == "openrouter"

    def test_unpriced_model_returns_none(self, priced):
        with priced.app_context():
            assert pricing.estimate_cost("unknown/model", 1000, 1000) is None


class TestSummaryCost:
    def test_summary_includes_cost_block(self, test_app, monkeypatch):
        from benchmark import BenchmarkResult

        monkeypatch.setattr(pricing, "_fetch_json", lambda url, timeout=30: OPENROUTER_FIXTURE)
        with test_app.app_context():
            pricing.refresh_pricing()

            r = BenchmarkResult(
                endpoint_name="e", endpoint_url="u", model_name="openai/gpt-4o",
                prompt="p", num_requests=1, concurrency=1,
            )
            r.success.append(True)
            r.ttft_ms.append(10.0)
            r.latency_ms.append(110.0)
            r.itl_ms.append(20.0)
            r.itl_per_request.append([20.0])
            r.input_tokens.append(1000)
            r.output_tokens.append(200)
            r.tokens_generated.append(200)
            r.outcomes.append("success")
            r.wall_time_s = 1.0

            summary = r.summary()
        assert summary["cost"] is not None
        assert summary["cost"]["matched_model"] == "openai/gpt-4o"
        # 1000 in @ 2.5/M + 200 out @ 10/M = 0.0025 + 0.002
        assert summary["cost"]["estimated_cost_usd"] == pytest.approx(0.0045)

    def test_summary_cost_none_when_unpriced(self, test_app):
        from benchmark import BenchmarkResult

        with test_app.app_context():
            r = BenchmarkResult(
                endpoint_name="e", endpoint_url="u", model_name="no-such-model",
                prompt="p", num_requests=1, concurrency=1,
            )
            r.success.append(True)
            r.ttft_ms.append(10.0)
            r.latency_ms.append(110.0)
            r.input_tokens.append(10)
            r.output_tokens.append(5)
            r.tokens_generated.append(5)
            r.outcomes.append("success")
            r.wall_time_s = 1.0
            assert r.summary()["cost"] is None


class TestPricingAPI:
    def test_status_empty_table(self, client):
        res = client.get("/api/pricing")
        assert res.status_code == 200
        data = res.get_json()
        assert data["models"] == 0
        assert data["stale"] is True

    def test_refresh_endpoint(self, client, monkeypatch):
        monkeypatch.setattr(pricing, "_fetch_json", lambda url, timeout=30: OPENROUTER_FIXTURE)
        res = client.post("/api/pricing/refresh", json={})
        assert res.status_code == 200
        data = res.get_json()
        assert data["stored"] == 2
        assert data["source"] == "openrouter"

        status = client.get("/api/pricing").get_json()
        assert status["models"] == 2
        assert status["stale"] is False

    def test_refresh_failure_returns_502(self, client, monkeypatch):
        def fake_fetch(url, timeout=30):
            raise OSError("network down")

        monkeypatch.setattr(pricing, "_fetch_json", fake_fetch)
        res = client.post("/api/pricing/refresh", json={})
        assert res.status_code == 502
        assert "error" in res.get_json()

    def test_lookup_endpoint(self, client, monkeypatch):
        monkeypatch.setattr(pricing, "_fetch_json", lambda url, timeout=30: OPENROUTER_FIXTURE)
        client.post("/api/pricing/refresh", json={})

        res = client.get("/api/pricing/lookup?model=gpt-4o")
        assert res.status_code == 200
        assert res.get_json()["model_id"] == "openai/gpt-4o"

        res = client.get("/api/pricing/lookup?model=unknown")
        assert res.status_code == 404
