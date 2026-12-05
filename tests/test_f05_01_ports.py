"""Contract-only checks for the first F05-01 cross-module port."""

import inspect
import sys
import unittest
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from qisha.modules.m02.ports import StaffAssignmentReader, StaffAssignmentView


class PortContractTests(unittest.TestCase):

    def test_reader_is_protocol_with_explicit_scope(self):
        self.assertTrue(StaffAssignmentReader._is_protocol)

        params = inspect.signature(
            StaffAssignmentReader.assignments
        ).parameters

        self.assertEqual(
            set(params),
            {"self", "tenant_id", "user_id", "as_of"},
        )

        for name in ("tenant_id", "user_id", "as_of"):
            self.assertEqual(
                params[name].kind,
                inspect.Parameter.KEYWORD_ONLY,
            )

    def test_assignment_view_is_immutable(self):
        when = datetime(2026, 12, 4, tzinfo=timezone.utc)

        snapshot = StaffAssignmentView(
            "t1", "u1", "p1", None,
            "reviewer", when, None, None,
        )

        with self.assertRaises(FrozenInstanceError):
            snapshot.duty = "admin"

    def test_adapter_can_implement_port_without_m03_import(self):
        when = datetime(2026, 12, 4, tzinfo=timezone.utc)

        class FakeM03Adapter:
            def assignments(self, *, tenant_id, user_id, as_of):
                return (
                    StaffAssignmentView(
                        tenant_id, user_id, "p1", None,
                        "reviewer", as_of, None, None,
                    ),
                )

        reader: StaffAssignmentReader = FakeM03Adapter()

        result = reader.assignments(
            tenant_id="t1",
            user_id="u1",
            as_of=when,
        )

        self.assertEqual(
            (result[0].tenant_id, result[0].user_id),
            ("t1", "u1"),
        )
        self.assertIsNone(result[0].cohort_id)


if __name__ == "__main__":
    unittest.main()
