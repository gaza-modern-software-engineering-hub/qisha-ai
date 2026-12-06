# F05-09 local L2 development and test environment

Status: implementation authored; Python execution, Red-phase evidence and all runtime verification NOT RUN. Python 3.14.10 compatibility is NOT VERIFIED. This standard-library tool needs Python 3.11 or later for tomllib; the requested verification baselines are bundled Python 3.12.14 and separately installed Python 3.14.10.

## Scope

This is a local configuration and fixture gate for M00/M01/M02 context. It does not start Django, an HTTP server, a database or a worker. It does not install packages, provision resources or implement F05-03. The two profiles are reproducible validation inputs, not evidence of a running application environment.

The backend helper is in M00 and imports only the standard library. Tenant fixture facts represent core.tenant (M01); the empty gate collection represents the read-only gov.l3_gate_record context (M02). Account handles are fixture descriptors, not created users, sessions or grants. No other module is imported by M00.

## Manual setup

1. Review the local setup and newly authored fictional fixture source with the Product Owner. Record the review separately; do not invent signoff or a specification lock.
2. Install the requested Python 3.14.10 side by side using a provenance-checked installer. Preserve existing Python installations. If that exact version is unavailable, record BLOCKED and request a runtime decision rather than silently substituting another version.
3. Select an explicit interpreter path. Do not use an ambiguous PATH-based python command. No virtual environment or package installation is needed for these checks.
4. Run the verification commands below from the repository root. Save actual commands, versions, exit codes and sanitized results in a local log. Bundled Python results do not establish Python 3.14.10 compatibility.

## Profiles and resource boundaries

infra/local/dev.toml and infra/local/test.toml require explicit selection. Both must validate before either profile is accepted. There is no default profile, inherited environment configuration, secret setting or production profile.

Development uses resource_name qisha_l2_dev and work_root .qisha-local/f05_09/dev. Test uses qisha_l2_test and .qisha-local/f05_09/test. These paths are declarations only: validation never creates them. Shared, overlapping or escaping paths are rejected, including resolved aliases and symlink escapes. Any later resource provisioning requires its own scoped implementation.

Only literal 127.0.0.1 and ::1 bind addresses are accepted. The validator never binds or connects. External hosts, production addresses, wildcard listeners, connection URLs and undeclared settings are rejected. Both profiles read the same immutable fictional fixture; neither mutates it.

## Verification

Set $QishaPython to the selected executable, then run:

```powershell
& $QishaPython -B -c "import platform; print(platform.python_version())"
& $QishaPython -B -m unittest discover -s tests -p 'test_f05_09_*.py' -v
& $QishaPython -B infra/check_local_l2_environment.py --profile dev
& $QishaPython -B infra/check_local_l2_environment.py --profile test
& $QishaPython -B infra/check_module_boundaries.py
& $QishaPython -B -m unittest discover -s tests -p 'test_f05_01_*.py' -v
& $QishaPython -B infra/check_repository_foundation.py
& $QishaPython -B infra/check_tracked_credentials.py
git diff --check
git status --short
```

Expected: test/check commands exit 0; profile receipts report ACCEPTED, L2 SYNTHETIC and the selected profile. Negative cases pass only when rejection occurs. CLI policy rejection exits 1; missing/invalid arguments or unavailable/malformed input exit 2. Receipts never include exception text or rejected values. Fixture SHA-256 is emitted only after successful validation. A malformed fixture is BLOCKED; a parsed fixture that violates policy is REJECTED.

The F05-01 regression suite creates and cleans up its existing temporary source-tree probe. The local L2 checker itself writes nothing and does not inspect environment variables. -B suppresses bytecode output. Git status should show only the approved ten new files/directories; directory summaries may require git status --short --untracked-files=all to expand.

Both foundation guards inspect tracked/indexed material. They do not cover new untracked content before separately authorized staging. Their current path policy allows tests/fixtures/f05_09 and both guide locations. Do not weaken the guards or force-add private files. git diff --check likewise does not check untracked file content.

## Receipts and acceptance limits

Receipts are JSON on stdout: task, L2 SYNTHETIC, profile, fixture version/digest, actual interpreter version, normalized check command, expected/actual result, exit/reason code and trace IDs. The command is an allowlisted semantic command; keep the exact executable invocation in the human's local verification log. Receipt classification describes the synthetic check, never endorses a rejected input's level. red_phase remains NOT RUN because the authoring agent did not execute tests before implementation.

API-G-01 is tenant level/label context. API-G-02 is read-only gate context: eventual write attempts require 405 plus a denial audit event. No HTTP or audit implementation is provided here. A complete gate record cannot enable L3 in this release. No L3 activation key exists in either profile. The fixture's empty l3_gate_records collection is a read-only representation, not an activation mechanism.

AC-046: predictive or non-L2 local content rejected; the original L1-in-L3 recommendation scenario remains NOT RUN.
AC-229: local L1/L3/missing-level fixture and configuration rejection tests authored; import endpoint NOT RUN.
AC-230: envelope, tenant, account and receipt SYNTHETIC labels checked; Passport/report UI NOT RUN.
AC-231: nonempty gate evidence and L3 configuration rejected; API and database enforcement NOT RUN.
AC-249: only synthetic_demonstration_only claim accepted; causal/certification/prediction fixtures rejected; product approval/display NOT RUN.
AC-251: exact two-organization fictional vocabulary, pseudonymous handles and provenance required; running demo inspection NOT RUN.
TP-143: local level, NLP-off, prohibited-output and demographic-field rejection checks authored; HTTP denial events, DB CHECK/RLS, model-label import and product workflows NOT RUN. This task does not close the entire TP.

All authored tests remain NOT RUN until manually executed. Passing local checks is not full application AC acceptance. F05-03, API-library compatibility, hosted CI, deployment, institutional data and AI activation remain outside this change.

## Decisions and review

The developer may document schema layout, reason codes, fictional identifiers, local resource names and standard-library test organization in the PR. The Product Owner reviews setup and fictional provenance; policy, scope or runtime substitutions need the appropriate owner decision. Do not copy private decision records, canonical evidence, institutional data or local logs into a public PR. Ordinary review requires a qualified independent human; sensitive effects require the applicable two independent qualified human reviews including the module owner. This document supplies no approval or signoff.