"""S1-BL-002 batch 1 (W04-03 R-01..R-07, AC-004/100/134/254).

The group, principals, assignments and participants are authored L2 fixtures.
The prohibited values are synthetic sentinels. M01 sessions and M02 policy
run against the synthetic scope until S1-BL-001 and durable storage are wired.
"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

from test_f05_04_session import NOW, ORIGIN, POLICY, SYNTHETIC_PASSWORD

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m02.roster_access import LocalRosterAccess
from qisha.modules.m03.roster_http import create_roster_handler
from qisha.modules.m06.roster_denominator import calculate_roster_denominator


def fixture_id(label):
    return str(uuid5(NAMESPACE_URL, f"qisha:s1-bl-002:synthetic-l2:{label}"))


TENANT = fixture_id("tenant")
PROGRAM = fixture_id("program")
COHORT = fixture_id("cohort")
GROUP = fixture_id("group")
FOREIGN_GROUP = fixture_id("foreign-group")
PUBLIC_SCOPE = {"program_id": PROGRAM, "cohort_id": COHORT, "group_id": GROUP}
ROSTER_VERSIONS = f"/api/v1/groups/{GROUP}/roster-versions"
FREEZE = {"reason": {"code": "roster_confirmed"}}
TRAINEES = {
    fixture_id(f"trainee-{number}"): f"L2-PSEUDO-{number}"
    for number in range(1, 5)
}


class RosterDraftAndFreezeContracts(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.events = []
        self.audit_available = True
        identities = {
            "manager": session.Identity(TENANT, fixture_id("manager"), Role.TRAINING_MANAGER, 1),
            "trainer": session.Identity(TENANT, fixture_id("trainer"), Role.TRAINER, 1),
            "me": session.Identity(TENANT, fixture_id("me"), Role.ME_OFFICER, 1),
            "org-admin": session.Identity(TENANT, fixture_id("org-admin"), Role.ORG_ADMIN, 1),
            "foreign": session.Identity(fixture_id("foreign-tenant"), fixture_id("foreign-manager"),
                                        Role.TRAINING_MANAGER, 1),
        }
        accounts = {(actor.tenant_id, actor.user_id): actor for actor in identities.values()}
        self.accounts = accounts
        self.assignment_rows = {
            actor.user_id: StaffAssignmentView(
                tenant_id=actor.tenant_id, user_id=actor.user_id, program_id=PROGRAM,
                cohort_id=COHORT, group_id=GROUP, duty=duty, valid_from=NOW,
                valid_until=None, revoked_at=None,
            )
            for actor, duty in ((identities["manager"], "manager"), (identities["trainer"], "trainer"),
                                (identities["me"], "me"))
        }
        self.sessions = session.SessionService(
            policy=session.SessionPolicy(**{**POLICY, "mfa_option": session.MfaOption.TOTP}),
            clock=lambda: self.now, current_identity=lambda tenant, user: accounts.get((tenant, user)),
            authenticate=lambda handle, password: (
                identities.get(handle) if password == SYNTHETIC_PASSWORD else None
            ),
            reauthenticate_identity=lambda identity, password: password == SYNTHETIC_PASSWORD,
            verify_factor=lambda identity, option, proof: proof == "synthetic-roster-factor",
            record_event=self.events.append,
        )
        self.actor = self.sign_in("manager")
        self.trainer = self.sign_in("trainer")
        self.foreign = self.sign_in("foreign")
        self.manager_id = identities["manager"].user_id
        self.handle = create_roster_handler(
            access=LocalRosterAccess(
                sessions=self.sessions, assignments=self, record_event=self.events.append,
            ),
            groups={(TENANT, GROUP): dict(PUBLIC_SCOPE)},
            trainees={(TENANT, PROGRAM, key): value for key, value in TRAINEES.items()},
            clock=lambda: self.now, record_audit=self.record_audit, replay_ttl=timedelta(minutes=5),
        )

    def assignments(self, *, tenant_id, user_id, as_of):
        row = self.assignment_rows.get(user_id)
        return (row,) if row and row.tenant_id == tenant_id else ()

    def record_audit(self, event):
        if not self.audit_available:
            raise RuntimeError("Synthetic audit service unavailable")
        self.events.append(event)

    @staticmethod
    def proof(issued):
        return session.RequestProof(issued.csrf_token, ORIGIN, None, "same-origin")

    def sign_in(self, handle):
        pre = self.sessions.issue_pre_session()
        result = self.sessions.sign_in(
            pre_session_id=pre.identifier, handle=handle, password=SYNTHETIC_PASSWORD,
            proof=self.proof(pre),
        )
        if result.status is session.SessionStatus.MFA_PENDING:
            pending = result.session
            result = self.sessions.complete_mfa(
                pending.identifier, "synthetic-roster-factor", self.proof(pending),
            )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def step_up(self):
        result = self.sessions.reauthenticate(
            self.actor.identifier, SYNTHETIC_PASSWORD, self.proof(self.actor),
            factor_proof="synthetic-roster-factor",
        )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        self.actor = result.session

    def request(self, method, path, body=None, *, if_match=None, actor=None, csrf=True,
                idempotency_key=None):
        actor = self.actor if actor is None else actor
        headers = {"Accept-Language": "en"}
        if actor:
            headers.update({
                "Cookie": f"__Host-qisha_session={actor.identifier}",
                "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin",
            })
            if csrf:
                headers["X-CSRF-Token"] = actor.csrf_token
        if body is not None:
            headers["Content-Type"] = "application/json"
        if method == "POST" and path.endswith("/roster-versions"):
            headers["Idempotency-Key"] = idempotency_key or str(uuid4())
        if if_match is not None:
            headers["If-Match"] = if_match
        status, response_headers, payload = self.handle(method, path, headers, body)
        return status, {key.lower(): value for key, value in response_headers.items()}, payload

    def assert_problem(self, response, expected_status, code=None):
        status, headers, body = response
        self.assertEqual(status, expected_status, body)
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/problem+json")
        self.assertEqual(body["status"], expected_status)
        if code is not None:
            self.assertEqual(body["code"], code)

    def create_draft(self):
        status, _, roster = self.request("POST", ROSTER_VERSIONS, {})
        self.assertEqual(status, 201, roster)
        self.assertEqual(roster["status"], "draft")
        self.assertEqual(roster["scope"], PUBLIC_SCOPE)
        self.assertEqual(roster["eligible_count"], 0)
        return f"/api/v1/roster-versions/{roster['id']}", roster

    def read_roster(self, path):
        status, headers, roster = self.request("GET", path)
        self.assertEqual(status, 200, roster)
        self.assertTrue(headers["etag"])
        return headers["etag"], roster

    def rows(self, path):
        status, _, body = self.request("GET", path)
        self.assertEqual(status, 200, body)
        return body["data"]

    def put_member(self, path, trainee_id, *, eligible=True, extra=None):
        membership_id = fixture_id(f"membership-{trainee_id}")
        body = {"trainee_in_program_id": trainee_id, "eligible": eligible}
        body.update(extra or {})
        etag, _ = self.read_roster(path)
        return self.request("PUT", f"{path}/memberships/{membership_id}", body, if_match=etag)

    def seed_draft(self):
        path, draft = self.create_draft()
        for number, trainee_id in enumerate(TRAINEES, start=1):
            status, _, body = self.put_member(path, trainee_id, eligible=number <= 3)
            self.assertEqual(status, 200, body)
            self.assertEqual(body["trainee_pseudo_id"], TRAINEES[trainee_id])
        return path, draft

    def freeze(self, path):
        etag, _ = self.read_roster(path)
        self.step_up()
        status, headers, roster = self.request("POST", f"{path}/freeze", FREEZE, if_match=etag)
        self.assertEqual(status, 200, roster)
        self.assertTrue(headers["etag"])
        self.assertNotEqual(headers["etag"], etag)
        return headers["etag"], roster

    def test_draft_contains_only_pseudonymous_memberships_in_its_group(self):
        path, draft = self.seed_draft()

        self.assertEqual([item["id"] for item in self.rows(ROSTER_VERSIONS)], [draft["id"]])
        status, _, trainer_projection = self.request("GET", f"{path}/memberships", actor=self.trainer)
        self.assertEqual(status, 200, trainer_projection)
        self.assertCountEqual(
            trainer_projection["data"], [{"trainee_pseudo_id": pseudo} for pseudo in TRAINEES.values()],
        )
        status, _, first_page = self.request("GET", f"{path}/memberships?limit=2")
        self.assertEqual(status, 200, first_page)
        self.assertTrue(first_page["page"]["has_more"])
        cursor = first_page["page"]["next_cursor"]
        second_page = self.rows(f"{path}/memberships?limit=2&cursor={cursor}")
        self.assertCountEqual(first_page["data"] + second_page, self.rows(f"{path}/memberships"))
        _, current = self.read_roster(path)
        self.assertEqual(current["status"], "draft")
        self.assertEqual(current["scope"], PUBLIC_SCOPE)
        self.assertCountEqual(
            [(row["trainee_pseudo_id"], row["eligible"]) for row in self.rows(f"{path}/memberships")],
            [(pseudo, number <= 3) for number, pseudo in enumerate(TRAINEES.values(), start=1)],
        )

    def test_trainer_cursor_is_opaque_and_bound_to_the_session(self):
        path, _ = self.seed_draft()
        url = f"{path}/memberships"
        status, _, first = self.request("GET", f"{url}?limit=2", actor=self.trainer)
        self.assertEqual(status, 200)
        cursor = first["page"]["next_cursor"]
        self.assertTrue(cursor)
        for trainee_id in TRAINEES:
            member_id = fixture_id(f"membership-{trainee_id}")
            self.assertNotIn(member_id.replace("-", ""), cursor)
            self.assertNotIn(member_id, cursor)
        next_page = f"{url}?limit=2&cursor={cursor}"
        status, _, second = self.request("GET", next_page, actor=self.trainer)
        self.assertEqual(status, 200)
        self.assertCountEqual(first["data"] + second["data"], [
            {"trainee_pseudo_id": pseudo} for pseudo in TRAINEES.values()
        ])
        self.assert_problem(self.request("GET", next_page, actor=self.sign_in("trainer")),
                            400, "malformed_request")

    def test_out_of_scope_roster_does_not_expose_method_or_write_errors(self):
        path, _ = self.seed_draft()
        missing = f"/api/v1/roster-versions/{uuid4()}"
        self.assert_problem(self.request("PATCH", path), 405, "method_not_allowed")
        admin = self.sign_in("org-admin")
        self.assert_problem(self.request("GET", ROSTER_VERSIONS, actor=admin), 404, "not_found")
        for suffix in ("", "/memberships"):
            actual = self.request("GET", path + suffix, actor=admin)
            absent = self.request("GET", missing + suffix, actor=admin)
            self.assert_problem(actual, 404, "not_found")
            self.assertEqual(actual[1], absent[1])
            self.assertEqual({k: v for k, v in actual[2].items() if k != "request_id"},
                             {k: v for k, v in absent[2].items() if k != "request_id"})
        self.assignment_rows.pop(self.manager_id)
        for method, suffix in (("PATCH", ""), ("POST", "/freeze")):
            with self.subTest(method=method):
                actual = self.request(method, path + suffix)
                absent = self.request(method, missing + suffix)
                self.assert_problem(actual, 404, "not_found")
                self.assertEqual(actual[1], absent[1])
                self.assertEqual({k: v for k, v in actual[2].items() if k != "request_id"},
                                 {k: v for k, v in absent[2].items() if k != "request_id"})

    def test_concurrent_membership_writes_return_the_current_etag_once(self):
        path, _ = self.create_draft()
        etag, _ = self.read_roster(path)

        def insert(trainee_id):
            return self.request("PUT", f"{path}/memberships/{fixture_id(trainee_id)}",
                                {"eligible": True, "trainee_in_program_id": trainee_id},
                                if_match=etag)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(insert, list(TRAINEES)[:2]))
        self.assertCountEqual([result[0] for result in results], [200, 412])
        winner = next(result for result in results if result[0] == 200)
        current, roster = self.read_roster(path)
        self.assertEqual(winner[1]["etag"], current)
        self.assertNotEqual(current, etag)
        self.assertEqual(roster["eligible_count"], 1)

    def test_replay_audits_the_result_and_fails_closed_if_audit_is_unavailable(self):
        key = str(uuid4())
        status, _, draft = self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key)
        self.assertEqual(status, 201)
        self.audit_available = False
        self.assert_problem(self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key),
                            503, "unavailable")
        self.audit_available = True
        status, headers, replay = self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key)
        self.assertEqual(status, 201)
        self.assertEqual(headers["idempotent-replayed"], "true")
        self.assertEqual(replay["id"], draft["id"])
        events = [event for event in self.events if event.event_type == "roster.replayed"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].resource_id, draft["id"])
        self.assertEqual(events[0].reference, replay["meta"]["request_id"])
        self.assertIsNone(events[0].after_reference)
        self.assertEqual(sum(event.event_type == "roster.draft_created" for event in self.events), 1)

    def test_unknown_group_cannot_create_a_roster_in_the_cohort(self):
        self.assert_problem(
            self.request("POST", f"/api/v1/groups/{FOREIGN_GROUP}/roster-versions", {}), 404
        )
        self.assertEqual(self.rows(ROSTER_VERSIONS), [])

    def test_second_open_draft_in_same_group_is_rejected(self):
        key = str(uuid4())
        status, _, draft = self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key)
        self.assertEqual(status, 201, draft)
        status, headers, replay = self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key)
        self.assertEqual(status, 201, replay)
        self.assertEqual(headers["idempotent-replayed"], "true")
        self.assertEqual(replay["id"], draft["id"])
        self.assert_problem(self.request("POST", ROSTER_VERSIONS, {}), 409)
        self.assertEqual([item["id"] for item in self.rows(ROSTER_VERSIONS)], [draft["id"]])
        path = f"/api/v1/roster-versions/{draft['id']}"
        inserted = self.put_member(path, next(iter(TRAINEES)))
        self.assertEqual(inserted[0], 200, inserted[2])
        _, frozen = self.freeze(path)
        status, headers, replay = self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key)
        self.assertEqual(status, 201, replay)
        self.assertEqual(headers["idempotent-replayed"], "true")
        self.assertEqual(replay["id"], frozen["id"])
        self.assertEqual(replay["status"], "frozen")
        self.assertEqual(replay["eligible_count"], 1)
        self.assert_problem(self.request("POST", ROSTER_VERSIONS, {}), 409)
        assignment = self.assignment_rows.pop(self.manager_id)
        self.assert_problem(self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key), 404, "not_found")
        self.assignment_rows[self.manager_id] = assignment
        self.now += timedelta(minutes=5)
        self.assert_problem(self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key), 409)
        self.assertEqual(sum(event.event_type == "roster.draft_created" for event in self.events), 1)

    def test_direct_identity_fields_are_rejected_on_draft_creation(self):
        for field in ("display_name", "contact"):
            with self.subTest(field=field):
                sentinel = f"SYNTHETIC-DIRECT-IDENTITY-{field}"
                response = self.request("POST", ROSTER_VERSIONS, {field: sentinel})
                self.assert_problem(response, 422)
                self.assertNotIn(sentinel, repr(response))
                self.assertNotIn(sentinel, repr(self.events))
                self.assertEqual(self.rows(ROSTER_VERSIONS), [])

    def test_direct_identity_fields_are_rejected_without_changing_membership(self):
        path, _ = self.create_draft()
        original_etag, _ = self.read_roster(path)
        for field in ("display_name", "contact"):
            with self.subTest(field=field):
                sentinel = f"SYNTHETIC-DIRECT-IDENTITY-{field}"
                response = self.put_member(path, next(iter(TRAINEES)), extra={field: sentinel})
                self.assert_problem(response, 422)
                self.assertNotIn(sentinel, repr(response))
                self.assertNotIn(sentinel, repr(self.events))
                self.assertEqual(self.rows(f"{path}/memberships"), [])
                self.assertEqual(self.read_roster(path)[0], original_etag)

    def test_empty_draft_cannot_freeze(self):
        path, _ = self.create_draft()
        etag, _ = self.read_roster(path)
        self.step_up()
        response = self.request("POST", f"{path}/freeze", FREEZE, if_match=etag)
        self.assert_problem(response, 422)
        self.assertEqual(self.read_roster(path)[1]["status"], "draft")

    def test_freeze_requires_current_roster_etag(self):
        path, _ = self.create_draft()
        old_etag, _ = self.read_roster(path)
        response = self.put_member(path, next(iter(TRAINEES)))
        self.assertEqual(response[0], 200, response[2])

        current_etag, _ = self.read_roster(path)
        route = f"{path}/freeze"
        self.assert_problem(self.request("POST", route, FREEZE, if_match=current_etag, actor=False), 401)
        self.assert_problem(self.request("POST", route, FREEZE, if_match=current_etag,
                                         actor=self.foreign), 404)
        self.assert_problem(self.request("POST", route, FREEZE, if_match=current_etag,
                                         actor=self.trainer), 403, "forbidden")
        self.assert_problem(self.request("POST", route, FREEZE, if_match=current_etag, csrf=False),
                            403, "csrf_rejected")
        self.assert_problem(self.request("POST", route, FREEZE, if_match=current_etag),
                            403, "reauth_required")
        self.step_up()
        self.assert_problem(self.request("POST", route, FREEZE), 428)
        self.assert_problem(self.request("POST", route, FREEZE, if_match=old_etag), 412)
        assignment = self.assignment_rows.pop(self.manager_id)
        self.assert_problem(self.request("POST", route, FREEZE, if_match=current_etag), 404, "not_found")
        self.assignment_rows[self.manager_id] = assignment
        self.audit_available = False
        self.assert_problem(self.request("POST", route, FREEZE, if_match=current_etag), 503)
        self.audit_available = True
        self.now += POLICY["reauthentication_window"]
        self.assert_problem(self.request("POST", route, FREEZE, if_match=current_etag),
                            403, "reauth_required")
        etag, roster = self.read_roster(path)
        self.assertEqual(etag, current_etag)
        self.assertEqual(roster["status"], "draft")
        self.assertFalse(any(event.event_type == "roster.frozen" for event in self.events))

    def test_freeze_pins_the_same_scoped_roster_with_three_eligible_members(self):
        path, draft = self.seed_draft()
        etag, roster = self.freeze(path)

        self.assertEqual(roster["id"], draft["id"])
        self.assertEqual(roster["scope"], PUBLIC_SCOPE)
        self.assertEqual(roster["status"], "frozen")
        self.assertEqual(roster["eligible_count"], 3)
        self.assertTrue(roster["frozen_at"])
        read_etag, current = self.read_roster(path)
        self.assertEqual(read_etag, etag)
        self.assertEqual(current["status"], "frozen")
        self.assertEqual(current["eligible_count"], 3)
        scope = {"tenant_id": TENANT, **PUBLIC_SCOPE, "roster_version_id": roster["id"]}
        snapshot = self.handle.roster_snapshot(scope)
        self.assertEqual(calculate_roster_denominator(roster=snapshot, observations=[]), {"E": 3})
        self.assertIsNone(self.handle.roster_snapshot({**scope, "group_id": FOREIGN_GROUP}))
        events = [event for event in self.events if event.event_type == "roster.frozen"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].reason_code, FREEZE["reason"]["code"])

    def test_membership_can_be_deleted_while_the_roster_is_a_draft(self):
        path, _ = self.seed_draft()
        etag, _ = self.read_roster(path)
        member = self.rows(f"{path}/memberships")[0]
        response = self.request(
            "DELETE", f"{path}/memberships/{member['membership_id']}", if_match=etag,
        )
        self.assertEqual(response[0], 204, response[2])
        self.assertNotIn(member["membership_id"], {
            row["membership_id"] for row in self.rows(f"{path}/memberships")
        })

    def test_frozen_roster_rejects_put_and_delete_and_preserves_snapshot(self):
        path, _ = self.seed_draft()
        etag, _ = self.freeze(path)
        before = self.rows(f"{path}/memberships")
        trainee_id = next(iter(TRAINEES))
        member_path = f"{path}/memberships/{fixture_id(f'membership-{trainee_id}')}"

        put = self.request(
            "PUT", member_path, {"trainee_in_program_id": trainee_id, "eligible": False},
            if_match=etag,
        )
        self.assert_problem(put, 409, "roster_frozen")
        self.assert_problem(self.request("DELETE", member_path, if_match=etag), 409)
        self.assertCountEqual(self.rows(f"{path}/memberships"), before)
        read_etag, roster = self.read_roster(path)
        self.assertEqual(read_etag, etag)
        self.assertEqual(roster["eligible_count"], 3)


    def test_cursor_rejects_changed_actor_role_or_version(self):
        path, _ = self.seed_draft()
        listing = path + "/memberships"
        cursor = self.request("GET", listing + "?limit=1")[2]["page"]["next_cursor"]
        query = "?cursor=" + cursor
        self.assert_problem(self.request("GET", listing + query, actor=self.trainer), 400)
        self.assertEqual(self.put_member(path, next(iter(TRAINEES)), eligible=False)[0], 200)
        self.assert_problem(self.request("GET", listing + query), 400)

    def test_epoch_and_role_change_invalidate_replay(self):
        key = str(uuid4())
        self.assertEqual(self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key)[0], 201)
        account = TENANT, self.manager_id
        self.accounts[account] = replace(self.accounts[account], auth_epoch=2)
        self.assert_problem(self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key), 401)
        self.accounts[account] = replace(self.accounts[account], auth_epoch=1)
        self.actor = self.sign_in("manager")
        self.sessions._assigned_roles = lambda _: (Role.TRAINING_MANAGER, Role.TRAINER)
        switched = self.sessions.switch_role(self.actor.identifier, Role.TRAINER, self.proof(self.actor))
        self.assertIs(switched.status, session.SessionStatus.ACTIVE)
        self.assert_problem(self.request("POST", ROSTER_VERSIONS, {}, idempotency_key=key), 401)
        self.accounts[account] = replace(self.accounts[account], role=Role.TRAINER)
        self.assignment_rows[self.manager_id] = replace(self.assignment_rows[self.manager_id], duty="trainer")
        self.assert_problem(self.request("POST", ROSTER_VERSIONS, {}, actor=switched.session,
                                         idempotency_key=key), 403)


class FrozenRosterDenominatorContracts(unittest.TestCase):
    def setUp(self):
        self.scope = {"tenant_id": TENANT, **PUBLIC_SCOPE, "roster_version_id": fixture_id("roster")}
        self.memberships = [
            {"trainee_in_program_id": trainee_id, "eligible": number <= 3}
            for number, trainee_id in enumerate(TRAINEES, start=1)
        ]

    def test_draft_cannot_supply_a_measurement_denominator(self):
        result = calculate_roster_denominator(
            roster={"scope": self.scope, "status": "draft", "memberships": self.memberships},
            observations=[],
        )
        self.assertEqual(result["code"], "calculation_rejected")
        self.assertNotIn("E", result)

    def test_e_uses_frozen_eligibility_even_with_missing_post_and_outside_ids(self):
        first, second, third, ineligible = TRAINEES
        outside = fixture_id("unlisted-trainee")
        roster = {"scope": self.scope, "status": "frozen", "memberships": self.memberships}

        def observation(trainee_id, occasion):
            return {
                "scope": self.scope, "trainee_in_program_id": trainee_id,
                "occasion": occasion, "score": "80",
            }

        complete = [observation(trainee, "post") for trainee in (first, second, third)]
        sparse = [
            observation(first, "post"), observation(second, "pre"),
            observation(ineligible, "post"), observation(outside, "post"),
        ]
        cases = (
            ("complete", complete),
            ("single observed eligible post", [observation(first, "post")]),
            ("missing post with unrelated posts", sparse),
            ("no observations", []),
        )
        for label, observations in cases:
            with self.subTest(observations=label):
                result = calculate_roster_denominator(roster=roster, observations=observations)
                self.assertEqual(result["E"], 3)

        repeated = {**roster, "memberships": [*self.memberships, self.memberships[0]]}
        self.assertEqual(calculate_roster_denominator(roster=repeated, observations=[]), {"E": 3})
        conflicting = {
            **roster, "memberships": [*self.memberships, {**self.memberships[0], "eligible": False}],
        }
        self.assertEqual(calculate_roster_denominator(roster=conflicting, observations=[]),
                         {"code": "calculation_rejected"})

    def test_empty_frozen_snapshot_and_missing_observation_values(self):
        roster = {"scope": self.scope, "status": "frozen", "memberships": []}
        observations = [{"trainee_in_program_id": next(iter(TRAINEES)), "occasion": "post", "score": None}]
        self.assertEqual(calculate_roster_denominator(roster=roster, observations=observations), {"E": 0})
        roster["memberships"] = self.memberships
        self.assertEqual(calculate_roster_denominator(roster=roster, observations=observations), {"E": 3})


class R04WireAllowlist(unittest.TestCase):
    def test_stored_membership_extras_are_omitted_from_role_projections(self):
        fixture = RosterDraftAndFreezeContracts()
        fixture.setUp()
        path, draft = fixture.seed_draft()
        stored = fixture.handle._store.roster(TENANT, draft["id"])
        for member in stored.members.values():
            member["synthetic_unapproved_field"] = "L2-UNAPPROVED-SENTINEL"
        detailed_fields = {"membership_id", "trainee_pseudo_id", "eligible", "trainee_in_program_id"}
        for actor, allowed in (
            (fixture.actor, detailed_fields),
            (fixture.sign_in("me"), detailed_fields),
            (fixture.trainer, {"trainee_pseudo_id"}),
        ):
            status, _, body = fixture.request("GET", f"{path}/memberships", actor=actor)
            self.assertEqual(status, 200, body)
            self.assertTrue(body["data"])
            self.assertTrue(all(set(row) == allowed for row in body["data"]), body)
