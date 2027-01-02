from dataclasses import replace
from datetime import UTC, datetime, timedelta
import unittest

from qisha.modules.m01.contracts import Role
from qisha.modules.m09.review import (
    ReviewAuthority, ReviewContext, ReviewDelegation, ReviewDenied, Reviewer,
    ReviewerAssignment, ReviewScope, ReviewVersion, independent_reviewers, validate_review,
)


class ReviewPolicyTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=UTC)
        self.scope = ReviewScope("tenant", "program", "cohort", "recommendation")
        self.reviewer = Reviewer("independent-person", "review-user", Role.TRAINING_MANAGER)
        self.version = ReviewVersion(7, 2, "a" * 64, "b" * 64)
        self.assignment = ReviewerAssignment(self.scope, 2, self.reviewer)
        self.context = ReviewContext(
            self.scope, "pending_review", self.version, self.assignment,
            "drafter-person", "requester-person", frozenset({"trainer-a", "trainer-b"}),
            frozenset({self.reviewer}),
        )
        self.grant = ReviewDelegation(
            "grant", self.reviewer, self.scope,
            self.now - timedelta(hours=1), self.now + timedelta(hours=1), None,
        )
        self.authority = ReviewAuthority(
            self.scope, self.reviewer, "session", 4, "session", 4,
            self.now + timedelta(minutes=1), self.grant,
        )

    def evaluate(self, **overrides):
        args = dict(
            context=self.context, session_proof="opaque-proof",
            if_match='"7"', presented_version=self.version, decision="accept",
            reason={"code": "approved_fixture_reason"}, modified_text=None, now=self.now,
            authorize=self.authorize,
            validate_content=lambda decision, reason, text: reason == {"code": "approved_fixture_reason"},
        )
        return validate_review(**(args | overrides))

    def authorize(self, proof, scope, version, now):
        self.assertEqual((proof, scope, version, now),
                         ("opaque-proof", self.scope, self.version, self.now))
        return self.authority

    def denied(self, expected, **overrides):
        with self.assertRaises(ReviewDenied) as caught:
            self.evaluate(**overrides)
        self.assertEqual(caught.exception.code, expected)

    def test_accept_modify_reject(self):
        self.assertEqual(self.evaluate(), "accepted")
        self.assertEqual(self.evaluate(decision="reject"), "rejected")
        self.assertEqual(
            self.evaluate(decision="modify", modified_text={"ar": "مراجعة", "en": "Review"}),
            "modified",
        )

    def test_conflict_applies_across_roles_and_accounts(self):
        for person in ("drafter-person", "requester-person", "trainer-a", "trainer-b"):
            with self.subTest(person=person):
                alternate_account = Reviewer(person, "other-user", Role.EXPERT_APPROVER)
                context = replace(self.context, eligible_reviewers=frozenset({alternate_account}))
                self.assertEqual(independent_reviewers(context), frozenset())
                assignment = ReviewerAssignment(self.scope, 2, alternate_account)
                self.denied("review_forbidden", context=replace(context, assignment=assignment),
                            authorize=lambda *_: replace(self.authority, reviewer=alternate_account))

    def test_missing_roster_is_distinct_from_authoritative_empty_roster(self):
        self.assertEqual(independent_reviewers(replace(self.context, eligible_reviewers=frozenset())), frozenset())
        self.denied("review_authority_unavailable",
                    context=replace(self.context, eligible_reviewers=None))

    def test_revoked_expired_or_missing_delegation_denies(self):
        for grant in (None, replace(self.grant, revoked_at=self.now),
                      replace(self.grant, valid_until=self.now),
                      replace(self.grant, valid_from=self.now + timedelta(seconds=1)),
                      replace(self.grant, scope=replace(self.scope, cohort_id="other"))):
            with self.subTest(grant=grant):
                self.denied("review_forbidden", authorize=lambda *_: replace(self.authority, delegation=grant))

    def test_exact_authority_scope_and_current_assignment_required(self):
        for field in ("tenant_id", "program_id", "cohort_id", "recommendation_id"):
            with self.subTest(field=field):
                scope = replace(self.scope, **{field: "other"})
                self.denied("review_forbidden", authorize=lambda *_: replace(self.authority, scope=scope))
        self.denied("review_forbidden", context=replace(self.context, assignment=None))
        self.denied("review_forbidden",
                    context=replace(self.context, assignment=replace(self.assignment, scope=scope)))
        self.denied("review_forbidden", authorize=lambda *_: None)

    def test_step_up_is_bound_to_session_epoch_and_freshness(self):
        for authority in (replace(self.authority, step_up_session_id="other"),
                          replace(self.authority, step_up_epoch=3),
                          replace(self.authority, step_up_valid_until=self.now)):
            with self.subTest(authority=authority):
                self.denied("step_up_required", authorize=lambda *_: authority)
        self.denied("review_authority_unavailable", session_proof=None)

    def test_strong_version_draft_evidence_and_cycle_must_all_match(self):
        for tag in ('W/"7"', "7", '"07"', '"6"', '"7", "8"', f'"{self.version.draft_sha256}"'):
            with self.subTest(tag=tag):
                self.denied("version_conflict", if_match=tag)
        for stale in (replace(self.version, draft_sha256="c" * 64),
                      replace(self.version, evidence_sha256="c" * 64),
                      replace(self.version, cycle=1)):
            with self.subTest(stale=stale):
                self.denied("version_conflict", presented_version=stale)
        self.denied("version_conflict",
                    context=replace(self.context, assignment=replace(self.assignment, cycle=1)))

    def test_terminal_abstention_cannot_be_reviewed(self):
        self.denied("state_conflict", context=replace(self.context, state="abstained"))

    def test_reason_and_bilingual_content_checked_by_approved_provider(self):
        self.denied("invalid_request", reason={"note": "missing code"})
        self.denied("invalid_request", decision="modify", modified_text={"en": "Review"})
        self.denied("invalid_review_content", reason={"code": "unapproved"})
        self.denied("review_content_unavailable", validate_content=None)
        self.denied("invalid_review_content", decision="modify",
                    modified_text={"ar": "مراجعة", "en": "Review"},
                    validate_content=lambda *_: False)

    def test_org_admin_role_does_not_confer_an_ordinary_review(self):
        admin = Reviewer("admin-person", "admin-user", Role.ORG_ADMIN)
        context = replace(self.context, eligible_reviewers=frozenset({admin}))
        self.denied("review_authority_unavailable", context=context)
