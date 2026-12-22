"""PostgreSQL export commit adapter using request-bound canonical authority."""
import json

from .report import ReportError


class PostgresExportCommit:
    """One request's commit hook; proof comes from the trusted HTTP session.

    open_application(proof) must provide the existing bound application
    transaction context manager. No grant facts are taken from HTTP input.
    """

    def __init__(self, *, open_application, session_proof):
        if not callable(open_application) or not isinstance(session_proof, str) \
                or not session_proof:
            raise ValueError("bound_export_session_required")
        self.open_application = open_application
        self.session_proof = session_proof

    def __call__(self, record, event):
        expected = {"action": "export.executed",
                    "tenant_id": record["tenant_id"],
                    "actor_id": record["actor_id"],
                    "export_request_id": record["id"],
                    "report_snapshot_id": record["report_snapshot_id"],
                    "grant_id": record["grant_id"], "sha256": record["sha256"]}
        if event != expected:
            raise ReportError(422, "validation_failed")
        with self.open_application(self.session_proof) as sql:
            with sql.cursor() as cursor:
                cursor.execute("SELECT * FROM app.int001_current_grant(%s,%s)",
                               (self.session_proof, record["grant_id"]))
                grant = cursor.fetchone()
                if grant is None:
                    raise ReportError(403, "forbidden")
                # Canonical function returns program/cohort/group and window.
                scope = {key: str(value) for key, value in zip(
                    ("program_id", "cohort_id", "group_id"), grant[7:10])
                    if value is not None}
                cursor.execute(
                    "SELECT * FROM gov.commit_export(%s,%s,%s,%s,%s,%s,"
                    "%s::jsonb,%s,%s,%s)",
                    (record["tenant_id"], record["id"], record["actor_id"],
                     record["report_snapshot_id"], record["grant_id"],
                     record["sha256"], json.dumps(scope), grant[12], grant[13],
                     self.session_proof))
                return cursor.fetchone()
