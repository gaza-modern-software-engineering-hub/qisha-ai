"""S2-COMPLETE-BL-003 controlled I-12/I-13 command input contracts."""

from io import BytesIO
from json import dumps, loads
import unittest

from qisha.modules.m05.quarantine import QuarantineError, parse_quarantine_command


RECORD_ID = "736f57d8-6e68-4c11-a3f5-29358a49ba31"
REPLAY_KEY = "8efd677c-93eb-44a0-ab2b-a61e32fe443e"
ESCALATE = {"reason": {"code": "further_independent_review_needed"}}


def request(body, **overrides):
    data = body if isinstance(body, bytes) else dumps(body).encode()
    return {
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(data)),
        "HTTP_IF_MATCH": '"3"',
        "wsgi.input": BytesIO(data),
        **overrides,
    }


class QuarantineCommandTests(unittest.TestCase):
    def test_accept_record_validates_explicit_record_and_reason(self):
        command = parse_quarantine_command(request({
            "decision": "accept_record",
            "accepted_record_id": RECORD_ID,
            "reason": {"code": "source_record_verified", "note": "  Evidence checked  "},
        }, HTTP_IDEMPOTENCY_KEY=REPLAY_KEY), "resolve")
        self.assertEqual(command.version, 3)
        self.assertEqual(command.decision, "accept_record")
        self.assertEqual(command.accepted_record_id, RECORD_ID)
        self.assertEqual(command.replay_key, REPLAY_KEY)
        self.assertEqual(command.reason_note, "Evidence checked")
        self.assertNotIn("Evidence checked", repr(command))

    def test_reject_all_and_escalate_have_separate_approved_reasons(self):
        rejected = parse_quarantine_command(request({
            "decision": "reject_all",
            "reason": {"code": "no_source_record_verified"},
        }), "resolve")
        escalated = parse_quarantine_command(request(ESCALATE), "escalate")
        self.assertEqual(rejected.decision, "reject_all")
        self.assertIsNone(rejected.accepted_record_id)
        self.assertIsNone(escalated.decision)
        self.assertIsNone(escalated.replay_key)
        self.assertEqual(escalated.reason_code, "further_independent_review_needed")

    def test_rejects_wrong_resolution_reason_missing_or_extra_record(self):
        for body in (
            {"decision": "accept_record", "reason": {"code": "source_record_verified"}},
            {"decision": "accept_record", "accepted_record_id": "arbitrary",
             "reason": {"code": "source_record_verified"}},
            {"decision": "reject_all", "accepted_record_id": None,
             "reason": {"code": "no_source_record_verified"}},
            {"decision": "reject_all", "reason": {"code": "source_record_verified"}},
            {"decision": "reject_all", "reason": "private explanation"},
        ):
            with self.subTest(body=body), self.assertRaises(QuarantineError) as captured:
                parse_quarantine_command(request(body), "resolve")
            self.assertEqual(captured.exception.status, 422)

    def test_rejects_authority_fields_and_unsanitized_notes(self):
        for body in (
            {**ESCALATE, "requester_id": RECORD_ID},
            {**ESCALATE, "competency_affecting": False},
            {"reason": {**ESCALATE["reason"], "note": "x\u0000y"}},
            {"reason": {**ESCALATE["reason"], "note": "x" * 1001}},
            {"reason": {**ESCALATE["reason"], "note": None}},
        ):
            with self.subTest(body=body), self.assertRaises(QuarantineError) as captured:
                parse_quarantine_command(request(body), "escalate")
            self.assertEqual(captured.exception.code, "validation_failed")

    def test_rejects_duplicate_json_fields(self):
        payload = b'{"reason":{"code":"further_independent_review_needed","code":"source_record_verified"}}'
        with self.assertRaises(QuarantineError) as captured:
            parse_quarantine_command(request(payload), "escalate")
        self.assertEqual(captured.exception.code, "malformed_request")

    def test_requires_single_strong_case_version(self):
        missing = request(ESCALATE)
        del missing["HTTP_IF_MATCH"]
        with self.assertRaises(QuarantineError) as captured:
            parse_quarantine_command(missing, "escalate")
        self.assertEqual(captured.exception.status, 428)
        for tag in ('W/"3"', "3", "*", '"3","4"', '"03"', ""):
            with self.subTest(tag=tag), self.assertRaises(QuarantineError) as captured:
                parse_quarantine_command(request(ESCALATE, HTTP_IF_MATCH=tag), "escalate")
            self.assertEqual(captured.exception.status, 412)

    def test_enforces_body_framing_and_canonical_replay_key(self):
        for overrides, expected_status in (
            ({"CONTENT_LENGTH": "65537"}, 413),
            ({"CONTENT_LENGTH": "10"}, 400),
            ({"CONTENT_LENGTH": "-1"}, 400),
            ({"CONTENT_TYPE": "text/plain"}, 415),
            ({"HTTP_TRANSFER_ENCODING": "chunked"}, 400),
            ({"HTTP_IDEMPOTENCY_KEY": "not-a-uuid"}, 422),
        ):
            with self.subTest(overrides=overrides), self.assertRaises(QuarantineError) as captured:
                parse_quarantine_command(request(ESCALATE, **overrides), "escalate")
            self.assertEqual(captured.exception.status, expected_status)


class QuarantineRouteTests(unittest.TestCase):
    path = f"/api/v1/quarantine-cases/{RECORD_ID}/escalate"

    def post(self, body=ESCALATE, *, path=None, escalate_case=None, **headers):
        from qisha.modules.m05.http import application

        def unused(*args):
            self.fail("quarantine commands must use the dedicated command binding")

        app = application(unused, unused, unused, escalate_case=escalate_case)
        captured = []
        response = app(
            request(body, PATH_INFO=path or self.path, REQUEST_METHOD="POST", **headers),
            lambda status, fields: captured.append((int(status.split()[0]), dict(fields))),
        )
        status, fields = captured[0]
        return status, fields, loads(b"".join(response))

    def test_routes_are_unavailable_without_explicit_escalation_binding(self):
        resolve_path = self.path.removesuffix("escalate") + "resolve"
        self.assertEqual(self.post()[0], 404)
        self.assertEqual(self.post(path=resolve_path)[0], 404)

        def unexpected(*args):
            self.fail("a guarded escalation binding does not enable resolution")

        self.assertEqual(self.post(path=resolve_path, escalate_case=unexpected)[0], 404)

    def test_only_safe_case_projection_and_strong_etag_are_returned(self):
        def escalate(env, case_id):
            self.assertEqual(case_id, RECORD_ID)
            command = parse_quarantine_command(env, "escalate")
            return {"id": case_id, "state": "escalated", "version": command.version + 1}

        status, headers, body = self.post(escalate_case=escalate)
        self.assertEqual(status, 200)
        self.assertEqual(headers["ETag"], '"4"')
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(body, {"id": RECORD_ID, "state": "escalated", "version": 4})
        self.assertNotIn("Idempotent-Replayed", headers)

        def replay(env, case_id):
            return {**escalate(env, case_id), "replayed": True, "reason_note": "private"}

        replay_status, replay_headers, replay_body = self.post(escalate_case=replay)
        self.assertEqual(replay_status, 200)
        self.assertEqual(replay_headers["Idempotent-Replayed"], "true")
        self.assertEqual(replay_body, body)

    def test_scope_denial_and_missing_capability_share_the_same_safe_projection(self):
        def deny(env, case_id):
            raise PermissionError(f"Internal decision for {case_id}")

        absent = self.post()
        denied = self.post(escalate_case=deny)
        self.assertEqual(denied[0], 404)
        self.assertEqual(absent[1], denied[1])
        self.assertNotIn("ETag", denied[1])
        for key in ("type", "title", "status", "code"):
            self.assertEqual(absent[2][key], denied[2][key])
        self.assertNotIn(RECORD_ID, dumps(denied[2]))

    def test_invalid_reason_uses_localized_sanitized_problem_response(self):
        def escalate(env, case_id):
            parse_quarantine_command(env, "escalate")
            self.fail("invalid reason reached escalation")

        payload = {"reason": {"code": "private data sent by caller"}}
        en = self.post(payload, escalate_case=escalate, HTTP_ACCEPT_LANGUAGE="en")
        ar = self.post(payload, escalate_case=escalate, HTTP_ACCEPT_LANGUAGE="ar")
        for status, headers, body in (en, ar):
            self.assertEqual(status, 422)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["Content-Type"], "application/problem+json")
            self.assertEqual(set(body), {"type", "title", "status", "code", "request_id"})
            self.assertEqual(body["code"], "validation_failed")
            self.assertNotIn(payload["reason"]["code"], dumps(body))
        self.assertNotEqual(en[2]["title"], ar[2]["title"])
        self.assertEqual(ar[2]["title"], "فشل التحقق")

    def test_every_arabic_problem_title_is_readable_arabic(self):
        from qisha.modules.m05.http import _CASE_PROBLEMS

        self.assertEqual({code: arabic for code, (_, arabic) in _CASE_PROBLEMS.items()}, {
            "malformed_request": "طلب غير صالح",
            "unknown_parameter": "معامل غير معروف",
            "unauthenticated": "المصادقة مطلوبة",
            "csrf_rejected": "تعذّر التحقق من الطلب",
            "not_found": "غير موجود",
            "state_conflict": "تعارض الحالة",
            "idempotency_key_reused": "استُخدم مفتاح منع التكرار مسبقاً",
            "precondition_failed": "فشل الشرط المسبق",
            "payload_too_large": "الطلب كبير جداً",
            "unsupported_media_type": "نوع المحتوى غير مدعوم",
            "validation_failed": "فشل التحقق",
            "precondition_required": "الشرط المسبق مطلوب",
            "unavailable": "الخدمة غير متاحة",
        })
