"""Alembic setup: which database to migrate and which models to compare it with."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.config import get_settings
from app.db import models  # noqa: F401  (importing registers the tables on Base)
from app.db.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_database_url() -> str:
    """Development database by default. For the test one: alembic -x db=test ..."""
    settings = get_settings()
    target = context.get_x_argument(as_dictionary=True).get("db", "dev")
    if target == "dev":
        return settings.database_url
    if target == "test":
        if settings.test_database_url is None:
            raise RuntimeError("TEST_DATABASE_URL is not set")
        return settings.test_database_url
    raise RuntimeError(f"Unknown db '{target}': use dev or test")


def run_migrations_offline() -> None:
    """Print the SQL instead of running it (alembic upgrade head --sql)."""
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Connect to the database and run the migrations."""
    engine = create_engine(get_database_url(), poolclass=pool.NullPool)

    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
