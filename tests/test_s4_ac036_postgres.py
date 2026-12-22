"""AC-036 disposable PostgreSQL notification-shape tests (migration 031)."""

import os
import unittest


@unittest.skipUnless(os.environ.get("QISHA_AC036_PG"), "PG gated")
class AppealNotificationPostgresTests(unittest.TestCase):
    def test_notification_coherence_and_app_role_read(self):
        import hashlib

        import psycopg

        tenant = "22222222-2222-4222-8222-222222222222"
        dsn = "host=127.0.0.1 port=55444 dbname=qisha_f05_03_test"
        columns = (
            "tenant_id, appeal_id, program_id, trainee_in_program_id, "
            "evidence_item_ref, state, version, requester_id, handler_id, "
            "original_decision_maker_id, assessor_id, reason_code, "
            "competency_impact, decision_reason_ref, assigned_to, "
            "handler_role, decision_reason, note, history, "
            "escalation_reason, decision_reason_code, "
            "notification_channel, notification_state, "
            "notification_outcome, notification_handler_role, "
            "notification_reason")
        submitted = (
            tenant, "ap-notify-1", "program-1", "tip-1", "ev-1",
            "submitted", 1, "te-1", None, "me-1", "as-1", "wrong", False,
            None, "me-2", None, None, None,
            '[{"state":"submitted","handler_role":null}]', None, None,
            None, None, None, None, None)
        placeholders = ",".join(["%s"] * len(submitted))
        with psycopg.connect(dsn + " user=postgres") as conn:
            conn.execute(
                "INSERT INTO core.tenant VALUES (%s,'L2','L2 SYNTHETIC') "
                "ON CONFLICT DO NOTHING", (tenant,))
            conn.execute(
                "INSERT INTO f05_03_private.session_grant "
                "(digest,tenant_id,login_role,expires_at) VALUES "
                "(%s,%s,'qisha_app',now()+interval '1 hour')",
                (hashlib.sha256(b"proof-ac036").digest(), tenant))
            conn.execute(
                f"INSERT INTO passport.correction_appeal ({columns}) "
                f"VALUES ({placeholders})", submitted)
            conn.commit()

            # A notification cannot exist before a decision.
            with self.assertRaisesRegex(Exception, "correction_appeal_notification_check"):
                conn.execute(
                    "UPDATE passport.correction_appeal SET "
                    "notification_channel='in_app', "
                    "notification_state='available', "
                    "notification_outcome='rejected', "
                    "notification_handler_role='MEOfficer', "
                    "notification_reason='not established' "
                    "WHERE appeal_id='ap-notify-1'")
            conn.rollback()

            # A rejected decision requires the matching in-app notification.
            with self.assertRaisesRegex(Exception, "correction_appeal_notification_check"):
                conn.execute(
                    "UPDATE passport.correction_appeal SET state='rejected', "
                    "version=2, handler_id='me-2', "
                    "handler_role='MEOfficer', "
                    "decision_reason='not established', "
                    "decision_reason_ref='0123456789abcdef01234567', "
                    "decision_reason_code='decision_recorded', "
                    "history='[{\"state\":\"submitted\","
                    "\"handler_role\":null},{\"state\":\"rejected\","
                    "\"handler_role\":\"MEOfficer\"}]'::jsonb "
                    "WHERE appeal_id='ap-notify-1'")
            conn.rollback()

            conn.execute(
                "UPDATE passport.correction_appeal SET state='rejected', "
                "version=2, handler_id='me-2', handler_role='MEOfficer', "
                "decision_reason='not established', "
                "decision_reason_ref='0123456789abcdef01234567', "
                "decision_reason_code='decision_recorded', "
                "history='[{\"state\":\"submitted\",\"handler_role\":null},"
                "{\"state\":\"rejected\",\"handler_role\":\"MEOfficer\"}]'"
                "::jsonb, notification_channel='in_app', "
                "notification_state='available', "
                "notification_outcome='rejected', "
                "notification_handler_role='MEOfficer', "
                "notification_reason='not established' "
                "WHERE appeal_id='ap-notify-1'")
            conn.commit()

            # Accepted notification carries no reason; escalated carries none.
            accepted = list(submitted)
            accepted[1] = "ap-notify-accepted"
            accepted[5] = "accepted"; accepted[6] = 2
            accepted[8] = "me-2"; accepted[13] = "0123456789abcdef01234567"
            accepted[15] = "MEOfficer"; accepted[16] = "verified"
            accepted[18] = ('[{"state":"submitted","handler_role":null},'
                            '{"state":"accepted","handler_role":"MEOfficer"}]')
            accepted[20] = "decision_recorded"
            accepted[21:] = ["in_app", "available", "accepted",
                             "MEOfficer", None]
            conn.execute(
                f"INSERT INTO passport.correction_appeal ({columns}) "
                f"VALUES ({placeholders})", accepted)
            escalated = list(submitted)
            escalated[1] = "ap-notify-escalated"
            escalated[5] = "escalated"; escalated[6] = 2
            escalated[8] = "me-2"; escalated[15] = "MEOfficer"
            escalated[18] = ('[{"state":"submitted","handler_role":null},'
                             '{"state":"escalated","handler_role":"MEOfficer"}]')
            escalated[19] = "competency impact"
            conn.execute(
                f"INSERT INTO passport.correction_appeal ({columns}) "
                f"VALUES ({placeholders})", escalated)
            conn.commit()
            legacy = conn.execute(
                "SELECT notification_channel, notification_state, "
                "notification_outcome, notification_handler_role, "
                "notification_reason FROM passport.correction_appeal "
                "WHERE appeal_id='ap-notify-legacy'").fetchone()
            self.assertEqual(
                legacy,
                ("in_app", "available", "rejected", "MEOfficer",
                 "legacy reason"),
                "migration 031 must backfill a pre-existing decided row")

        with psycopg.connect(dsn + " user=qisha_app") as conn:
            conn.execute("SELECT app.bind_session('proof-ac036')")
            row = conn.execute(
                "SELECT notification_channel, notification_state, "
                "notification_outcome, notification_handler_role, "
                "notification_reason FROM passport.correction_appeal "
                "WHERE appeal_id='ap-notify-1'").fetchone()
            self.assertEqual(
                row,
                ("in_app", "available", "rejected", "MEOfficer",
                 "not established"))


if __name__ == "__main__":
    unittest.main()
