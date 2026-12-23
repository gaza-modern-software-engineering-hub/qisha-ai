"""Alembic environment: the URL comes from the caller (svc_admin / tests), never from a file in the repository."""
from alembic import context
from sqlalchemy import create_engine

url = context.config.attributes.get("url") or context.config.get_main_option("sqlalchemy.url")
if not url:
    raise RuntimeError("database URL missing: run migrations through svc_admin")
if url.startswith("postgresql://"):
    url = "postgresql+psycopg://" + url[len("postgresql://"):]
engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
