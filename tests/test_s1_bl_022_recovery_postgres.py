"""L2 synthetic PostgreSQL contracts for W04-02 §21.1 and W04-03 §7.3.1.

The Batch 3 migration and handler factory are the storage integration seams.
Test SQL provisions only prerequisites and observes committed state. HTTP
requests must create and consume their own recovery rows and success audits.
"""

import json
import os
import re
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from hmac import digest
from pathlib import Path
from traceback import extract_tb
from secrets import token_bytes, token_urlsafe
from threading import Barrier
from time import monotonic, sleep

import test_s1_bl_022_recovery as batch1
import test_s1_bl_022_recovery_batch2 as batch2


DATABASE = "qisha_s1_bl_022_batch3_test"
CLUSTER = "qisha_s1_bl_022_batch3_disposable"
ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "infra/local/004_s1_bl_022_recovery.sql"
TENANT = batch1.TENANT_A
OTHER_TENANT = batch1.TENANT_B
LOOKUP = "qisha_batch3_lookup"
SUBJECT = batch1.SUBJECT
PROOF_ID = batch1.synthetic_id("batch-3-proof")
SESSION_IDS = tuple(batch1.synthetic_id(f"batch-3-session-{n}") for n in range(2))
REDEEMED = batch2.REDEEMED_EVENT


def dsn(user="postgres"):
    return (f"host=127.0.0.1 port={os.environ['QISHA_BATCH3_PGPORT']} "
            f"dbname={DATABASE} user={user} connect_timeout=5")


def tenant_login(tenant):
    return "qisha_b3_t_" + tenant.replace("-", "")


def service(fixture, verifier_key):
    from qisha.modules.m02.recovery_postgres import create_postgres_recovery_handler

    return create_postgres_recovery_handler(
        discovery_dsn=dsn(LOOKUP), system_id=os.environ["QISHA_BATCH3_SYSTEM_ID"],
        tenant_dsns={tenant: dsn(tenant_login(tenant)) for tenant in (TENANT, OTHER_TENANT)},
        allowed_origins={batch1.ORIGIN}, verifier_key=verifier_key, sessions=fixture.sessions,
        clock=lambda: fixture.now,
        current_authority=lambda tenant, user: fixture.authorities.get((tenant, user)),
        decision_reason_codes={batch1.DECISION_REASON, batch2.REVOKE_REASON},
        request_ttl=batch1.REQUEST_TTL, hash_password=batch2.fixture_digest,
    )


def issue(fixture, receipt):
    return fixture._send(
        "POST", f"{batch1.REQUEST_PATH}/{receipt}/issue", fixture.requester,
        headers={"Idempotency-Key": batch2.ISSUE_KEY},
    )


def restart_and_replay():
    receipt, key = json.load(sys.stdin)
    fixture = batch1.RecoveryContractTests()
    fixture.setUp()
    fixture.handler = service(fixture, bytes.fromhex(key))
    fixture.requester = fixture._step_up(fixture.requester)
    json.dump(issue(fixture, receipt), sys.stdout)


@unittest.skipUnless(os.getenv("QISHA_BATCH3_POSTGRES") == "1", "requires Batch 3 PostgreSQL")
class PostgresRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.psql = Path(os.getenv("QISHA_BATCH3_PSQL", ""))
        port = os.getenv("QISHA_BATCH3_PGPORT", "")
        system_id = os.getenv("QISHA_BATCH3_SYSTEM_ID", "")
        passfile = Path(os.getenv("PGPASSFILE", ""))
        if (not cls.psql.is_absolute() or not cls.psql.is_file()
                or not re.fullmatch(r"[1-9][0-9]{0,4}", port)
                or not 1 <= int(port) <= 65535 or port == "5432"
                or not re.fullmatch(r"[1-9][0-9]{0,19}", system_id)
                or not passfile.is_absolute() or not passfile.is_file()
                or passfile.resolve().is_relative_to(ROOT)):
            raise RuntimeError("BLOCKED: configure the dedicated loopback cluster using the Batch 3 runner")

        cls.pg_env = {key: value for key, value in os.environ.items()
                      if not key.upper().startswith("PG")}
        cls.pg_env.update(PGPASSFILE=str(passfile), PGCLIENTENCODING="UTF8")
        identity = cls.query("""
            SELECT current_database(), inet_server_addr(), inet_server_port(),
                   current_setting('cluster_name'), system_identifier
            FROM pg_control_system();
        """)
        if identity.strip() != f"{DATABASE}|127.0.0.1|{port}|{CLUSTER}|{system_id}":
            raise RuntimeError("BLOCKED: Batch 3 PostgreSQL cluster identity mismatch")
        if MIGRATION.is_file():
            cls.query(MIGRATION.read_text(encoding="utf-8"), single_transaction=True)
            roles = {LOOKUP: "qisha_batch3_discovery",
                     tenant_login(TENANT): "qisha_batch3_tenant",
                     tenant_login(OTHER_TENANT): "qisha_batch3_tenant"}
            with passfile.open("a", encoding="ascii") as stream:
                for login, group in roles.items():
                    password = token_bytes(32).hex()
                    cls.query(f"CREATE ROLE {login} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB "
                              f"NOBYPASSRLS IN ROLE {group} PASSWORD '{password}';")
                    stream.write(f"127.0.0.1:{port}:{DATABASE}:{login}:{password}\n")

    @classmethod
    def query(cls, sql, *, params=None, single_transaction=False):
        command = [str(cls.psql), "-X", "-w", "-qAt", "-d", dsn(), "-v", "ON_ERROR_STOP=1"]
        if single_transaction:
            command.append("-1")
        for name, value in (params or {}).items():
            command.extend(("-v", f"{name}={value}"))
        result = subprocess.run(
            [*command, "-f", "-"], input=sql, capture_output=True, text=True,
            encoding="utf-8", env=cls.pg_env, timeout=25, check=False,
        )
        if result.returncode:
            raise RuntimeError(f"Batch 3 PostgreSQL statement failed (psql exit {result.returncode})")
        return result.stdout

    def setUp(self):
        self.assertTrue(MIGRATION.is_file(), "RED: Batch 3 PostgreSQL recovery migration is missing")
        self.key = token_bytes(32)
        self.old_password = token_urlsafe(24)
        self.new_password = token_urlsafe(24)
        self.proof, self.context, self.csrf = (token_urlsafe(24) for _ in range(3))
        self.fixture = batch1.RecoveryContractTests()
        self.fixture.setUp()
        self.epoch = self.fixture.identities[TENANT, SUBJECT].auth_epoch
        self.params = {
            "tenant": TENANT, "other": OTHER_TENANT, "subject": SUBJECT, "program": batch1.PROGRAM_A,
            "epoch": self.epoch, "now": batch1.NOW.isoformat(),
            "activation_id": batch1.synthetic_id("batch-3-first-activation"),
            "activation_time": (batch1.NOW - timedelta(days=30)).isoformat(),
            "password_hash": batch2.fixture_digest(self.old_password),
            "session_a": SESSION_IDS[0], "session_b": SESSION_IDS[1],
            "unrelated": batch1.synthetic_id("same-tenant-unrelated-subject"),
            "unrelated_session": batch1.synthetic_id("same-tenant-unrelated-session"),
            "unrelated_hash": sha256(token_bytes(32)).hexdigest(),
            "other_session_hash": sha256(token_bytes(32)).hexdigest(),
            "session_hash_a": sha256(token_bytes(32)).hexdigest(),
            "session_hash_b": sha256(token_bytes(32)).hexdigest(),
        }
        self.query("""
            TRUNCATE auth.recovery_proof, auth.idempotency_receipt,
                     auth.recovery_verifier, auth.recovery_request,
                     core.session, core.user_account, audit.event;
            INSERT INTO core.user_account
                (tenant_id, id, scope_ref, account_version, auth_epoch, password_hash,
                 first_activation_ref, first_activation_version, first_activation_at,
                 institutional_delivery_approved)
            VALUES (:'tenant', :'subject', jsonb_build_object('program_id', :'program'),
                    3, :'epoch', :'password_hash', :'activation_id', 1, :'activation_time', true),
                   (:'other', :'subject', jsonb_build_object('program_id', :'program'),
                    3, :'epoch', :'password_hash', :'activation_id', 1, :'activation_time', true),
                   (:'tenant', :'unrelated', jsonb_build_object('program_id', :'program'),
                    3, :'epoch', :'password_hash', :'activation_id', 1, :'activation_time', true);
            INSERT INTO core.session (tenant_id, id, user_id, token_sha256, auth_epoch)
            VALUES (:'tenant', :'session_a', :'subject', :'session_hash_a', :'epoch'),
                   (:'tenant', :'session_b', :'subject', :'session_hash_b', :'epoch'),
                   (:'other', :'session_a', :'subject', :'other_session_hash', :'epoch'),
                   (:'tenant', :'unrelated_session', :'unrelated', :'unrelated_hash', :'epoch');
        """, params=self.params, single_transaction=True)
        self.fixture.handler = service(self.fixture, self.key)

        self.receipt = self.fixture._pending()
        reviewer = self.fixture._step_up(self.fixture._sign_in(TENANT, batch1.REVIEWER_A))
        etag = self.fixture._review_etag(self.receipt, reviewer)
        self.fixture._assert_receipt(
            self.fixture._decide(self.receipt, reviewer, etag=etag), 200, self.receipt, "approved",
        )
        self.fixture.requester = self.fixture._step_up(self.fixture.requester)
        status, headers, body = issue(self.fixture, self.receipt)
        self.assertEqual(status, 201)
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertTrue(isinstance(body.get("code"), str) and body["code"])
        self.code = body["code"]
        self.expiry = body["expires_at"]
        self.params.update(receipt=self.receipt, proof_id=PROOF_ID)
        self.query("""
            INSERT INTO auth.recovery_proof
                (tenant_id, id, request_ref, subject_ref, scope_ref, context_digest,
                 keyed_verifier, csrf_digest, proof_key_version, origin_binding,
                 purpose, authority_epoch, issued_at, expires_at)
            VALUES (:'tenant', :'proof_id', :'receipt', :'subject',
                    jsonb_build_object('program_id', :'program'), :'context_digest',
                    :'keyed_verifier', :'csrf_digest', 1, :'origin',
                    'recovery_code', :'epoch', :'now', :'expiry');
        """, params={**self.params,
                     "context_digest": digest(self.key, f"A-22/context/{self.context}".encode(), "sha256").hex(),
                     "keyed_verifier": self.proof_digest("proof", self.proof),
                     "csrf_digest": self.proof_digest("csrf", self.csrf),
                     "origin": batch1.ORIGIN, "expiry": body["expires_at"]})

    def proof_digest(self, field, value):
        material = f"A-22/{field}/{TENANT}/{self.receipt}/{value}".encode("utf-8")
        return digest(self.key, material, "sha256").hex()

    def redeem(self, handler, password, *, header_overrides=None, receipt=None, body_overrides=None):
        return handler("POST", f"{batch1.REQUEST_PATH}/{receipt or self.receipt}/redeem", {
            "Accept-Language": "en", "Content-Type": "application/json",
            "Cookie": f"__Host-Qisha-Recovery={self.context}", "Origin": batch1.ORIGIN,
            "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": self.csrf,
            **(header_overrides or {}),
        }, {"code": self.code, "institutional_proof": self.proof, "new_password": password,
            **(body_overrides or {})})

    def snapshot(self):
        # Each call opens a fresh observer connection. One statement sees one
        # committed version of all rows. xmin records the transaction that wrote each row.
        return json.loads(self.query("""
            SELECT jsonb_build_object(
                'account', (SELECT jsonb_build_array(password_hash, account_version, auth_epoch,
                                                     xmin::text)
                            FROM core.user_account WHERE tenant_id = :'tenant' AND id = :'subject'),
                'sessions', (SELECT jsonb_agg(jsonb_build_array(id, revoked_at IS NOT NULL, xmin::text)
                                              ORDER BY id)
                             FROM core.session WHERE tenant_id = :'tenant' AND user_id = :'subject'),
                'request', (SELECT jsonb_build_array(state, audit_ref, xmin::text)
                            FROM auth.recovery_request WHERE tenant_id = :'tenant' AND id = :'receipt'),
                'code', (SELECT jsonb_build_array(consumed_at IS NOT NULL, xmin::text)
                         FROM auth.recovery_verifier
                         WHERE tenant_id = :'tenant' AND recovery_request_id = :'receipt'),
                'proof', (SELECT jsonb_build_array(consumed_at IS NOT NULL, xmin::text)
                          FROM auth.recovery_proof WHERE tenant_id = :'tenant' AND id = :'proof_id'),
                'successes', (SELECT coalesce(jsonb_agg(jsonb_build_array(id, xmin::text)), '[]')
                              FROM audit.event WHERE tenant_id = :'tenant' AND resource_ref = :'receipt'
                                AND event_type = 'user.recovery_redeemed' AND outcome = 'succeeded'),
                'issue_count', (SELECT count(*) FROM audit.event WHERE tenant_id = :'tenant'
                                  AND resource_ref = :'receipt' AND event_type = 'user.recovery_issued'
                                  AND outcome = 'succeeded')
            );
        """, params=self.params))

    def assert_issued(self, state):
        self.assertTrue(state["account"][0] == batch2.fixture_digest(self.old_password))
        self.assertEqual(state["account"][1:3], [3, self.epoch])
        self.assertEqual([row[:2] for row in state["sessions"]],
                         [[identifier, False] for identifier in sorted(SESSION_IDS)])
        self.assertEqual(state["request"][0], "issued")
        self.assertIs(state["code"][0], False)
        self.assertIs(state["proof"][0], False)
        self.assertEqual(state["successes"], [])
        self.assertEqual(state["issue_count"], 1)

    def assert_committed(self, state, password):
        self.assertTrue(state["account"][0] == batch2.fixture_digest(password))
        self.assertEqual(state["account"][1:3], [4, self.epoch + 1])
        self.assertEqual([row[:2] for row in state["sessions"]],
                         [[identifier, True] for identifier in sorted(SESSION_IDS)])
        self.assertEqual(state["request"][0], "redeemed")
        self.assertIs(state["code"][0], True)
        self.assertIs(state["proof"][0], True)
        self.assertEqual(len(state["successes"]), 1)
        audit_ref, transaction = state["successes"][0]
        self.assertEqual(state["request"][1], audit_ref)
        self.assertEqual(state["issue_count"], 1)
        rows = [state["account"], *state["sessions"], state["request"], state["code"], state["proof"]]
        self.assertEqual({row[-1] for row in rows}, {transaction}, "writes must share the success transaction")

    def assert_redeemed(self, response):
        status, headers, body = response
        self.assertEqual(status, 200)
        headers = {name.lower(): value for name, value in headers.items()}
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertNotIn("set-cookie", headers)
        self.assertTrue(body == {"state": "redeemed"}, "expected the closed redemption receipt")

    def test_redeem_commits_credentials_sessions_verifiers_and_audit_together(self):
        self.assert_issued(self.snapshot())
        self.assert_redeemed(self.redeem(self.fixture.handler, self.new_password))
        self.assert_committed(self.snapshot(), self.new_password)

    def test_database_audit_failure_rolls_back_and_same_credentials_can_retry(self):
        before = self.snapshot()
        self.assert_issued(before)
        self.query("""
            ALTER TABLE audit.event ADD CONSTRAINT batch3_fail_success_audit
            CHECK (event_type <> 'user.recovery_redeemed' OR outcome <> 'succeeded') NOT VALID;
        """)
        try:
            status, headers, body = self.redeem(self.fixture.handler, self.new_password)
            self.assertIn(status, range(500, 600))
            self.assertEqual({k.lower(): v for k, v in headers.items()}.get("cache-control"), "no-store")
            self.assertTrue(all(secret not in repr(body) for secret in (self.code, self.proof, self.new_password)))
            self.assertTrue(before == self.snapshot(), "audit failure changed committed recovery state")
            self.assertEqual(self.query("""
                SELECT count(*) FROM audit.event WHERE event_type = 'user.recovery_failed'
                  AND outcome = 'failed' AND reason_code = 'storage_unavailable'
                  AND tenant_id IS NULL AND actor_ref IS NULL AND resource_ref IS NULL;
            """).strip(), "1")
        finally:
            self.query("ALTER TABLE audit.event DROP CONSTRAINT batch3_fail_success_audit;")

        self.assert_redeemed(self.redeem(self.fixture.handler, self.new_password))
        self.assert_committed(self.snapshot(), self.new_password)

    def test_competing_redemptions_have_one_winner_and_worker_restart_replays_only_receipt(self):
        process = subprocess.run(
            [sys.executable, "-B", "-c",
             "from test_s1_bl_022_recovery_postgres import restart_and_replay; restart_and_replay()"],
            cwd=Path(__file__).resolve().parent, input=json.dumps([self.receipt, self.key.hex()]),
            capture_output=True, text=True, encoding="utf-8", timeout=25, check=False,
        )
        self.assertEqual(process.returncode, 0, "fresh service process could not replay issuance")
        replay = json.loads(process.stdout)
        with self.subTest(operation="issuance replay"):
            self.assertEqual(replay[0], 200)
            self.assertEqual(replay[1].get("cache-control"), "no-store")
            self.assertEqual(replay[1].get("idempotent-replayed"), "true")
            self.assertTrue(replay[2] == {"receipt_id": self.receipt, "state": "issued"},
                            "replay must return only the safe receipt")
            self.assertTrue(self.code not in repr(replay), "issuance replay exposed the original code")
            self.assert_issued(self.snapshot())
            self.assertEqual(self.query("""
                SELECT count(*) FROM audit.event WHERE resource_ref = :'receipt'
                  AND event_type = 'user.recovery_issue_replayed' AND outcome = 'permitted';
            """, params=self.params).strip(), "1")

        start = Barrier(2, timeout=10)

        def compete(password):
            fixture = batch1.RecoveryContractTests()
            fixture.setUp()
            handler = service(fixture, self.key)
            start.wait()
            return self.redeem(handler, password)

        passwords = (self.new_password, token_urlsafe(24))
        with ThreadPoolExecutor(max_workers=2) as workers:
            attempts = [workers.submit(compete, password) for password in passwords]
            responses = [attempt.result(timeout=25) for attempt in attempts]
        statuses = [response[0] for response in responses]
        self.assertCountEqual(statuses, [200, 403])
        winner = statuses.index(200)
        self.assert_redeemed(responses[winner])
        _, headers, body = responses[1 - winner]
        headers = {name.lower(): value for name, value in headers.items()}
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertNotIn("set-cookie", headers)
        self.assertTrue(body in (None, "", b""), "losing redemption must have a uniform empty denial")
        self.assert_committed(self.snapshot(), passwords[winner])

    def test_tenant_bound_logins_and_broker_privileges(self):
        import psycopg

        with psycopg.connect(dsn(tenant_login(TENANT)), autocommit=True) as conn:
            flags = conn.execute("""
                SELECT current_user = session_user, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb
                FROM pg_roles WHERE rolname = session_user
            """).fetchone()
            self.assertEqual(flags, (True, False, False, False, False))
            conn.execute("SELECT set_config('qisha.tenant', %s, false)", (OTHER_TENANT,))
            rows = conn.execute("SELECT tenant_id::text FROM core.user_account WHERE id = %s", (SUBJECT,))
            self.assertEqual(rows.fetchall(), [(TENANT,)])
            changed = conn.execute("UPDATE core.user_account SET auth_epoch = 99 WHERE tenant_id = %s",
                                   (OTHER_TENANT,))
            self.assertEqual(changed.rowcount, 0)
            for statement in (
                "CREATE TABLE public.batch3_unapproved (id int)",
                "CREATE TEMP TABLE batch3_unapproved (id int)",
                "SELECT password_hash FROM core.user_account",
                "SELECT token_sha256 FROM core.session",
                "UPDATE audit.event SET reason_code = 'changed'",
                "DELETE FROM audit.event",
            ):
                with self.subTest(statement=statement), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
        with psycopg.connect(dsn(LOOKUP), autocommit=True) as conn:
            for statement in ("SELECT tenant_id FROM core.user_account", "SELECT id FROM auth.recovery_proof"):
                with self.subTest(statement=statement), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)

    def test_foreign_receipt_and_malformed_proof_have_no_recovery_effect(self):
        before = self.snapshot()
        foreign = self.fixture._step_up(self.fixture._sign_in(OTHER_TENANT, batch1.REVIEWER_B))
        hidden = self.fixture._read(self.receipt, foreign)
        unknown = self.fixture._read(batch1.UNKNOWN_RECEIPT, foreign)
        self.assertEqual(hidden[:2], unknown[:2])
        self.assertEqual(hidden[0], 404)
        self.assertEqual(len(hidden[2].pop("request_id")), len(unknown[2].pop("request_id")))
        self.assertEqual(hidden[2], unknown[2])
        no_credentials = self.redeem(self.fixture.handler, self.new_password, receipt=batch1.UNKNOWN_RECEIPT)
        self.assertEqual(no_credentials[0], 403)
        foreign_receipt = batch1.synthetic_id("batch3-foreign-receipt")
        self.query("""
            INSERT INTO audit.event (id, tenant_id, occurred_at, event_type, outcome, resource_ref,
                                     resource_type, action, policy_version, versions)
            SELECT :'foreign_receipt', :'other', occurred_at, event_type, outcome, :'foreign_receipt',
                   resource_type, action, policy_version, versions
              FROM audit.event WHERE resource_ref = :'receipt' AND event_type = 'user.recovery_requested';
            INSERT INTO auth.recovery_request (tenant_id, id, requester_ref, subject_ref, binding,
                                              expires_at, version_tag, state, audit_ref)
            SELECT :'other', :'foreign_receipt', requester_ref, subject_ref, binding,
                   expires_at, version_tag, 'pending', :'foreign_receipt'
              FROM auth.recovery_request WHERE tenant_id = :'tenant' AND id = :'receipt';
        """, params={**self.params, "foreign_receipt": foreign_receipt}, single_transaction=True)
        self.assertEqual(self.redeem(self.fixture.handler, self.new_password, receipt=foreign_receipt),
                         no_credentials)
        for headers in (
            {"Cookie": f"__Host-Qisha-Recovery={self.context}; __Host-Qisha-Recovery={self.context}"},
            {"Cookie": f"__Host-Qisha-Recovery={self.context}; malformed"},
            {"Origin": "https://other.invalid"},
            {"Sec-Fetch-Site": "cross-site"},
            {"x-csrf-token": self.csrf},
            {"X-CSRF-Token": "invalid"},
        ):
            self.assertEqual(self.redeem(self.fixture.handler, self.new_password, header_overrides=headers),
                             no_credentials)
        self.assertEqual(self.redeem(self.fixture.handler, self.new_password,
                                     body_overrides={"institutional_proof": "\ud800"}), no_credentials)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.query("""
            SELECT count(*) FROM audit.event WHERE reason_code = 'invalid_recovery_credentials'
              AND tenant_id IS NULL AND actor_ref IS NULL AND resource_ref IS NULL;
        """).strip(), "9")

    def test_deferred_denial_audit_failure_preserves_uniform_responses(self):
        self.query("""
            CREATE FUNCTION audit.reject_denial() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'Synthetic deferred denial rejection'; END; $$;
            CREATE CONSTRAINT TRIGGER reject_denial AFTER INSERT ON audit.event
                DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
                WHEN (NEW.event_type = 'user.recovery_denied') EXECUTE FUNCTION audit.reject_denial();
        """)
        before = self.snapshot()
        try:
            with self.assertLogs("qisha.modules.m02.recovery_postgres", level="WARNING") as logged:
                unbound = self.redeem(self.fixture.handler, self.new_password, receipt=batch1.UNKNOWN_RECEIPT)
                bound = self.redeem(self.fixture.handler, self.new_password, body_overrides={"code": "invalid"})
            self.assertEqual(bound, unbound)
            self.assertEqual(bound[0], 403)
            self.assertEqual(len(logged.records), 2)
            self.assertEqual(self.snapshot(), before)
        finally:
            self.query("DROP TRIGGER reject_denial ON audit.event; DROP FUNCTION audit.reject_denial();")

    def test_current_proof_version_and_revocation_are_required(self):
        before = self.snapshot()
        self.query("UPDATE auth.recovery_proof SET proof_key_version = 2 WHERE id = :'proof_id';",
                   params=self.params)
        unsupported = self.redeem(self.fixture.handler, self.new_password)
        self.assertEqual(unsupported[0], 403)
        self.query("""
            UPDATE auth.recovery_proof SET proof_key_version = 1, revoked_at = issued_at WHERE id = :'proof_id';
        """, params=self.params)
        self.assertEqual(self.redeem(self.fixture.handler, self.new_password), unsupported)
        after = self.snapshot()
        self.assertEqual({key: value for key, value in after.items() if key != "proof"},
                         {key: value for key, value in before.items() if key != "proof"})
        self.assertIs(after["proof"][0], False)

    def test_revoke_updates_issued_verifier_and_blocks_later_redemption(self):
        reviewer = self.fixture._step_up(self.fixture._sign_in(TENANT, batch1.REVIEWER_A))
        status, headers, detail = self.fixture._read(self.receipt, reviewer)
        self.assertEqual(status, 200)
        self.assertEqual(detail["state"], "issued")
        etag = headers["etag"]
        self.assertTrue(etag.startswith('"') and etag.endswith('"'))
        path = f"{batch1.REQUEST_PATH}/{self.receipt}/revoke"
        body = {"reason": {"code": batch2.REVOKE_REASON}}
        result = self.fixture._send("POST", path, reviewer, headers={"If-Match": etag}, body=body)
        self.fixture._assert_receipt(result, 200, self.receipt, "revoked")
        self.assertEqual(self.query("""
            SELECT (v.revoked_at IS NOT NULL AND v.consumed_at IS NULL AND v.xmin = r.xmin
                    AND r.xmin = a.xmin AND a.event_type = 'user.recovery_revoked')
              FROM auth.recovery_verifier v JOIN auth.recovery_request r
                ON (v.tenant_id, v.recovery_request_id) = (r.tenant_id, r.id)
              JOIN audit.event a ON (r.tenant_id, r.audit_ref) = (a.tenant_id, a.id)
             WHERE r.id = :'receipt';
        """, params=self.params).strip(), "t")
        self.assertEqual(self.redeem(self.fixture.handler, self.new_password)[0], 403)

    def test_redemption_preserves_unrelated_subject_and_tenant_sessions(self):
        self.assert_redeemed(self.redeem(self.fixture.handler, self.new_password))
        self.assert_committed(self.snapshot(), self.new_password)
        self.assertEqual(self.query("""
            SELECT count(*) FROM core.session WHERE revoked_at IS NULL
              AND ((tenant_id = :'other' AND id = :'session_a') OR user_id = :'unrelated');
        """, params=self.params).strip(), "2")
        self.assertEqual(self.query("""
            SELECT count(*) FROM core.user_account WHERE password_hash = :'password_hash'
              AND account_version = 3 AND auth_epoch = :'epoch'
              AND (tenant_id = :'other' OR id = :'unrelated');
        """, params=self.params).strip(), "2")

    def test_post_hash_expiry_and_current_approval_are_revalidated(self):
        before = self.snapshot()
        earlier = self.fixture.now
        key = TENANT, batch1.REVIEWER_A
        authority = self.fixture.authorities[key]
        for change in ("expiry", "revocation"):
            def hash_password(password):
                if change == "expiry":
                    self.fixture.now = earlier + batch1.REQUEST_TTL
                else:
                    self.fixture.authorities[key] = replace(authority, revoked_at=self.fixture.now)
                return batch2.fixture_digest(password)

            with self.subTest(change=change):
                self.fixture.handler.hash_password = hash_password
                self.assertEqual(self.redeem(self.fixture.handler, self.new_password)[0], 403)
                self.assertEqual(self.snapshot(), before)
                self.fixture.now, self.fixture.authorities[key] = earlier, authority

    def test_expiry_while_waiting_on_persisted_session_is_revalidated(self):
        import psycopg

        before = self.snapshot()
        with ThreadPoolExecutor(max_workers=1) as worker:
            with psycopg.connect(dsn()) as blocker, psycopg.connect(dsn(), autocommit=True) as observer:
                blocker.execute("SELECT id FROM core.session WHERE tenant_id = %s AND id = %s FOR UPDATE",
                                (TENANT, SESSION_IDS[0]))
                future = worker.submit(self.redeem, self.fixture.handler, self.new_password)
                deadline = monotonic() + 10
                while True:
                    waiting = observer.execute("""
                        SELECT EXISTS (SELECT FROM pg_stat_activity
                         WHERE usename = %s AND wait_event_type = 'Lock' AND query LIKE '%%FROM core.session%%')
                    """, (tenant_login(TENANT),)).fetchone()[0]
                    if waiting:
                        break
                    self.assertFalse(future.done(), "redemption completed before the session lock was released")
                    self.assertLess(monotonic(), deadline, "redemption did not reach the session lock")
                    sleep(0.02)
                self.fixture.now += batch1.REQUEST_TTL
            self.assertEqual(future.result(timeout=10)[0], 403)
        self.assertEqual(self.snapshot(), before)

    def test_replay_fails_closed_after_approval_change_or_audit_rejection(self):
        handler = service(self.fixture, self.key)
        self.fixture.handler = handler
        key = TENANT, batch1.REVIEWER_A
        authority = self.fixture.authorities[key]
        self.fixture.authorities[key] = replace(authority, revoked_at=self.fixture.now)
        self.assertEqual(issue(self.fixture, self.receipt)[0], 403)
        self.fixture.authorities[key] = authority
        self.query("""
            CREATE FUNCTION audit.suppress_replay() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RETURN NULL; END; $$;
            CREATE TRIGGER suppress_replay BEFORE INSERT ON audit.event FOR EACH ROW
                WHEN (NEW.event_type = 'user.recovery_issue_replayed') EXECUTE FUNCTION audit.suppress_replay();
        """)
        try:
            self.assertEqual(issue(self.fixture, self.receipt)[0], 503)
            self.assert_issued(self.snapshot())
        finally:
            self.query("DROP TRIGGER suppress_replay ON audit.event; DROP FUNCTION audit.suppress_replay();")
        self.assertEqual(issue(self.fixture, self.receipt)[0], 200)

    def test_suppressed_publication_writes_rollback(self):
        before = self.snapshot()
        for table, operation in (
            ("core.user_account", "UPDATE"), ("core.session", "UPDATE"),
            ("auth.recovery_request", "UPDATE"), ("auth.recovery_verifier", "UPDATE"),
            ("auth.recovery_proof", "UPDATE"), ("audit.event", "INSERT"),
        ):
            with self.subTest(table=table):
                self.query(f"""
                    CREATE FUNCTION audit.suppress_write() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RETURN NULL; END; $$;
                    CREATE TRIGGER suppress_write BEFORE {operation} ON {table} FOR EACH ROW
                        EXECUTE FUNCTION audit.suppress_write();
                """)
                try:
                    self.assertEqual(self.redeem(self.fixture.handler, self.new_password)[0], 503)
                    self.assertEqual(self.snapshot(), before)
                finally:
                    self.query(f"DROP TRIGGER suppress_write ON {table}; DROP FUNCTION audit.suppress_write();")
        self.assert_redeemed(self.redeem(self.fixture.handler, self.new_password))
        self.assert_committed(self.snapshot(), self.new_password)

    def test_deferred_commit_failure_rolls_back_before_response(self):
        before = self.snapshot()
        self.query("""
            CREATE FUNCTION audit.reject_commit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'Synthetic deferred audit rejection'; END; $$;
            CREATE CONSTRAINT TRIGGER reject_commit AFTER INSERT ON audit.event
                DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
                WHEN (NEW.event_type = 'user.recovery_redeemed') EXECUTE FUNCTION audit.reject_commit();
        """)
        try:
            self.assertEqual(self.redeem(self.fixture.handler, self.new_password)[0], 503)
            self.assertEqual(self.snapshot(), before)
        finally:
            self.query("DROP TRIGGER reject_commit ON audit.event; DROP FUNCTION audit.reject_commit();")
        self.assert_redeemed(self.redeem(self.fixture.handler, self.new_password))
        self.assert_committed(self.snapshot(), self.new_password)


class _SanitizedResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.passed = set()

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.add(test.id())
        print(f"ok {test.id()}", flush=True)

    def _diagnostic(self, test, error):
        frames = ", ".join(f"{Path(frame.filename).name}:{frame.lineno}" for frame in extract_tb(error[2])[-5:])
        print(f"{test.id()}: {error[0].__name__} at {frames}", flush=True)

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self._diagnostic(test, error)

    def addError(self, test, error):
        super().addError(test, error)
        self._diagnostic(test, error)

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        if error is not None:
            self._diagnostic(test, error)

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        print(f"skipped {test.id()} ({reason})", flush=True)


def run_verified_suite(*, full=False):
    loader = unittest.TestLoader()
    pattern = "test*.py" if full else "test_s1_bl_022_recovery*.py"
    suite = loader.discover(str(ROOT / "tests"), pattern=pattern)
    required = {test.id() for test in loader.loadTestsFromTestCase(PostgresRecoveryTests)}
    originals = {
        "test_competing_redemptions_have_one_winner_and_worker_restart_replays_only_receipt",
        "test_database_audit_failure_rolls_back_and_same_credentials_can_retry",
        "test_redeem_commits_credentials_sessions_verifiers_and_audit_together",
    }
    result = _SanitizedResult()
    suite.run(result)
    print(f"tests={result.testsRun} passed={len(result.passed)} failures={len(result.failures)} "
          f"errors={len(result.errors)} skips={len(result.skipped)} postgres_passed={len(result.passed & required)} "
          f"postgres_required={len(required)}")
    return int(not result.wasSuccessful() or (result.skipped and not full) or not required.issubset(result.passed)
               or not originals.issubset({name.rsplit('.', 1)[-1] for name in required}))
