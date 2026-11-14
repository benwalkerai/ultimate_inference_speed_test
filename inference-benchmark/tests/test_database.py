"""Tests for database.py and models.py modules."""

from datetime import datetime, timezone

from database import create_app, init_db, db, BenchmarkResult as DatabaseBenchmarkResult
from models import Endpoint, Result


class TestDatabaseModels:
    """Tests for database models."""

    def test_benchmark_result_model_columns(self):
        """Test BenchmarkResult model column definitions."""
        assert DatabaseBenchmarkResult.__tablename__ == "benchmark_results"
        assert DatabaseBenchmarkResult.endpoint_name.nullable is False
        assert DatabaseBenchmarkResult.endpoint_url.nullable is False
        assert DatabaseBenchmarkResult.model_name.nullable is False
        assert DatabaseBenchmarkResult.prompt.nullable is False
        assert DatabaseBenchmarkResult.success.nullable is False
        assert DatabaseBenchmarkResult.created_at.nullable is False

    def test_benchmark_result_to_dict(self, test_app):
        """Test BenchmarkResult.to_dict() method."""
        with test_app.app_context():
            result = DatabaseBenchmarkResult(
                endpoint_name="test",
                endpoint_url="http://test.com",
                model_name="test-model",
                prompt="test prompt",
            )
            result.ttft_ms = 100.0
            result.latency_ms = 500.0
            result.tokens_generated = 100
            result.input_tokens = 20
            result.output_tokens = 80
            result.success = True
            result.created_at = datetime.now(timezone.utc)

            data = result.to_dict()
            assert data["endpoint_name"] == "test"
            assert data["endpoint_url"] == "http://test.com"
            assert data["model_name"] == "test-model"
            assert data["prompt"] == "test prompt"
            assert data["ttft_ms"] == 100.0
            assert data["latency_ms"] == 500.0
            assert data["tokens_generated"] == 100
            assert data["input_tokens"] == 20
            assert data["output_tokens"] == 80
            assert data["success"] is True
            assert "created_at" in data


class TestCreateApp:
    """Tests for create_app() factory."""

    def test_create_app_default(self):
        """Test create_app with default settings."""
        app = create_app()
        assert app is not None
        assert app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] is False

    def test_create_app_with_database_url(self, monkeypatch):
        """Test create_app with custom DATABASE_URL."""
        monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
        app = create_app()
        assert "sqlite" in app.config["SQLALCHEMY_DATABASE_URI"]


class TestInitDB:
    """Tests for init_db() function."""

    def test_init_db(self, test_app):
        """Test init_db creates tables."""
        init_db(test_app)
        # Tables should exist
        with test_app.app_context():
            tables = db.inspect(db.engine).get_table_names()
            assert "endpoints" in tables
            assert "results" in tables
            assert "benchmark_results" in tables


class TestModelsEndpoint:
    """Tests for Endpoint model."""

    def test_endpoint_model_columns(self):
        """Test Endpoint model column definitions."""
        assert Endpoint.__tablename__ == "endpoints"
        assert Endpoint.name.nullable is False
        assert Endpoint.name.unique is True
        assert Endpoint.url.nullable is False
        assert Endpoint.model_name.nullable is False
        assert Endpoint.is_active.nullable is False

    def test_endpoint_to_dict(self, test_app):
        """Test Endpoint.to_dict() method."""
        with test_app.app_context():
            endpoint = Endpoint(
                name="test-endpoint",
                url="http://localhost:8000/v1/chat/completions",
                model_name="test-model",
                is_active=True,
            )
            endpoint.created_at = datetime.now(timezone.utc)
            endpoint.updated_at = datetime.now(timezone.utc)

            data = endpoint.to_dict()
            assert data["id"] == endpoint.id
            assert data["name"] == "test-endpoint"
            assert data["url"] == "http://localhost:8000/v1/chat/completions"
            assert data["model_name"] == "test-model"
            assert data["is_active"] is True
            assert "created_at" in data
            assert "updated_at" in data

    def test_endpoint_relationship(self, test_app):
        """Test Endpoint-Result relationship."""
        with test_app.app_context():
            endpoint = Endpoint(
                name="test-endpoint",
                url="http://localhost:8000",
                model_name="test-model",
                is_active=True,
            )
            db.session.add(endpoint)
            db.session.commit()

            result = Result(endpoint_id=endpoint.id)
            db.session.add(result)
            db.session.commit()

            # Access relationship
            assert endpoint.results.count() == 1
            assert endpoint.results[0].id == result.id


class TestModelsResult:
    """Tests for Result model."""

    def test_result_model_columns(self):
        """Test Result model column definitions."""
        assert Result.__tablename__ == "results"
        assert Result.endpoint_id.nullable is False
        assert Result.endpoint_id.index is True
        assert Result.success.nullable is False

    def test_result_to_dict(self, test_app, setup_endpoint):
        """Test Result.to_dict() method."""
        with test_app.app_context():
            result = Result(
                endpoint_id=setup_endpoint,
                ttft_ms=100.0,
                latency_ms=500.0,
                tokens_generated=100,
                input_tokens=20,
                output_tokens=80,
                success=True,
                error_message=None,
            )
            result.created_at = datetime.now(timezone.utc)
            db.session.add(result)
            db.session.commit()

            data = result.to_dict()
            assert data["id"] == result.id
            assert data["endpoint_id"] == setup_endpoint
            assert data["endpoint_name"] == "test-endpoint"
            assert data["ttft_ms"] == 100.0
            assert data["latency_ms"] == 500.0
            assert data["tokens_generated"] == 100
            assert data["input_tokens"] == 20
            assert data["output_tokens"] == 80
            assert data["success"] is True
            assert data["error_message"] is None
            assert "created_at" in data

    def test_result_to_dict_without_endpoint(self, test_app):
        """Test Result.to_dict() when endpoint is deleted."""
        with test_app.app_context():
            result = Result(endpoint_id=999999)  # Non-existent endpoint
            data = result.to_dict()
            assert data["endpoint_name"] is None
