"""Database helpers (psycopg 3). One connection per service unit; the tenant of a connection is set from the trusted context only."""
import contextlib
import os

import psycopg

import svc_context
import svc_paths  # noqa: F401

SCHEMA_HEAD = "0003"
MIGRATIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")


class Unavailable(RuntimeError):
    """The database cannot be reached or is busy; the request may be retried."""


def connect_timeout():
    """Seconds to wait for a new database connection: ML_DB_CONNECT_TIMEOUT_SECONDS, default 5, kept within 1..120."""
    try:
        value = int(os.environ.get("ML_DB_CONNECT_TIMEOUT_SECONDS", "5"))
    except ValueError:
        return 5
    return min(max(value, 1), 120)


def connect(url, lock_timeout_ms=10000):
    try:
        conn = psycopg.connect(url, autocommit=True, connect_timeout=connect_timeout())
    except psycopg.OperationalError as err:
        raise Unavailable("database_unreachable") from err
    conn.execute("SELECT set_config('lock_timeout', %s, false)", (str(int(lock_timeout_ms)),))
    return conn


def assert_restricted(conn):
    """Row-level security is bypassed by superusers and BYPASSRLS roles: refuse to serve with one."""
    row = conn.execute("SELECT rolsuper OR rolbypassrls, pg_has_role(current_user, 'qisha_app', 'member') FROM pg_roles WHERE rolname = current_user").fetchone()
    if row is None or row[0] or not row[1]:
        raise Unavailable("database_login_not_restricted")
    if svc_context.enabled(conn) and not os.environ.get(svc_context.ENV):
        raise Unavailable("tenant_context_key_required")  # otherwise every query would silently find nothing


def set_tenant(conn, tenant_id):
    """Row-level security reads this setting; an empty value matches no row."""
    conn.execute("SELECT set_config('app.tenant_id', %s, false), set_config('app.tenant_sig', %s, false)", (tenant_id or "", svc_context.signature_for(conn, tenant_id)))


@contextlib.contextmanager
def advisory_lock(conn, name):
    """Cross-process exclusion (session level, re-entrant)."""
    try:
        conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (name,))
    except psycopg.errors.LockNotAvailable as err:
        raise Unavailable("tenant_busy") from err
    try:
        yield
    finally:
        if not conn.closed:
            conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (name,))


@contextlib.contextmanager
def try_advisory_lock(conn, name):
    """Yields True when the lock was taken now, False when somebody holds it (no waiting)."""
    got = conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (name,)).fetchone()[0]
    try:
        yield got
    finally:
        if got and not conn.closed:
            conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (name,))


def alembic_config(url):
    from alembic.config import Config
    cfg = Config()
    cfg.set_main_option("script_location", MIGRATIONS.replace("%", "%%"))
    cfg.attributes["url"] = url
    return cfg


def migrate(url, revision="head"):
    from alembic import command
    command.upgrade(alembic_config(url), revision)


def rollback(url, revision="base"):
    from alembic import command
    command.downgrade(alembic_config(url), revision)


def schema_version(conn):
    try:
        row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
    except psycopg.errors.UndefinedTable:
        return None
    return row[0] if row else None
