"""Database models for benchmark results and endpoint configurations."""

from __future__ import annotations

from datetime import datetime, timezone

from database import db


def _utcnow() -> datetime:
    """Timezone-aware UTC now (datetime.utcnow is deprecated)."""
    return datetime.now(timezone.utc)


class Endpoint(db.Model):  # type: ignore
    """Stored endpoint configuration used for benchmarking."""

    __tablename__ = "endpoints"

    id: int = db.Column(db.Integer, primary_key=True)  # type: ignore
    name: str = db.Column(db.String(100), nullable=False, unique=True)  # type: ignore
    url: str = db.Column(db.String(500), nullable=False)  # type: ignore
    model_name: str = db.Column(db.String(100), nullable=False)  # type: ignore
    provider: str = db.Column(db.String(20), default="openai", nullable=False)  # type: ignore
    api_key: str | None = db.Column(db.String(500), nullable=True)  # type: ignore
    hardware_profile_id: int | None = db.Column(  # type: ignore
        db.Integer, db.ForeignKey("hardware_profiles.id"), nullable=True
    )
    is_active: bool = db.Column(db.Boolean, default=True, nullable=False)  # type: ignore
    created_at: datetime = db.Column(db.DateTime, default=_utcnow, nullable=False)  # type: ignore
    updated_at: datetime = db.Column(  # type: ignore
        db.DateTime, default=_utcnow, onupdate=_utcnow, nullable=False
    )

    results = db.relationship("Result", backref="endpoint", lazy="dynamic", cascade="all, delete-orphan")  # type: ignore
    runs = db.relationship("BenchmarkRun", backref="endpoint", lazy="dynamic", cascade="all, delete-orphan")  # type: ignore
    hardware_profile = db.relationship("HardwareProfile", lazy="joined")  # type: ignore

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "url": self.url,
            "model_name": self.model_name,
            "provider": self.provider,
            "has_api_key": bool(self.api_key),
            "hardware_profile": self.hardware_profile.to_dict() if self.hardware_profile else None,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class HardwareProfile(db.Model):  # type: ignore
    """Hardware behind an endpoint (GPU/system specs + price) for cost normalisation.

    GPU accelerators use ``device_type='gpu'`` with the vram/bandwidth fields;
    whole machines (laptops, mini-PCs, DGX-class systems) additionally carry
    ``device_type='system'|'laptop'`` plus cpu/ram/storage fields.
    """

    __tablename__ = "hardware_profiles"

    id: int = db.Column(db.Integer, primary_key=True)  # type: ignore
    name: str = db.Column(db.String(200), nullable=False, unique=True)  # type: ignore
    device_type: str = db.Column(db.String(20), nullable=False, default="gpu")  # type: ignore
    cpu_model: str | None = db.Column(db.String(120), nullable=True)  # type: ignore
    cpu_cores: int | None = db.Column(db.Integer, nullable=True)  # type: ignore
    ram_gb: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    ram_type: str | None = db.Column(db.String(40), nullable=True)  # type: ignore
    storage_gb: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    storage_type: str | None = db.Column(db.String(40), nullable=True)  # type: ignore
    vram_gb: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    memory_bandwidth_gbps: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    tdp_w: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    price_usd: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    source: str = db.Column(db.String(100), nullable=False, default="curated")  # type: ignore
    verified: bool = db.Column(db.Boolean, default=False, nullable=False)  # type: ignore
    notes: str | None = db.Column(db.Text, nullable=True)  # type: ignore
    created_at: datetime = db.Column(db.DateTime, default=_utcnow, nullable=False)  # type: ignore

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "device_type": self.device_type,
            "cpu_model": self.cpu_model,
            "cpu_cores": self.cpu_cores,
            "ram_gb": self.ram_gb,
            "ram_type": self.ram_type,
            "storage_gb": self.storage_gb,
            "storage_type": self.storage_type,
            "vram_gb": self.vram_gb,
            "memory_bandwidth_gbps": self.memory_bandwidth_gbps,
            "tdp_w": self.tdp_w,
            "price_usd": self.price_usd,
            "source": self.source,
            "verified": self.verified,
            "notes": self.notes,
        }


class Result(db.Model):  # type: ignore
    """Individual benchmark result record."""

    __tablename__ = "results"

    id: int = db.Column(db.Integer, primary_key=True)  # type: ignore
    endpoint_id: int = db.Column(db.Integer, db.ForeignKey("endpoints.id"), nullable=False, index=True)  # type: ignore
    run_id: int | None = db.Column(db.Integer, db.ForeignKey("benchmark_runs.id"), nullable=True, index=True)  # type: ignore

    ttft_ms: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    latency_ms: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    tokens_generated: int | None = db.Column(db.Integer, nullable=True)  # type: ignore
    input_tokens: int | None = db.Column(db.Integer, nullable=True)  # type: ignore
    output_tokens: int | None = db.Column(db.Integer, nullable=True)  # type: ignore
    success: bool = db.Column(db.Boolean, default=False, nullable=False)  # type: ignore
    error_message: str | None = db.Column(db.Text, nullable=True)  # type: ignore
    conformance_passed: bool | None = db.Column(db.Boolean, nullable=True)  # type: ignore
    conformance_detail: str | None = db.Column(db.Text, nullable=True)  # type: ignore
    outcome: str | None = db.Column(db.String(30), nullable=True)  # type: ignore
    created_at: datetime = db.Column(db.DateTime, default=_utcnow, nullable=False, index=True)  # type: ignore

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "endpoint_id": self.endpoint_id,
            "endpoint_name": self.endpoint.name if self.endpoint else None,
            "run_id": self.run_id,
            "ttft_ms": self.ttft_ms,
            "latency_ms": self.latency_ms,
            "tokens_generated": self.tokens_generated,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "success": self.success,
            "error_message": self.error_message,
            "conformance_passed": self.conformance_passed,
            "conformance_detail": self.conformance_detail,
            "outcome": self.outcome,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Workload(db.Model):  # type: ignore
    """A type of inference work (prose, code, reasoning, ...) used to drive benchmarks.

    Built-in workloads are seeded on first run (``is_builtin=True``); users may
    add their own. Each carries the prompt to send plus metadata describing the
    kind of load it generates.
    """

    __tablename__ = "workloads"

    id: int = db.Column(db.Integer, primary_key=True)  # type: ignore
    name: str = db.Column(db.String(100), nullable=False, unique=True)  # type: ignore
    category: str = db.Column(db.String(50), nullable=False, index=True)  # type: ignore
    description: str = db.Column(db.Text, nullable=True)  # type: ignore
    prompt: str = db.Column(db.Text, nullable=False)  # type: ignore
    expected_output_tokens: int | None = db.Column(db.Integer, nullable=True)  # type: ignore
    is_builtin: bool = db.Column(db.Boolean, default=False, nullable=False)  # type: ignore
    created_at: datetime = db.Column(db.DateTime, default=_utcnow, nullable=False)  # type: ignore

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "prompt": self.prompt,
            "expected_output_tokens": self.expected_output_tokens,
            "is_builtin": self.is_builtin,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class BenchmarkRun(db.Model):  # type: ignore
    """A single benchmark execution: one endpoint x one workload x N requests.

    Groups the per-request :class:`Result` rows and stores the aggregate
    summary so a run can be replayed/compared without recomputation.
    """

    __tablename__ = "benchmark_runs"

    id: int = db.Column(db.Integer, primary_key=True)  # type: ignore
    endpoint_id: int = db.Column(db.Integer, db.ForeignKey("endpoints.id"), nullable=False, index=True)  # type: ignore
    workload_id: int | None = db.Column(db.Integer, db.ForeignKey("workloads.id"), nullable=True, index=True)  # type: ignore

    num_requests: int = db.Column(db.Integer, nullable=False, default=10)  # type: ignore
    concurrency: int = db.Column(db.Integer, nullable=False, default=5)  # type: ignore
    temperature: float | None = db.Column(db.Float, nullable=True)  # type: ignore
    max_tokens: int | None = db.Column(db.Integer, nullable=True)  # type: ignore

    summary: dict | None = db.Column(db.JSON, nullable=True)  # type: ignore

    started_at: datetime = db.Column(db.DateTime, default=_utcnow, nullable=False, index=True)  # type: ignore
    finished_at: datetime | None = db.Column(db.DateTime, nullable=True)  # type: ignore

    workload = db.relationship("Workload")  # type: ignore
    results = db.relationship("Result", backref="run", lazy="dynamic", cascade="all, delete-orphan")  # type: ignore

    def to_dict(self, include_summary: bool = True) -> dict[str, object]:
        data: dict[str, object] = {
            "id": self.id,
            "endpoint_id": self.endpoint_id,
            "endpoint_name": self.endpoint.name if self.endpoint else None,
            "model_name": self.endpoint.model_name if self.endpoint else None,
            "workload_id": self.workload_id,
            "workload_name": self.workload.name if self.workload else None,
            "workload_category": self.workload.category if self.workload else None,
            "num_requests": self.num_requests,
            "concurrency": self.concurrency,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }
        if include_summary and self.summary:
            data["summary"] = self.summary
        return data


class ModelPricing(db.Model):  # type: ignore
    """Per-model token pricing, auto-built from public price lists."""

    __tablename__ = "model_pricing"

    id: int = db.Column(db.Integer, primary_key=True)  # type: ignore
    model_id: str = db.Column(db.String(300), unique=True, nullable=False, index=True)  # type: ignore
    alias: str | None = db.Column(db.String(300), nullable=True, index=True)  # type: ignore
    display_name: str | None = db.Column(db.String(300), nullable=True)  # type: ignore
    input_per_mtok: float = db.Column(db.Float, nullable=False)  # type: ignore
    output_per_mtok: float = db.Column(db.Float, nullable=False)  # type: ignore
    source: str = db.Column(db.String(30), nullable=False)  # type: ignore
    fetched_at: datetime = db.Column(db.DateTime, nullable=False)  # type: ignore


class Report(db.Model):  # type: ignore
    """A generated analysis report (e.g. weekly) with its rendered HTML."""

    __tablename__ = "reports"

    id: int = db.Column(db.Integer, primary_key=True)  # type: ignore
    title: str = db.Column(db.String(200), nullable=False)  # type: ignore
    window_days: int = db.Column(db.Integer, nullable=False, default=7)  # type: ignore
    period_start: datetime | None = db.Column(db.DateTime, nullable=True)  # type: ignore
    period_end: datetime | None = db.Column(db.DateTime, nullable=True)  # type: ignore
    summary: dict | None = db.Column(db.JSON, nullable=True)  # type: ignore
    html: str = db.Column(db.Text, nullable=True)  # type: ignore
    created_at: datetime = db.Column(db.DateTime, default=_utcnow, nullable=False, index=True)  # type: ignore

    def to_dict(self, include_html: bool = False) -> dict[str, object]:
        data: dict[str, object] = {
            "id": self.id,
            "title": self.title,
            "window_days": self.window_days,
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
        if self.summary:
            data["summary"] = self.summary
        if include_html and self.html:
            data["html"] = self.html
        return data
