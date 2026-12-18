"""Exercise the BL004 HTTP fixture and the scoped M03 snapshot port."""
import unittest
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import test_s1_bl_004_snapshot as support


class ImportScopeTests(unittest.TestCase):
    def test_destination(self):
        from qisha.modules.m05.destination import resolve_destination
        fixture = support.LifecycleTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        content = fixture.target()
        target = fixture.approved("targets", content)
        policy = fixture.approved("attempt-policies", {
            "selection_rule": "first_valid", "instrument_version_id": content["instrument_version_id"],
        })
        c = fixture.c
        headers = {"Cookie": f"__Host-qisha_session={fixture.me.identifier}"}
        scope = dict(tenant_id=c.tenant_id, program_id=c.program_id, cohort_id=c.cohort_id,
                     group_id=c.group_id, roster_version_id=str(uuid4()))
        actor = SimpleNamespace(tenant_id=c.tenant_id)
        roster = {"scope": scope, "status": "frozen", "memberships": (
            {"trainee_in_program_id": str(uuid4()), "eligible": True},)}
        def resolve(destination):
            return resolve_destination(actor, destination, c.route.import_snapshot,
                                       lambda *args, **kwargs: roster, headers, target["id"],
                                       policy["id"], date(2030, 1, 1))
        self.assertEqual(resolve(scope)[0]["targets"]["id"], target["id"])
        for field in scope:
            with self.subTest(field=field), self.assertRaises(PermissionError):
                resolve(dict(scope, **{field: str(uuid4())}))
        roster["status"] = "draft"
        with self.assertRaises(PermissionError):
            resolve(scope)
