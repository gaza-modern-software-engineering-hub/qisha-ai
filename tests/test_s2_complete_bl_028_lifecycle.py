import json
import threading
import unittest
import urllib.error
import urllib.request
from wsgiref.simple_server import make_server

from qisha.composition import create_lifecycle_profile
from qisha.modules.m14.lifecycle import LifecycleService

OA = {"user_id": "oa-1", "tenant_id": "tenant-a", "role": "OrgAdmin"}
ME = {"user_id": "me-1", "tenant_id": "tenant-a", "role": "MEOfficer"}
EX = {"user_id": "ex-1", "tenant_id": "tenant-a",
      "role": "ExpertApprover", "step_up": True}


class LifecycleTests(unittest.TestCase):
    def test_http_schedules_proposal_and_jobs(self):
        principals = {"oa": OA, "me": ME}
        events = []
        service = LifecycleService(
            permit=lambda p, s: True, record_event=events.append,
            jobs=[{"tenant_id": "tenant-a", "job_id": "job-1",
                   "category": "results",
                   "state": "blocked_no_authorization"}])
        app = create_lifecycle_profile(
            service=service,
            resolve_principal=lambda e: principals.get(
                e.get("HTTP_X_USER", "")),
            check_unsafe=lambda e, p: e.get("HTTP_X_CSRF") == "ok")
        server = make_server("127.0.0.1", 0, app)
        threading.Thread(target=server.serve_forever,
                         daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        def call(method, path, user, body=None, headers=None):
            req = urllib.request.Request(
                base + path, method=method,
                data=json.dumps(body).encode() if body else None,
                headers={"X-User": user,
                         "Content-Type": "application/json",
                         **(headers or {})})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, json.loads(e.read() or b"{}")
        try:
            status, schedules = call(
                "GET", "/api/v1/retention-schedules", "oa")
            self.assertEqual(status, 200)
            self.assertTrue(all(
                i["period"] is None and not i["automatic_deletion"]
                for i in schedules["items"]))
            status, _ = call(
                "POST", "/api/v1/retention-schedules", "oa",
                {"category": "results", "period": "P30D",
                 "justification_ref": "just-1"},
                {"Idempotency-Key": "k1", "X-CSRF": "ok"})
            self.assertEqual(status, 201)
            # Compound ISO-8601 duration (Codex regression): P1Y6M is
            # accepted as a proposal only, never activated.
            status, compound = call(
                "POST", "/api/v1/retention-schedules", "oa",
                {"category": "results", "period": "P1Y6M",
                 "justification_ref": "just-2"},
                {"Idempotency-Key": "k-compound", "X-CSRF": "ok"})
            self.assertEqual(status, 201)
            self.assertEqual(compound["period"], "P1Y6M")
            self.assertEqual(compound["state"], "proposed")
            self.assertFalse(compound["automatic_deletion"])
            for bad in ("P", "PT", "P1YT", "P6M1Y", "P1Y6X", "P0D"):
                status, _ = call(
                    "POST", "/api/v1/retention-schedules", "oa",
                    {"category": "results", "period": bad,
                     "justification_ref": "just-bad"},
                    {"Idempotency-Key": "k-" + bad, "X-CSRF": "ok"})
                self.assertEqual(status, 422, bad)
            status, proposed = call(
                "POST", "/api/v1/retention-schedules", "oa",
                {"category": "results", "period": None,
                 "justification_ref": "just-1"},
                {"Idempotency-Key": "k2", "X-CSRF": "ok"})
            self.assertEqual(status, 201)
            self.assertEqual(proposed["state"], "proposed")
            status, jobs = call("GET", "/api/v1/deletion-jobs", "oa")
            self.assertEqual(status, 200)
            self.assertEqual(jobs["items"][0]["state"],
                             "blocked_no_authorization")
            status, _ = call("POST", "/api/v1/deletion-jobs", "oa",
                             {}, {"X-CSRF": "ok"})
            self.assertEqual(status, 405)
            status, _ = call("GET", "/api/v1/deletion-jobs", "me")
            self.assertEqual(status, 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_rights_independent_approval(self):
        service = LifecycleService(
            permit=lambda p, s: True, record_event=lambda e: None)
        entry = service.draft_rights(ME, {
            "source_ref": "src-1", "purpose_ref": "purpose-1",
            "data_level": "L2"})
        with self.assertRaises(Exception):
            service.approve_rights(
                {**ME, "role": "ExpertApprover", "step_up": True},
                entry["id"])
        approved = service.approve_rights(EX, entry["id"])
        self.assertEqual(approved["state"], "approved")
        with self.assertRaises(Exception):
            service.draft_rights(ME, {
                "source_ref": "src-2", "purpose_ref": "purpose-1",
                "data_level": "L3"})


    def test_uuid_variant_self_approval_and_audit_failure(self):
        service = LifecycleService(
            permit=lambda p, s: True, record_event=lambda e: None)
        drafter = {**ME, "user_id":
                   "11111111-2222-4333-8444-555555555555"}
        entry = service.draft_rights(drafter, {
            "source_ref": "src-9", "purpose_ref": "purpose-9",
            "data_level": "L2"})
        for variant in (
                "URN:UUID:11111111-2222-4333-8444-555555555555",
                "11111111222243338444555555555555"):
            with self.assertRaises(Exception):
                service.approve_rights(
                    {"user_id": variant, "tenant_id": "tenant-a",
                     "role": "ExpertApprover", "step_up": True},
                    entry["id"])
        failing = LifecycleService(
            permit=lambda p, s: True,
            record_event=lambda e: (_ for _ in ()).throw(
                RuntimeError("audit down")))
        with self.assertRaises(Exception):
            failing.draft_rights(ME, {
                "source_ref": "src-10", "purpose_ref": "purpose-9",
                "data_level": "L2"})
        self.assertEqual(failing._rights, {})
