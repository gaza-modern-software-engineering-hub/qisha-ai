"""Transactional cohort import adapter for the disposable synthetic profile."""
from hashlib import sha256
from logging import getLogger
from uuid import uuid4

from .import_gate import template_content_sha256
from .lifecycle import Conflict, fingerprint


_LOGGER = getLogger(__name__)


class Stale(Conflict):
    pass


class _Denied(PermissionError):
    def __init__(self, actor, action):
        super().__init__("import access denied")
        self.actor = actor
        self.action = action


def _public_state(state):
    """Map internal states to the approved OpenAPI vocabulary.

    Validation failures use the existing recoverable public failure state.
    """
    return {"validation_failed": "commit_failed"}.get(state, state)


class Store:
    """Authority binds the current M01 proof and locks M02 scope until commit.

    Both authority and the mandatory M12 audit writer use the supplied transaction.
    """

    def __init__(self, connect, authority, audit, current, *, verify_destination=None):
        self.current = current
        self.verify_destination = verify_destination
        self.connect = connect
        self.authority = authority
        self.audit = audit

    def _bind(self, db, scope, action, lock_key=None, check=True):
        """Bind authority without a tenant-wide lock.

        Serialization is scoped to the smallest key that protects the
        invariant (replay key, duplicate source, or the batch row lock),
        and never spans network reads or business validation, so a cancel
        can win against an in-flight upload or validation.
        """
        if set(scope) != {"program_id", "cohort_id"}:
            raise PermissionError
        actor = self.authority(db, scope, action)
        if not actor:
            # Session may still be bound even when the action is denied;
            # recover tenant/actor so the denial itself can be audited.
            row = db.execute("SELECT app.current_tenant()::text, "
                             "app.import_actor()::text").fetchone()
            if row and row[0] and row[1]:
                raise _Denied((row[0], row[1]), action)
            raise PermissionError
        if db.execute("SELECT app.current_tenant()::text").fetchone()[0] != actor[0]:
            raise PermissionError
        if lock_key is not None:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 4))",
                       (actor[0] + ":" + lock_key,))
        if check:
            self._check(db, scope, action, actor)
        return actor

    def _audit_denial(self, scope, denied, batch=None):
        """Best-effort chained denial audit in its own transaction."""
        try:
            from qisha.modules.m12.ports import append_import_denial
            with self.connect() as db, db.transaction():
                try:
                    tenant, actor = self._bind(db, scope, "read", check=False)
                except _Denied:
                    tenant, actor = denied.actor
                if (tenant, actor) != denied.actor:
                    raise PermissionError
                append_import_denial(db, tenant, actor,
                                     denied.action if isinstance(denied.action, str) else "read",
                                     batch)
        except Exception as error:
            # Class name only: driver messages can carry row values.
            _LOGGER.error("import.denial_audit_failed %s", type(error).__name__)

    def _read_role(self, db, scope, action, actor):
        role = db.execute("""
            SELECT app.status_read_role(%s,%s,%s,%s,%s)
        """, (scope["program_id"], scope["cohort_id"], action[1], *actor)).fetchone()[0]
        try:
            allowed = role is not None and self.current(db, scope, action, actor) is True
        except PermissionError:
            allowed = False
        if not allowed:
            raise _Denied(actor, action)
        return role

    def _check(self, db, scope, action, actor):
        if isinstance(action, tuple) and action[1] in ("quarantine", "case", "trainees"):
            return self._read_role(db, scope, action, actor)
        try:
            allowed = (
                db.execute("SELECT app.import_actor()::text").fetchone()[0] == actor[1]
                and db.execute("SELECT app.import_scope_allowed(%s,%s,%s)",
                               (scope["program_id"], scope["cohort_id"], action == "commit")).fetchone()[0]
                and self.current(db, scope, action, actor) is True)
        except PermissionError:
            allowed = False
        if not allowed:
            raise _Denied(actor, action)

    def create(self, scope, template, key, destination=None):
        if not isinstance(key, str) or not key.strip():
            raise Conflict
        try:
            return self._create(scope, template, key, destination)
        except _Denied as denied:
            self._audit_denial(scope, denied)
            raise PermissionError from None

    def _create(self, scope, template, key, destination):
        from json import dumps
        from psycopg.types.json import Jsonb
        if destination is not None and self.verify_destination is None:
            spec = destination.get("validation") if isinstance(destination, dict) else None
            if not isinstance(spec, dict) or not {
                    "eligible", "instrument", "occurrences", "items",
                    "assessors", "bounds"} <= set(spec):
                raise Conflict
        with self.connect() as db, db.transaction():
            tenant, actor = self._bind(db, scope, "create", lock_key="create:" + key)
            if self.verify_destination is not None:
                bound = destination.get("scope") if isinstance(destination, dict) else None
                if (not isinstance(bound, dict) or bound.get("tenant_id") != tenant
                        or any(bound.get(field) != value for field, value in scope.items())):
                    raise PermissionError
                destination = self.verify_destination(db, tenant, actor, destination)
                if not destination:
                    raise PermissionError
            destination_digest = (sha256(dumps(destination, sort_keys=True,
                                               separators=(",", ":"), allow_nan=False).encode()).hexdigest()
                                  if destination is not None else None)
            digest = fingerprint([tenant, actor, scope, template, destination_digest], b"")
            token = sha256(key.encode()).hexdigest()
            old = db.execute('SELECT id,request_digest FROM "import".import_batch '
                             'WHERE tenant_id=%s AND creator=%s AND replay_key=%s',
                             (tenant, actor, token)).fetchone()
            if old:
                if old[1] != digest:
                    raise Conflict
                self._check(db, scope, "create", (tenant, actor))
                return str(old[0])
            definition = db.execute("SELECT content,digest FROM defs.import_template_version "
                                    "WHERE tenant_id=%s AND id=%s AND status='approved'",
                                    (tenant, template)).fetchone()
            if (not definition or definition[0].get("id") != template
                    or definition[0].get("status") != "approved"
                    or template_content_sha256(definition[0]) != definition[1]):
                raise Conflict
            batch = str(uuid4())
            db.execute('INSERT INTO "import".import_batch '
                       '(tenant_id,id,program_id,cohort_id,template_id,template_digest,creator,'
                       'replay_key,request_digest,destination,destination_digest) '
                       'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                       (tenant, batch, scope["program_id"], scope["cohort_id"], template,
                        definition[1], actor, token, digest,
                        Jsonb(destination) if destination is not None else None,
                        destination_digest))
            self.audit(db, "import.created", batch)
            self._check(db, scope, "create", (tenant, actor))
            return batch

    def upload(self, scope, resource, principal, purpose, media_type, reader, authorize, clock,
               *, review_ref=None, resolve_review=None):
        try:
            return self._upload(scope, resource, principal, purpose, media_type,
                                reader, authorize, clock, review_ref=review_ref,
                                resolve_review=resolve_review)
        except _Denied as denied:
            self._audit_denial(scope, denied, resource.resource_id)
            raise PermissionError from None

    def _upload(self, scope, resource, principal, purpose, media_type, reader, authorize, clock,
                *, review_ref=None, resolve_review=None):
        """Scope, principal and R10 resource come from server-side resolvers."""
        from types import SimpleNamespace
        from psycopg.types.json import Jsonb
        from .import_gate import upload_file, _resolve_verified_review

        # Phase 1 (short tx): authorize and learn the template byte cap.
        # The body is then read with no transaction or lock held, so a slow
        # client cannot block the tenant and a cancel can win mid-read.
        with self.connect() as db, db.transaction():
            tenant, actor = self._bind(db, scope, "upload")
            row = db.execute("""
                SELECT t.content FROM "import".import_batch b
                JOIN defs.import_template_version t
                ON (t.tenant_id,t.id)=(b.tenant_id,b.template_id)
                WHERE b.tenant_id=%s AND b.id=%s AND b.creator=%s AND t.status='approved'
                  AND b.program_id=%s AND b.cohort_id=%s
            """, (tenant, resource.resource_id, actor, scope["program_id"], scope["cohort_id"])).fetchone()
            if not row:
                raise PermissionError
            cap = row[0].get("max_bytes")
            if type(cap) is not int or cap < 0:
                raise Conflict
        body = reader(cap + 1)
        if type(body) is not bytes:
            raise Conflict
        reader = lambda limit: body[:limit]

        with self.connect() as db, db.transaction():
            tenant, actor = self._bind(db, scope, "upload")
            if ((tenant, actor) != (principal.tenant_id, principal.user_id)
                    or resource.tenant_id != tenant or resource.group_id is not None
                    or resource.program_id != scope["program_id"]
                    or resource.cohort_id != scope["cohort_id"]):
                raise PermissionError
            batch = resource.resource_id
            item = db.execute("""
                SELECT b.state,b.source_sha256,b.template_digest,t.content,t.digest,t.id::text,b.destination_digest
                FROM "import".import_batch b JOIN defs.import_template_version t
                ON (t.tenant_id,t.id)=(b.tenant_id,b.template_id)
                WHERE b.tenant_id=%s AND b.id=%s AND b.creator=%s AND b.program_id=%s
                AND b.cohort_id=%s AND t.status='approved'
            """, (tenant, batch, actor, resource.program_id, resource.cohort_id)).fetchone()
            if not item:
                raise PermissionError
            state, source, pinned, template, digest, version, destination_digest = item
            if (state not in ("awaiting_upload", "staged") or template.get("id") != version
                    or pinned != digest or digest != template_content_sha256(template)):
                raise Conflict
            from dataclasses import replace
            resource = replace(resource, state=state)
            replay = None
            binding = None

            def review(ref):
                return resolve_review(db, ref)

            def staging(**data):
                nonlocal replay, binding
                if data["template_sha256"] != pinned or data["template_version_id"] != version:
                    return False
                expected = data.get("expected_review")
                binding = expected
                if expected and not _resolve_verified_review(review, expected, clock()):
                    return False
                if state == "staged":
                    if source != data["source_sha256"]:
                        return False
                    replay = (batch, state)
                    return True
                db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 4))",
                           (tenant + ":source:" + resource.program_id + ":"
                            + resource.cohort_id + ":" + version + ":"
                            + data["source_sha256"],))
                existing = db.execute("""
                    SELECT id::text,state,creator::text,destination_digest FROM "import".import_batch WHERE tenant_id=%s
                    AND program_id=%s AND cohort_id=%s AND template_id=%s AND source_sha256=%s
                    AND state NOT IN ('discarded','expired','rejected')
                """, (tenant, resource.program_id, resource.cohort_id, version,
                      data["source_sha256"])).fetchone()
                if existing:
                    if existing[2] != actor or existing[3] != destination_digest:
                        raise Conflict
                    replay = existing[:2]
                    return True
                with db.cursor() as cur:
                    cur.executemany('INSERT INTO "import".source_record (tenant_id,batch_id,row_locator,cells) VALUES (%s,%s,%s,%s)',
                                    [(tenant, batch, i, Jsonb(row))
                                     for i, row in enumerate(data["rows"], 1)])
                changed = db.execute("""
                    UPDATE "import".import_batch SET state='staged', version=version+1,
                    source_sha256=%s, rows_read=%s, trailing_blanks=%s, header_order=%s
                    WHERE tenant_id=%s AND id=%s AND state='awaiting_upload'
                """, (data["source_sha256"], data["rows_read"], data["trailing_blanks"],
                      list(data["header_order"]), tenant, batch))
                if changed.rowcount != 1:
                    raise Conflict
                return True

            def authorize_current(**kwargs):
                return authorize(**{**kwargs, "resource": resource})

            result = upload_file(principal=principal, batch=replace(resource, state="awaiting_upload"),
                                 template=template,
                                 purpose=purpose, media_type=media_type, read_upload=reader,
                                 redaction_review_ref=review_ref, resolve_review=review,
                                 authorize_upload=authorize_current, writes=SimpleNamespace(staging=staging),
                                 as_of=clock())
            if result["status"] == 503:
                raise RuntimeError("upload unavailable")
            if result["status"] == 422 and state == "awaiting_upload":
                receipt = result["rejection"]
                changed = db.execute("""
                    UPDATE "import".import_batch SET state='rejected',version=version+1,
                    source_sha256=%s,rejection=%s WHERE tenant_id=%s AND id=%s
                """, (receipt["source_sha256"], Jsonb(receipt), tenant, batch))
                if changed.rowcount != 1:
                    raise Conflict
                self.audit(db, "import.rejected", batch)
                self._check(db, scope, "upload", (tenant, actor))
            if result["status"] == 201:
                if authorize(principal=principal, resource=resource, action="C",
                             purpose=purpose).decision != "permit":
                    raise PermissionError
                if replay:
                    self._check(db, scope, ("read", replay[0]), (tenant, actor))
                    if replay[0] != batch:
                        changed = db.execute("""
                            UPDATE "import".import_batch SET state='discarded',version=version+1,
                            reimport_of=%s,source_sha256=%s WHERE tenant_id=%s AND id=%s
                        """, (replay[0], result["source_sha256"], tenant, batch))
                        if changed.rowcount != 1:
                            raise Conflict
                    self.audit(db, "import.reimport_identical", batch)
                    result = {"status": 200, "id": replay[0], "state": _public_state(replay[1])}
                else:
                    self.audit(db, "import.staged", batch)
                if binding and not _resolve_verified_review(review, binding, clock()):
                    raise PermissionError
                self._check(db, scope, "upload", (tenant, actor))
            if result.get("state"):
                result = {**result, "state": _public_state(result["state"])}
            return result

    def command(self, scope, batch, action, version, counts, key, *, reason_code=None, reason_note=None):
        """Current authority must include fresh human step-up for commit."""
        try:
            return self._command(scope, batch, action, version, counts, key, reason_code, reason_note)
        except _Denied as denied:
            self._audit_denial(scope, denied, batch)
            raise PermissionError from None

    def _command(self, scope, batch, action, version, counts, key, reason_code, reason_note):
        from .lifecycle import Batch, cancel, request, Result
        from .reasons import import_reason
        if reason_code is not None or reason_note is not None:
            reason = {"code": reason_code}
            if reason_note is not None:
                reason["note"] = reason_note
            reason_code, reason_note = import_reason(action, reason)
        if not isinstance(key, str) or not key.strip() or action not in ("validate", "commit", "cancel"):
            raise Conflict
        with self.connect() as db, db.transaction():
            tenant, actor = self._bind(db, scope, action, lock_key="batch:" + str(batch))
            token = sha256(key.encode()).hexdigest()
            digest = fingerprint([scope, batch, action, version, counts, reason_code, reason_note], b"")
            row = db.execute("""
                SELECT state,version,validation FROM "import".import_batch
                WHERE tenant_id=%s AND id=%s AND program_id=%s AND cohort_id=%s AND creator=%s
            """, (tenant, batch, scope["program_id"], scope["cohort_id"], actor)).fetchone()
            if not row:
                raise PermissionError
            old = db.execute('SELECT digest,job_id::text FROM "import".command '
                             'WHERE tenant_id=%s AND actor=%s AND token=%s',
                             (tenant, actor, token)).fetchone()
            if old:
                if old[0] != digest:
                    raise Conflict
                self._check(db, scope, action, (tenant, actor))
                return old[1]
            if action in ("commit", "cancel") and (type(version) is not int or version != row[1]):
                raise Stale
            if action == "commit" and row[2] and counts != dict(row[2]["result"]["counts"]):
                raise Stale
            prior = Batch(row[0], row[1], Result(**row[2]["result"]) if row[2] else None)
            if action == "validate" and version is None:
                version = prior.version
            new = cancel(prior, version) if action == "cancel" else request(prior, action, version, counts)
            if new.job:
                db.execute("INSERT INTO core.job(tenant_id,id,cohort_id,type) VALUES (%s,%s,%s,%s)",
                           (tenant, new.job, scope["cohort_id"], "import." + action))
            changed = db.execute("""
                UPDATE "import".import_batch SET state=%s,version=%s,job_id=%s,requested_by=%s
                WHERE tenant_id=%s AND id=%s AND version=%s
            """, (new.state, new.version, new.job, actor, tenant, batch, version))
            if changed.rowcount != 1:
                raise Conflict
            db.execute('INSERT INTO "import".command VALUES (%s,%s,%s,%s,%s,%s)',
                       (tenant, actor, token, digest, batch, new.job))
            if reason_code is not None:
                self.audit(db, "import." + new.state, batch, reason=reason_code, note=reason_note)
            else:
                self.audit(db, "import." + new.state, batch)
            self._check(db, scope, action, (tenant, actor))
            return new.job

    def read(self, scope, batch=None, view="summary"):
        if view == "quarantine":
            return self.quarantine_cases(scope, batch)
        try:
            return self._read(scope, batch, view)
        except _Denied as denied:
            self._audit_denial(scope, denied, batch)
            raise PermissionError from None

    def _read(self, scope, batch=None, view="summary"):
        """Return only projections authorized by the transaction-bound scope port."""
        if view not in ("summary", "records", "diagnostics") or (view != "summary" and not batch):
            raise PermissionError
        with self.connect() as db, db.transaction():
            action = ("read", view, batch)
            tenant, actor = self._bind(db, scope, action)
            rows = db.execute("""
                SELECT b.id::text,b.state,b.version,b.template_id::text,t.code,b.source_sha256,
                       b.validation,b.rejection,b.reimport_of::text,b.rows_read,b.trailing_blanks,
                       b.job_id::text FROM "import".import_batch b
                JOIN defs.import_template_version t ON (t.tenant_id,t.id)=(b.tenant_id,b.template_id)
                WHERE b.tenant_id=%s AND b.program_id=%s AND b.cohort_id=%s
                AND b.creator=%s AND (%s::uuid IS NULL OR b.id=%s) ORDER BY b.id
            """, (tenant, scope["program_id"], scope["cohort_id"], actor, batch, batch)).fetchall()
            if batch and not rows:
                raise _Denied((tenant, actor), action)
            data = []
            for uid, state, version, template, code, source, validation, rejection, ref, n, blanks, job in rows:
                item = dict(id=uid, state=_public_state(state), version=version, template_version_id=template,
                            template_code=code, scope=scope, privacy_level="L2")
                if self.current(db, scope, ("detail", uid), (tenant, actor)) is True:
                    item.update(source_sha256=source, reimport_of=ref)
                    if rejection:
                        item["rejection"] = rejection
                    if job:
                        item["job"] = {"job_id": job, "state": db.execute(
                            "SELECT app.import_job_state(%s)", (job,)).fetchone()[0]}
                    if n is not None and self.current(db, scope, ("counts", uid), (tenant, actor)) is True:
                        item["rows"] = {"read": n, "materialized": n-blanks, "staged": n-blanks}
                        if validation and state in ("validated", "commit_pending", "committed", "commit_failed"):
                            item["fate_counts"] = dict(validation["result"]["counts"])
                elif view != "summary":
                    raise _Denied((tenant, actor), action)
                data.append(item)
            if view != "summary":
                data = []
                if state not in ("discarded", "expired", "rejected", "validating", "validation_failed") and validation:
                    if view == "diagnostics":
                        data = [dict(row_locator=locator, column_position=position, permitted_header=header,
                                     reason_code=reason, fate=fate, severity="error")
                                for locator, position, header, reason, fate in db.execute("""
                            SELECT row_locator,column_position,permitted_header,reason_code,fate
                            FROM "import".row_diagnostic
                            WHERE tenant_id=%s AND batch_id=%s ORDER BY row_locator
                        """, (tenant, batch))]
                        self._check(db, scope, action, (tenant, actor))
                        return data
                    fates = validation["result"]["fates"]
                    for rid, locator, cells in db.execute("""
                        SELECT id::text,row_locator,cells FROM "import".source_record
                        WHERE tenant_id=%s AND batch_id=%s ORDER BY row_locator
                    """, (tenant, batch)):
                        fate = fates[locator-1]
                        if fate != "duplicate_collapsed":
                            data.append(dict(id=rid, row_locator=locator, permitted_cells=cells, status=fate))
            self._check(db, scope, action, (tenant, actor))
            return data[0] if batch and view == "summary" else data

    def read_job(self, scope, job):
        """API-M-10 for the job actor; an unknown and a foreign job look the same."""
        try:
            with self.connect() as db, db.transaction():
                action = ("read", "job", job)
                tenant, actor = self._bind(db, scope, action)
                row = db.execute("""
                    SELECT b.id::text,s.type,s.state,s.attempts,s.max_attempts,s.outcome_code
                    FROM "import".command c
                    JOIN "import".import_batch b ON (b.tenant_id,b.id)=(c.tenant_id,c.batch_id)
                    CROSS JOIN LATERAL app.import_job_status(c.job_id) s
                    WHERE c.tenant_id=%s AND c.actor=%s AND c.job_id=%s
                      AND b.program_id=%s AND b.cohort_id=%s
                """, (tenant, actor, job, scope["program_id"], scope["cohort_id"])).fetchone()
                if not row or row[1] is None:
                    raise _Denied((tenant, actor), action)
                self._check(db, scope, action, (tenant, actor))
                batch, kind, state, attempts, bound, outcome = row
                return {"job_id": job, "type": kind, "state": state, "attempts": attempts,
                        "max_attempts": bound, "outcome_code": outcome, "resource_id": batch}
        except _Denied as denied:
            self._audit_denial(scope, denied)
            raise PermissionError from None

    def _cases(self, db, scope, tenant, *, batch=None, case=None,
               after=None, limit=201, status_only=False):
        # All fields come from one statement, so revalidation can replace
        # a whole projection without mixing case and record generations.
        rows = db.execute("""
            SELECT c.id::text,c.state,c.batch_id::text,c.conceptual_key_sha256,
                   c.decision,c.version,CASE WHEN NOT %s THEN ARRAY(
                       SELECT sr.id::text FROM "import".quarantine_case_record q
                       JOIN "import".source_record sr
                         ON (sr.tenant_id,sr.batch_id,sr.row_locator)
                          = (q.tenant_id,q.batch_id,q.row_locator)
                       WHERE (q.tenant_id,q.case_id,q.batch_id)=(c.tenant_id,c.id,c.batch_id)
                       ORDER BY q.row_locator) END
            FROM "import".quarantine_case c
            JOIN "import".import_batch b
              ON (b.tenant_id,b.id)=(c.tenant_id,c.batch_id)
            WHERE c.tenant_id=%s AND b.program_id=%s AND b.cohort_id=%s
              AND (%s::uuid IS NULL OR c.batch_id=%s)
              AND (%s::uuid IS NULL OR c.id=%s)
              AND (%s::uuid IS NULL OR c.id>%s)
              AND b.state IN ('validated','commit_pending','committed','commit_failed')
            ORDER BY c.id LIMIT %s
        """, (status_only, tenant, scope["program_id"], scope["cohort_id"],
              batch, batch, case, case, after, after, limit))
        fields = ("id", "state", "batch_id", "conceptual_key_sha256",
                  "decision", "version", "record_ids")
        if status_only:
            fields = fields[:2]
        return [dict(zip(fields, row)) for row in rows]

    def quarantine_cases(self, scope, batch, limit=201, after=None):
        action = ("read", "quarantine", batch)
        try:
            with self.connect() as db, db.transaction():
                actor = self._bind(db, scope, action)
                tenant = actor[0]
                if not db.execute("""
                    SELECT 1 FROM "import".import_batch
                    WHERE tenant_id=%s AND id=%s AND program_id=%s AND cohort_id=%s
                """, (tenant, batch, scope["program_id"], scope["cohort_id"])).fetchone():
                    raise _Denied(actor, action)
                role = self._read_role(db, scope, action, actor)
                data = self._cases(db, scope, tenant, batch=batch, after=after,
                                   limit=limit, status_only=role == "TrainingManager")
                self._check(db, scope, action, actor)
                return data
        except _Denied as denied:
            self._audit_denial(scope, denied, batch)
            raise PermissionError from None

    def read_case(self, scope, case):
        """API-I-11 returns the current scoped case and an opaque record list."""
        action = ("read", "case", case)
        try:
            with self.connect() as db, db.transaction():
                actor = self._bind(db, scope, action)
                data = self._cases(db, scope, actor[0], case=case, limit=1)
                if not data:
                    raise _Denied(actor, action)
                self._check(db, scope, action, actor)
                return data[0]
        except _Denied as denied:
            self._audit_denial(scope, denied)
            raise PermissionError from None

    def escalate_case(self, scope, case, command, *, proof, csrf):
        """Execute the restricted disposable I-13 command on the bound request."""
        from .quarantine import QuarantineError

        action = ("read", "case", case)
        with self.connect() as db, db.transaction():
            self._bind(db, scope, action)
            result = db.execute(
                "SELECT app.quarantine_escalate(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (proof, csrf, scope["program_id"], scope["cohort_id"], case, command.version,
                 command.reason_code, command.reason_note, command.replay_key),
            ).fetchone()[0]
            code = result.get("code")
            if code in {"forbidden", "not_found"}:
                raise PermissionError
            if code:
                status, public_code = {
                    "unauthenticated": (401, "unauthenticated"),
                    "csrf_rejected": (403, "csrf_rejected"),
                    "invalid_request": (422, "validation_failed"),
                    "version_conflict": (412, "precondition_failed"),
                    "state_conflict": (409, "state_conflict"),
                    "idempotency_conflict": (409, "idempotency_key_reused"),
                }.get(code, (503, "unavailable"))
                raise QuarantineError(status, public_code)
            return result

    def trainees(self, scope, prefix=None, limit=200, after=None):
        """P-15 projects pseudonyms from the current frozen roster in scope."""
        if (not 1 <= limit <= 201 or (prefix is not None and not 3 <= len(prefix) <= 64)
                or (after is not None and not 1 <= len(after) <= 512)):
            raise ValueError
        action = ("read", "trainees")
        try:
            with self.connect() as db, db.transaction():
                actor = self._bind(db, scope, action)
                rows = db.execute("""
                    SELECT DISTINCT t.id::text,t.pseudo_id
                    FROM core.trainee_in_program t
                    JOIN core.roster_membership m
                      ON (m.tenant_id,m.program_id,m.trainee_id)
                       = (t.tenant_id,t.program_id,t.id)
                    WHERE t.tenant_id=%s AND t.program_id=%s
                      AND EXISTS (SELECT FROM core.roster_version rv
                                  WHERE (rv.tenant_id,rv.program_id,rv.id)
                                          = (m.tenant_id,m.program_id,m.roster_id)
                                    AND rv.cohort_id=%s AND rv.frozen_at IS NOT NULL)
                      AND (%s::text IS NULL OR starts_with(t.pseudo_id,%s))
                      AND (%s::text IS NULL OR t.pseudo_id > %s)
                    ORDER BY t.pseudo_id LIMIT %s
                """, (actor[0], scope["program_id"], scope["cohort_id"],
                      prefix, prefix, after, after, limit)).fetchall()
                self._check(db, scope, action, actor)
                return [dict(id=uid, program_id=scope["program_id"], trainee_pseudo_id=pseudo)
                        for uid, pseudo in rows]
        except _Denied as denied:
            self._audit_denial(scope, denied)
            raise PermissionError from None
