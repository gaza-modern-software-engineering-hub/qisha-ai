"""Upgrade of a populated preceding schema with the review, action, correction and appeal migrations."""

import gc
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from qisha.modules.m09.actions_postgres import CorrectiveActionPostgres
from qisha.modules.m09.review import ReviewError

import test_s2_bl_006_postgres as baseline
import test_s2_bl_008_coordination_postgres as coordination
import test_s2_bl_010_review_publication_postgres as publication


LOCAL = Path(__file__).resolve().parents[1] / "infra/local"
MIGRATIONS = tuple(LOCAL / name for name in (
    "025_s2_bl_010_staff_identity.sql", "026_s2_bl_008_review_publication.sql",
    "027_s2_bl_009_action_creation.sql", "041_m09_followup_commands.sql",
    "043_m08_generation_provenance.sql", "044_m09_review_cycle_transitions.sql",
    "056_m09_followup_application.sql", "057_m09_loop_application.sql",
    "058_m11_decision_loop_report.sql", "065_m05_source_correction.sql", "066_m09_re_review.sql",
    "067_m06_run_request.sql", "068_m10_appeals.sql", "069_m10_staff_identity.sql",
    "073_m09_review_independence.sql",
))
PREFLIGHT = LOCAL / "preflight_s2_bl_010_upgrade.sql"
DATABASE = "qisha_f05_03_test"
UPGRADE = os.getenv("QISHA_BL010_UPGRADE_DB")
PARKED = "qisha_f05_03_parked"


def rename(*pairs):
    gc.collect()
    with psycopg.connect(host="127.0.0.1", port=baseline.PORT, dbname="postgres", user="postgres",
                         autocommit=True) as db:
        for old, new in pairs:
            db.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(old), sql.Identifier(new)))


def swap(test, pairs):
    """Rename in order; each completed rename registers its own reversal."""
    for old, new in pairs:
        rename((old, new))
        test.addCleanup(rename, (new, old))


def psql(*arguments, database=DATABASE):
    return subprocess.run(
        [os.environ["QISHA_F05_03_PSQL"], "-X", "-qAt", "-w", "-h", "127.0.0.1",
         "-p", baseline.PORT, "-U", "postgres", "-d", database, *arguments],
        capture_output=True, text=True, encoding="utf-8", timeout=120, check=True,
    ).stdout


class DatabaseSwapTests(unittest.TestCase):
    def test_failure_between_renames_restores_the_first(self):
        names = {"live", "copy"}

        def fake(*pairs):
            for old, new in pairs:
                if old not in names or new in names:
                    raise psycopg.OperationalError("fixture rename failure")
                names.remove(old)
                names.add(new)

        case = unittest.TestCase()
        with patch.object(sys.modules[__name__], "rename", fake):
            with self.assertRaises(psycopg.OperationalError):
                swap(case, (("live", "parked"), ("missing", "live")))
            self.assertEqual(names, {"parked", "copy"})
            case.doCleanups()
        self.assertEqual(names, {"live", "copy"})


@unittest.skipUnless(UPGRADE, "requires the runner's copy of the preceding schema")
class PopulatedUpgradeTests(unittest.TestCase):
    """The migrations check the database name, so the copy takes that name while it is tested."""

    def setUp(self):
        swap(self, ((DATABASE, PARKED), (UPGRADE, DATABASE)))

    def contents(self):
        with baseline.connect() as db:
            tables = db.execute("""
                SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE c.relkind IN ('r', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema')
                  AND n.nspname !~ '^pg_' ORDER BY 1, 2
            """).fetchall()
            return {table: db.execute(sql.SQL("""
                SELECT count(*), md5(coalesce(string_agg(t::text, E'\\n' ORDER BY t::text), '')) FROM {} t
            """).format(sql.Identifier(*table))).fetchone() for table in tables}

    def privileges(self):
        with baseline.connect() as db:
            return dict(db.execute("""
                SELECT 'relation ' || c.oid::regclass, (c.relowner::regrole::text, c.relacl::text,
                       c.relrowsecurity, c.relforcerowsecurity)::text
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE c.relkind IN ('r', 'p', 'v', 'S') AND n.nspname !~ '^(pg_|information_schema)'
                UNION ALL
                SELECT 'function ' || p.oid::regprocedure, (p.proowner::regrole::text, p.proacl::text, p.prosecdef)::text
                FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname !~ '^(pg_|information_schema)'
                UNION ALL
                SELECT 'schema ' || nspname, (nspowner::regrole::text, nspacl::text)::text
                FROM pg_namespace WHERE nspname !~ '^(pg_|information_schema)'
                UNION ALL
                SELECT 'policy ' || polrelid::regclass || ' ' || polname,
                       (polcmd, polroles::regrole[]::text, pg_get_expr(polqual, polrelid),
                        pg_get_expr(polwithcheck, polrelid))::text
                FROM pg_policy
            """).fetchall())

    def add_recommendation(self, prepared):
        """Add a second draft of the same run and rule."""
        fixture, digest = prepared.fixture, hashlib.sha256(uuid4().bytes).hexdigest()
        with baseline.connect() as db:
            fixture.bind(db)
            db.execute("""
                INSERT INTO decision.recommendation
                    (tenant_id, id, program_id, cohort_id, rule_id, run_id, draft_sha256, evidence)
                SELECT tenant_id, left(%s, 32), program_id, cohort_id, rule_id, run_id, %s, %s
                FROM decision.recommendation WHERE id = %s
            """, (digest, digest, Jsonb(fixture.link_draft), prepared.scope["id"]))
        return digest

    def review_before_upgrade(self, prepared):
        with baseline.connect() as db:
            prepared.fixture.bind(db)
            review, = db.execute("""
                INSERT INTO decision.review (tenant_id, recommendation_id, review_cycle, assignment_sequence,
                                             reviewer_id, decision)
                VALUES (%s, %s, 1, 1, %s, 'accept') RETURNING id
            """, (prepared.tenant, prepared.scope["id"], prepared.reviewer.user_id)).fetchone()
            db.execute("INSERT INTO decision.review_reason (tenant_id, review_id, reason_code) VALUES (%s, %s, 'legacy')",
                       (prepared.tenant, review))
        return str(review)

    def add_report(self, prepared, report_type="cohort_summary", traces=None):
        """Store a report of the draft's run. Without traces, this is the row of the preceding schema."""
        key = prepared.tenant, prepared.fixture.link_run
        with baseline.connect() as db:
            release = uuid4()
            db.execute("INSERT INTO m11_private.release_run VALUES (%s, %s, %s)", (*key, release))
            report, = db.execute("""
                INSERT INTO gov.report_snapshot
                    (tenant_id, run_id, release_id, report_type, context, projection_sha256, created_by)
                VALUES (%s, %s, %s, %s, '{}', repeat('a', 64), %s) RETURNING id
            """, (*key, release, report_type, prepared.actor)).fetchone() if traces is None else db.execute("""
                INSERT INTO gov.report_snapshot
                    (tenant_id, run_id, release_id, report_type, context, projection_sha256, created_by, traces)
                VALUES (%s, %s, %s, %s, '{}', repeat('a', 64), %s, %s) RETURNING id
            """, (*key, release, report_type, prepared.actor, Jsonb(traces))).fetchone()
        return report

    def report_rows(self):
        with baseline.connect() as db:
            return db.execute("SELECT to_jsonb(s) FROM gov.report_snapshot s ORDER BY id").fetchall()

    def add_departed_trainer(self, prepared):
        """Seed a suspended trainer whose duty covered the evidence period."""
        trainer = str(uuid4())
        with baseline.connect() as db:
            db.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, false)", (prepared.tenant, trainer))
            db.execute("""
                INSERT INTO core.staff_assignment (tenant_id, id, user_id, program_id, cohort_id, duty, validity)
                SELECT tenant_id, %s, %s, program_id, id, 'trainer', tstzrange(lower(period), upper(period))
                FROM core.cohort WHERE (tenant_id, id) = (%s, %s)
            """, (uuid4(), trainer, prepared.tenant, prepared.scope["cohort_id"]))
        return trainer

    def replace_period(self, prepared, period):
        key = (prepared.tenant, prepared.scope["cohort_id"])
        with baseline.connect() as db:
            prior, = db.execute("SELECT period::text FROM core.cohort WHERE (tenant_id, id) = (%s, %s)", key).fetchone()
            db.execute("UPDATE core.cohort SET period = %s::daterange WHERE (tenant_id, id) = (%s, %s)", (period, *key))
        return prior

    def refused(self, code, command, *arguments, **options):
        with self.assertRaises(ReviewError) as caught:
            command(*arguments, **options)
        self.assertEqual(caught.exception.code, code)

    def test_upgrade_preserves_history_and_grants_no_authority_to_it(self):
        prepared = coordination.Bl008CoordinationPostgresTests(
            methodName="test_c05_assignment_replay_and_c04_serialization")
        prepared.setUp()
        prepared._assign()
        reviewed, open_draft = prepared.scope["id"], self.add_recommendation(prepared)
        review = self.review_before_upgrade(prepared)
        prepared.scope = {**prepared.scope, "id": open_draft[:32]}
        prepared._assign(key="second")
        tenant = str(prepared.tenant)
        expected = {f"{tenant}|review_without_publication|{review}",
                    f"{tenant}|drafter_without_account|{open_draft[:32]}",
                    f"{tenant}|requester_without_provenance|{open_draft[:32]}"}
        self.assertEqual(set(psql("-f", str(PREFLIGHT)).splitlines()), expected)
        with self.assertRaises(subprocess.CalledProcessError):
            psql("-f", str(PREFLIGHT), database="postgres")
        cohort = str(prepared.scope["cohort_id"])
        trainer = self.add_departed_trainer(prepared)
        unbound = {f"{tenant}|party_without_binding|{trainer}"}
        self.assertEqual(set(psql("-f", str(PREFLIGHT)).splitlines()), expected | unbound)
        period = self.replace_period(prepared, "[2030-01-01,)")
        self.assertEqual(set(psql("-f", str(PREFLIGHT)).splitlines()),
                         expected | {f"{tenant}|cohort_without_finite_period|{cohort}"})
        self.replace_period(prepared, period)

        self.add_report(prepared)
        reports = self.report_rows()
        before, granted = self.contents(), self.privileges()
        for table, count in (("recommendation", 2), ("review_cycle", 2), ("review_assignment", 2), ("review", 1)):
            self.assertEqual(before["decision", table][0], count)
        self.assertGreater(before["audit", "audit_event"][0], 0)
        psql("-1", "-v", "ON_ERROR_STOP=1", *(value for path in MIGRATIONS for value in ("-f", str(path))))
        after, current = self.contents(), self.privileges()
        # 069 replaces this table with the staff registry, and only while it is empty.
        retired = "competency", "person_binding"
        self.assertEqual(before.pop(retired)[0], 0)
        self.assertNotIn(retired, after)
        granted = {name: value for name, value in granted.items() if ".".join(retired) not in name}
        # 058 adds one column to the stored reports and changes nothing else in them.
        table = "gov", "report_snapshot"
        self.assertEqual((before.pop(table)[0], after.pop(table)[0]), (1, 1))
        self.assertEqual(self.report_rows(), [({**row, "traces": []},) for row, in reports])
        self.add_report(prepared, "decision_loop", [{"draft_ref": str(uuid4()), "review_state": "draft"}])
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.add_report(prepared, traces=[{"draft_ref": str(uuid4()), "review_state": "draft"}])
        self.assertEqual({table: after[table] for table in before}, before)
        self.assertEqual({name: current[name] for name in granted}, granted)
        self.assertEqual({name.split("(")[0] for name in current.keys() - granted.keys()
                          if name.startswith(("function app.m08_", "function app.m09_"))},
                         {"function app." + name for name in (
                             "m09_open_follow_up", "m09_declare_follow_up", "m09_record_follow_up",
                             "m09_open_loop", "m08_generate", "m08_generation_job",
                             "m08_link_no_feedback", "m09_coordinate",
                             "m09_decide_review", "m09_record_loop_event", "m09_create_action", "m09_action_scopes",
                             "m09_list_actions", "m09_read_action", "m09_recommendation_scopes",
                             "m09_list_recommendations", "m09_read_recommendation", "m09_read_undecided")})
        added = after.keys() - before.keys()
        # Only the approved reason catalogue arrives with rows. It is no history and no authority.
        self.assertEqual({table: after[table][0] for table in added if after[table][0]},
                         {("decision", "review_reason_code"): 13})
        with baseline.connect() as db:
            for table in added:
                self.assertEqual(db.execute("""
                    SELECT has_table_privilege(role, %s::regclass, 'SELECT, INSERT, UPDATE, DELETE')
                    FROM unnest(ARRAY['qisha_app', 'qisha_worker', 'qisha_int001_m01']) role
                """, (".".join(table),)).fetchall(), [(False,)] * 3)
        self.assertEqual(set(psql("-f", str(PREFLIGHT)).splitlines()), expected | unbound)

        c06 = publication.ReviewPublicationPostgresTests(
            methodName="test_publishes_exact_current_review_and_atomic_audit")
        prepared.fixture.draft_hash = open_draft
        c06.attach(prepared, bind_drafter=False)
        with baseline.connect() as db:
            prepared.fixture.bind(db)
            person = uuid4()
            binding = c06.registry.change(db, trainer, person)
            c06.registry.change(db, trainer, person, "revoke", binding)
        c06.trainers = {trainer}
        # Verified history resolves the departed trainer even after revocation.
        self.assertEqual(set(psql("-f", str(PREFLIGHT)).splitlines()), expected)
        # Without an account the drafter's identity, and so independence, is unknown.
        c06._assert_error("review_authority_unavailable")
        c06._assert_no_publication(existing=1)
        c11 = CorrectiveActionPostgres(prepared.fixture.scoped_connection,
                                       resolve_requester=lambda *_: str(c06.registry.second),
                                       authorize=lambda *_: True)
        action = {"owner_user_id": prepared.actor, "due_date": "2031-01-31",
                  "indicator": {"metric_code": "improvement_pp", "instrument_version_id": str(uuid4())},
                  "follow_up_window": {"start": "2031-02-01", "end": "2031-03-01"}}
        self.refused("not_found", c11.create, prepared.credentials, review, action, idempotency_key="legacy")
        c06.recommendation = reviewed
        c06._assert_error("state_conflict")

        # The open draft is usable once real identity evidence exists.
        c06.recommendation = open_draft[:32]
        with baseline.connect() as db:
            prepared.fixture.bind(db)
            c06.bind_drafter(db)
        self.assertEqual(c06._publish()["decision"], "accept")
        self.assertEqual(set(psql("-f", str(PREFLIGHT)).splitlines()),
                         {f"{tenant}|review_without_publication|{review}",
                          f"{tenant}|requester_without_provenance|{open_draft[:32]}"})
