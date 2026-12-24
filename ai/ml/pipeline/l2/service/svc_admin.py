"""Operator actions. These are NOT reachable through HTTP: a tenant credential cannot perform them.

    python -I -B pipeline/l2/service/svc_admin.py migrate|init|register-tenant (--rights sets the data-rights context)|set-clock|create-logins|downgrade|dev-token ...
The database URL comes from ML_ADMIN_DATABASE_URL (an owner/superuser connection)."""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import svc_paths  # noqa: E402,F401
import svc_config  # noqa: E402
import svc_context  # noqa: E402
import svc_db as db  # noqa: E402
import svc_keys  # noqa: E402
import svc_ledger  # noqa: E402
import svc_restore  # noqa: E402
import svc_retention  # noqa: E402
import q21_refs  # noqa: E402

LOGINS = {"qisha_api_login": ("qisha_app",), "qisha_worker_login": ("qisha_app", "qisha_worker")}


def platform(url, settings):
    from svc_platform import ServicePlatform
    return ServicePlatform(db.connect(url), settings)


def create_logins(url, passwords):
    """Login users for the API and the worker; members of the restricted roles, never superuser, never BYPASSRLS."""
    from psycopg import sql
    with db.connect(url) as conn:
        for name, roles in LOGINS.items():
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
            verb = "ALTER" if exists else "CREATE"
            conn.execute(sql.SQL(verb + " ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD {}").format(sql.Identifier(name), sql.Literal(passwords[name])))
            for r in roles:
                conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(r), sql.Identifier(name)))


def bootstrap_roles(url):
    """Administrator only: applies bootstrap_roles.sql (owner, monitor and backup roles)."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bootstrap_roles.sql"), encoding="utf-8") as f:
        script = f.read()
    with db.connect(url) as conn:
        conn.execute(script)


def register_tenant(url, settings, tenant, rights=None, expires_at=None):
    p = platform(url, settings)
    with p.session(tenant):
        out = p.register_tenant(tenant)
        if rights:
            p.set_rights(tenant, rights, expires_at)
    p.conn.close()
    return out


def set_clock(url, settings, now):
    p = platform(url, settings)
    p.set_clock(now)
    p.conn.close()


def dev_token(settings, tenant, subject, roles, seconds=3600):
    """Development/test only: a signed token for a fictional user. Production settings have no shared secret, so this cannot mint anything there."""
    import jwt
    if settings.auth_mode != "dev":
        raise svc_config.ConfigError("dev tokens exist only with ML_AUTH_MODE=dev")
    now = int(time.time())
    return jwt.encode({"iss": settings.issuer, "aud": settings.audience, "sub": subject, settings.tenant_claim: tenant, settings.roles_claim: list(roles), "iat": now, "exp": now + seconds},
                      settings.dev_secret, algorithm="HS256")


def enrol_learner_ref_keys(url, settings):
    """PROPOSAL: record verifiers for the keys in ML_LEARNER_REF_KEY_FILE. Without this the service refuses to write keyed references."""
    p = platform(url, settings)
    try:
        if p.refs is None:
            raise SystemExit("ML_LEARNER_REF_KEY_FILE is required")
        p.enrol_learner_ref_keys()
        return p.refs.ids()
    finally:
        p.conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    sub.add_parser("downgrade")
    sub.add_parser("init")
    sub.add_parser("create-logins")
    sub.add_parser("enrol-learner-ref-keys")
    g = sub.add_parser("generate-learner-ref-key", help="writes a NEW key file; never replaces one")
    g.add_argument("out")
    g.add_argument("key_id")
    g.add_argument("--previous", default=None)
    sub.add_parser("learner-ref-status")
    sub.add_parser("upgrade-learner-refs")
    sub.add_parser("init-ledger")
    sub.add_parser("bootstrap-roles")
    gk = sub.add_parser("generate-context-key", help="writes a NEW key file; never replaces one")
    gk.add_argument("out")
    et = sub.add_parser("enable-tenant-context", help="accept only signed tenant context (keys of this file)")
    et.add_argument("key_file")
    sub.add_parser("disable-tenant-context")
    pl_ = sub.add_parser("prune-ledger")
    pl_.add_argument("keep_seconds", type=int)
    sub.add_parser("reconcile-restore")
    ra = sub.add_parser("retain-artifacts")
    ra.add_argument("policy")
    ra.add_argument("--execute", action="store_true", help="without this flag nothing is changed (dry run)")
    r = sub.add_parser("register-tenant")
    r.add_argument("tenant")
    r.add_argument("--rights", default=None)
    r.add_argument("--expires-at", type=float, default=None)
    rc = sub.add_parser("reconcile-artifacts")
    rc.add_argument("--tenant", default=None)
    rc.add_argument("--execute", action="store_true", help="without this flag nothing is changed (dry run)")
    rc.add_argument("--grace-seconds", type=int, default=3600)
    rc.add_argument("--purge-after-seconds", type=int, default=7 * 86400)
    c = sub.add_parser("set-clock")
    c.add_argument("now", type=float)
    t = sub.add_parser("dev-token")
    t.add_argument("tenant")
    t.add_argument("subject")
    t.add_argument("roles", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "dev-token":
        print(dev_token(svc_config.load(), a.tenant, a.subject, a.roles))
        return 0
    if a.cmd == "generate-learner-ref-key":
        q21_refs.provision(a.out, a.key_id, a.previous)
        print(json.dumps({"written": a.out, "active_key_id": a.key_id}))
        return 0
    if a.cmd == "generate-context-key":
        svc_context.provision(a.out)
        print(json.dumps({"written": a.out}))
        return 0
    if a.cmd in ("init-ledger", "prune-ledger"):
        ledger = svc_ledger.Ledger.from_env()
        if ledger is None:
            raise SystemExit("ML_DELETION_LEDGER_FILE is required")
        print(json.dumps({"initialised": ledger.path} if a.cmd == "init-ledger" and ledger.init() is None else {"pruned": ledger.prune(a.keep_seconds)}))
        return 0
    if a.cmd == "reconcile-restore":
        print(json.dumps(svc_restore.reconcile(svc_config.load())))
        return 0
    url = os.environ.get("ML_ADMIN_DATABASE_URL")
    if not url:
        raise SystemExit("ML_ADMIN_DATABASE_URL is required")
    if a.cmd == "bootstrap-roles":
        bootstrap_roles(url)
    elif a.cmd == "enable-tenant-context":
        svc_context.enable(url, svc_context.load_keys(a.key_file))
    elif a.cmd == "disable-tenant-context":
        svc_context.disable(url)
    elif a.cmd == "learner-ref-status":
        print(json.dumps(svc_keys.status(url, svc_config.load())))
    elif a.cmd == "upgrade-learner-refs":
        print(json.dumps(svc_keys.upgrade_refs(url, svc_config.load())))
    elif a.cmd == "retain-artifacts":
        settings = svc_config.load()
        with db.connect(url) as conn:
            print(json.dumps(svc_retention.run(conn, settings.artifact_root, svc_retention.load_policy(a.policy, settings.environment), a.execute)))
    elif a.cmd == "enrol-learner-ref-keys":
        print(json.dumps(enrol_learner_ref_keys(url, svc_config.load())))
    elif a.cmd == "migrate":
        db.migrate(url)
    elif a.cmd == "downgrade":
        db.rollback(url)
    elif a.cmd == "create-logins":
        create_logins(url, {"qisha_api_login": os.environ["ML_API_DB_PASSWORD"], "qisha_worker_login": os.environ["ML_WORKER_DB_PASSWORD"]})
    elif a.cmd == "init":
        platform(url, svc_config.load()).conn.close()  # freezes the policy and creates the platform identity
    elif a.cmd == "register-tenant":
        print(json.dumps(register_tenant(url, svc_config.load(), a.tenant, a.rights, a.expires_at)))
    elif a.cmd == "reconcile-artifacts":
        import svc_reconcile
        conn = db.connect(url)
        print(json.dumps(svc_reconcile.reconcile(conn, svc_config.load().artifact_root, a.tenant, a.execute, a.grace_seconds, a.purge_after_seconds), indent=1))
        conn.close()
    elif a.cmd == "set-clock":
        set_clock(url, svc_config.load(), a.now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
