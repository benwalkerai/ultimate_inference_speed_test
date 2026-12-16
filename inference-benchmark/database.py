"""Application factory and database setup for the inference benchmark."""

import os

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text

db = SQLAlchemy()  # type: ignore


def _ensure_result_run_id() -> None:
    """Add columns missing from databases created before runs/conformance existed.

    db.create_all() only creates missing tables, never alters existing ones,
    so older SQLite files need a manual ALTER. Idempotent.
    """
    inspector = inspect(db.engine)
    if "results" not in inspector.get_table_names():
        return
    columns = {col["name"] for col in inspector.get_columns("results")}
    if "run_id" not in columns:
        db.session.execute(text("ALTER TABLE results ADD COLUMN run_id INTEGER"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_results_run_id ON results (run_id)"))
        db.session.commit()
    if "conformance_passed" not in columns:
        db.session.execute(text("ALTER TABLE results ADD COLUMN conformance_passed BOOLEAN"))
        db.session.execute(text("ALTER TABLE results ADD COLUMN conformance_detail TEXT"))
        db.session.commit()
    if "outcome" not in columns:
        db.session.execute(text("ALTER TABLE results ADD COLUMN outcome VARCHAR(30)"))
        db.session.commit()


def _ensure_endpoint_columns() -> None:
    """Add provider/api_key/hardware_profile_id to pre-existing endpoints tables."""
    inspector = inspect(db.engine)
    if "endpoints" not in inspector.get_table_names():
        return
    columns = {col["name"] for col in inspector.get_columns("endpoints")}
    if "provider" not in columns:
        db.session.execute(
            text("ALTER TABLE endpoints ADD COLUMN provider VARCHAR(20) NOT NULL DEFAULT 'openai'")
        )
        db.session.commit()
    if "api_key" not in columns:
        db.session.execute(text("ALTER TABLE endpoints ADD COLUMN api_key VARCHAR(500)"))
        db.session.commit()
    if "hardware_profile_id" not in columns:
        db.session.execute(
            text("ALTER TABLE endpoints ADD COLUMN hardware_profile_id INTEGER REFERENCES hardware_profiles (id)")
        )
        db.session.commit()


def _ensure_hardware_columns() -> None:
    """Add system-spec columns (device_type/cpu/ram/storage) to hardware_profiles."""
    inspector = inspect(db.engine)
    if "hardware_profiles" not in inspector.get_table_names():
        return
    columns = {col["name"] for col in inspector.get_columns("hardware_profiles")}
    additions = {
        "device_type": "VARCHAR(20) NOT NULL DEFAULT 'gpu'",
        "cpu_model": "VARCHAR(120)",
        "cpu_cores": "INTEGER",
        "ram_gb": "FLOAT",
        "ram_type": "VARCHAR(40)",
        "storage_gb": "FLOAT",
        "storage_type": "VARCHAR(40)",
    }
    for name, ddl in additions.items():
        if name not in columns:
            db.session.execute(text(f"ALTER TABLE hardware_profiles ADD COLUMN {name} {ddl}"))
            db.session.commit()


def seed_hardware() -> None:
    """Insert built-in hardware profiles that do not exist yet. Idempotent."""
    from hardware import seed_hardware as _seed

    _seed()


def seed_workloads() -> None:
    """Insert built-in workload profiles that do not exist yet. Idempotent."""
    from models import Workload
    from workloads import BUILTIN_WORKLOADS

    existing = {w.name for w in Workload.query.all()}
    added = 0
    for spec in BUILTIN_WORKLOADS:
        if spec["name"] not in existing:
            db.session.add(Workload(is_builtin=True, **spec))
            added += 1
    if added:
        db.session.commit()


# Backwards-compatible private alias
_seed_workloads = seed_workloads


def create_app() -> Flask:
    """Flask application factory.

    Creates and configures the Flask application with database settings,
    creates any missing tables, migrates the results table if needed, and
    seeds the built-in workload profiles.
    """
    app = Flask(__name__)

    app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv(
        "DATABASE_URL", "sqlite:///benchmark.db"
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    db.init_app(app)

    # Register all models so create_all() sees every table.
    import models  # noqa: F401  # pylint: disable=unused-import

    with app.app_context():
        db.create_all()
        _ensure_result_run_id()
        _ensure_endpoint_columns()
        _ensure_hardware_columns()
        _seed_workloads()
        seed_hardware()

    return app


def init_db(app: Flask) -> None:
    """Initialize the database and create all tables.

    Args:
        app: The Flask application instance.
    """
    with app.app_context():
        db.create_all()
