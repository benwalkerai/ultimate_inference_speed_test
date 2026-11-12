import os
from datetime import datetime

from flask import Flask
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class BenchmarkResult(db.Model):
    __tablename__ = "benchmark_results"

    id = db.Column(db.Integer, primary_key=True)
    endpoint_name = db.Column(db.String(100), nullable=False)
    endpoint_url = db.Column(db.String(500), nullable=False)
    model_name = db.Column(db.String(100), nullable=False)
    prompt = db.Column(db.Text, nullable=False)
    ttft_ms = db.Column(db.Float, nullable=True)
    latency_ms = db.Column(db.Float, nullable=True)
    tokens_generated = db.Column(db.Integer, nullable=True)
    tokens_per_second = db.Column(db.Float, nullable=True)
    input_tokens = db.Column(db.Integer, nullable=True)
    output_tokens = db.Column(db.Integer, nullable=True)
    success = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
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


def create_app():
    """Flask application factory."""
    app = Flask(__name__)

    app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv(
        "DATABASE_URL", "sqlite:///benchmark.db"
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    db.init_app(app)

    with app.app_context():
        db.create_all()

    return app


def init_db(app):
    """Initialize the database and create all tables."""
    with app.app_context():
        db.create_all()