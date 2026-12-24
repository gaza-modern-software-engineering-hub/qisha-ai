import copy
import json
import unittest
from fractions import Fraction

from qisha.composition import create_metrics_profile
from qisha.modules.m06.dashboard import completeness_dashboard
from qisha.modules.m06.metrics_http import create_metrics_app


PRINCIPAL = {"user_id": "me1", "tenant_id": "t1",
             "cohort_id": "c1", "role": "MEOfficer"}
RUN = {
    "id": "run1", "tenant_id": "t1", "cohort_id": "c1",
    "skill_code": "skill-1", "state": "current",
    "result_status": "OK", "period": "2026-A",
    "versions": {"roster": "roster-v2", "definitions": "def-v3",
                 "instrument": "inst-v1", "target": "target-v1"},
    "source_refs": ["batch-7"],
    "exclusions": {"EX-NOT-ELIGIBLE": {"n": 6, "state": "available"},
                   "EX-SKILL-COVERAGE": {"state": "withheld"}},
    "denominators": {"E": 40, "K": 24, "V": 32, "A": 16},
    "secret": "must-not-leak",
}


def dashboard(counts, proof=lambda scope: True, **overrides):
    bindings = {"tenant_id": "t1", "cohort_id": "c1",
                "run_id": "run1", "proof_key": b"proof-key",
                "disclosure_proof": proof}
    bindings.update(overrides)
    return completeness_dashboard(counts, **bindings)


class Service:
    def __init__(self, runs=None):
        self.runs = [copy.deepcopy(RUN)] if runs is None else runs

    def list_runs(self, principal):
        return self.runs

    def get_run(self, principal, run_id):
        return next((run for run in self.runs
                     if isinstance(run, dict)
                     and run.get("id") == run_id), None)


def call(app, path, method="GET", query="", headers=None):
    captured = {}
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path,
               "QUERY_STRING": query}
    environ.update(headers or {})
    body = b"".join(app(
        environ,
        lambda status, response_headers: captured.update(
            status=status, headers=dict(response_headers))))
    return captured["status"], captured["headers"], json.loads(body)


def metrics_app(service=None, principal=None, permit=None,
                proof=lambda scope: True, proof_key="proof-key"):
    return create_metrics_app(
        service or Service(),
        resolve_principal=lambda environ: copy.deepcopy(
            PRINCIPAL if principal is None else principal),
        permit=permit or (lambda principal, resource, action, scope: True),
        proof_key=proof_key, disclosure_proof=proof)


class ProofKeyBindingTests(unittest.TestCase):
    def test_bytes_and_text_keys_bind_identically_on_every_surface(self):
        def scopes_for(key):
            scopes = []
            app = metrics_app(
                proof_key=key,
                proof=lambda scope: scopes.append(scope) or True)
            for suffix in ("", "/run1", "/run1/metrics"):
                status, _, _ = call(app, "/api/v1/calculation-runs" + suffix)
                self.assertTrue(status.startswith("200"), suffix)
            return scopes

        self.assertEqual(scopes_for(b"proof-key"), scopes_for("proof-key"))


class DashboardTests(unittest.TestCase):
    def test_authorized_completeness_and_small_cell(self):
        result = dashboard({"E": 40, "K": 24, "V": 32, "A": 16})
        self.assertEqual(result["state"], "available")
        self.assertEqual(result["denominators"]["E"],
                         {"n": 40, "state": "available"})
        self.assertEqual(
            result["metrics"]["pair_coverage_pct"]["exact"], "60")
        self.assertEqual(
            result["metrics"]["evidence_coverage_pct"]["display"],
            "80.00")
        self.assertEqual(
            result["metrics"]["attainment_pct"]["exact"], "50")
        self.assertEqual(result["metrics"]["missing_or_insufficient"],
                         {"n": 8, "state": "available"})

        small = dashboard({"E": 40, "K": 1, "V": 32, "A": 16})
        self.assertEqual(small["denominators"]["K"],
                         {"state": "withheld"})
        self.assertEqual(small["metrics"]["pair_coverage_pct"],
                         {"state": "withheld"})
        self.assertEqual(
            small["metrics"]["evidence_coverage_pct"]["display"],
            "80.00")

    def test_proof_is_affirmative_and_composition_bound(self):
        counts = {"E": 40, "K": 24, "V": 32, "A": 16}
        self.assertEqual(dashboard(counts, proof=None),
                         {"state": "withheld"})
        self.assertEqual(dashboard(counts, proof=lambda scope: "yes"),
                         {"state": "withheld"})

        def raising(scope):
            raise RuntimeError("proof unavailable")

        self.assertEqual(dashboard(counts, proof=raising),
                         {"state": "withheld"})

        scopes = []
        dashboard(counts, proof=lambda scope: scopes.append(scope) or True)
        dashboard({"E": 40, "K": 25, "V": 32, "A": 16},
                  proof=lambda scope: scopes.append(scope) or True)
        self.assertNotEqual(scopes[0], scopes[1])
        self.assertRegex(scopes[0][-1], r"\A[0-9a-f]{64}\Z")

    def test_complement_and_boundary_hold_before_proof(self):
        calls = []

        def proof(scope):
            calls.append(scope)
            return True

        for counts in ({"E": 40, "K": 39, "V": 32, "A": 16},
                       {"E": 20, "K": 10, "V": 6, "A": 0},
                       {"E": 15, "K": 10, "V": 5, "A": 0}):
            self.assertEqual(dashboard(counts, proof=proof),
                             {"state": "withheld"})
        self.assertEqual(calls, [])

    def test_complete_unavailable_and_malformed(self):
        full = dashboard({"E": 40, "K": 40, "V": 40, "A": 40})
        self.assertEqual(full["denominators"]["A"]["n"], 40)
        self.assertEqual(full["metrics"]["missing_or_insufficient"],
                         {"n": 0, "state": "available"})
        self.assertEqual(
            full["metrics"]["pair_coverage_pct"]["display"], "100.00")

        zero = dashboard({"E": 0, "K": 0, "V": 0, "A": 0})
        self.assertEqual(zero["state"], "unavailable")
        self.assertEqual(
            dashboard({"E": 0, "K": 0, "V": 0, "A": 0}, proof=None),
            {"state": "withheld"})
        for counts in ({"E": True, "K": 0, "V": 0, "A": 0},
                       {"E": 40, "K": 41, "V": 32, "A": 16},
                       {"E": 40, "K": 24, "V": 32},
                       {"E": 40, "K": 24, "V": 32, "A": 16, "X": 1}):
            self.assertEqual(dashboard(counts), {"state": "withheld"})

    def test_result_status_coherence(self):
        counts = {"E": 40, "K": 24, "V": 32, "A": 16}
        for status in ("NO_APPROVED_TARGET", "RAW_UNITS_ONLY",
                       "REJECTED", "DENIED", "INCOMPATIBLE_GROUPS",
                       "BLOCKED_UNSUPPORTED_CLAIM",
                       "INSUFFICIENT_EVIDENCE"):
            self.assertEqual(
                dashboard(counts, result_status=status),
                {"state": "withheld"})
        zero = dashboard({"E": 0, "K": 0, "V": 0, "A": 0},
                         result_status="NO_APPROVED_TARGET")
        self.assertEqual(zero["state"], "unavailable")
        self.assertEqual(zero["context"]["result_status"],
                         "NO_APPROVED_TARGET")

    def test_arabic_display_parity(self):
        result = dashboard({"E": 40, "K": 24, "V": 32, "A": 16},
                           language="ar")
        metric = result["metrics"]["evidence_coverage_pct"]
        self.assertEqual(metric["display"], "80.00")
        self.assertEqual(metric["display_text"], "٨٠٫٠٠٪")
        self.assertEqual(result["labels"]["withheld"],
                         "محجوب لحماية الخصوصية")


class MetricsHttpTests(unittest.TestCase):
    def test_authorized_list_detail_metrics_and_permit_scope(self):
        permits = []

        def permit(principal, resource, action, scope):
            permits.append((resource, action, dict(scope)))
            return True

        app = metrics_app(permit=permit)
        status, headers, body = call(app, "/api/v1/calculation-runs")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertNotIn("etag", headers)
        self.assertEqual(body["items"][0]["id"], "run1")
        self.assertNotIn("denominators", body["items"][0])

        status, _, body = call(app, "/api/v1/calculation-runs/run1")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(body["versions"]["roster"], "roster-v2")
        self.assertEqual(body["skill_code"], "skill-1")
        self.assertEqual(body["result_status"], "OK")
        self.assertNotIn("secret", body)
        self.assertNotIn("denominators", body)

        status, _, body = call(
            app, "/api/v1/calculation-runs/run1/metrics",
            query="language=ar")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(
            body["metrics"]["pair_coverage_pct"]["display"], "60.00")
        self.assertEqual(
            body["metrics"]["pair_coverage_pct"]["display_text"],
            "٦٠٫٠٠٪")
        self.assertEqual(body["context"], {
            "calculation_run_id": "run1", "cohort_id": "c1",
            "skill_code": "skill-1", "period": "2026-A",
            "result_status": "OK", "temporal_state": "current"})
        self.assertIn("attainment_pct", body["metrics"])
        self.assertTrue(all(
            resource == "R13" and action == "READ"
            for resource, action, _ in permits))
        self.assertEqual(permits[-1][2]["cohort_id"], "c1")
        self.assertEqual(permits[-1][2]["route"], "API-M-04")

    def test_proof_gating_uniform_denial_and_falsy_key(self):
        for proof, key in ((lambda scope: False, "proof-key"),
                           (None, "proof-key"),
                           (lambda scope: True, "")):
            app = metrics_app(proof=proof, proof_key=key)
            _, _, listed = call(app, "/api/v1/calculation-runs")
            self.assertEqual(listed, {"items": [], "next_cursor": None,
                                      "state": "withheld"})
            denied = [call(app, path)[::2] for path in (
                "/api/v1/calculation-runs/run1",
                "/api/v1/calculation-runs/run1/metrics",
                "/api/v1/calculation-runs/missing",
                "/api/v1/calculation-runs/missing/metrics")]
            self.assertTrue(all(status.startswith("404")
                                for status, _ in denied))
            self.assertTrue(all(body == denied[0][1]
                                for _, body in denied))

    def test_list_detail_proof_digest_binds_released_payload(self):
        scopes = []
        proof = lambda scope: scopes.append(scope) or True
        call(metrics_app(proof=proof), "/api/v1/calculation-runs")
        changed = copy.deepcopy(RUN)
        changed["period"] = "2026-B"
        call(metrics_app(Service([changed]), proof=proof),
             "/api/v1/calculation-runs")
        call(metrics_app(proof=proof), "/api/v1/calculation-runs/run1")
        call(metrics_app(Service([changed]), proof=proof),
             "/api/v1/calculation-runs/run1")
        self.assertNotEqual(scopes[0], scopes[1])
        self.assertNotEqual(scopes[2], scopes[3])

    def test_snapshot_integrity_during_proof(self):
        run = copy.deepcopy(RUN)
        run["state"] = ["current"]

        def proof(scope):
            run["state"].append("SECRET")
            return True

        # A nested state is malformed for the closed detail shape and
        # must not be released after mutation during proof.
        status, _, body = call(
            metrics_app(Service([run]), proof=proof),
            "/api/v1/calculation-runs/run1")
        self.assertTrue(status.startswith("404"))
        self.assertNotIn("SECRET", json.dumps(body))

        run = copy.deepcopy(RUN)

        def mutating_proof(scope):
            run["period"] = "SECRET"
            run["denominators"]["E"] = 400
            return True

        status, _, body = call(
            metrics_app(Service([run]), proof=mutating_proof),
            "/api/v1/calculation-runs/run1")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(body["period"], "2026-A")

    def test_scope_role_and_cross_scope_refusal(self):
        other_cohort = copy.deepcopy(RUN)
        other_cohort["cohort_id"] = "c2"
        app = metrics_app(Service([other_cohort]))
        _, _, listed = call(app, "/api/v1/calculation-runs")
        self.assertEqual(listed["items"], [])
        for path in ("/api/v1/calculation-runs/run1",
                     "/api/v1/calculation-runs/run1/metrics"):
            self.assertTrue(call(app, path)[0].startswith("404"))

        cohortless = dict(PRINCIPAL)
        del cohortless["cohort_id"]
        self.assertTrue(call(
            metrics_app(principal=cohortless),
            "/api/v1/calculation-runs")[0].startswith("401"))
        trainee = dict(PRINCIPAL, role="Trainee")
        self.assertTrue(call(
            metrics_app(principal=trainee),
            "/api/v1/calculation-runs")[0].startswith("401"))

    def test_filters_pagination_and_query_validation(self):
        second = copy.deepcopy(RUN)
        second.update(id="run2", period="2026-B", state="stale")
        app = metrics_app(Service([second, copy.deepcopy(RUN)]))
        _, _, body = call(app, "/api/v1/calculation-runs",
                          query="limit=1")
        self.assertEqual([item["id"] for item in body["items"]],
                         ["run1"])
        self.assertEqual(body["next_cursor"], "run1")
        _, _, body = call(app, "/api/v1/calculation-runs",
                          query="limit=1&cursor=run1")
        self.assertEqual([item["id"] for item in body["items"]],
                         ["run2"])
        _, _, body = call(app, "/api/v1/calculation-runs",
                          query="state=stale")
        self.assertEqual([item["id"] for item in body["items"]],
                         ["run2"])
        _, _, body = call(app, "/api/v1/calculation-runs",
                          query="period=2026-B")
        self.assertEqual([item["id"] for item in body["items"]],
                         ["run2"])
        self.assertTrue(call(
            app, "/api/v1/calculation-runs",
            query="unknown=1")[0].startswith("422"))

    def test_malformed_binder_fails_closed_typed(self):
        def raising_resolver(environ):
            raise RuntimeError("resolver failed")

        app = create_metrics_app(
            Service(), resolve_principal=raising_resolver,
            permit=lambda *args: True, proof_key="k",
            disclosure_proof=lambda scope: True)
        status, _, body = call(app, "/api/v1/calculation-runs")
        self.assertTrue(status.startswith("401"))
        self.assertEqual(body["error"]["code"], "unauthenticated")

        class BrokenService:
            def list_runs(self, principal):
                return None

            def get_run(self, principal, run_id):
                return "not-a-run"

        app = metrics_app(BrokenService())
        status, _, body = call(app, "/api/v1/calculation-runs")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(body["state"], "withheld")
        self.assertTrue(call(
            app, "/api/v1/calculation-runs/run1")[0].startswith("404"))

        status, _, body = call(app, "/api/v1/calculation-runs",
                               method="POST", query="language=ar")
        self.assertTrue(status.startswith("405"))
        self.assertEqual(body["error"]["message"],
                         "الطريقة غير مسموحة")

    def test_unproved_cursor_filter_and_malformed_list_oracle(self):
        app = metrics_app(proof=lambda scope: False)
        responses = [call(app, "/api/v1/calculation-runs", query=query)
                     for query in ("cursor=run1", "cursor=missing",
                                   "cursor=run1&state=current",
                                   "cursor=run1&state=stale",
                                   "cursor=run1&period=2026-A",
                                   "cursor=run1&period=other")]
        self.assertTrue(all(status.startswith("200")
                            for status, _, _ in responses))
        self.assertTrue(all(body == responses[0][2]
                            for _, _, body in responses))

        malformed = copy.deepcopy(RUN)
        del malformed["versions"]
        for proof in (lambda scope: False, lambda scope: True):
            status, _, body = call(
                metrics_app(Service([malformed]), proof=proof),
                "/api/v1/calculation-runs")
            self.assertTrue(status.startswith("200"))
            self.assertEqual(body["state"], "withheld")
            status, _, body = call(
                metrics_app(proof=proof), "/api/v1/calculation-runs",
                query="cursor=missing")
            self.assertTrue(status.startswith("200"))
            self.assertEqual(body["state"], "withheld")

    def test_detail_context_required_and_exclusion_catalogue(self):
        codes = (
            "EX-AMBIGUOUS-DECIMAL", "EX-APPLICABILITY-INVALID",
            "EX-APPLICABILITY-MISSING", "EX-ATTEMPT-TIE-SUSPENDED",
            "EX-CONFLICT-QUARANTINE", "EX-DUP-IDENTICAL",
            "EX-INVALID-RANGE", "EX-INVALID-VALUE", "EX-MISSING-POST",
            "EX-MISSING-PRE", "EX-NO-POLICY-MULTI-ATTEMPT",
            "EX-NOT-ELIGIBLE", "EX-OVERLAPPING-GROUPS",
            "EX-POST-VERSION-MISMATCH", "EX-PRE-INCOMPATIBLE",
            "EX-SKILL-COVERAGE")
        run = copy.deepcopy(RUN)
        run["exclusions"] = {
            code: {"n": 6, "state": "available"} for code in codes}
        status, _, body = call(
            metrics_app(Service([run])),
            "/api/v1/calculation-runs/run1")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(set(body["exclusions"]), set(codes))

        for field in ("versions", "source_refs", "exclusions",
                      "skill_code", "result_status"):
            incomplete = copy.deepcopy(RUN)
            del incomplete[field]
            self.assertTrue(call(
                metrics_app(Service([incomplete])),
                "/api/v1/calculation-runs/run1")[0].startswith("404"))
            self.assertTrue(call(
                metrics_app(Service([incomplete])),
                "/api/v1/calculation-runs/run1/metrics")[0]
                .startswith("404"))

    def test_get_run_failure_and_permit_mutation_snapshot(self):
        class RaisingService(Service):
            def get_run(self, principal, run_id):
                raise RuntimeError("store failed")

        for path in ("/api/v1/calculation-runs/run1",
                     "/api/v1/calculation-runs/run1/metrics"):
            self.assertTrue(call(
                metrics_app(RaisingService()), path)[0]
                .startswith("404"))

        run = copy.deepcopy(RUN)
        calls = []

        def permit(principal, resource, action, scope):
            calls.append(scope["cohort_id"])
            if len(calls) == 2:
                run["cohort_id"] = "c2"
                run["period"] = "SECRET"
            return True

        status, _, body = call(
            metrics_app(Service([run]), permit=permit),
            "/api/v1/calculation-runs/run1/metrics")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(body["context"]["cohort_id"], "c1")
        self.assertEqual(body["context"]["period"], "2026-A")

    def test_permit_cannot_mutate_authorized_principal_or_scope(self):
        other = copy.deepcopy(RUN)
        other.update(id="run2", cohort_id="c2")

        def permit(principal, resource, action, scope):
            principal["cohort_id"] = "c2"
            scope["cohort_id"] = "c2"
            scope["tenant_id"] = "other"
            scope["route"] = "OTHER"
            return True

        app = metrics_app(Service([copy.deepcopy(RUN), other]),
                          permit=permit)
        status, _, body = call(app, "/api/v1/calculation-runs")
        self.assertTrue(status.startswith("200"))
        self.assertEqual([item["id"] for item in body["items"]],
                         ["run1"])
        status, _, body = call(
            app, "/api/v1/calculation-runs/run1/metrics")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(body["context"]["cohort_id"], "c1")

    def test_unencodable_proof_key_fails_closed(self):
        bad_key = "\ud800"
        self.assertEqual(
            completeness_dashboard(
                {"E": 40, "K": 24, "V": 32, "A": 16},
                tenant_id="t1", cohort_id="c1", run_id="run1",
                proof_key=bad_key,
                disclosure_proof=lambda scope: True),
            {"state": "withheld"})
        app = metrics_app(proof_key=bad_key)
        status, _, body = call(app, "/api/v1/calculation-runs")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(body["state"], "withheld")
        for path in ("/api/v1/calculation-runs/run1",
                     "/api/v1/calculation-runs/run1/metrics",
                     "/api/v1/calculation-runs/missing",
                     "/api/v1/calculation-runs/missing/metrics"):
            self.assertTrue(call(app, path)[0].startswith("404"))
        with self.assertRaises(ValueError):
            create_metrics_profile(
                service=Service(), resolve_principal=lambda environ: {},
                permit=lambda *args: True, proof_key=bad_key)

    def test_composition_withholds_until_release_history_exists(self):
        bindings = {
            "service": Service(),
            "resolve_principal": lambda environ: dict(PRINCIPAL),
            "permit": lambda *args: True,
        }
        app = create_metrics_profile(proof_key="k", **bindings)
        for suffix in ("/run1", "/run1/metrics"):
            status, _, _ = call(app, "/api/v1/calculation-runs" + suffix)
            self.assertTrue(status.startswith("404"), suffix)
        _, _, body = call(app, "/api/v1/calculation-runs")
        self.assertEqual(body["state"], "withheld")
        self.assertEqual(body["items"], [])
        with self.assertRaises(TypeError):
            create_metrics_profile(
                proof_key="k", disclosure_proof=lambda scope: True, **bindings)
        with self.assertRaises(ValueError):
            create_metrics_profile(proof_key="", **bindings)


if __name__ == "__main__":
    unittest.main()
