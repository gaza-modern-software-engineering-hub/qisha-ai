# F05-09 local L2 development and test environment

The original Red phase was NOT RUN. Python 3.14.10 verification for the PR review fixes is pending the local retest record. This standard-library tool needs Python 3.11 or later for tomllib; the requested verification baselines are bundled Python 3.12.14 and separately installed Python 3.14.10.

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

Development uses resource_name qisha_l2_dev and work_root .qisha-local/f05_09/dev. Test uses qisha_l2_test and .qisha-local/f05_09/test. These paths are declarations only: validation never creates them. The checker pins both paths to their profile names. It rejects overlapping paths, links, junctions, reparse points and mount boundaries. The two configuration files and the fixture must be regular files at their fixed paths. All three pass path checks before input files are opened. Any later resource provisioning requires its own scoped implementation.

Only literal 127.0.0.1 and ::1 bind addresses are accepted. The validator never binds or connects. External hosts, production addresses, wildcard listeners, connection URLs and undeclared settings are rejected. Both profiles read the same immutable fictional fixture; neither mutates it.

## Verification

Set $QishaPython to the Python 3.14.10 executable and run the local verifier from the repository root. Save the exit code immediately in PowerShell.

```powershell
& $QishaPython -B ../Tools/qisha_verify.py --tag f05-09-retest --expect-version 3.14.10 --logdir ../Logs
$VerifyExit = $LASTEXITCODE
"Verification exit code: $VerifyExit"
```

For manual checks, capture $LASTEXITCODE immediately after each Python or Git command and write it beside that command in the local run record. Record the date, interpreter version, commands, exit codes, HEAD, and whether the run included working tree changes. Keep the raw log in Logs and out of the PR. The original Red phase stays NOT RUN. Record the PR review retest as a separate run.

The technical review records a developer-reported Windows run on Python 3.14.10 for the earlier PR revision. Its commands, exit codes and HEAD have not been established here. Record those fields from the current retest log before citing it for this revision.

Run record for this revision (fill from actual local results):

| Date | Python | Commands | Exit codes | HEAD |
|---|---|---|---|---|
| Pending | 3.14.10 requested | Local verifier above | NOT RUN | Record at run time |

The verifier runs the F05-09 and F05-01 suites, both profiles, the boundary checker and both foundation guards. A valid profile should exit 0 and report ACCEPTED with an L2 SYNTHETIC receipt. An unauthorized path or policy violation is REJECTED (1). Missing, corrupt or unreadable input and paths that cannot be resolved are BLOCKED (2). Both failures return a sanitized receipt with a null digest.

The F05-01 regression suite creates and cleans up its existing temporary probe. The L2 checker itself writes nothing. The foundation and credential guards inspect Git index content, which excludes untracked files. The foundation guard also supports --local-preflight. It reports HEAD, branch, working-tree state, sanitized origin identity and locally reachable history path policy. It returns 2 and reports REVIEW_REQUIRED for a dirty tree, an origin mismatch or prohibited paths in that history. The verifier records this preflight status as informational. The normal foundation guard remains a required check.

Use git diff --check for unstaged tracked changes and git diff --cached --check for staged changes. Neither includes untracked files. After an authorized commit, run git diff --check origin/main...HEAD to check the branch changes since the merge base with the local origin/main ref. Record each command's exit code separately.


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