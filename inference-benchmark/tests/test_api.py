"""Integration tests for API endpoints using Flask test client."""

import pytest

from database import db as database
from models import Endpoint


@pytest.fixture
def client(test_app):
    """Create a test client for the Flask app."""
    test_app.config["TESTING"] = True
    test_app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"

    with test_app.app_context():
        database.create_all()
        yield test_app.test_client()
        database.drop_all()


@pytest.fixture
def setup_endpoint(test_app):
    """Create a test endpoint in the database."""
    with test_app.app_context():
        endpoint = Endpoint(
            name="test-endpoint",
            url="http://localhost:8000/v1/chat/completions",
            model_name="test-model",
            is_active=True,
        )
        database.session.add(endpoint)
        database.session.commit()
        return endpoint.id


class TestHealthEndpoint:
    """Tests for /health endpoint."""

    def test_health_check(self, client):
        """Test health check returns OK."""
        response = client.get("/health")
        assert response.status_code == 200
        data = response.get_json()
        assert data["status"] == "ok"


class TestListEndpoints:
    """Tests for /api/endpoints GET endpoint."""

    def test_list_endpoints_empty(self, client):
        """Test listing endpoints when none exist."""
        response = client.get("/api/endpoints")
        assert response.status_code == 200
        data = response.get_json()
        assert data["endpoints"] == []

    def test_list_endpoints_with_data(self, client, setup_endpoint):
        """Test listing endpoints with data."""
        response = client.get("/api/endpoints")
        assert response.status_code == 200
        data = response.get_json()
        assert len(data["endpoints"]) == 1
        assert data["endpoints"][0]["name"] == "test-endpoint"
        assert data["endpoints"][0]["is_active"]


class TestCreateEndpoint:
    """Tests for /api/endpoints POST endpoint."""

    def test_create_endpoint_success(self, client):
        """Test creating a new endpoint."""
        data = {
            "name": "new-endpoint",
            "url": "http://example.com/v1/chat",
            "model_name": "gpt-4",
        }
        response = client.post("/api/endpoints", json=data)
        assert response.status_code == 201
        data = response.get_json()
        assert data["name"] == "new-endpoint"
        assert data["url"] == "http://example.com/v1/chat"
        assert data["model_name"] == "gpt-4"
        assert data["is_active"]

    def test_create_endpoint_missing_fields(self, client):
        """Test creating endpoint with missing fields."""
        data = {"name": "test"}
        response = client.post("/api/endpoints", json=data)
        assert response.status_code == 400

    def test_create_endpoint_duplicate(self, client, setup_endpoint):
        """Test creating endpoint with duplicate name."""
        data = {
            "name": "test-endpoint",
            "url": "http://different.com",
            "model_name": "other-model",
        }
        response = client.post("/api/endpoints", json=data)
        assert response.status_code == 409


class TestRunBenchmark:
    """Tests for /api/run-benchmark endpoint."""

    def test_run_benchmark_missing_parameters(self, client):
        """Test run_benchmark with missing endpoint parameter."""
        data = {"num_requests": 10}
        response = client.post("/api/run-benchmark", json=data)
        assert response.status_code == 400

    def test_run_benchmark_endpoint_not_found(self, client):
        """Test run_benchmark with non-existent endpoint."""
        data = {
            "endpoint_name": "non-existent",
            "num_requests": 2,
        }
        response = client.post("/api/run-benchmark", json=data)
        assert response.status_code == 200
        data = response.get_json()
        assert len(data["summaries"]) == 1
        assert data["summaries"][0]["error"] == "not found or inactive"

    def test_run_benchmark_active(self, client, setup_endpoint):
        """Test run_benchmark with active endpoint (will fail to connect but should save)."""
        data = {
            "endpoint_name": "test-endpoint",
            "num_requests": 1,
            "concurrency": 1,
        }
        response = client.post("/api/run-benchmark", json=data)
        # Should return 200 even if connection fails (benchmark runs)
        assert response.status_code == 200
        data = response.get_json()
        assert "summaries" in data

    def test_run_benchmark_single_url(self, client, setup_endpoint):
        """Test run_benchmark with single endpoint dict."""
        data = {
            "endpoint_name": "test-endpoint",
            "num_requests": 2,
        }
        response = client.post("/api/run-benchmark", json=data)
        assert response.status_code == 200


class TestListResults:
    """Tests for /api/results GET endpoint."""

    def test_list_results_empty(self, client):
        """Test listing results when none exist."""
        response = client.get("/api/results")
        assert response.status_code == 200
        data = response.get_json()
        assert data["results"] == []

    def test_list_results_with_data(self, client, setup_endpoint):
        """Test listing results with data."""
        # First run a benchmark to create results
        data = {
            "endpoint_name": "test-endpoint",
            "num_requests": 2,
        }
        client.post("/api/run-benchmark", json=data)

        # List results
        response = client.get("/api/results")
        assert response.status_code == 200
        data = response.get_json()
        assert len(data["results"]) >= 1

    def test_list_results_filtered_by_endpoint(self, client, setup_endpoint):
        """Test listing results filtered by endpoint name."""
        data = {
            "endpoint_name": "test-endpoint",
            "num_requests": 2,
        }
        client.post("/api/run-benchmark", json=data)

        response = client.get("/api/results?endpoint_name=test-endpoint")
        assert response.status_code == 200
        data = response.get_json()
        assert len(data["results"]) >= 1

    def test_list_results_limit(self, client, setup_endpoint):
        """Test listing results with limit."""
        data = {
            "endpoint_name": "test-endpoint",
            "num_requests": 10,
        }
        client.post("/api/run-benchmark", json=data)

        response = client.get("/api/results?limit=3")
        assert response.status_code == 200
        data = response.get_json()
        assert len(data["results"]) <= 3


class TestGetResult:
    """Tests for /api/results/<id> GET endpoint."""

    def test_get_result_not_found(self, client):
        """Test getting a non-existent result."""
        response = client.get("/api/results/9999")
        assert response.status_code == 404

    def test_get_result_success(self, client, setup_endpoint):
        """Test getting an existing result."""
        # First run a benchmark
        data = {
            "endpoint_name": "test-endpoint",
            "num_requests": 1,
        }
        client.post("/api/run-benchmark", json=data)

        # Get the first result
        list_response = client.get("/api/results?limit=1")
        results = list_response.get_json()["results"]

        if results:
            result_id = results[0]["id"]
            response = client.get(f"/api/results/{result_id}")
            assert response.status_code == 200
            data = response.get_json()
            assert data["endpoint_id"] is not None
            assert "endpoint_name" in data


class TestSummary:
    """Tests for /api/summary endpoint."""

    def test_summary_empty(self, client):
        """Test summary when no results exist."""
        response = client.get("/api/summary")
        assert response.status_code == 200
        data = response.get_json()
        assert data["total_results"] == 0
        assert data["successful_results"] == 0
        assert data["success_rate"] == 0.0

    def test_summary_with_data(self, client, setup_endpoint):
        """Test summary with benchmark results."""
        # Run benchmarks with various success rates
        data = {
            "endpoint_name": "test-endpoint",
            "num_requests": 3,
        }
        client.post("/api/run-benchmark", json=data)

        response = client.get("/api/summary")
        assert response.status_code == 200
        data = response.get_json()
        assert data["total_results"] >= 1
        assert 0.0 <= data["success_rate"] <= 1.0


class TestRootAndPages:
    """Tests for page routes."""

    def test_index_page(self, client):
        """Test index page returns 200."""
        response = client.get("/")
        assert response.status_code == 200
        assert b"benchmark" in response.data.lower()

    def test_results_page(self, client):
        """Test results page returns 200."""
        response = client.get("/results")
        assert response.status_code == 200


class TestDatabasePersistence:
    """Tests for database persistence across requests."""

    def test_results_persist_across_requests(self, client, setup_endpoint):
        """Test that results persist between API calls."""
        # Run a benchmark
        data = {
            "endpoint_name": "test-endpoint",
            "num_requests": 2,
        }
        response1 = client.post("/api/run-benchmark", json=data)
        assert response1.status_code == 200

        # List results in a new request
        response2 = client.get("/api/results")
        assert response2.status_code == 200
        data = response2.get_json()
        assert len(data["results"]) >= 1

    def test_endpoint_persistence(self, client, setup_endpoint):
        """Test that endpoint persists between requests."""
        response = client.get("/api/endpoints")
        assert response.status_code == 200
        data = response.get_json()
        assert len(data["endpoints"]) == 1
        assert data["endpoints"][0]["name"] == "test-endpoint"


class TestConcurrentRequests:
    """Tests for concurrent request handling."""

    def test_concurrent_benchmark_requests(self, test_app, setup_endpoint):
        """Test handling multiple concurrent benchmark requests."""
        client = test_app.test_client()

        # Run multiple benchmarks concurrently
        import concurrent.futures

        def run_benchmark():
            return client.post(
                "/api/run-benchmark",
                json={"endpoint_name": "test-endpoint", "num_requests": 1},
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
            futures = [executor.submit(run_benchmark) for _ in range(3)]
            responses = [f.result() for f in futures]

        # All should complete successfully (200)
        for resp in responses:
            assert resp.status_code == 200
