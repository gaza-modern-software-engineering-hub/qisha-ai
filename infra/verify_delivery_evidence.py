"""Fail-closed evaluator. Inputs must come from a separately authorized evidence publisher.

This module does not authenticate local JSON or install repository protection.
"""
import argparse
import json
from pathlib import Path

REQUIRED = frozenset({"functional_acceptance", "architecture", "security", "authorization", "tenant_isolation", "privacy", "database_integrity", "migration_compatibility", "contracts", "required_tests", "exact_head_ci"})


def _verify(policy, evidence, *, repository, pr, head):
    errors = []
    if not policy.get("trusted_source") or not policy.get("trusted_publishers"):
        errors.append("trusted source/publishers not configured")
    if evidence.get("source") != policy.get("trusted_source"):
        errors.append("untrusted source")
    if evidence.get("publisher") not in policy.get("trusted_publishers", []):
        errors.append("untrusted publisher")
    if (evidence.get("repository"), evidence.get("pr"), evidence.get("head")) != (repository, pr, head):
        errors.append("stale or wrong target")
    if evidence.get("policy_version") != policy.get("version"):
        errors.append("stale policy")
    if evidence.get("authorized") is not True:
        errors.append("unauthorized change")
    if evidence.get("blocking_findings") != []:
        errors.append("blocking or missing findings")
    authors = evidence.get("implementers", [])
    reviews = evidence.get("reviews", [])
    identities = set()
    scopes = set()
    for review in reviews:
        identity = review.get("reviewer")
        if not identity or identity in authors or identity in identities:
            errors.append("review independence")
        identities.add(identity)
        scopes.update(review.get("scopes", []))
        permitted = policy.get("reviewer_registry", {}).get(identity, [])
        if not permitted or not set(review.get("scopes", [])) <= set(permitted):
            errors.append("ineligible specialist reviewer")
        if review.get("head") != head or review.get("result") != "PASS" or not review.get("evidence_ref") or review.get("blocking_findings") != []:
            errors.append("incomplete or stale review")
    if not authors or len(identities) < 2 or not {"architecture", "security", "acceptance"} <= scopes:
        errors.append("missing independent specialist coverage")
    checks = evidence.get("checks", {})
    for name in REQUIRED:
        check = checks.get(name, {})
        if check.get("status") == "NOT_APPLICABLE" and name not in {"functional_acceptance", "exact_head_ci", "required_tests"}:
            if not check.get("reason") or not set(check.get("reviewers", [])) <= identities or len(set(check.get("reviewers", []))) < 2:
                errors.append(name + ": unreviewed applicability")
        elif check.get("status") != "PASS" or check.get("head") != head or not check.get("evidence_ref"):
            errors.append(name + ": missing, failed or stale")
    criteria = evidence.get("acceptance", [])
    expected = policy.get("mandatory_acceptance", [])
    if not expected or {row.get("id") for row in criteria} != set(expected) or len(criteria) != len(expected):
        errors.append("mandatory acceptance inventory mismatch")
    for row in criteria:
        if row.get("status") != "PASS" or row.get("head") != head or row.get("active") is not True or not row.get("evidence_ref"):
            errors.append("incomplete mandatory acceptance")
    return errors


def verify(policy, evidence, *, repository, pr, head):
    try:
        if not isinstance(policy, dict) or not isinstance(evidence, dict):
            return ["invalid evidence schema"]
        return _verify(policy, evidence, repository=repository, pr=pr, head=head)
    except (TypeError, ValueError, KeyError, AttributeError):
        return ["invalid evidence schema"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--head", required=True)
    args = parser.parse_args()
    try:
        errors = verify(json.loads(args.policy.read_text()), json.loads(args.evidence.read_text()), repository=args.repository, pr=args.pr, head=args.head)
    except (ValueError, TypeError, KeyError, AttributeError, OSError):
        errors = ["invalid or unavailable evidence"]
    print("BLOCKED: " + "; ".join(errors) if errors else "PASS: scoped evidence evaluation only")
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
