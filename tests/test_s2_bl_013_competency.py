import unittest
from qisha.modules.m10.competency import CompetencyError, CompetencyService

EXPERT = {"user_id": "ex-1", "tenant_id": "tenant-a",
          "role": "ExpertApprover", "step_up": True}
PAYLOAD = {
    "trainee_in_program_id": "tip-1", "program_id": "program-1",
    "skill_code": "skill-1", "skill_version": "v1",
    "rubric_version_id": "rubric-1",
    "instrument_type": "observed_performance",
    "assessor_scores": [{"assessor_id": "as-1",
                         "indicator_ref": "ind-1", "score_ref": "sc-1"}],
    "agreement_plan_ref": "plan-1", "cohort_trainer_id": "tr-1",
    "decision": "reviewed_met", "reason": "observed"}


class Source:
    def load_rubric(self, tenant, rubric_id):
        return {"status": "approved", "tenant_id": tenant,
                "program_id": "program-1", "skill_code": "skill-1",
                "skill_version": "v1", "agreement_plan_ref": "plan-1"}

    def load_context(self, tenant, program, trainee, skill):
        return {"cohort_trainer_id": "tr-1",
                "rubric_version_id": "rubric-1",
                "assessor_scores": PAYLOAD["assessor_scores"]}


def service(events=None):
    return CompetencyService(
        Source(), permit=lambda p, s: True,
        record_event=(events.append if events is not None
                      else lambda e: None))


class CompetencyTests(unittest.TestCase):
    def test_decision_and_read(self):
        events = []
        svc = service(events)
        record = svc.decide(EXPERT, dict(PAYLOAD), "key-1")
        self.assertEqual(record["state"], "reviewed_met")
        self.assertEqual(events[0]["event_type"], "competency.decided")
        self.assertEqual(svc.get(EXPERT, record["id"])["id"], record["id"])
        self.assertEqual(svc.decide(EXPERT, dict(PAYLOAD), "key-1"), record)

    def test_reviewer_separation_and_gates(self):
        svc = service()
        bad = dict(PAYLOAD, cohort_trainer_id="ex-1")
        with self.assertRaises(CompetencyError):
            svc.decide(EXPERT, bad, "key-2")
        bad = dict(PAYLOAD, instrument_type="knowledge")
        with self.assertRaises(CompetencyError):
            svc.decide(EXPERT, bad, "key-3")
        bad = dict(PAYLOAD, assessor_scores=[])
        with self.assertRaises(CompetencyError):
            svc.decide(EXPERT, bad, "key-4")
        with self.assertRaises(CompetencyError):
            svc.decide(dict(EXPERT, step_up=False), dict(PAYLOAD), "key-5")


if __name__ == "__main__":
    unittest.main()
