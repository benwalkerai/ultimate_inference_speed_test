"""Tests for optional API-key authentication (INFERENCE_BENCHMARK_API_KEY)."""

import pytest

KEY = "***"


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setenv("INFERENCE_BENCHMARK_API_KEY", KEY)


class TestApiAuth:
    def test_open_when_unset(self, client):
        res = client.get("/api/endpoints")
        assert res.status_code == 200

    def test_api_requires_key(self, client, with_key):
        res = client.get("/api/endpoints")
        assert res.status_code == 401
        assert "error" in res.get_json()

    def test_x_api_key_header_works(self, client, with_key):
        res = client.get("/api/endpoints", headers={"X-API-Key": KEY})
        assert res.status_code == 200

    def test_bearer_header_works(self, client, with_key):
        res = client.get("/api/endpoints", headers={"Authorization": f"Bearer {KEY}"})
        assert res.status_code == 200

    def test_wrong_key_rejected(self, client, with_key):
        res = client.get("/api/endpoints", headers={"X-API-Key": "wrong"})
        assert res.status_code == 401

    def test_health_exempt(self, client, with_key):
        assert client.get("/health").status_code == 200

    def test_write_routes_gated(self, client, with_key):
        res = client.post(
            "/api/endpoints",
            json={"name": "gated", "url": "http://x/v1/chat/completions", "model_name": "m"},
        )
        assert res.status_code == 401


class TestPageAuth:
    def test_pages_redirect_to_login(self, client, with_key):
        res = client.get("/", follow_redirects=False)
        assert res.status_code == 302
        assert "/login" in res.headers["Location"]

    def test_login_form_renders(self, client, with_key):
        res = client.get("/login")
        assert res.status_code == 200
        assert b"api_key" in res.data

    def test_login_wrong_key(self, client, with_key):
        res = client.post("/login", data={"api_key": "probe-wrong-value"})
        assert res.status_code == 401

    def test_login_sets_session(self, client, with_key):
        res = client.post("/login", data={"api_key": KEY}, follow_redirects=False)
        assert res.status_code == 302
        assert res.headers["Location"] == "/"
        # Session cookie now grants page access.
        assert client.get("/").status_code == 200
        assert client.get("/results").status_code == 200

    def test_open_redirect_blocked(self, client, with_key):
        res = client.post(
            "/login?next=https://evil.example", data={"api_key": KEY}, follow_redirects=False
        )
        assert res.status_code == 302
        assert res.headers["Location"] == "/"

    def test_login_open_when_key_unset(self, client):
        res = client.get("/login", follow_redirects=False)
        assert res.status_code == 302  # redirects to index
