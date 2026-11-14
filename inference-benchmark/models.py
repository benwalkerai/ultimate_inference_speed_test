"""Database models for benchmark results and endpoint configurations."""

from __future__ import annotations

from datetime import datetime, timezone

from database import db


class Endpoint(db.Model):  # type: ignore
    """Stored endpoint configuration used for benchmarking."""

    __tablename__ = "endpoints"

    id: int = db.Column(db.Integer, primary_key=True)  # type: ignore
    name: str = db.Column(db.String(100), nullable=False, unique=True)  # type: ignore
    url: str = db.Column(db.String(500), nullable=False)  # type: ignore
    model_name: str = db.Column(db.String(100), nullable=False)  # type: ignore
    is_active: bool = db.Column(db.Boolean, default=True, nullable=False)  # type: ignore
    created_at: datetime = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)  # type: ignore
    updated_at: datetime = db.Column(  # type: ignore
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    results = db.relationship("Result", backref="endpoint", lazy="dynamic", cascade="all, delete-orphan")  # type: ignore

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "url": self.url,
            "model_name": self.model_name,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class Result(db.Model):  # type: ignore
    """Individual benchmark result record."""

    __tablename__ = "results"

    id: int = db.Column(db.Integer, primary_key=True)  # type: ignore
    endpoint_id: int = db.Column(db.Integer, db.ForeignKey("endpoints.id"), nullable=False, index=True)  # type: ignore

    ttft_ms: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    latency_ms: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    tokens_generated: int | None = db.Column(db.Integer, nullable=True)  # type: ignore
    input_tokens: int | None = db.Column(db.Integer, nullable=True)  # type: ignore
    output_tokens: int | None = db.Column(db.Integer, nullable=True)  # type: ignore
    success: bool = db.Column(db.Boolean, default=False, nullable=False)  # type: ignore
    error_message: str | None = db.Column(db.Text, nullable=True)  # type: ignore
    created_at: datetime = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False, index=True)  # type: ignore

    def to_dict(self) -> dict[str, object]:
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
