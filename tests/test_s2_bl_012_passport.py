import copy
import json
import unittest

from qisha.composition import create_passport_profile
from qisha.modules.m10.passport import PassportError, PassportService
from qisha.modules.m10.passport_http import create_passport_app

TENANT = "tenant-1"
DIMS = {
    "attendance": {"state": "available"},
    "completion": {"state": "available"},
    "learning_improvement": {
        "state": "unavailable", "reason": "missing_pre"},
    "threshold_attainment": {"state": "attained"},
    "evidence_sufficiency": {"state": "self_reported"},
    "reviewed_practical_competency": {"state": "unassessed"},
    "institutional_certification": {"state": "external_not_recorded"},
}
RAW = {
    "tenant_id": TENANT, "program_id": "program-1",
    "trainee_in_program_id": "tip-1", "pseudonym": "trainee-a1",
    "synthetic": True,
    "skills": [{"skill_code": "skill-1", "skill_version": "v1",
                "dimensions": DIMS}],
}
TRAINEE = {"user_id": "user-1", "tenant_id": TENANT, "role": "Trainee",
           "trainee_in_program_id": "tip-1", "program_id": "program-1"}


class Source:
    def __init__(self, raw=None):
        self.raw = copy.deepcopy(RAW if raw is None else raw)

    def load_passport(self, principal, ident):
        return copy.deepcopy(self.raw)

    def load_activity(self, principal):
        return [{"activity_id": "act-1", "kind": "appeal",
                 "state": "pending", "handler_role": "MEOfficer",
                 "tenant_id": TENANT, "program_id": "program-1",
                 "trainee_in_program_id": "tip-1",
                 "handler_name": "secret"}]


def service(source=None, events=None):
    return PassportService(
        source or Source(), permit=lambda *args: True,
        record_event=(events.append if events is not None
                      else lambda event: None))


class PassportTests(unittest.TestCase):
    def test_own_seven_dimensions_not_certificate(self):
        result = service().own(TRAINEE, "ar")
        dims = result["skills"][0]["dimensions"]
        self.assertEqual(len(dims), 7)
        self.assertEqual(dims["attendance"]["state"], "unassessed")
        self.assertEqual(dims["completion"]["state"], "unassessed")
        self.assertEqual(dims["learning_improvement"]["state"],
                         "unavailable")
        self.assertEqual(dims["evidence_sufficiency"]["state"],
                         "self_reported")
        self.assertIn("ليس شهادة", result["notice"])
        self.assertFalse(result["download_available"])
        self.assertFalse(result["share_available"])

    def test_cross_program_and_other_trainee_refused(self):
        raw = copy.deepcopy(RAW)
        raw["program_id"] = "program-2"
        with self.assertRaises(PassportError) as ctx:
            service(Source(raw)).own(TRAINEE)
        self.assertEqual(ctx.exception.status, 404)
        other = dict(TRAINEE, trainee_in_program_id="tip-2")
        with self.assertRaises(PassportError):
            service().own(other)

    def test_institutional_roles_audit_and_oa_never(self):
        events = []
        trainer = {"user_id": "tr-1", "tenant_id": TENANT,
                   "role": "Trainer", "program_id": "program-1"}
        result = service(events=events).institutional(trainer, "tip-1")
        self.assertEqual(events[0]["action"],
                         "passport.viewed_by_non_owner")
        self.assertNotIn("appeal", json.dumps(result))
        oa = {"user_id": "oa-1", "tenant_id": TENANT,
              "role": "OrgAdmin"}
        with self.assertRaises(PassportError) as ctx:
            service().institutional(oa, "tip-1")
        self.assertEqual(ctx.exception.status, 403)

    def test_audit_failure_blocks_institutional(self):
        svc = PassportService(
            Source(), permit=lambda *args: True,
            record_event=lambda event: (_ for _ in ()).throw(
                RuntimeError()))
        trainer = {"user_id": "tr-1", "tenant_id": TENANT,
                   "role": "Trainer", "program_id": "program-1"}
        with self.assertRaises(PassportError) as ctx:
            svc.institutional(trainer, "tip-1")
        self.assertEqual(ctx.exception.status, 503)

    def test_http_no_download_share_certificate(self):
        app = create_passport_app(
            Source(), resolve_principal=lambda environ: TRAINEE,
            permit=lambda *args: True,
            record_event=lambda event: None)
        for path, expected in [
                ("/api/v1/me/passport", "200"),
                ("/api/v1/me/results", "200"),
                ("/api/v1/me/activity", "200"),
                ("/api/v1/me/passport.pdf", "404"),
                ("/api/v1/me/passport/share", "404")]:
            status = []
            body = b"".join(app(
                {"REQUEST_METHOD": "GET", "PATH_INFO": path,
                 "QUERY_STRING": ""},
                lambda s, h: status.append((s, h))))
            self.assertTrue(status[0][0].startswith(expected), path)
            self.assertIn(("cache-control", "no-store"), status[0][1])
            self.assertNotIn(b"handler_name", body)

    def test_composition_requires_bindings(self):
        with self.assertRaises(ValueError):
            create_passport_profile(
                source=Source(), resolve_principal=lambda e: TRAINEE,
                permit=None, record_event=lambda event: None)


if __name__ == "__main__":
    unittest.main()
