"""Database models and application factory for the inference benchmark."""

import os
from datetime import datetime
from typing import TYPE_CHECKING, Any

from flask import Flask
from flask_sqlalchemy import SQLAlchemy

if TYPE_CHECKING:
    from flask_sqlalchemy.model import Model

db = SQLAlchemy()


class BenchmarkResult(db.Model):
    """Database model for storing benchmark results."""

    __tablename__ = "benchmark_results"

    id: int = db.Column(db.Integer, primary_key=True)
    endpoint_name: str = db.Column(db.String(100), nullable=False)
    endpoint_url: str = db.Column(db.String(500), nullable=False)
    model_name: str = db.Column(db.String(100), nullable=False)
    prompt: str = db.Column(db.Text, nullable=False)
    ttft_ms: float | None = db.Column(db.Float, nullable=True)
    latency_ms: float | None = db.Column(db.Float, nullable=True)
    tokens_generated: int | None = db.Column(db.Integer, nullable=True)
    tokens_per_second: float | None = db.Column(db.Float, nullable=True)
    input_tokens: int | None = db.Column(db.Integer, nullable=True)
    output_tokens: int | None = db.Column(db.Integer, nullable=True)
    success: bool = db.Column(db.Boolean, default=False, nullable=False)
    created_at: datetime = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self) -> dict[str, Any]:
        """Convert the model instance to a dictionary."""
        return {
            "id": self.id,
            "endpoint_name": self.endpoint_name,
            "endpoint_url": self.endpoint_url,
            "model_name": self.model_name,
            "prompt": self.prompt,
            "ttft_ms": self.ttft_ms,
            "latency_ms": self.latency_ms,
            "tokens_generated": self.tokens_generated,
            "tokens_per_second": self.tokens_per_second,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "success": self.success,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


def create_app() -> Flask:
    """Flask application factory.

    Creates and configures the Flask application with database settings.
    """
    app = Flask(__name__)

    app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv(
        "DATABASE_URL", "sqlite:///benchmark.db"
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    db.init_app(app)

    with app.app_context():
        db.create_all()

    return app


def init_db(app: Flask) -> None:
    """Initialize the database and create all tables.

    Args:
        app: The Flask application instance.
    """
    with app.app_context():
        db.create_all()