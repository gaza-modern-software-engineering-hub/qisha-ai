"""F05-09 local-only validation. No persistence, services or module dependencies."""
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import platform
import re
import stat
import tomllib


FIXTURE_PATH = 'tests/fixtures/f05_09/l2_synthetic.json'


class PolicyError(ValueError):
    """Policy rejection with a fixed public message, never rejected content."""

    def __init__(self):
        super().__init__('L2_POLICY_REJECTED')


def require(condition):
    if not condition:
        raise PolicyError()


def exact_fields(value, fields):
    require(type(value) is dict and set(value) == set(fields))


def labelled(value, *, fixture=False):
    require(value.get('privacy_level') == 'L2' and value.get('label') == 'SYNTHETIC')
    if fixture:
        require(value.get('data_kind') == 'SYNTHETIC')


def validate_config(value):
    exact_fields(value, ('schema_version', 'profile', 'privacy_level', 'label',
                         'source', 'bind_address', 'resource_name', 'work_root', 'fixture'))
    require(type(value['schema_version']) is int and value['schema_version'] == 1)
    labelled(value)
    require(value['profile'] in ('dev', 'test'))
    require(value['source'] == 'newly_authored_fiction')
    require(value['bind_address'] in ('127.0.0.1', '::1'))
    require(value['fixture'] == FIXTURE_PATH)
    name = value['resource_name']
    require(type(name) is str and re.fullmatch(r'qisha_l2_(dev|test)', name) is not None)
    require(name == 'qisha_l2_' + value['profile'])
    require(value['work_root'] == '.qisha-local/f05_09/' + value['profile'])
    return value


def validate_profiles(dev, test):
    validate_config(dev)
    validate_config(test)
    require(dev['profile'] == 'dev' and test['profile'] == 'test')
    require(dev['resource_name'] != test['resource_name'])
    left = PurePosixPath(dev['work_root'])
    right = PurePosixPath(test['work_root'])
    require(left != right and left not in right.parents and right not in left.parents)


def validate_fixture(value):
    exact_fields(value, ('schema_version', 'fixture_version', 'privacy_level', 'label',
                         'data_kind', 'source', 'claim', 'tenants', 'accounts', 'l3_gate_records'))
    require(type(value['schema_version']) is int and value['schema_version'] == 1)
    require(value['fixture_version'] == 'f05_09_v1')
    labelled(value, fixture=True)
    require(value['source'] == 'newly_authored_fiction')
    require(value['claim'] == 'synthetic_demonstration_only')
    require(value['l3_gate_records'] == [])
    tenants = value['tenants']
    accounts = value['accounts']
    require(type(tenants) is list and len(tenants) == 2)
    require(type(accounts) is list and len(accounts) == 2)
    expected = {
        'SYN-ORG-A': ('Fictional Lab A', 'مختبر افتراضي أ'),
        'SYN-ORG-B': ('Fictional Lab B', 'مختبر افتراضي ب'),
    }
    tenant_ids = []
    for tenant in tenants:
        exact_fields(tenant, ('tenant_id', 'display_name_en', 'display_name_ar',
                              'privacy_level', 'label', 'data_kind'))
        labelled(tenant, fixture=True)
        identifier = tenant['tenant_id']
        require(type(identifier) is str and identifier in expected)
        require((tenant['display_name_en'], tenant['display_name_ar']) == expected[identifier])
        tenant_ids.append(identifier)
    require(set(tenant_ids) == set(expected))
    pairs = []
    for account in accounts:
        exact_fields(account, ('tenant_id', 'login_handle', 'privacy_level', 'label', 'data_kind'))
        labelled(account, fixture=True)
        require(type(account['tenant_id']) is str and account['tenant_id'] in expected)
        require(type(account['login_handle']) is str)
        pairs.append((account['tenant_id'], account['login_handle']))
    require(set(pairs) == {('SYN-ORG-A', 'SYN-A-001'), ('SYN-ORG-B', 'SYN-B-001')})
    return value


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def read_fixture(path):
    raw = path.read_bytes()
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object)
    validate_fixture(value)
    return sha256(raw).hexdigest()


def checked_path(repository, relative, *, regular_file):
    """Check every component without following links or opening files.

    An absent directory is valid for a declared work root. Required inputs
    propagate missing or unreadable metadata as unavailable input.
    """
    current = repository
    device = repository.stat().st_dev
    parts = PurePosixPath(relative).parts
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            if regular_file:
                raise
            return repository.joinpath(*parts)
        require(not stat.S_ISLNK(info.st_mode))
        require(not (getattr(info, 'st_file_attributes', 0)
                     & stat.FILE_ATTRIBUTE_REPARSE_POINT))
        require(info.st_dev == device)
        if regular_file and index == len(parts) - 1:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        else:
            require(stat.S_ISDIR(info.st_mode) and not current.is_mount())
    return current


def check_repository(root, profile):
    require(profile in ('dev', 'test'))
    try:
        repository = root.resolve(strict=True)
    except RuntimeError:
        # Older pathlib versions report a resolution loop as RuntimeError.
        raise OSError('INPUT_UNAVAILABLE') from None

    paths = {
        name: checked_path(repository, f'infra/local/{name}.toml', regular_file=True)
        for name in ('dev', 'test')
    }
    fixture_path = checked_path(repository, FIXTURE_PATH, regular_file=True)
    profiles = {}
    for name, path in paths.items():
        with path.open('rb') as stream:
            profiles[name] = tomllib.load(stream)
    validate_profiles(profiles['dev'], profiles['test'])
    for config in profiles.values():
        checked_path(repository, config['work_root'], regular_file=False)
    return read_fixture(fixture_path)


def build_receipt(*, profile, exit_code, fixture_digest=None):
    safe_profile = profile if profile in ('dev', 'test') else 'UNSELECTED'
    safe_code = exit_code if type(exit_code) is int and exit_code in (0, 1, 2) else 2
    digest = fixture_digest if (type(fixture_digest) is str and
                               re.fullmatch(r'[0-9a-f]{64}', fixture_digest)) else None
    if safe_code == 0 and (safe_profile == 'UNSELECTED' or digest is None):
        safe_code = 2
    if safe_code != 0:
        digest = None
    return {
        'task': 'F05-09', 'privacy_level': 'L2', 'label': 'SYNTHETIC',
        'profile': safe_profile, 'fixture_version': 'f05_09_v1',
        'fixture_sha256': digest, 'python_version': platform.python_version(),
        'command': ('check_local_l2_environment --profile ' + safe_profile),
        'exit_code': safe_code, 'expected': 'ACCEPTED',
        'actual': ('ACCEPTED', 'REJECTED', 'BLOCKED')[safe_code],
        'reason_code': ('L2_VALIDATED', 'L2_POLICY_REJECTED', 'INPUT_UNAVAILABLE')[safe_code],
        'trace': ['AC-046', 'AC-229', 'AC-230', 'AC-231', 'AC-249', 'AC-251', 'TP-143'],
        'verification_scope': 'LOCAL_CONFIGURATION_AND_FIXTURE_ONLY',
        'red_phase': 'NOT RUN',
    }