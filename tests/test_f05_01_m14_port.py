"""F05-01: Contract-only tests for M14's deletion hook."""

import inspect
import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from qisha.modules.m14.ports import (
    DeletionReceipt,
    DeletionRequest,
    OwnedDataDeletionHook,
)


class DeletionHookTests(unittest.TestCase):

    def test_hook_is_protocol_with_keyword_only_request(self):
        self.assertTrue(OwnedDataDeletionHook._is_protocol)

        params = inspect.signature(
            OwnedDataDeletionHook.delete_expired
        ).parameters

        self.assertEqual(set(params), {"self", "request"})
        self.assertEqual(
            params["request"].kind,
            inspect.Parameter.KEYWORD_ONLY,
        )

    def test_request_is_immutable(self):
        request = DeletionRequest(
            "tenant-1", "results", "job-1", "schedule-v1"
        )

        with self.assertRaises(FrozenInstanceError):
            request.tenant_id = "tenant-2"

    def test_injected_fake_adapter_matches_contract(self):
        class FakeOwnerAdapter:
            def delete_expired(self, *, request):
                return DeletionReceipt(
                    tenant_id=request.tenant_id,
                    category=request.category,
                    job_id=request.job_id,
                    module_id="m06",
                    verification_ref="synthetic-test-only",
                    schedule_version_ref=request.schedule_version_ref,
                )

        hook: OwnedDataDeletionHook = FakeOwnerAdapter()

        receipt = hook.delete_expired(
            request=DeletionRequest(
                "tenant-1", "results", "job-1", "schedule-v1"
            )
        )

        self.assertEqual(receipt.tenant_id, "tenant-1")
        self.assertEqual(receipt.module_id, "m06")
        self.assertEqual(receipt.job_id, "job-1")
        self.assertEqual(receipt.category, "results")
        self.assertEqual(receipt.schedule_version_ref, "schedule-v1")
        self.assertEqual(
            receipt.verification_ref, "synthetic-test-only"
        )


if __name__ == "__main__":
    unittest.main()
