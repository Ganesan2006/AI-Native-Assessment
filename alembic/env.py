"""Alembic migration environment configured with SQLAlchemy ORM metadata."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.backend.core.config import load_settings
from app.backend.core.database import Base

# Register all SQLAlchemy models on Base.metadata
from app.backend.modules.approvals import models as _approvals_models  # noqa: F401
from app.backend.modules.auth import models as _auth_models  # noqa: F401
from app.backend.modules.payments import models as _payments_models  # noqa: F401
from app.backend.modules.policies import models as _policies_models  # noqa: F401
from app.backend.modules.runs import models as _runs_models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    return load_settings().sqlalchemy_database_url


def run_migrations_offline() -> None:
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = get_url()
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
