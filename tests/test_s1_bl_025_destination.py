"""Secure import destination uses authoritative definition and roster projections."""
import unittest
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from qisha.modules.m05.composition import destination_snapshot


class ImportScopeTests(unittest.TestCase):
    def test_destination(self):
        scope = {key: str(uuid4()) for key in (
            "tenant_id", "program_id", "cohort_id", "group_id", "roster_version_id",
        )}
        target, policy, member = (str(uuid4()) for _ in range(3))
        versions = {"targets": {"id": target}, "attempt-policies": {"id": policy}}
        authority = tuple(scope[field] for field in ("tenant_id", "program_id", "cohort_id", "group_id"))
        actor = SimpleNamespace(tenant_id=scope["tenant_id"])
        roster = {"scope": scope, "status": "frozen", "memberships": (
            {"trainee_in_program_id": member, "trainee_pseudo_id": "SYN-L2-913", "eligible": True},
        )}
        context = {"occurrences": {"post": "reference"}, "assessors": [], "separator": "."}

        def definitions(headers, target_id, policy_id, as_of, *, destination, import_fields):
            if destination != authority:
                raise PermissionError
            self.assertEqual((target, policy, True), (target_id, policy_id, import_fields))
            return versions, {"instrument": ["approved", "v1"], "items": [], "bounds": [0, "10.5"]}

        def resolve(destination):
            return destination_snapshot(
                actor, destination, definitions, lambda *args, **kwargs: roster,
                {}, target, policy, date(2030, 1, 1),
                resolve_assessment_context=lambda *args: context,
            )

        result = resolve(scope)
        self.assertEqual(result["versions"], versions)
        self.assertEqual(result["validation"]["eligible"], {"SYN-L2-913": member})
        self.assertEqual(result["validation"]["bounds"], [0, "10.5"])
        for field in scope:
            with self.subTest(field=field), self.assertRaises(PermissionError):
                resolve(dict(scope, **{field: str(uuid4())}))
        context["bounds"] = [0, 999]
        with self.assertRaises(PermissionError):
            resolve(scope)
        del context["bounds"]
        roster["status"] = "draft"
        with self.assertRaises(PermissionError):
            resolve(scope)
