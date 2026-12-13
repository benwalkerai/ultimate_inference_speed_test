"""Application factory and database setup for the inference benchmark."""

import os

from flask import Flask
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()  # type: ignore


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
