from logging.config import fileConfig
import os
import sys
from sqlalchemy import engine_from_config, pool
from alembic import context

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from database.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# ---------------------------------------------------------------------------
# Database URL resolution — three-tier priority
# ---------------------------------------------------------------------------
# 1. ALEMBIC_DB_URL env var (explicit override — use to force SQLite locally)
# 2. DATABASE_URL env var / .env.local (production Postgres)
# 3. alembic.ini sqlalchemy.url fallback (SQLite for local dev)
# ---------------------------------------------------------------------------

# Only load .env.local if DATABASE_URL is not already set in the shell
from dotenv import load_dotenv
load_dotenv(".env.local", override=False)   # override=False = shell wins

explicit_url = os.getenv("ALEMBIC_DB_URL")   # emergency override
db_url = explicit_url or os.getenv("DATABASE_URL") or ""

if db_url:
    # Alembic needs a sync driver, strip asyncpg
    if db_url.startswith("postgresql+asyncpg://"):
        db_url = db_url.replace("postgresql+asyncpg://", "postgresql://")
    # Only apply if it looks like a valid URL scheme
    if "://" in db_url:
        config.set_main_option("sqlalchemy.url", db_url)
    # else: fall through to alembic.ini SQLite default


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True, version_name_length=128)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, version_name_length=128)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
