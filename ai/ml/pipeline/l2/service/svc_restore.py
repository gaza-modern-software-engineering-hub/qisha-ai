"""Operator action after restoring a database backup: applies again every deletion and revocation in the ledger that the restored database does not have.

Order: restore the database and artifacts; migrate; enrol keys if they are newer than the backup; run this with the API and workers stopped; start them. Until it has run, the
service refuses every operation on an affected tenant. It uses the ordinary restricted application login (row-level security applies). Repeating it is safe."""
import svc_paths  # noqa: F401
import svc_db as db


def reconcile(settings):
    from svc_platform import ServicePlatform
    p = ServicePlatform(db.connect(settings.database_url), settings)
    applied, skipped = {"deletion": 0, "revocation": 0}, []
    try:
        if p.ledger is None:
            raise SystemExit("ML_DELETION_LEDGER_FILE is required")
        for tenant in sorted({e["tenant"] for e in p.ledger.entries()}):
            with p.session(tenant):
                if p.fs.read(("tenants", tenant, "identity.json")) is None:
                    skipped.append(tenant)  # registered after the backup: nothing of theirs was restored
                    continue
            with p.session(tenant):  # row-level security: what the database holds is visible only inside the tenant's scope
                todo = p.pending(tenant)
            for entry in todo:
                with p.session(tenant, atomic=True):
                    p.apply(tenant, entry)
                applied[entry["kind"]] += 1
        return {"applied": applied, "tenants_absent_from_the_backup": skipped}
    finally:
        p.conn.close()
