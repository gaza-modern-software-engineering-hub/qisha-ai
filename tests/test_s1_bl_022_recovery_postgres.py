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
from datetime import timedelta
from hashlib import sha256
from hmac import digest
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from threading import Barrier

import test_s1_bl_022_recovery as batch1
import test_s1_bl_022_recovery_batch2 as batch2


DATABASE = "qisha_s1_bl_022_batch3_test"
CLUSTER = "qisha_s1_bl_022_batch3_disposable"
ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "infra/local/004_s1_bl_022_recovery.sql"
TENANT = batch1.TENANT_A
SUBJECT = batch1.SUBJECT
PROOF_ID = batch1.synthetic_id("batch-3-proof")
SESSION_IDS = tuple(batch1.synthetic_id(f"batch-3-session-{n}") for n in range(2))
REDEEMED = batch2.REDEEMED_EVENT


def dsn():
    return (f"host=127.0.0.1 port={os.environ['QISHA_BATCH3_PGPORT']} "
            f"dbname={DATABASE} user=postgres connect_timeout=5")


def service(fixture, verifier_key):
    from qisha.modules.m02.recovery_postgres import create_postgres_recovery_handler

    return create_postgres_recovery_handler(
        dsn=dsn(), verifier_key=verifier_key, sessions=fixture.sessions,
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
            "tenant": TENANT, "subject": SUBJECT, "program": batch1.PROGRAM_A,
            "epoch": self.epoch, "now": batch1.NOW.isoformat(),
            "activation_id": batch1.synthetic_id("batch-3-first-activation"),
            "activation_time": (batch1.NOW - timedelta(days=30)).isoformat(),
            "password_hash": batch2.fixture_digest(self.old_password),
            "session_a": SESSION_IDS[0], "session_b": SESSION_IDS[1],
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
                    3, :'epoch', :'password_hash', :'activation_id', 1, :'activation_time', true);
            INSERT INTO core.session (tenant_id, id, user_id, token_sha256, auth_epoch)
            VALUES (:'tenant', :'session_a', :'subject', :'session_hash_a', :'epoch'),
                   (:'tenant', :'session_b', :'subject', :'session_hash_b', :'epoch');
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

    def redeem(self, handler, password):
        return handler("POST", f"{batch1.REQUEST_PATH}/{self.receipt}/redeem", {
            "Accept-Language": "en", "Content-Type": "application/json",
            "Cookie": f"__Host-Qisha-Recovery={self.context}", "Origin": batch1.ORIGIN,
            "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": self.csrf,
        }, {"code": self.code, "institutional_proof": self.proof, "new_password": password})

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
