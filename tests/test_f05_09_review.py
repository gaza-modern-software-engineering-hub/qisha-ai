"""F05-09 PR review regression tests against disposable repository layouts."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = Path('infra/check_local_l2_environment.py')
MODULE = Path('backend/qisha/modules/m00/local_environment.py')
FIXTURE = Path('tests/fixtures/f05_09/l2_synthetic.json')
LOCAL = Path('infra/local')
WORK = Path('.qisha-local/f05_09')
SENTINEL = 'GENERATED_REVIEW_SENTINEL'
AUDIT_RUNNER = """
import os
import runpy
import sys

def forbid_read(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes)):
        candidate = os.fsdecode(args[0])
        if os.path.normcase(os.path.abspath(candidate)) in forbidden:
            raise AssertionError('Unexpected open before rejection')

script, profile, *paths = sys.argv[1:]
forbidden = {os.path.normcase(os.path.abspath(path)) for path in paths}
sys.addaudithook(forbid_read)
sys.argv = [script, '--profile', profile]
runpy.run_path(script, run_name='__main__')
"""

sys.path.insert(0, str(ROOT / 'backend'))
from qisha.modules.m00.local_environment import build_receipt


class LocalL2ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.repo = Path(self.temp) / 'repository'
        self.other = Path(self.temp) / 'unrelated_cwd'
        self.other.mkdir()
        for path in (CLI, MODULE, LOCAL / 'dev.toml', LOCAL / 'test.toml'):
            dest = self.repo / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, dest)
        for package in ('qisha', 'qisha/modules', 'qisha/modules/m00'):
            path = Path('backend') / package / '__init__.py'
            shutil.copyfile(ROOT / path, self.repo / path)

        self.fixture_path = self.repo / FIXTURE
        self.fixture_path.parent.mkdir(parents=True)
        self.fixture = json.loads((ROOT / FIXTURE).read_text(encoding='utf-8'))
        self.write_fixture(self.fixture)

    def write_fixture(self, value):
        self.fixture_path.write_text(json.dumps(value), encoding='utf-8')

    def link(self, path, target, *, directory=False):
        try:
            path.symlink_to(target, target_is_directory=directory)
        except (NotImplementedError, OSError) as exc:
            if isinstance(exc, NotImplementedError) or (
                os.name == 'nt' and getattr(exc, 'winerror', None) == 1314
            ):
                self.skipTest('Symlink support or Windows symlink privilege unavailable')
            raise

    def snapshot(self):
        return {
            (str(Path(directory).relative_to(self.temp)), name)
            for directory, directories, files in os.walk(self.temp, followlinks=False)
            for name in directories + files
        }

    def assert_cli(self, expected_codes, *, profile='dev', forbidden_reads=()):
        before = self.snapshot()
        if forbidden_reads:
            arguments = [
                '-c', AUDIT_RUNNER, str(self.repo / CLI), profile,
                *map(str, forbidden_reads),
            ]
        else:
            arguments = [str(self.repo / CLI), '--profile', profile]
        result = subprocess.run(
            [sys.executable, '-B', *arguments], cwd=self.other,
            capture_output=True, encoding='utf-8', timeout=10, check=False,
        )
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(result.stderr, '')
        self.assertNotIn(SENTINEL, result.stdout)
        self.assertNotIn(str(self.repo), result.stdout)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt['exit_code'], result.returncode)
        self.assertIn(result.returncode, expected_codes)
        status = {0: 'ACCEPTED', 1: 'REJECTED', 2: 'BLOCKED'}
        self.assertEqual(receipt['actual'], status[result.returncode])
        if result.returncode:
            self.assertIsNone(receipt['fixture_sha256'])
        return receipt

    def test_rev_05_01_explicit_synthetic_marker_and_validated_digest(self):
        for profile in ('dev', 'test'):
            with self.subTest(profile=profile):
                receipt = self.assert_cli((0,), profile=profile)
                self.assertEqual(receipt['profile'], profile)
                self.assertEqual(receipt['privacy_level'], 'L2')
                self.assertEqual(receipt['label'], 'SYNTHETIC')
                self.assertEqual(
                    receipt['fixture_sha256'],
                    sha256(self.fixture_path.read_bytes()).hexdigest(),
                )

    def test_rev_05_01_rejects_missing_empty_non_synthetic_or_conflicting_markers(self):
        for field, value in (
            ('data_kind', None), ('data_kind', ''), ('data_kind', SENTINEL),
            ('label', 'NON_SYNTHETIC'), ('privacy_level', 'L3'),
        ):
            with self.subTest(field=field, value=value):
                candidate = dict(self.fixture)
                if value is None:
                    del candidate[field]
                else:
                    candidate[field] = value
                self.write_fixture(candidate)
                self.assert_cli((1,))

    def test_rev_05_01_requires_classification_on_each_fixture_record(self):
        for section in ('tenants', 'accounts'):
            with self.subTest(section=section):
                candidate = json.loads(json.dumps(self.fixture))
                del candidate[section][0]['data_kind']
                self.write_fixture(candidate)
                self.assert_cli((1,))

    def test_rev_05_01_rejects_unknown_and_duplicate_json_keys(self):
        self.write_fixture({**self.fixture, 'unknown_field': SENTINEL})
        self.assert_cli((1,))
        self.fixture_path.write_text(
            '{"data_kind":"SYNTHETIC",' + json.dumps(self.fixture)[1:],
            encoding='utf-8',
        )
        self.assert_cli((1,))

    def test_rev_05_02_rejects_either_profile_link_before_opening_profiles(self):
        paths = [self.repo / LOCAL / name for name in ('dev.toml', 'test.toml')]
        for path in paths:
            with self.subTest(profile=path.name):
                original = path.read_bytes()
                outside = self.other / path.name
                outside.write_bytes(original)
                path.unlink()
                self.link(path, outside)
                try:
                    self.assert_cli((1,), forbidden_reads=(*paths, outside))
                finally:
                    path.unlink()
                    path.write_bytes(original)

    def test_rev_05_02_rejects_dev_link_to_backend_directory(self):
        dev = self.repo / LOCAL / 'dev.toml'
        dev.unlink()
        target = self.repo / 'backend'
        self.link(dev, target, directory=True)
        self.assert_cli((1,), forbidden_reads=(dev, target))

    def test_rev_05_02_rejects_fixture_link_even_to_valid_in_repo_bytes(self):
        alternate = self.fixture_path.with_name('alternate.json')
        self.fixture_path.rename(alternate)
        self.link(self.fixture_path, alternate)
        self.assert_cli((1,), forbidden_reads=(self.fixture_path, alternate))

    def test_rev_05_02_rejects_regular_file_at_work_root_before_fixture_read(self):
        work_root = self.repo / WORK / 'dev'
        work_root.parent.mkdir(parents=True)
        work_root.write_text(SENTINEL, encoding='utf-8')
        self.assert_cli((1,), forbidden_reads=(self.fixture_path,))

    def test_rev_05_02_rejects_dev_work_root_link_to_backend(self):
        work_root = self.repo / WORK / 'dev'
        work_root.parent.mkdir(parents=True)
        self.link(work_root, self.repo / 'backend', directory=True)
        receipt = self.assert_cli((1,), forbidden_reads=(self.fixture_path,))
        self.assertEqual(receipt['reason_code'], 'L2_POLICY_REJECTED')
        self.assertIsNone(receipt['fixture_sha256'])

    def test_rev_05_02_rejects_overlapping_identical_or_unpinned_roots_before_fixture_read(self):
        path = self.repo / LOCAL / 'test.toml'
        original = path.read_text(encoding='utf-8')
        for root in ('dev', 'dev/nested', 'alternate_test'):
            with self.subTest(root=root):
                path.write_text(
                    original.replace('.qisha-local/f05_09/test', f'.qisha-local/f05_09/{root}'),
                    encoding='utf-8',
                )
                self.assert_cli((1,), forbidden_reads=(self.fixture_path,))

    def test_rev_05_02_rejects_fifo_inputs_before_opening(self):
        if not hasattr(os, 'mkfifo'):
            self.skipTest('FIFO creation unavailable on this platform')
        for path in (self.repo / LOCAL / 'test.toml', self.fixture_path):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.unlink()
                os.mkfifo(path)
                try:
                    self.assert_cli((1,), forbidden_reads=(path,))
                finally:
                    path.unlink()
                    path.write_bytes(original)

    def test_rev_05_02_rejects_device_target_before_opening(self):
        device = Path(os.devnull)
        if not device.is_absolute() or not device.is_char_device():
            self.skipTest('No filesystem character device available for this test')
        self.fixture_path.unlink()
        self.link(self.fixture_path, device)
        self.assert_cli((1,), forbidden_reads=(self.fixture_path, device))

    def test_rev_05_03_circular_work_root_link_is_sanitized(self):
        work_root = self.repo / WORK / 'dev'
        work_root.parent.mkdir(parents=True)
        self.link(work_root, work_root, directory=True)
        self.assert_cli((1, 2))

    def test_rev_05_03_circular_fixture_link_is_sanitized(self):
        self.fixture_path.unlink()
        self.link(self.fixture_path, self.fixture_path)
        self.assert_cli((1, 2))

    def test_rev_05_03_missing_or_corrupt_config_is_blocked(self):
        config = self.repo / LOCAL / 'test.toml'
        config.unlink()
        self.assert_cli((2,))
        config.write_text(f'{SENTINEL} = [', encoding='utf-8')
        self.assert_cli((2,))

    def test_rev_05_03_unreadable_config_is_blocked(self):
        config = self.repo / LOCAL / 'dev.toml'
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes

            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            open_file = kernel.CreateFileW
            open_file.argtypes = (
                wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
            )
            open_file.restype = wintypes.HANDLE
            kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
            kernel.CloseHandle.restype = wintypes.BOOL
            # Open the existing file for reading with no sharing.
            handle = open_file(str(config), 0x80000000, 0, None, 3, 0x80, None)
            if handle == ctypes.c_void_p(-1).value:
                self.fail(f'Could not lock test config (Windows error {ctypes.get_last_error()})')
            self.addCleanup(kernel.CloseHandle, handle)
            with self.assertRaises(OSError):
                config.read_bytes()
        else:
            original_mode = config.stat().st_mode
            self.addCleanup(config.chmod, original_mode)
            config.chmod(0)
            try:
                config.read_bytes()
            except PermissionError:
                pass
            else:
                self.skipTest('Current process can read files without permission bits')
        self.assert_cli((2,))

    def test_rev_05_03_invalid_json_is_blocked(self):
        self.fixture_path.write_text(f'{{"{SENTINEL}":', encoding='utf-8')
        self.assert_cli((2,))

    def test_rev_05_04_cli_invalid_profile_has_no_digest(self):
        self.assert_cli((2,), profile=SENTINEL)


class ReceiptReviewTests(unittest.TestCase):
    def test_rev_05_04_failed_receipts_discard_even_valid_digest(self):
        for exit_code, status in ((1, 'REJECTED'), (2, 'BLOCKED')):
            with self.subTest(exit_code=exit_code):
                receipt = build_receipt(profile='dev', exit_code=exit_code, fixture_digest='a' * 64)
                self.assertEqual((receipt['exit_code'], receipt['actual']), (exit_code, status))
                self.assertIsNone(receipt['fixture_sha256'])

    def test_rev_05_04_incomplete_success_metadata_is_blocked(self):
        for profile, digest in (
            (None, 'a' * 64), (SENTINEL, 'a' * 64),
            ('dev', None), ('test', 'g' * 64), ('test', ''),
        ):
            with self.subTest(profile=profile, digest=digest):
                receipt = build_receipt(profile=profile, exit_code=0, fixture_digest=digest)
                self.assertEqual((receipt['exit_code'], receipt['actual']), (2, 'BLOCKED'))
                self.assertIsNone(receipt['fixture_sha256'])
                self.assertNotIn(SENTINEL, json.dumps(receipt))

    def test_rev_05_04_valid_success_preserves_receipt_fields(self):
        receipt = build_receipt(profile='test', exit_code=0, fixture_digest='a' * 64)
        self.assertEqual((receipt['exit_code'], receipt['actual']), (0, 'ACCEPTED'))
        self.assertEqual(receipt['fixture_sha256'], 'a' * 64)
        for field, expected in (
            ('task', 'F05-09'), ('profile', 'test'), ('privacy_level', 'L2'),
            ('label', 'SYNTHETIC'), ('reason_code', 'L2_VALIDATED'),
            ('red_phase', 'NOT RUN'),
        ):
            self.assertEqual(receipt[field], expected)


if __name__ == '__main__':
    unittest.main()
