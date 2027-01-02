"""Follow-up rules that need no database."""

from datetime import UTC, date, datetime
from types import SimpleNamespace
import unittest

from qisha.modules.m06.ports import measured_run_evidence
from qisha.modules.m06.provenance import CalculationRun
from qisha.modules.m09.followup import ABSENCE_CODES, measured_label, projection
from qisha.modules.m09.followup_postgres import _outcome
from qisha.modules.m09.review import ReviewError

from test_s1_bl_027_provenance import snapshot

VERSIONS = {"instruments": {"id": "i", "sha256": "1"}, "skills": {"id": "s", "sha256": "2"}}
START = date(2031, 2, 1)


class FollowUpRuleTests(unittest.TestCase):
    def label(self, *times, outcome=VERSIONS, value=1):
        return measured_label(baseline=VERSIONS, outcome=outcome, value=value, start=START, end=date(2031, 3, 1),
                              measured=tuple(datetime.fromisoformat(time) for time in times) or None)

    def test_descriptive_needs_equal_versions_and_every_measurement_inside_the_window(self):
        inside = ("2031-02-01T00:00:00+00:00", "2031-03-01T23:59:59+00:00")
        self.assertEqual(self.label(*inside), "descriptive")
        changed = VERSIONS | {"skills": {"id": "s", "sha256": "3"}}
        for reason, label in (
                ("version", self.label(*inside, outcome=changed)), ("no value", self.label(*inside, value=None)),
                ("unknown time", self.label()),
                ("early", self.label("2031-01-31T23:59:59+00:00", inside[1])),
                ("late", self.label(inside[0], "2031-03-02T00:00:00+00:00")),
                # The window is in UTC dates, whatever offset the source used.
                ("offset", self.label("2031-02-01T01:00:00+03:00", inside[1]))):
            with self.subTest(reason):
                self.assertEqual(label, "inconclusive")

    def test_measurement_times_come_from_the_scored_post_results(self):
        def measured(*changes):
            data = snapshot()
            for row, change in zip(data["observations"], changes):
                row |= change
            data["observations"] += changes[3:]
            return measured_run_evidence(CalculationRun.create(snapshot=data))[2]
        day = [datetime(2031, 2, number, tzinfo=UTC) for number in range(1, 6)]
        times = [{"assessed_at": day[0]}, {"assessed_at": day[1]}, {"assessed_at": day[2]}]
        self.assertEqual(measured(*times), (day[1], day[2]))
        self.assertIsNone(measured(*times[:2]))
        retake = {"member": "p1", "occasion": "post", "score": "95", "status": "accepted",
                  "assessed_at": day[4], "attempt_seq": 2}
        # The first valid attempt is the scored one; other people and unscored rows do not count.
        self.assertEqual(measured(*times, retake, retake | {"member": "p9"},
                                  retake | {"member": "p2", "score": None}), (day[1], day[2]))

    def test_projection_withholds_everything_derived_from_an_outcome(self):
        value = projection(identifier="f", action_id="a", declared_at=datetime(2030, 1, 1, tzinfo=UTC),
                           start=START, end=START, baseline_run_id="r", recorded=True)
        self.assertEqual(value.keys(), {"id", "action_id", "declared_at", "window", "baseline_run_id", "version"})

    def test_only_catalogued_absence_codes_reach_the_store(self):
        self.assertEqual(ABSENCE_CODES, {"no_measurement", "cohort_unavailable", "instrument_unavailable"})
        for body in ({"absence_reason_code": "withheld"}, {"absence_reason_code": "insufficient"},
                     {"absence_reason_code": "stale"}, {"absence_reason_code": None}, {},
                     {"absence_reason_code": "no_measurement", "outcome_run_id": str(START)}):
            with self.subTest(body), self.assertRaises(ReviewError) as caught:
                _outcome(body)
            self.assertEqual(caught.exception.code, "validation_failed")


class FollowUpRouteTests(unittest.TestCase):
    ORIGIN = "https://spa.example.test"

    def call(self, method, path, mounted=True):
        from qisha.composition import create_app

        def inner(environ, start_response):
            start_response("200 OK", [])
            return [b"follow-up"]

        app = create_app(sessions=SimpleNamespace(policy=SimpleNamespace(allowed_origins={self.ORIGIN})),
                         followups_app=inner if mounted else None, allowed_origins=[self.ORIGIN])
        captured = {}
        body = b"".join(app({"REQUEST_METHOD": method, "PATH_INFO": path, "HTTP_ORIGIN": self.ORIGIN},
                            lambda status, headers: captured.update(status=int(status[:3]), headers=dict(headers))))
        return captured["status"], captured["headers"], body

    def test_only_the_three_follow_up_routes_are_mounted(self):
        for path in ("/api/v1/corrective-actions/a/follow-ups", "/api/v1/follow-ups/f", "/api/v1/follow-ups/f/outcome"):
            with self.subTest(path):
                status, headers, body = self.call("POST", path)
                self.assertEqual((status, body), (200, b"follow-up"))
                self.assertEqual(headers["Access-Control-Expose-Headers"], "ETag, Idempotent-Replayed")
                self.assertEqual(self.call("OPTIONS", path)[1]["Access-Control-Allow-Headers"],
                                 "Content-Type, X-CSRF-Token, Idempotency-Key, If-Match")
                self.assertEqual(self.call("POST", path, mounted=False)[0], 404)
        for path in ("/api/v1/corrective-actions/a", "/api/v1/corrective-actions", "/api/v1/follow-ups",
                     "/api/v1/follow-ups/f/other", "/api/v1/reviews/r/corrective-actions",
                     "/api/v1/recommendations/r/loop-events"):
            with self.subTest(path):
                self.assertEqual(self.call("POST", path)[0], 404)
