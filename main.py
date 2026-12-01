"""Backward-compatible entrypoint for existing development commands."""

from app.main import app, create_app

__all__ = ["app", "create_app"]
