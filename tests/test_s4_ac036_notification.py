"""AC-036 trainee outcome notification through the actual HTTP surface."""

import json
import threading
import unittest
import urllib.error
import urllib.request
from wsgiref.simple_server import make_server

from qisha.composition import create_appeals_profile


TE = {"user_id": "te-1", "tenant_id": "tenant-a", "role": "Trainee",
      "program_id": "program-1", "trainee_in_program_id": "tip-1"}
OTHER_TE = {"user_id": "te-2", "tenant_id": "tenant-a", "role": "Trainee",
            "program_id": "program-1", "trainee_in_program_id": "tip-2"}
FOREIGN_TE = {"user_id": "te-1", "tenant_id": "tenant-b", "role": "Trainee",
              "program_id": "program-1", "trainee_in_program_id": "tip-1"}
ME = {"user_id": "me-2", "tenant_id": "tenant-a", "role": "MEOfficer",
      "step_up": True}


class Source:
    def load_evidence(self, tenant, program, tip, ref):
        return {"tenant_id": tenant, "program_id": program,
                "trainee_in_program_id": tip,
                "original_decision_maker_id": "me-1",
                "assessor_id": "as-1", "competency_impact": False}

    def load_record(self, tenant, ref):
        return {"tenant_id": tenant, "program_id": "program-1",
                "state": "committed",
                "permitted_fields": {"score": "number"},
                "performer_id": "perf-1", "competency_impact": False}


class AppealNotificationHttpTests(unittest.TestCase):
    def _app(self, events, commits, *, fail_audit=False):
        principals = {"te": TE, "other": OTHER_TE,
                      "foreign": FOREIGN_TE, "me": ME}

        def record_event(event):
            if fail_audit and event.get("event_type") == "appeal.decided":
                raise RuntimeError("synthetic audit failure")
            events.append(event)

        return create_appeals_profile(
            source=Source(),
            resolve_principal=lambda environ: principals.get(
                environ.get("HTTP_X_USER", "")),
            permit=lambda principal, scope: True,
            record_event=record_event,
            check_unsafe=lambda environ, principal:
                environ.get("HTTP_X_CSRF") == "ok",
            commit_accept=lambda record, event: commits.append((record, event)))

    def _serve(self, app):
        server = make_server("127.0.0.1", 0, app)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    @staticmethod
    def _call(base, method, path, user, body=None, headers=None):
        request = urllib.request.Request(
            base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"X-User": user, "Content-Type": "application/json",
                     **(headers or {})})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read() or b"{}")

    def _submit(self, base, key):
        status, appeal = self._call(
            base, "POST", "/api/v1/me/appeals", "te",
            {"evidence_item_ref": "ev-1", "reason_code": "wrong"},
            {"Idempotency-Key": key, "X-CSRF": "ok"})
        self.assertEqual(status, 201, appeal)
        self.assertIsNone(appeal["notification"])
        return appeal

    def test_accepted_and_rejected_outcomes_notify_only_the_trainee(self):
        for decision, reason in (("accepted", "verified"),
                                 ("rejected", "evidence is insufficient")):
            with self.subTest(decision=decision):
                events, commits = [], []
                base = self._serve(self._app(events, commits))
                appeal = self._submit(base, f"key-{decision}")

                status, decided = self._call(
                    base, "POST", f"/api/v1/appeals/{appeal['id']}/decision",
                    "me", {"decision": decision, "reason": reason},
                    {"X-CSRF": "ok", "If-Match": '"1"'})
                self.assertEqual(status, 200, decided)

                status, own = self._call(
                    base, "GET", f"/api/v1/appeals/{appeal['id']}", "te")
                self.assertEqual(status, 200, own)
                self.assertEqual(own["state"], decision)
                self.assertEqual(own["notification"], {
                    "channel": "in_app",
                    "state": "available",
                    "outcome": decision,
                    "handler_role": "MEOfficer",
                    "reason": reason if decision == "rejected" else None,
                })
                serialized = json.dumps(own, sort_keys=True)
                for private_value in ("me-2", "me-1", "as-1", "handler_id",
                                      "original_decision_maker_id",
                                      "assessor_id", "decision_reason"):
                    self.assertNotIn(private_value, serialized)

                for viewer in ("other", "foreign"):
                    status, _ = self._call(
                        base, "GET", f"/api/v1/appeals/{appeal['id']}", viewer)
                    self.assertEqual(status, 404)

                decided_events = [event for event in events
                                  if event.get("event_type") == "appeal.decided"]
                if decision == "accepted":
                    self.assertEqual(len(commits), 1)
                    decided_events.append(commits[0][1])
                    self.assertEqual(
                        commits[0][0]["notification"]["outcome"], "accepted")
                self.assertEqual(len(decided_events), 1)
                self.assertEqual(decided_events[0]["notification_channel"],
                                 "in_app")
                self.assertEqual(decided_events[0]["notification_outcome"],
                                 decision)
                self.assertNotIn(reason, json.dumps(decided_events[0]))

    def test_audit_failure_creates_no_notification_or_decision(self):
        events, commits = [], []
        base = self._serve(self._app(events, commits, fail_audit=True))
        appeal = self._submit(base, "key-audit-failure")

        status, _ = self._call(
            base, "POST", f"/api/v1/appeals/{appeal['id']}/decision", "me",
            {"decision": "rejected", "reason": "not established"},
            {"X-CSRF": "ok", "If-Match": '"1"'})
        self.assertEqual(status, 503)

        status, own = self._call(
            base, "GET", f"/api/v1/appeals/{appeal['id']}", "te")
        self.assertEqual(status, 200, own)
        self.assertEqual(own["state"], "submitted")
        self.assertEqual(own["version"], 1)
        self.assertIsNone(own["notification"])
        self.assertEqual(commits, [])

    def test_accept_commit_failure_creates_no_notification(self):
        events, commits = [], []

        def fail_commit(record, event):
            commits.append((record, event))
            raise RuntimeError("synthetic commit failure")

        principals = {"te": TE, "me": ME}
        app = create_appeals_profile(
            source=Source(),
            resolve_principal=lambda environ: principals.get(
                environ.get("HTTP_X_USER", "")),
            permit=lambda principal, scope: True,
            record_event=events.append,
            check_unsafe=lambda environ, principal:
                environ.get("HTTP_X_CSRF") == "ok",
            commit_accept=fail_commit)
        base = self._serve(app)
        appeal = self._submit(base, "key-commit-failure")
        status, _ = self._call(
            base, "POST", f"/api/v1/appeals/{appeal['id']}/decision", "me",
            {"decision": "accepted", "reason": "verified"},
            {"X-CSRF": "ok", "If-Match": '"1"'})
        self.assertEqual(status, 503)
        self.assertEqual(len(commits), 1)
        status, own = self._call(
            base, "GET", f"/api/v1/appeals/{appeal['id']}", "te")
        self.assertEqual(status, 200, own)
        self.assertEqual(own["state"], "submitted")
        self.assertEqual(own["version"], 1)
        self.assertIsNone(own["notification"])


if __name__ == "__main__":
    unittest.main()
