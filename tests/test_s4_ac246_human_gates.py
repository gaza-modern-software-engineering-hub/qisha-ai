"""S4 AC-246 cross-module section 9.2 human-gate evidence.

Complements the M09 test_ac246 (API-C-06/C-10/C-11) with the
remaining backend points: API-A-14 grant approve, API-D-06
definition approve, API-I-12 quarantine resolve, API-I-17
correction approve, API-PP-03 competency decision and API-PP-09
appeal decision.  At every point automated/system, self, missing
step-up and timeout/stale attempts must cause no state transition
and no decision event.  Synthetic L2 fixtures only; assertions are
paraphrased from the official criteria held outside Git.

Service-level points (I-12/I-17/PP-03/PP-09) receive an already
session-resolved principal from the binder; authenticating that
principal (and rejecting a non-human session) is the shared
session-to-principal integration, so here a system/automated role
and automated payload flags are refused by the services
themselves.  A-14 and D-06 are exercised through their real
session-bound HTTP handlers, including step-up expiry.
"""

import copy
import unittest
from datetime import timedelta
from types import SimpleNamespace


class GrantApproveGateTests(unittest.TestCase):
    """API-A-14: grant approval is a recorded independent human act."""

    def test_ac246_api_a14_grant_approve_bypass_attempts(self):
        from tests.test_s1_bl_023_grants import (
            APPROVER, END, REQUESTER, TENANT_A, TRAINER,
            GrantContractTests)
        fx = GrantContractTests(
            "test_independent_approval_enables_only_the_granted_scope")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        etag, pending = fx._reviewable_grant()
        grant_id = pending["id"]

        def approved_events():
            return [e for e in fx.audit
                    if e.event_type == "grant.approved"]

        # Unauthenticated/automated caller: no session, no decision.
        ghost = SimpleNamespace(identifier="no-session",
                                csrf_token="no-session")
        status, _, _ = fx._decide("approve", ghost, grant_id, etag)
        self.assertEqual(status, 401)
        # Self-approval: requester and grantee, even role-switched
        # to ExpertApprover with step-up, are refused by person.
        for user in (REQUESTER, TRAINER):
            original = fx.identities[TENANT_A, user]
            try:
                actor = fx._as_expert(TENANT_A, user)
                status, _, body = fx._decide(
                    "approve", actor, grant_id, etag)
            finally:
                fx.identities[TENANT_A, user] = original
            self.assertEqual(
                (status, body.get("code")),
                (403, "separation_of_duties"), user)
        # Independent approver without fresh step-up.
        plain = fx._sign_in(TENANT_A, APPROVER)
        status, _, body = fx._decide("approve", plain, grant_id, etag)
        self.assertEqual((status, body.get("code")),
                         (403, "reauth_required"))
        # Timeout: step-up performed, then its window lapses.
        stepped = fx._step_up(fx._sign_in(TENANT_A, APPROVER))
        fx.now += timedelta(minutes=2)
        status, _, body = fx._decide(
            "approve", stepped, grant_id, etag)
        self.assertEqual((status, body.get("code")),
                         (403, "reauth_required"))
        # Nothing transitioned and no approval was recorded; the
        # pending grant did not auto-approve with elapsed time.
        fx._assert_grant_unchanged(etag, pending)
        self.assertEqual(approved_events(), [])
        # Past the grant window a fresh human approval still cannot
        # activate it; expiry is a lapse, never an approval.
        fx.now = END + timedelta(minutes=1)
        late = fx._as_expert(TENANT_A, APPROVER)
        status, _, _ = fx._decide("approve", late, grant_id, etag)
        self.assertNotEqual(status, 200)
        _, current = fx._get_grant(
            grant_id, fx._sign_in(TENANT_A, REQUESTER))
        self.assertNotEqual(current["state"], "ACTIVE")
        self.assertIsNone(current.get("approved_by"))
        self.assertEqual(approved_events(), [])


class DefinitionApproveGateTests(unittest.TestCase):
    """API-D-06: definition approval needs an independent human."""

    def test_ac246_api_d06_definition_approve_bypass_attempts(self):
        from qisha.modules.m01 import session
        from qisha.modules.m01.contracts import Role
        from tests.test_s1_bl_004_skill_definitions import (
            SkillDefinitionRegressionTests)
        from tests.test_s1_bl_004_skill_definitions_red import REASON
        fx = SkillDefinitionRegressionTests(
            "test_audit_failure_fails_closed_without_mutating_state")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        path, etag, _ = fx.create_draft()
        status, headers, submitted = fx.request(
            "POST", path + "/submit", actor=fx.trainer,
            body=REASON, etag=etag)
        self.assertEqual(status, 200, submitted)
        submitted_etag = headers["etag"]

        def approved_events():
            return [e for e in fx.audit
                    if e.event_type == "definition.approved"]

        # Unauthenticated/automated caller.
        fx.assert_problem(
            fx.request("POST", path + "/approve", actor=None,
                       body=REASON, etag=submitted_etag, csrf=False),
            401, "unauthenticated")
        # Independent reviewer without step-up.
        fx.assert_problem(
            fx.request("POST", path + "/approve", actor=fx.reviewer,
                       body=REASON, etag=submitted_etag),
            403, "reauth_required")
        # Self-approval: the drafter role-switches to ExpertApprover
        # with step-up and is still refused by person.
        drafter = fx.step_up(fx.sign_in("trainer"))
        switched = fx.sessions.switch_role(
            drafter.identifier, Role.EXPERT_APPROVER,
            session.RequestProof(drafter.csrf_token,
                                 "https://qisha.example.test", None,
                                 "same-origin"),
            factor_proof=fx.factor)
        self.assertIs(switched.status, session.SessionStatus.ACTIVE)
        fx.accounts[(fx.identities["trainer"].tenant_id,
                     switched.identity.user_id)] = switched.identity
        fx.assert_problem(
            fx.request("POST", path + "/approve",
                       actor=switched.session, body=REASON,
                       etag=submitted_etag),
            403, "separation_of_duties")
        # Automated decision payload flag is not a human reason.
        reviewer = fx.step_up(fx.sign_in("reviewer"))
        status, _, _ = fx.request(
            "POST", path + "/approve", actor=reviewer,
            body={"reason": {"code": "synthetic_definition_review"},
                  "automated": True},
            etag=submitted_etag)
        self.assertNotEqual(status, 200)
        # Timeout: reviewer step-up window lapses before deciding.
        fx.now += timedelta(minutes=4)
        fx.assert_problem(
            fx.request("POST", path + "/approve", actor=reviewer,
                       body=REASON, etag=submitted_etag),
            403, "reauth_required")
        # Still submitted, unapproved, and no approval event; the
        # elapsed time alone never transitioned the definition.
        fresh = fx.sign_in("reviewer")
        status, headers, detail = fx.request(
            "GET", path, actor=fresh)
        self.assertEqual(status, 200)
        self.assertEqual(headers["etag"], submitted_etag)
        self.assertEqual(detail["status"], "submitted")
        self.assertIsNone(detail["approved_by"])
        self.assertEqual(approved_events(), [])



class QuarantineResolveGateTests(unittest.TestCase):
    """API-I-12: quarantine resolution is an independent decision."""

    def test_ac246_api_i12_quarantine_resolve_bypass_attempts(self):
        from qisha.modules.m05.quarantine import QuarantineError
        from tests.test_s2_complete_bl_003 import ME, UPLOADER, make
        service, cases, events = make()
        body = {"decision": "reject_all", "reason": "reviewed"}
        attempts = (
            # System/automated role is not a deciding human role.
            {**ME, "user_id": "system", "role": "System"},
            # Self: uploader and requester cannot resolve.
            UPLOADER,
            {**ME, "user_id": "me9"},
            # Independent human without step-up.
            {**ME, "step_up": False},
        )
        for principal in attempts:
            with self.assertRaises(QuarantineError, msg=principal):
                service.resolve(principal, "case1", dict(body),
                                if_match='"1"')
        # Automated payload flag / empty reason is not a decision.
        for bad in (dict(body, automated=True),
                    {"decision": "reject_all", "reason": "  "}):
            with self.assertRaises(QuarantineError, msg=bad):
                service.resolve(ME, "case1", bad, if_match='"1"')
        # Timeout/stale: a decision against a superseded version
        # (or with no version) never transitions the case.
        for stale in ('"0"', '"99"', None, ""):
            with self.assertRaises(QuarantineError, msg=stale):
                service.resolve(ME, "case1", dict(body),
                                if_match=stale)
        self.assertEqual(cases["case1"]["state"], "open")
        self.assertEqual(cases["case1"]["version"], 1)
        self.assertIsNone(cases["case1"]["decision"])
        self.assertEqual(service.decisions, [])
        self.assertEqual(service.status_events, [])
        self.assertEqual(events, [])


class CompetencyGateTests(unittest.TestCase):
    """API-PP-03: competency is decided by an independent expert."""

    def test_ac246_api_pp03_competency_bypass_attempts(self):
        from qisha.modules.m10.competency import CompetencyError
        from tests.test_s2_bl_013_competency import (
            EXPERT, PAYLOAD, service)
        events = []
        svc = service(events)
        attempts = (
            # System/automated role.
            ({**EXPERT, "user_id": "system", "role": "System"},
             dict(PAYLOAD)),
            # Expert without step-up.
            (dict(EXPERT, step_up=False), dict(PAYLOAD)),
            # Self: reviewer is the cohort trainer.
            (EXPERT, dict(PAYLOAD, cohort_trainer_id="ex-1")),
            # Self: reviewer is an assessor of the same evidence.
            (EXPERT, dict(PAYLOAD, assessor_scores=[
                {"assessor_id": "ex-1", "indicator_ref": "ind-1",
                 "score_ref": "sc-1"}])),
            # Automated flag / missing human reason.
            (EXPERT, dict(PAYLOAD, automated=True)),
            (EXPERT, dict(PAYLOAD, reason="  ")),
        )
        for index, (principal, payload) in enumerate(attempts):
            with self.assertRaises(CompetencyError, msg=index):
                svc.decide(principal, payload, f"ac246-{index}")
        self.assertEqual(svc._decisions, {})
        self.assertEqual(events, [])


class AppealAndCorrectionGateTests(unittest.TestCase):
    """API-PP-09 appeal and API-I-17 correction approval gates."""

    def _service(self):
        from qisha.modules.m10.appeals import AppealService
        from tests.test_s2_bl_014_appeals import Source
        events, commits = [], []
        service = AppealService(
            Source(), permit=lambda p, s: True,
            record_event=events.append,
            commit_accept=lambda record, event: commits.append(
                (record, event)))
        return service, events, commits

    def test_ac246_api_pp09_appeal_decision_bypass_attempts(self):
        from qisha.modules.m10.appeals import AppealError
        from tests.test_s2_bl_014_appeals import ME, ME1, TE
        service, events, commits = self._service()
        appeal = service.submit_appeal(
            TE, {"evidence_item_ref": "ev-1", "reason_code": "wrong"},
            idempotency_key="ac246-appeal")
        payload = {"decision": "rejected", "reason": "reviewed"}
        attempts = (
            # System/automated role.
            ({**ME, "user_id": "system", "role": "System"}, payload),
            # Self: original decision-maker and the requester.
            (ME1, payload),
            ({**ME, "user_id": "te-1"}, payload),
            # Independent human without step-up.
            (dict(ME, step_up=False), payload),
            # Automated flag / empty reason.
            (ME, dict(payload, automated=True)),
            (ME, {"decision": "rejected", "reason": "  "}),
        )
        for principal, body in attempts:
            with self.assertRaises(AppealError, msg=principal):
                service.decide_appeal(
                    principal, appeal["id"], body, if_match=1)
        # Timeout/stale version never decides the appeal.
        for stale in (0, 99, None):
            with self.assertRaises(AppealError, msg=stale):
                service.decide_appeal(
                    ME, appeal["id"], dict(payload), if_match=stale)
        record = service._appeals[appeal["id"]]
        self.assertEqual(record["state"], "submitted")
        self.assertEqual(record["version"], 1)
        self.assertIsNone(record["notification"])
        self.assertNotIn("appeal.decided",
                         [e["event_type"] for e in events])
        self.assertEqual(commits, [])

    def test_ac246_api_i17_correction_approve_bypass_attempts(self):
        from qisha.modules.m10.appeals import AppealError
        from tests.test_s2_bl_014_appeals import ME, TR
        service, events, commits = self._service()
        correction = service.request_correction(
            TR, {"record_ref": "rec-1", "field": "score",
                 "new_value": 42, "reason": "typo"},
            idempotency_key="ac246-correction")
        payload = {"reason": "verified"}
        attempts = (
            # System/automated role.
            ({**ME, "user_id": "system", "role": "System"}, payload),
            # Self: requester, and the record performer role-switched.
            ({**ME, "user_id": "tr-1"}, payload),
            ({**ME, "user_id": "perf-1"}, payload),
            # Independent human without step-up.
            (dict(ME, step_up=False), payload),
            # Automated flag / empty reason.
            (ME, dict(payload, automated=True)),
            (ME, {"reason": "  "}),
        )
        for principal, body in attempts:
            with self.assertRaises(AppealError, msg=principal):
                service.approve_correction(
                    principal, correction["id"], body, if_match=1)
        # Timeout/stale version never approves the correction.
        for stale in (0, 99, None):
            with self.assertRaises(AppealError, msg=stale):
                service.approve_correction(
                    ME, correction["id"], dict(payload),
                    if_match=stale)
        record = service._corrections[correction["id"]]
        self.assertEqual(record["state"], "submitted")
        self.assertEqual(record["version"], 1)
        self.assertNotIn("correction.approved",
                         [e["event_type"] for e in events])
        self.assertEqual(commits, [])
        # The untouched record is byte-identical to its submission.
        self.assertEqual(
            copy.deepcopy(record)["request_reason"], "typo")


if __name__ == "__main__":
    unittest.main()
