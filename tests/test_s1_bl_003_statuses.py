"""S1-BL-003 (S1 thin cut): five record states stay separate, scoped reads.

AC-006: a trainee with a missing pre-measurement and a valid post stays
``incomplete`` with the post preserved (missing is never zero); a confirmed
identity/link conflict is ``quarantined``. Resolution/escalation writes are
S2 (after BL-008) and must not exist in this slice.
"""
import unittest
from uuid import uuid4


class TraineeViewTests(unittest.TestCase):
    def view(self, records):
        from qisha.modules.m05.statuses import trainee_view
        return trainee_view(records)

    def test_missing_pre_valid_post_is_incomplete_post_preserved(self):
        result = self.view([
            {"occasion": "pre", "status": "missing_incomplete",
             "reason_code": "EX-MISSING-PRE"},
            {"occasion": "post", "status": "accepted", "reason_code": None},
        ])
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["occasions"]["post"], "accepted")
        self.assertEqual(result["occasions"]["pre"], "missing_incomplete")
        self.assertNotIn(0, result.values())

    def test_conflict_is_quarantined_not_merged(self):
        result = self.view([
            {"occasion": "post", "status": "quarantined_conflict",
             "reason_code": "EX-CONFLICT-QUARANTINE"},
            {"occasion": "post", "status": "quarantined_conflict",
             "reason_code": "EX-CONFLICT-QUARANTINE"},
        ])
        self.assertEqual(result["status"], "quarantined")

    def test_five_states_are_distinct_and_unknown_rejected(self):
        from qisha.modules.m05.statuses import RECORD_STATES
        self.assertEqual(RECORD_STATES, ("accepted", "rejected",
                                         "quarantined_conflict",
                                         "missing_incomplete", "corrected"))
        with self.assertRaises(ValueError):
            self.view([{"occasion": "pre", "status": "zero_filled",
                        "reason_code": None}])

    def test_rejected_and_corrected_do_not_collapse_into_missing(self):
        result = self.view([
            {"occasion": "pre", "status": "rejected",
             "reason_code": "EX-INVALID-RANGE"},
            {"occasion": "post", "status": "corrected", "reason_code": None},
        ])
        self.assertEqual(result["status"], "corrected")
        self.assertEqual(result["counts"]["rejected"], 1)
        self.assertEqual(result["counts"]["corrected"], 1)
        self.assertEqual(result["counts"]["missing_incomplete"], 0)


class ScopedReadHttpTests(unittest.TestCase):
    def app(self, store):
        from qisha.modules.m05.http import application
        return application(lambda env, action, batch: store,
                           lambda env, batch: {"program_id": batch,
                                               "cohort_id": "c"},
                           lambda env, batch: None)

    def call(self, app, method, path, query=""):
        import io
        env = {"REQUEST_METHOD": method, "PATH_INFO": path,
               "QUERY_STRING": query, "CONTENT_LENGTH": "0",
               "wsgi.input": io.BytesIO(b"")}
        seen = {}
        body = b"".join(app(env, lambda s, h: seen.update(status=s)))
        return int(seen["status"].split()[0]), body

    def test_quarantine_reads_and_no_resolve_write_in_s1(self):
        batch, case = str(uuid4()), str(uuid4())

        class Store:
            def read(self, scope, batch_id=None, view="summary"):
                if view == "quarantine":
                    return [{"id": case, "batch_id": batch_id, "state": "open",
                             "decision": None, "version": 1,
                             "conceptual_key_sha256": "a" * 64,
                             "record_ids": []}]
                raise AssertionError(view)

            def read_case(self, scope, case_id):
                return {"id": case_id, "state": "open", "version": 1}

            def trainees(self, scope, prefix=None, limit=200, after=None):
                return [{"id": str(uuid4()), "program_id": scope["program_id"],
                         "trainee_pseudo_id": "L2-PSEUDO-1",
                         "status": "incomplete"}]

        app = self.app(Store())
        status, _ = self.call(app, "GET",
                              f"/api/v1/import-batches/{batch}/quarantine-cases")
        self.assertEqual(status, 200)
        status, _ = self.call(app, "GET", f"/api/v1/quarantine-cases/{case}")
        self.assertEqual(status, 200)
        status, _ = self.call(app, "POST",
                              f"/api/v1/quarantine-cases/{case}/resolve")
        self.assertEqual(status, 404)
        status, _ = self.call(app, "POST",
                              f"/api/v1/quarantine-cases/{case}/escalate")
        self.assertEqual(status, 404)
        program = str(uuid4())
        status, _ = self.call(app, "GET", f"/api/v1/programs/{program}/trainees",
                              "pseudo_id_prefix=L2-")
        self.assertEqual(status, 200)
        status, _ = self.call(app, "GET", f"/api/v1/programs/{program}/trainees",
                              "pseudo_id_prefix=L2")
        self.assertEqual(status, 400)
