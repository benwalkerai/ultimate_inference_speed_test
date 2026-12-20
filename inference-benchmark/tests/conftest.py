"""Shared pytest fixtures and configuration."""

import pytest


from app import app as flask_app, limiter
from database import db as database
from database import seed_hardware, seed_workloads
from models import Endpoint

# Rate limiting is a production concern; it must not flake the test suite.
limiter.enabled = False


@pytest.fixture
def test_app():
    """Create a test Flask app with in-memory SQLite database and all routes."""
    flask_app.config["TESTING"] = True
    flask_app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    flask_app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    with flask_app.app_context():
        database.create_all()
        seed_workloads()
        seed_hardware()
        yield flask_app

    with flask_app.app_context():
        database.drop_all()


@pytest.fixture
def client(test_app):
    """Create a test client for the Flask app."""
    return test_app.test_client()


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


@pytest.fixture
def multiple_endpoints(test_app):
    """Create multiple test endpoints in the database."""
    with test_app.app_context():
        endpoints = [
            Endpoint(
                name="endpoint-1",
                url="http://localhost:8000/v1/chat/completions",
                model_name="model-1",
                is_active=True,
            ),
            Endpoint(
                name="endpoint-2",
                url="http://localhost:8001/v1/chat/completions",
                model_name="model-2",
                is_active=True,
            ),
            Endpoint(
                name="inactive-endpoint",
                url="http://localhost:8002/v1/chat/completions",
                model_name="model-3",
                is_active=False,
            ),
        ]
        for ep in endpoints:
            database.session.add(ep)
        database.session.commit()
        return [ep.id for ep in endpoints]
