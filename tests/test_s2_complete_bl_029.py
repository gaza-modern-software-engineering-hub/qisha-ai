import unittest

from qisha.modules.m12.audit_read import AuditReadService
from qisha.modules.m12.audit_read import ReviewError

EVENTS = [
    {"id": "e1", "tenant_id": "t1", "cohort_id": "c1",
     "action": "review.decided", "resource_type": "review",
     "resource_ref": "r1", "actor_id": "ex", "occurred_at": "x",
     "chain_seq": 1, "prev_hash": None, "event_hash": "h1",
     "secret_value": "nope"},
    {"id": "e2", "tenant_id": "t1", "cohort_id": "c1",
     "action": "import.committed", "resource_type": "import",
     "resource_ref": "b1", "actor_id": "me", "occurred_at": "y",
     "chain_seq": 2, "prev_hash": None, "event_hash": "h2"},
    {"id": "e3", "tenant_id": "t2", "cohort_id": "c1",
     "action": "review.decided", "resource_type": "review",
     "resource_ref": "r2", "actor_id": "ex", "occurred_at": "z",
     "chain_seq": 1, "prev_hash": None, "event_hash": "h9"},
]
OA = {"tenant_id": "t1", "user_id": "oa", "role": "OrgAdmin"}
TM = {"tenant_id": "t1", "user_id": "tm", "role": "TrainingManager"}
ME = {"tenant_id": "t1", "user_id": "me", "role": "MEOfficer"}


import hashlib
import json as _json
_prev = "0" * 64
for _e in EVENTS[:2]:
    _e["prev_hash"] = _prev
    _canonical = _json.dumps(
        [_e["tenant_id"], _e["id"], _e["action"], _e["actor_id"],
         _e["resource_ref"], _e.get("outcome"),
         _e.get("reason_code")],
        separators=(",", ":"), sort_keys=True)
    _e["event_hash"] = hashlib.sha256(
        bytes.fromhex(_prev) + _canonical.encode()).hexdigest()
    _prev = _e["event_hash"]


def make():
    return AuditReadService(EVENTS, permit=lambda p, r, a, s: True)


class AuditReadTests(unittest.TestCase):
    def test_scoped_categories_no_values(self):
        svc = make()
        self.assertEqual([e["id"] for e in svc.list_events(TM)],
                         ["e1"])
        self.assertEqual([e["id"] for e in svc.list_events(ME)],
                         ["e2"])
        self.assertEqual(len(svc.list_events(OA)), 2)
        self.assertNotIn("secret_value",
                         svc.list_events(OA)[0])

    def test_cross_tenant_hidden(self):
        with self.assertRaises(ReviewError):
            make().get_event(OA, "e3")

    def test_tamper_and_unchained_and_permit(self):
        svc = make()
        tampered = [dict(e) for e in EVENTS]
        tampered[1]["event_hash"] = "f" * 64
        bad = AuditReadService(tampered,
                               permit=lambda p, r, a, s: True)
        self.assertFalse(bad.chain_status(OA)["valid"])
        with_unchained = EVENTS + [{
            "id": "e9", "tenant_id": "t1", "action": "definition.x",
            "chain_seq": 99, "event_hash": None}]
        ok = AuditReadService(with_unchained,
                              permit=lambda p, r, a, s: True)
        self.assertTrue(ok.chain_status(OA)["valid"])
        denied = AuditReadService(EVENTS,
                                  permit=lambda p, r, a, s: "yes")
        self.assertEqual(denied.list_events(OA), [])

    def test_db_shaped_row(self):
        import hashlib as _h, json as _j
        row = {"id": "db1", "tenant_id": "t1",
               "action": "import.committed", "actor_id": "me",
               "resource_id": "batch-1", "chain_seq": 41,
               "prev_hash": "0" * 64, "outcome": "succeeded",
               "reason_code": None}
        canon = _j.dumps(["t1", "db1", "import.committed", "me",
                          "batch-1", "succeeded", None],
                         separators=(",", ":"), sort_keys=True)
        row["event_hash"] = _h.sha256(
            bytes.fromhex("0" * 64) + canon.encode()).hexdigest()
        svc = AuditReadService([row],
                               permit=lambda p, r, a, s: True)
        items = svc.list_events(OA, resource_ref="batch-1")
        self.assertEqual(items[0]["resource_ref"], "batch-1")
        self.assertTrue(svc.chain_status(OA)["valid"])

    def test_http_encoded_time_filter(self):
        from qisha.modules.m12.audit_http import create_audit_app
        events = [dict(EVENTS[0],
                       occurred_at="2026-12-20T12:30:00Z")]
        svc = AuditReadService(events,
                               permit=lambda p, r, a, s: True)
        app = create_audit_app(svc,
                               resolve_principal=lambda e: OA)
        captured = {}
        body = app({"REQUEST_METHOD": "GET",
                    "PATH_INFO": "/api/v1/audit-events",
                    "QUERY_STRING":
                    "from=2026-12-20T12%3A00%3A00Z&"
                    "to=2026-12-20T12%3A59%3A00Z"},
                   lambda s, h: captured.update(status=s))
        import json as _j
        items = _j.loads(b"".join(body))["items"]
        self.assertEqual(len(items), 1)
        for qs in ("to=garbage", "to="):
            body = app({"REQUEST_METHOD": "GET",
                        "PATH_INFO": "/api/v1/audit-events",
                        "QUERY_STRING": qs},
                       lambda s, h: captured.update(status=s))
            self.assertTrue(
                captured["status"].startswith("422"), qs)

    def test_chain_status_oa_only(self):
        svc = make()
        status = svc.chain_status(OA)
        self.assertTrue(status["valid"])
        self.assertEqual(status["head_hash"], EVENTS[1]["event_hash"])
        with self.assertRaises(ReviewError):
            svc.chain_status(TM)


if __name__ == "__main__":
    unittest.main()
