"""Transactional cohort import adapter for the disposable synthetic profile."""
from hashlib import sha256
from uuid import uuid4

from .import_gate import template_content_sha256
from .lifecycle import Conflict, fingerprint


class Stale(Conflict):
    pass


class _Denied(PermissionError):
    def __init__(self, actor, action):
        super().__init__("import access denied")
        self.actor = actor
        self.action = action


def _public_state(state):
    """Map internal states to the approved OpenAPI vocabulary.

    ``staged`` is not an approved OpenAPI batch state (recorded conflict);
    externally a staged batch is still awaiting validation, so it is
    reported as ``awaiting_upload`` until validation starts.
    """
    return {"staged": "awaiting_upload",
            "validation_failed": "commit_failed"}.get(state, state)


class Store:
    """Authority binds the current M01 proof and locks M02 scope until commit.

    Both authority and the mandatory M12 audit writer use the supplied transaction.
    """

    def __init__(self, connect, authority, audit, current):
        self.current = current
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
            try:
                self._check(db, scope, action, actor)
            except PermissionError:
                raise _Denied(actor, action) from None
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
                    return
                append_import_denial(db, tenant, actor,
                                     denied.action if isinstance(denied.action, str) else "read",
                                     batch)
        except Exception:
            pass

    def _check(self, db, scope, action, actor):
        if (db.execute("SELECT app.import_actor()::text").fetchone()[0] != actor[1]
                or self.current(db, scope, action, actor) is not True):
            raise PermissionError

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
        if destination is not None:
            spec = destination.get("validation") if isinstance(destination, dict) else None
            if not isinstance(spec, dict) or not {
                    "eligible", "instrument", "occurrences", "items",
                    "assessors", "bounds"} <= set(spec):
                raise Conflict
        destination_digest = (sha256(dumps(destination, sort_keys=True,
                                           separators=(",", ":")).encode()).hexdigest()
                              if destination is not None else None)
        with self.connect() as db, db.transaction():
            tenant, actor = self._bind(db, scope, "create", lock_key="create:" + key)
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
            """, (tenant, resource.resource_id, actor)).fetchone()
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
                SELECT b.state,b.source_sha256,b.template_digest,t.content,t.digest,t.id::text
                FROM "import".import_batch b JOIN defs.import_template_version t
                ON (t.tenant_id,t.id)=(b.tenant_id,b.template_id)
                WHERE b.tenant_id=%s AND b.id=%s AND b.creator=%s AND b.program_id=%s
                AND b.cohort_id=%s AND t.status='approved'
            """, (tenant, batch, actor, resource.program_id, resource.cohort_id)).fetchone()
            if not item:
                raise PermissionError
            state, source, pinned, template, digest, version = item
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
                    SELECT id::text,state FROM "import".import_batch WHERE tenant_id=%s
                    AND program_id=%s AND cohort_id=%s AND template_id=%s AND source_sha256=%s
                    AND state NOT IN ('discarded','expired','rejected')
                """, (tenant, resource.program_id, resource.cohort_id, version,
                      data["source_sha256"])).fetchone()
                if existing:
                    replay = existing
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
                      Jsonb(data.get("header_order") or []), tenant, batch))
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

    def command(self, scope, batch, action, version, counts, key):
        """Current authority must include fresh human step-up for commit."""
        try:
            return self._command(scope, batch, action, version, counts, key)
        except _Denied as denied:
            self._audit_denial(scope, denied, batch)
            raise PermissionError from None

    def _command(self, scope, batch, action, version, counts, key):
        from .lifecycle import Batch, cancel, request, Result
        if not isinstance(key, str) or not key.strip() or action not in ("validate", "commit", "cancel"):
            raise Conflict
        with self.connect() as db, db.transaction():
            tenant, actor = self._bind(db, scope, action, lock_key="batch:" + str(batch))
            token = sha256(key.encode()).hexdigest()
            digest = fingerprint([scope, batch, action, version, counts], b"")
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
                db.execute("INSERT INTO core.job(tenant_id,id,cohort_id) VALUES (%s,%s,%s)",
                           (tenant, new.job, scope["cohort_id"]))
            changed = db.execute("""
                UPDATE "import".import_batch SET state=%s,version=%s,job_id=%s,requested_by=%s
                WHERE tenant_id=%s AND id=%s AND version=%s
            """, (new.state, new.version, new.job, actor, tenant, batch, version))
            if changed.rowcount != 1:
                raise Conflict
            db.execute('INSERT INTO "import".command VALUES (%s,%s,%s,%s,%s,%s)',
                       (tenant, actor, token, digest, batch, new.job))
            self.audit(db, "import." + new.state, batch)
            self._check(db, scope, action, (tenant, actor))
            return new.job

    def read(self, scope, batch=None, view="summary"):
        try:
            return self._read(scope, batch, view)
        except _Denied as denied:
            self._audit_denial(scope, denied, batch)
            raise PermissionError from None

    def _read(self, scope, batch=None, view="summary"):
        """Return only projections authorized by the transaction-bound scope port."""
        if view not in ("summary", "records", "diagnostics", "quarantine") or (view != "summary" and not batch):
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
                AND (%s::uuid IS NULL OR b.id=%s) ORDER BY b.id
            """, (tenant, scope["program_id"], scope["cohort_id"], batch, batch)).fetchall()
            if batch and not rows:
                raise PermissionError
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
                    raise PermissionError
                data.append(item)
            if view == "quarantine":
                if state not in ("validated", "commit_pending", "committed",
                                 "commit_failed"):
                    data = []
                    self._check(db, scope, action, (tenant, actor))
                    return data
                data = [dict(id=case, batch_id=batch,
                             state=state,
                             decision=decision, version=case_version,
                             record_ids=[str(r[0]) for r in db.execute("""
                                 SELECT sr.id FROM "import".quarantine_case_record q
                                 JOIN "import".source_record sr
                                   ON (sr.tenant_id,sr.batch_id,sr.row_locator)
                                    = (q.tenant_id,q.batch_id,q.row_locator)
                                 WHERE q.tenant_id=%s AND q.case_id=%s
                                 ORDER BY q.row_locator""", (tenant, case))])
                        for case, key, state, decision, case_version in db.execute("""
                            SELECT id::text,conceptual_key_sha256,state,decision,version
                            FROM "import".quarantine_case
                            WHERE tenant_id=%s AND batch_id=%s ORDER BY id""",
                            (tenant, batch))]
            elif view != "summary":
                data = []
                if state not in ("discarded", "expired", "rejected", "validating") and validation:
                    fates = validation["result"]["fates"]
                    stored_diagnostics = {
                        row.get("row_locator"): row
                        for row in validation.get("diagnostics", [])
                        if isinstance(row, dict)}
                    for rid, locator, cells in db.execute("""
                        SELECT id::text,row_locator,cells FROM "import".source_record
                        WHERE tenant_id=%s AND batch_id=%s ORDER BY row_locator
                    """, (tenant, batch)):
                        fate = fates[locator-1]
                        if view == "records" and fate != "duplicate_collapsed":
                            data.append(dict(id=rid, row_locator=locator, permitted_cells=cells, status=fate))
                        if view == "diagnostics" and fate != "accepted":
                            diagnostic = stored_diagnostics.get(
                                locator, {})
                            data.append(dict(
                                row_locator=locator,
                                column_position=diagnostic.get(
                                    "column_position"),
                                permitted_header=diagnostic.get(
                                    "permitted_header"),
                                reason_code=validation["reasons"][locator-1],
                                fate=fate, severity="error"))
            self._check(db, scope, action, (tenant, actor))
            return data[0] if batch and view == "summary" else data


    def read_case(self, scope, case):
        """API-I-11 scoped quarantine case read (no S1 write path)."""
        try:
            with self.connect() as db, db.transaction():
                tenant, actor = self._bind(db, scope, ("read", "quarantine", case))
                row = db.execute("""
                    SELECT c.id::text,c.batch_id::text,c.conceptual_key_sha256,
                           c.state,c.decision,c.version
                    FROM "import".quarantine_case c
                    JOIN "import".import_batch b
                      ON (b.tenant_id,b.id)=(c.tenant_id,c.batch_id)
                    WHERE c.tenant_id=%s AND c.id=%s AND b.program_id=%s
                      AND b.cohort_id=%s
                      AND b.state IN ('validated','commit_pending',
                                      'committed','commit_failed')""",
                    (tenant, case, scope["program_id"], scope["cohort_id"])).fetchone()
                if not row:
                    raise PermissionError
                records = [dict(id=str(r[0]), row_locator=r[1], status=r[2],
                                reason_code=r[3]) for r in db.execute("""
                    SELECT sr.id,q.row_locator,e.status,e.reason_code
                    FROM "import".quarantine_case_record q
                    JOIN "import".source_record sr
                      ON (sr.tenant_id,sr.batch_id,sr.row_locator)
                       = (q.tenant_id,q.batch_id,q.row_locator)
                    LEFT JOIN LATERAL (
                        SELECT status,reason_code FROM "import".record_status_event
                        WHERE tenant_id=q.tenant_id AND batch_id=q.batch_id
                          AND row_locator=q.row_locator
                        ORDER BY version DESC LIMIT 1) e ON true
                    WHERE q.tenant_id=%s AND q.case_id=%s
                    ORDER BY q.row_locator""", (tenant, case))]
                self._check(db, scope, ("read", "quarantine", case), (tenant, actor))
                return dict(id=row[0], batch_id=row[1],
                            state=row[3],
                            decision=row[4], version=row[5], records=records)
        except _Denied as denied:
            self._audit_denial(scope, denied)
            raise PermissionError from None

    def trainees(self, scope, prefix=None, limit=200, after=None):
        """API-P-15 pseudonymous trainees with separated record statuses."""
        from .statuses import trainee_view
        try:
            with self.connect() as db, db.transaction():
                tenant, actor = self._bind(db, scope, ("read", "trainees"))
                rows = db.execute("""
                    SELECT t.id::text,t.pseudo_id,
                           bool_or(m.eligible) AS eligible
                    FROM core.trainee_in_program t
                    JOIN core.roster_membership m
                      ON (m.tenant_id,m.program_id,m.trainee_id)
                       = (t.tenant_id,t.program_id,t.id)
                    JOIN core.roster_version rv
                      ON (rv.tenant_id,rv.id)=(m.tenant_id,m.roster_id)
                     AND rv.frozen_at IS NOT NULL
                     AND rv.version=(SELECT max(version) FROM core.roster_version
                                     WHERE tenant_id=rv.tenant_id
                                       AND cohort_id=rv.cohort_id
                                       AND frozen_at IS NOT NULL)
                    WHERE t.tenant_id=%s AND t.program_id=%s AND rv.cohort_id=%s
                      AND (%s::text IS NULL OR starts_with(t.pseudo_id, %s))
                      AND (%s::text IS NULL OR t.pseudo_id > %s)
                    GROUP BY t.id,t.pseudo_id ORDER BY t.pseudo_id LIMIT %s""",
                    (tenant, scope["program_id"], scope["cohort_id"],
                     prefix, prefix, after, after, limit)).fetchall()
                events = {}
                for pseudo, occasion, status, reason in db.execute("""
                    SELECT sr.cells->>'trainee_pseudo_id',
                           sr.cells->>'occasion',e.status,e.reason_code
                    FROM "import".record_status_event e
                    JOIN "import".source_record sr
                      ON (sr.tenant_id,sr.batch_id,sr.row_locator)
                       = (e.tenant_id,e.batch_id,e.row_locator)
                    JOIN "import".import_batch b
                      ON (b.tenant_id,b.id)=(e.tenant_id,e.batch_id)
                    WHERE e.tenant_id=%s AND b.program_id=%s AND b.cohort_id=%s
                      AND b.state IN ('validated','commit_pending','committed')
                      AND b.id=(SELECT id FROM "import".import_batch
                                WHERE tenant_id=b.tenant_id
                                  AND program_id=b.program_id
                                  AND cohort_id=b.cohort_id
                                  AND state IN ('validated','commit_pending','committed')
                                ORDER BY created_seq DESC LIMIT 1)
                      AND e.version=(SELECT max(version)
                                     FROM "import".record_status_event
                                     WHERE tenant_id=e.tenant_id
                                       AND batch_id=e.batch_id
                                       AND row_locator=e.row_locator)""",
                    (tenant, scope["program_id"], scope["cohort_id"])):
                    events.setdefault(pseudo, []).append(
                        {"occasion": occasion, "status": status,
                         "reason_code": reason})
                self._check(db, scope, ("read", "trainees"), (tenant, actor))
                return [dict(id=uid, program_id=scope["program_id"],
                             trainee_pseudo_id=pseudo, eligible=bool(eligible),
                             **trainee_view(events.get(pseudo, [])))
                        for uid, pseudo, eligible in rows]
        except _Denied as denied:
            self._audit_denial(scope, denied)
            raise PermissionError from None
