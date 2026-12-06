"""F05-09 configuration tests. Red phase: NOT RUN by authoring agent."""
import copy
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from qisha.modules.m00.local_environment import PolicyError, validate_config, validate_profiles


def profile(name):
    return tomllib.loads((ROOT / 'infra/local' / (name + '.toml')).read_text(encoding='utf-8'))


class ConfigurationTests(unittest.TestCase):
    def test_valid_profiles_are_separate(self):
        validate_profiles(profile('dev'), profile('test'))

    def test_reject_invalid_configuration(self):
        cases = [('privacy_level', 'L1'), ('privacy_level', 'L3'),
                 ('privacy_level', ''), ('label', ''), ('profile', 'prod'),
                 ('bind_address', '0.0.0.0'), ('bind_address', '198.51.100.1'),
                 ('bind_address', 'https://production.invalid'),
                 ('fixture', '../private/input.json'), ('source', 'production'),
                 ('l3_enabled', True), ('nlp_enabled', True),
                 ('password', 'GENERATED_TEST_SENTINEL')]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                candidate = profile('dev')
                candidate[key] = value
                with self.assertRaises(PolicyError):
                    validate_config(candidate)
        candidate = profile('dev')
        del candidate['privacy_level']
        with self.assertRaises(PolicyError):
            validate_config(candidate)

    def test_reject_shared_or_nested_resources(self):
        for field in ('resource_name', 'work_root'):
            candidate = copy.deepcopy(profile('test'))
            candidate[field] = profile('dev')[field]
            with self.assertRaises(PolicyError):
                validate_profiles(profile('dev'), candidate)
        candidate = profile('test')
        candidate['work_root'] = profile('dev')['work_root'] + '/nested'
        with self.assertRaises(PolicyError):
            validate_profiles(profile('dev'), candidate)

    def test_reject_path_escape_and_unknown_field(self):
        for value in ('../escape', '/absolute', 'C:/outside', '.qisha-local/../escape'):
            candidate = profile('dev')
            candidate['work_root'] = value
            with self.assertRaises(PolicyError):
                validate_config(candidate)


if __name__ == '__main__':
    unittest.main()