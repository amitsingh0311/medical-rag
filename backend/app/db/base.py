"""Declarative model metadata shared with Alembic."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base for future typed SQLAlchemy models."""
