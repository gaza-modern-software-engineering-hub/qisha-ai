# F05-09 fixture classification guide

Classification: L2 SYNTHETIC. Version: f05_09_v1. Authored specifically for this task from invented organization labels and account handles. No private fixtures, oracle vectors, institutional records, public-participant rows or real identity data were copied. Provenance review is pending. W04-09 requires two qualified human reviewers independent of the author, including the relevant module owner.

## Allowed fixture

l2_synthetic.json is the sole accepted fixture path. JSON schema_version is integer 1. The envelope must have exactly schema_version, fixture_version, privacy_level, data_kind, label, source, claim, tenants, accounts and l3_gate_records. Duplicate JSON keys are rejected. Unknown fields at every record level are rejected.

- The envelope and each tenant and account declare privacy_level=L2 and data_kind=SYNTHETIC. The label remains SYNTHETIC for display contracts. Missing, blank or conflicting markers are rejected.
- source is newly_authored_fiction; claim is synthetic_demonstration_only.
- Exactly two fictional tenant records are accepted: SYN-ORG-A / Fictional Lab A / مختبر افتراضي أ and SYN-ORG-B / Fictional Lab B / مختبر افتراضي ب. These labels identify invented laboratories, not real institutions or people.
- Tenant fields are tenant_id, display_name_en, display_name_ar, privacy_level, data_kind and label. Exact fictional labels are pinned by validation.
- Exactly two account descriptors are accepted: SYN-ORG-A with SYN-A-001 and SYN-ORG-B with SYN-B-001. Fields are tenant_id, login_handle, privacy_level, data_kind and label. These are pseudonymous fixture handles, not credentials or operational accounts; no role, grant or password is assigned.
- l3_gate_records must be empty. A nonempty record, even with fictional jurisdiction/PIA/DSA/retention/safeguard/owner references, is rejected. core.tenant and gov.l3_gate_record are conceptual context only; no persistence schema is created.

This strict fixed vocabulary intentionally rejects new fixture content until the fixture and validator undergo review together. It is not a general-purpose PII classifier or a production import gate.

## Rejection and test material

L1, L3, absent levels, institutional/production/public sources, direct identity/contact fields, credential fields, automated labels, NLP settings, demographic conditions, predictions, causal claims and certification claims are rejected. External input paths and production/network addresses are rejected by profile validation. There is no L3 override, activation credential or secret setting.

Negative tests derive mutations in memory from the safe fixture and use harmless GENERATED_TEST_SENTINEL content. Do not introduce actual secrets, real identity information, copied production content or third-party participant data to test rejection. Missing, unreadable or malformed input and paths that cannot be resolved are BLOCKED (2). Unauthorized paths and policy violations, including duplicate JSON keys, are REJECTED (1). No rejected payload is persisted by the checker.

## Receipts and publication

The checker computes SHA-256 over accepted fixture bytes and emits L2 SYNTHETIC receipts to stdout. Receipts contain fixed reason codes, selected profile, fixture version/digest, interpreter version, normalized command, exit code and expected/actual result. They never echo rejected fields, values, exception text, environment variables or credentials. Only a successful receipt for dev or test includes the digest of the validated fixture bytes. Other receipts report a null digest. No raw rejection evidence file is created.

The receipt's L2 label describes the test environment, not the rejected input. Trace IDs identify coverage intent; they do not imply full AC or TP execution. The original Red phase remains NOT RUN. Record the Python 3.14.10 retest locally with date, version, commands, exit codes and HEAD using the [local environment guide](../../../infra/local/LOCAL_ENVIRONMENT.md). Capture $LASTEXITCODE immediately after each PowerShell command. Keep raw logs and personal paths out of tracked evidence. The environment guide also explains --local-preflight and the separate Git whitespace checks.

This guide and the newly authored fixture use tracked-eligible paths under tests/fixtures/f05_09. Keep private governance, private oracle fixtures, source documents and execution logs local. Both repository guards inspect indexed content only; new untracked files are outside their scan until separately authorized staging. Do not change guards to make this task pass.

## Acceptance boundary

AC-046/229/230/231/249/251 and TP-143 are mapped in infra/local/LOCAL_ENVIRONMENT.md. This fixture establishes local classification inputs only. It proves no tenant isolation, authentication, import, HTTP, database, recommendation, Passport or report behavior. API-G-01 level/label and API-G-02 read-only gate semantics are documented context; L3 remains disabled regardless of gate evidence. F05-03 is untouched. Human review and actual verification are required before accepting this task.