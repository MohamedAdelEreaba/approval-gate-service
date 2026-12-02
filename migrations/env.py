"""Alembic environment — wires migrations to the app's models and DATABASE_URL."""
import os
import sys
from logging.config import fileConfig

from alembic import context

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings   # noqa: E402
from app.db import Base           # noqa: E402
import app.models                 # noqa: E402,F401  (register all tables on Base)

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
_url = settings.DATABASE_URL


def run_migrations_offline():
    context.configure(url=_url, target_metadata=target_metadata,
                      literal_binds=True, render_as_batch=True,
                      compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    from sqlalchemy import create_engine
    connect_args = {"check_same_thread": False} if _url.startswith("sqlite") else {}
    engine = create_engine(_url, connect_args=connect_args, future=True)
    with engine.connect() as connection:
        # render_as_batch lets SQLite (which can't ALTER much) rebuild tables.
        context.configure(connection=connection, target_metadata=target_metadata,
                          render_as_batch=True, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
