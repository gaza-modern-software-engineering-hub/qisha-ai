"""Validate explicit local L2 profiles; emit a sanitized JSON receipt only."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from qisha.modules.m00.local_environment import PolicyError, build_receipt, check_repository


def main():
    args = sys.argv[1:]
    profile = args[1] if len(args) == 2 and args[0] == '--profile' else None
    if profile not in ('dev', 'test'):
        print(json.dumps(build_receipt(profile=None, exit_code=2)))
        return 2
    digest = None
    try:
        digest = check_repository(ROOT, profile)
        code = 0
    except PolicyError:
        code = 1
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        code = 2
    receipt = build_receipt(profile=profile, exit_code=code, fixture_digest=digest)
    print(json.dumps(receipt))
    return receipt['exit_code']


if __name__ == '__main__':
    sys.exit(main())