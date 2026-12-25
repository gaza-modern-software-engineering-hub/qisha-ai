"""Optional defence in depth for row-level security (OPEN-01). OFF unless an administrator enables it.

The application tells the database which tenant a connection works for. With this layer the database accepts that only with an HMAC made with a key the database LOGIN cannot
read, bound to the connection's backend process id, so a stolen database password alone selects nothing and a signature cannot be reused on another connection.
It does NOT protect against someone who holds the key file (a compromised application host). A transaction-pooling proxy in front of PostgreSQL would break session settings."""
import hashlib
import hmac
import os
import secrets
import time

import psycopg

LIFETIME = 12 * 3600  # seconds; the process id binding is what stops reuse, this bounds it in time
ENV = "ML_TENANT_CONTEXT_KEY_FILE"


def provision(path):
    """Writes a NEW key file; never replaces one."""
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii", newline="\n") as f:
        f.write(secrets.token_hex(32) + "\n")


def load_keys(path):
    """One hex key per line, the first is used for signing."""
    if os.name == "posix" and os.stat(path).st_mode & 0o077:
        raise ValueError("tenant_context_key_file_readable_by_others")
    with open(path, encoding="ascii") as f:
        keys = [bytes.fromhex(line.strip()) for line in f if line.strip()]
    if not keys or any(len(k) != 32 for k in keys):
        raise ValueError("tenant_context_key_file_invalid")
    return keys


def sign(key, tenant, backend_pid, now=None):
    expires = int(time.time() if now is None else now) + LIFETIME
    return "%d:%s" % (expires, hmac.new(key, ("%s|%d|%d" % (tenant, backend_pid, expires)).encode("utf-8"), hashlib.sha256).hexdigest())


def signature_for(conn, tenant):
    """The signature of this connection for the tenant, or "" when the layer is not configured."""
    path = os.environ.get(ENV)
    return sign(load_keys(path)[0], tenant, conn.info.backend_pid) if path and tenant else ""


def enabled(conn):
    return conn.execute("SELECT to_regprocedure('qisha_ml.signed_tenant()') IS NOT NULL").fetchone()[0]


def problem(conn):
    """Why this process cannot work with the configured context key, or None. Asks the database to accept one real signature."""
    path = os.environ.get(ENV)
    if not path:
        return "tenant_context_key_required" if enabled(conn) else None
    try:
        key = load_keys(path)[0]
    except (OSError, ValueError):
        return "tenant_context_key_invalid"
    if not enabled(conn):
        return None
    probe = "key-probe"
    try:
        conn.execute("SELECT set_config('app.tenant_id', %s, false), set_config('app.tenant_sig', %s, false)", (probe, sign(key, probe, conn.info.backend_pid)))
        accepted = conn.execute("SELECT qisha_ml.signed_tenant() IS NOT DISTINCT FROM %s", (probe,)).fetchone()[0]
    finally:
        conn.execute("SELECT set_config('app.tenant_id', '', false), set_config('app.tenant_sig', '', false)")
    return None if accepted else "tenant_context_key_rejected"


def _script():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tenant_context.sql"), encoding="utf-8") as f:
        return f.read()


def enable(admin_url, keys):
    """Administrator only, repeatable. The accepted keys become exactly `keys` (two during a rotation)."""
    with psycopg.connect(admin_url, autocommit=True) as conn, conn.transaction():
        conn.execute(_script())
        conn.execute("DELETE FROM qisha_ml.context_keys")
        for k in keys:
            conn.execute("INSERT INTO qisha_ml.context_keys (key) VALUES (%s)", (k,))


def disable(admin_url):
    with psycopg.connect(admin_url, autocommit=True) as conn, conn.transaction():
        for (table,) in conn.execute("SELECT tablename FROM pg_policies WHERE schemaname = 'qisha_ml' AND policyname = 'ctx_signed'").fetchall():
            conn.execute("DROP POLICY ctx_signed ON qisha_ml.%s" % table)
        conn.execute("DROP FUNCTION IF EXISTS qisha_ml.signed_tenant()")
        conn.execute("DROP FUNCTION IF EXISTS qisha_ml.hmac_sha256(bytea, bytea)")
        conn.execute("DROP TABLE IF EXISTS qisha_ml.context_keys")
