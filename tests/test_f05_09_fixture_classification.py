"""New fictional fixtures only; no application AC execution is claimed."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from qisha.modules.m00.local_environment import PolicyError, validate_fixture, read_fixture


def fixture():
    return json.loads((ROOT / 'tests/fixtures/f05_09/l2_synthetic.json').read_text(encoding='utf-8'))


class FixtureTests(unittest.TestCase):
    def test_two_fictional_tenants_and_pseudonyms(self):
        value = fixture()
        validate_fixture(value)
        self.assertEqual(len(value['tenants']), 2)
        self.assertEqual(len({t['tenant_id'] for t in value['tenants']}), 2)
        self.assertEqual({a['tenant_id'] for a in value['accounts']},
                         {t['tenant_id'] for t in value['tenants']})

    def test_labels_required_at_every_record(self):
        for section in ('envelope', 'tenants', 'accounts'):
            for field, replacement in (('privacy_level', 'L1'), ('privacy_level', 'L3'),
                                       ('privacy_level', None), ('label', '')):
                with self.subTest(section=section, field=field, replacement=replacement):
                    value = fixture()
                    target = value if section == 'envelope' else value[section][0]
                    if replacement is None:
                        del target[field]
                    else:
                        target[field] = replacement
                    with self.assertRaises(PolicyError):
                        validate_fixture(value)

    def test_reject_nonfiction_identity_secrets_and_automated_content(self):
        for key, replacement in (
            ('source', 'production'), ('source', 'public_participants'),
            ('source', 'institutional'), ('source', 'model_generated_labels'),
            ('email', 'GENERATED_TEST_SENTINEL'), ('phone', 'GENERATED_TEST_SENTINEL'),
            ('display_name', 'GENERATED_TEST_SENTINEL'),
            ('secret', 'GENERATED_TEST_SENTINEL'), ('prediction', True),
            ('demographic_condition', True), ('nlp_enabled', True),
            ('claim', 'certified'), ('claim', 'cause'),
            ('claim', 'سبب ضعف الأداء هو المدرب'), ('claim', 'مؤهل')):
            value = fixture()
            value[key] = replacement
            with self.subTest(key=key, replacement=replacement), self.assertRaises(PolicyError):
                validate_fixture(value)

    def test_duplicate_json_keys_rejected_before_receipt_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.json'
            path.write_text('{"privacy_level":"L2","privacy_level":"L3"}', encoding='utf-8')
            with self.assertRaises(PolicyError):
                read_fixture(path)

    def test_real_names_and_secret_values_in_allowed_slots_rejected(self):
        # Generated sentinel only, never a real identity or credential.
        for section, field in (('tenants', 'display_name_en'), ('accounts', 'login_handle')):
            value = fixture()
            value[section][0][field] = 'GENERATED_TEST_SENTINEL'
            with self.assertRaises(PolicyError):
                validate_fixture(value)

    def test_complete_gate_evidence_never_enables_l3(self):
        value = fixture()
        value['l3_gate_records'] = [{'jurisdiction': 'FICTIONAL', 'pia': 'FICTIONAL',
                                    'dsa': 'FICTIONAL', 'retention': 'FICTIONAL',
                                    'safeguards': 'FICTIONAL', 'owner_decision': 'FICTIONAL'}]
        with self.assertRaises(PolicyError):
            validate_fixture(value)

    def test_reject_nested_unknown_field_foreign_scope_and_duplicates(self):
        for kind in ('secret', 'scope', 'duplicate', 'gate', 'label_source'):
            value = copy.deepcopy(fixture())
            if kind == 'secret':
                value['accounts'][0]['token'] = 'GENERATED_TEST_SENTINEL'
            elif kind == 'scope':
                value['accounts'][0]['tenant_id'] = 'SYN-ORG-C'
            elif kind == 'duplicate':
                value['accounts'][1] = copy.deepcopy(value['accounts'][0])
            elif kind == 'gate':
                value['tenants'][0]['l3_gate_record_id'] = 'FICTIONAL'
            else:
                value['accounts'][0]['source'] = 'model'
            with self.subTest(kind=kind), self.assertRaises(PolicyError):
                validate_fixture(value)


if __name__ == '__main__':
    unittest.main()