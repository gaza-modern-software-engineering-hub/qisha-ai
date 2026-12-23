"""v1.17: availability-lag descriptive statistics are per development season; eligibility under a delay is reported apart from visibility; and the
holdout ledger cannot be shared by custody records of different availability lags (the defect that stopped the v1.16 sensitivity). SYNTHETIC tables only."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_adapter_quality_v112 as q  # noqa: E402
import adapter as ad  # noqa: E402
import workflow as wf  # noqa: E402

BASE = q.Sensitivity.BASE


def two_seasons():
    """Season B has one submission on day 3; season J has one on day 25 (so a 7-day delay hides it)."""
    t = q.tables()
    t["courses"].append({"code_module": "AAA", "code_presentation": "2013J", "length": 260})
    t["assessments"].append({"code_module": "AAA", "code_presentation": "2013J", "id_assessment": 20, "assessment_type": "TMA", "date": 25, "weight": "10"})
    t["studentRegistration"].append({"code_module": "AAA", "code_presentation": "2013J", "id_student": 2, "date_registration": -5, "date_unregistration": None})
    t["studentInfo"].append(dict(t["studentInfo"][0], code_presentation="2013J", id_student=2))
    t["studentAssessment"][0]["date_submitted"] = 3
    t["studentAssessment"].append({"id_assessment": 20, "id_student": 2, "date_submitted": 25, "is_banked": 0, "score": "50"})
    return t


class PerSeason(unittest.TestCase):
    def test_each_season_is_described_from_its_own_presentation(self):
        t = two_seasons()
        b = ad.availability_sensitivity(t, BASE, season_code="B")
        j = ad.availability_sensitivity(t, BASE, season_code="J")
        self.assertEqual((b["presentations"], j["presentations"]), ("2013B", "2013J"))
        self.assertEqual((b["lags"]["lag_0"]["activity_events"], j["lags"]["lag_0"]["activity_events"]), (1, 1))
        self.assertEqual((b["lags"]["lag_7"]["visible_by_cutoff"], j["lags"]["lag_7"]["visible_by_cutoff"]), (1, 0))
        pooled = ad.availability_sensitivity(t, BASE)
        self.assertEqual(pooled["lags"]["lag_0"]["activity_events"], 2)  # the pooled form is still available but is named as such
        self.assertEqual(pooled["presentations"], "2013")

    def test_eligibility_under_a_delay_is_reported_separately_from_visibility(self):
        t = two_seasons()
        t["studentRegistration"][-1]["date_registration"] = 25  # registered late: invisible once a 7-day delay applies
        r = ad.availability_sensitivity(t, BASE, season_code="J")["lags"]
        self.assertEqual([r[k]["enrollments_with_registration_visible"] for k in ("lag_0", "lag_7", "lag_14")], [1, 0, 0])

    def test_an_unknown_season_is_refused_and_the_holdout_year_stays_excluded(self):
        t = two_seasons()
        for kw in (dict(season_code="A"), dict(season_code="2014B"), dict(season_code="B", dev_year="2014")):
            with self.assertRaises(ad.Refused):
                ad.availability_sensitivity(t, BASE, **kw)


class LedgerPerLag(unittest.TestCase):
    def test_one_ledger_accepts_only_its_own_custody_identity_and_a_separate_one_accepts_another(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        rec = {"data_kind": "RESEARCH_AUTHORIZED", "custody_sha256": "a" * 64, "holdout_membership_sha256": "b" * 64, "design_sha256": "c" * 64,
               "dataset_manifest_sha256": "d" * 64, "inputs_binding_sha256": "e" * 64}
        first = wf.ledger_bind(d / "primary", rec)
        self.assertEqual(wf.ledger_bind(d / "primary", rec), first)  # same identity: accepted again
        self.assertEqual(wf.ledger_bind(d / "primary", dict(rec, custody_sha256="f" * 64)), first)  # the identity is dataset + holdout MEMBERSHIP only
        other = dict(rec, holdout_membership_sha256="f" * 64)  # a delay changes who is eligible, so the holdout membership of a lagged re-run differs
        with self.assertRaisesRegex(wf.Refused, "holdout_ledger_identity_mismatch"):
            wf.ledger_bind(d / "primary", other)
        self.assertNotEqual(wf.ledger_bind(d / "primary.sens7", other)["ledger_id"], first["ledger_id"])


if __name__ == "__main__":
    unittest.main()
