"""Database models for benchmark results and endpoint configurations."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from database import db


class Endpoint(db.Model):
    """Stored endpoint configuration used for benchmarking."""

    __tablename__ = "endpoints"

    id: int = db.Column(db.Integer, primary_key=True)
    name: str = db.Column(db.String(100), nullable=False, unique=True)
    url: str = db.Column(db.String(500), nullable=False)
    model_name: str = db.Column(db.String(100), nullable=False)
    is_active: bool = db.Column(db.Boolean, default=True, nullable=False)
    created_at: datetime = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at: datetime = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    results = db.relationship("Result", backref="endpoint", lazy="dynamic", cascade="all, delete-orphan")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "url": self.url,
            "model_name": self.model_name,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class Result(db.Model):
    """Individual benchmark result record."""

    __tablename__ = "results"

    id: int = db.Column(db.Integer, primary_key=True)
    endpoint_id: int = db.Column(db.Integer, db.ForeignKey("endpoints.id"), nullable=False, index=True)

    ttft_ms: float | None = db.Column(db.Float, nullable=True)
    latency_ms: float | None = db.Column(db.Float, nullable=True)
    tokens_generated: int | None = db.Column(db.Integer, nullable=True)
    input_tokens: int | None = db.Column(db.Integer, nullable=True)
    output_tokens: int | None = db.Column(db.Integer, nullable=True)
    success: bool = db.Column(db.Boolean, default=False, nullable=False)
    error_message: str | None = db.Column(db.Text, nullable=True)
    created_at: datetime = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "endpoint_id": self.endpoint_id,
            "endpoint_name": self.endpoint.name if self.endpoint else None,
            "ttft_ms": self.ttft_ms,
            "latency_ms": self.latency_ms,
            "tokens_generated": self.tokens_generated,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "success": self.success,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
