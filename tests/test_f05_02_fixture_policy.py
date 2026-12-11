"""Phase 1 contract tests for the synthetic CI fixture boundary."""

import json
import os
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from qisha.modules.m00 import local_environment


APPROVED_PATH = 'tests/fixtures/f05_02/l2_measurement_contract.json'


class FixturePolicyTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.repository = Path(sandbox.name) / 'checkout'
        self.fixture_path = self.repository / APPROVED_PATH
        self.fixture_path.parent.mkdir(parents=True)
        self.fixture_data = (ROOT / APPROVED_PATH).read_bytes()

    def load_fixture(self, repository, path):
        loader = getattr(local_environment, 'load_ci_fixture', None)
        self.assertTrue(callable(loader), 'The F05-02 CI fixture loader is not implemented')
        return loader(repository, path)

    def assert_path_rejected_without_reading(self, path):
        with patch('io.open') as io_open, patch('builtins.open') as builtin_open, patch('os.open') as os_open:
            with self.assertRaises(local_environment.PolicyError):
                self.load_fixture(self.repository, path)
        io_open.assert_not_called()
        builtin_open.assert_not_called()
        os_open.assert_not_called()

    def write_fixture_with_classification(self, field, value, *, remove=False):
        document = json.loads(self.fixture_data)
        if remove:
            del document[field]
        else:
            document[field] = value
        self.fixture_path.write_text(json.dumps(document), encoding='utf-8')

    def create_symlink(self, path, target, *, directory=False):
        try:
            path.symlink_to(target, target_is_directory=directory)
        except (NotImplementedError, OSError) as exc:
            if isinstance(exc, NotImplementedError) or (
                os.name == 'nt' and getattr(exc, 'winerror', None) == 1314
            ):
                self.skipTest('Symlink support or Windows symlink privilege unavailable')
            raise

    def test_accepts_approved_l2_synthetic_fixture(self):
        self.fixture_path.write_bytes(self.fixture_data)
        fixture = self.load_fixture(self.repository, APPROVED_PATH)
        self.assertEqual(fixture, self.load_fixture(ROOT, APPROVED_PATH))

        self.assertEqual(fixture['privacy_level'], 'L2')
        self.assertEqual(fixture['data_kind'], 'SYNTHETIC')
        self.assertEqual(fixture['source'], 'independently_authored_for_f05_02')
        self.assertEqual(fixture['rule_id'], 'BR-022')
        # BR-022 pair coverage (AC-120 arithmetic only) is 100 × K/E.
        # The fictional inputs are 3 pairs out of 8.
        inputs = fixture['inputs']
        self.assertEqual(inputs, {'eligible_count': 8, 'paired_count': 3})
        coverage = fixture['expected']['pair_coverage']
        self.assertEqual(coverage, {'exact': '75/2', 'unit': '%'})
        self.assertEqual(
            Fraction(coverage['exact']),
            Fraction(100 * inputs['paired_count'], inputs['eligible_count']),
        )

    def test_rejects_external_fixture_path(self):
        outside = self.repository.parent / 'outside.json'
        outside.write_bytes(self.fixture_data)
        for path in (str(outside), '../outside.json'):
            with self.subTest(path_form='absolute' if path == str(outside) else 'traversal'):
                self.assert_path_rejected_without_reading(path)

    def test_rejects_unapproved_fixture_path(self):
        paths = ('tests/fixtures/f05_02/unapproved.json', '.qisha-local/placeholder.json')
        for path in paths:
            with self.subTest(path=path):
                unapproved = self.repository / path
                unapproved.parent.mkdir(parents=True, exist_ok=True)
                unapproved.write_bytes(self.fixture_data)
                self.assert_path_rejected_without_reading(path)

    def test_rejects_approved_path_linked_outside_checkout(self):
        outside = self.repository.parent / 'outside.json'
        outside.write_bytes(self.fixture_data)
        self.create_symlink(self.fixture_path, outside)

        self.assert_path_rejected_without_reading(APPROVED_PATH)

    def test_rejects_approved_parent_linked_outside_checkout(self):
        outside = self.repository.parent / 'outside'
        outside.mkdir()
        (outside / self.fixture_path.name).write_bytes(self.fixture_data)
        fixture_directory = self.fixture_path.parent
        fixture_directory.rmdir()
        self.create_symlink(fixture_directory, outside, directory=True)

        self.assert_path_rejected_without_reading(APPROVED_PATH)

    def test_rejects_missing_fixture_classification(self):
        for field in ('privacy_level', 'data_kind'):
            with self.subTest(field=field):
                self.write_fixture_with_classification(field, None, remove=True)
                with self.assertRaises(local_environment.PolicyError):
                    self.load_fixture(self.repository, APPROVED_PATH)

    def test_rejects_invalid_fixture_classification(self):
        for field, value in (('privacy_level', 'L1'), ('privacy_level', 'L3'),
                             ('privacy_level', None), ('privacy_level', 'l2'),
                             ('data_kind', 'synthetic'), ('data_kind', 'SYNTHETIC '),
                             ('data_kind', 'INSTITUTIONAL'), ('data_kind', None)):
            with self.subTest(field=field, value=value):
                self.write_fixture_with_classification(field, value)
                with self.assertRaises(local_environment.PolicyError):
                    self.load_fixture(self.repository, APPROVED_PATH)

    def test_rejects_out_of_contract_fixture_content(self):
        changes = (
            ('extra field', {'unexpected': 'synthetic sentinel'}),
            ('source', {'source': 'unapproved_source'}),
            ('boolean count', {'inputs': {'eligible_count': 8, 'paired_count': True}}),
            ('empty population', {'inputs': {'eligible_count': 0, 'paired_count': 0}}),
            ('pairs exceed population', {'inputs': {'eligible_count': 2, 'paired_count': 3}}),
            ('stale exact value', {'expected': {'pair_coverage': {'exact': '38', 'unit': '%'}}}),
            ('float value', {'expected': {'pair_coverage': {'exact': 37.5, 'unit': '%'}}}),
            ('wrong unit', {'expected': {'pair_coverage': {'exact': '75/2', 'unit': 'pp'}}}),
        )
        for name, updates in changes:
            with self.subTest(case=name):
                document = json.loads(self.fixture_data)
                document.update(updates)
                self.fixture_path.write_text(json.dumps(document), encoding='utf-8')
                with self.assertRaisesRegex(local_environment.PolicyError, '^L2_POLICY_REJECTED$'):
                    self.load_fixture(self.repository, APPROVED_PATH)

    def test_rejects_unreadable_fixture_format_with_sanitized_error(self):
        duplicate_label = self.fixture_data.replace(
            b'"privacy_level": "L2",',
            b'"privacy_level": "L2", "privacy_level": "L2",',
            1,
        )
        self.assertNotEqual(duplicate_label, self.fixture_data)
        for name, content in (
            ('missing file', None),
            ('invalid UTF-8', b'\xff'),
            ('malformed JSON', b'{"privacy_level": "L2",'),
            ('duplicate key', duplicate_label),
        ):
            with self.subTest(case=name):
                if content is not None:
                    self.fixture_path.write_bytes(content)
                with self.assertRaisesRegex(local_environment.PolicyError, '^L2_POLICY_REJECTED$'):
                    self.load_fixture(self.repository, APPROVED_PATH)
