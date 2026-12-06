"""Receipt and CLI checks; subprocesses run only when a human runs this suite."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from qisha.modules.m00.local_environment import PolicyError, build_receipt
sys.path.insert(0, str(ROOT / 'infra'))
import check_local_l2_environment as cli


class ReceiptTests(unittest.TestCase):
    def test_receipt_is_allowlisted_and_labelled(self):
        receipt = build_receipt(profile='dev', exit_code=0, fixture_digest='a' * 64)
        self.assertEqual(set(receipt), {'task', 'privacy_level', 'label', 'profile',
                         'fixture_version', 'fixture_sha256', 'python_version',
                         'command', 'exit_code', 'expected', 'actual', 'reason_code',
                         'trace', 'verification_scope', 'red_phase'})
        self.assertEqual(receipt['privacy_level'], 'L2')
        self.assertEqual(receipt['label'], 'SYNTHETIC')
        self.assertEqual(receipt['red_phase'], 'NOT RUN')
        self.assertIn('TP-143', receipt['trace'])
        self.assertEqual(receipt['actual'], 'ACCEPTED')

    def test_receipt_does_not_echo_arbitrary_arguments(self):
        receipt = build_receipt(profile='GENERATED_TEST_SENTINEL', exit_code=1,
                                fixture_digest='GENERATED_TEST_SENTINEL')
        self.assertNotIn('GENERATED_TEST_SENTINEL', json.dumps(receipt))
        self.assertEqual(receipt['profile'], 'UNSELECTED')
        self.assertIsNone(receipt['fixture_sha256'])

    def test_cli_both_profiles_from_unrelated_directory_without_writes(self):
        for profile in ('dev', 'test'):
            with tempfile.TemporaryDirectory() as directory:
                result = subprocess.run([sys.executable, '-B', str(ROOT / 'infra/check_local_l2_environment.py'),
                                         '--profile', profile], cwd=directory,
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt['profile'], profile)
                self.assertEqual(receipt['exit_code'], 0)
                self.assertEqual(list(Path(directory).iterdir()), [])
                self.assertEqual(result.stderr, '')

    def test_cli_rejection_and_blocked_receipts_never_echo_exception_values(self):
        for error, expected_code in ((PolicyError(), 1),
                                      (OSError('GENERATED_TEST_SENTINEL'), 2),
                                      (ValueError('GENERATED_TEST_SENTINEL'), 2)):
            output = io.StringIO()
            with patch.object(sys, 'argv', ['checker', '--profile', 'dev']), \
                    patch.object(cli, 'check_repository', side_effect=error), \
                    contextlib.redirect_stdout(output):
                code = cli.main()
            self.assertEqual(code, expected_code)
            receipt = json.loads(output.getvalue())
            self.assertEqual(receipt['exit_code'], expected_code)
            self.assertIsNone(receipt['fixture_sha256'])
            self.assertNotIn('GENERATED_TEST_SENTINEL', output.getvalue())

    def test_cli_missing_and_invalid_profile_are_sanitized(self):
        for args in ([], ['--profile', 'GENERATED_TEST_SENTINEL']):
            result = subprocess.run([sys.executable, '-B', str(ROOT / 'infra/check_local_l2_environment.py'), *args],
                                    capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn('GENERATED_TEST_SENTINEL', result.stdout + result.stderr)
            self.assertEqual(result.stderr, '')
            self.assertEqual(json.loads(result.stdout)['reason_code'], 'INPUT_UNAVAILABLE')


if __name__ == '__main__':
    unittest.main()