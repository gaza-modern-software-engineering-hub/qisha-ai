"""Research activation gate (v1.7). Standard library only; trains nothing; reads no research data.

What this module does
  * Stage model: eight research stages with an acyclic dependency order (a stage never needs an output of itself or of a later stage).
  * Evidence verification: every needed item must point to a decision-record FILE under an evidence root. The file must exist, be a regular
    non-linked file inside the root, hash (sha256, recomputed) to the declared value, parse as a strict JSON record, name the same item, the
    required action, the stage, the purpose, the dataset id and version, carry an authority present in the supplied authority registry with
    the required role, be APPROVED, in date, and not revoked.
  * It separates four things that were conflated before: AUTHORIZATION (verified decision evidence), READINESS (verified outputs of earlier
    stages), EXECUTION (never performed here; eligibility only) and ACCEPTANCE (always a human review; never established here).

What it can NOT do: authenticate a person. A record that passes is STRUCTURALLY_VERIFIED, never "validly approved by a human"; every
result carries authentication = NOT_PERFORMED. A named person, a hash-shaped string or a status word alone never counts."""
import hashlib
import json
import os
import re
from datetime import date

HEX64 = re.compile(r"[0-9a-f]{64}")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
PLACEHOLDER = re.compile(r"(?i)^\s*$|to[_ -]?be[_ -]?set|^(tbd|todo|n/?a|none|null|placeholder|fixme|xxx+)$|^<.*>$")
BASES = ("signed", "chat_asserted_unsigned")
# v1.16 (owner decision QISHA-PO-ML-AUTH-016): for exactly three review items the owner replaced the independent human signature by the item's own verified evidence.
# The weaker basis below is accepted ONLY for AMENDABLE items, ONLY with the internal-reviewer role, ONLY while a verified GOVERNANCE_AMENDMENT_APPROVED record is in force,
# and the artifact binding (recomputed hash of the real lock, freeze or decision file) is still required. It never counts as independent human review.
AMENDMENT_BASIS = "owner_amendment_evidence_verified"
AMENDMENT_ITEM = "GOVERNANCE_AMENDMENT_APPROVED"
AMENDABLE = ("G_ML_02_READY", "PROTOCOL_LOCKED", "MODEL_SELECTION_FROZEN")
AMENDED_ROLE = "INTERNAL_REVIEWER"
RECORD_SCHEMA = "qisha-decision-record/1"
RECORD_KEYS = {"schema", "item", "action", "purpose", "dataset_id", "dataset_version", "applies_to", "authority", "authority_role", "basis",
               "decision", "issued_on", "expires_on", "artifact_sha256"}
MAX_RECORD_BYTES = 1_000_000
AUTHENTICATION = "NOT_PERFORMED"

# ---- stages (original milestone ids in the 53-row register; see planning/gates/stage-reconciliation-v1.7.tsv) -------------------------------
STAGES = (  # (id, description, milestone(s), item names required)
    ("S1_ACQUISITION_INSPECTION", "acquisition and readiness inspection of the lawfully released dataset", "ML-021-C (proposed id)",
     ("RIGHTS_RECEIPT", "DATASET_ACCESS_AUTHORIZED", "RESEARCH_ENV_AUTHORIZED")),
    ("S2_G_ML_02_ASSESSMENT", "G-ML-02 readiness assessment on the pinned release", "G-ML-02",
     ("RIGHTS_RECEIPT", "RESEARCH_ENV_AUTHORIZED", "DATASET_PINNED")),
    ("S3_RESEARCH_AUTHORIZATION", "G-ML-03 and applicable research authorization", "G-ML-03; AI-R02; T01-R",
     ("RIGHTS_RECEIPT", "G_ML_02_READY", "G_ML_03_AUTHORIZED", "AI_R02_AUTHORIZED", "T01_R_AUTHORIZED")),
    ("S4_TARGET_FEATURE_PREPARATION", "authorized target and feature preparation (real data)", "ML-040-C",
     ("S3_ITEMS", "AVAILABILITY_POLICY_ADOPTED", "DATASET_PINNED")),
    ("S5_TEMPORAL_PARTITIONING", "authorized temporal and learner-isolated partitioning", "ML-032-C",
     ("S3_ITEMS", "AVAILABILITY_POLICY_ADOPTED", "SPLIT_DESIGN_ADOPTED", "SUPPORT_LIMITS_SET", "FEATURES_PREPARED")),
    ("S6_PROTOCOL_LOCK", "protocol finalization and locking", "ML-050-C",
     ("S3_ITEMS", "AVAILABILITY_POLICY_ADOPTED", "SPLIT_DESIGN_ADOPTED", "SUPPORT_LIMITS_SET", "FEATURES_PREPARED", "PARTITION_BUILT")),
    ("S7_DEVELOPMENT_TRAINING", "development-set model training and selection", "ML-051-C",
     ("S3_ITEMS", "AVAILABILITY_POLICY_ADOPTED", "SPLIT_DESIGN_ADOPTED", "SUPPORT_LIMITS_SET", "FEATURES_PREPARED", "PARTITION_BUILT", "PROTOCOL_LOCKED")),
    ("S8_HOLDOUT_EVALUATION", "locked holdout evaluation (single use)", "ML-060-C; ML-061-C",
     ("S3_ITEMS", "AVAILABILITY_POLICY_ADOPTED", "SPLIT_DESIGN_ADOPTED", "SUPPORT_LIMITS_SET", "FEATURES_PREPARED", "PARTITION_BUILT", "PROTOCOL_LOCKED",
      "MODEL_SELECTION_FROZEN", "REVIEWER_AVAILABLE")),
)
STAGE_IDS = tuple(s[0] for s in STAGES)
STAGE_ORDER = {s[0]: i for i, s in enumerate(STAGES)}
S3_ITEMS = ("RIGHTS_RECEIPT", "RESEARCH_ENV_AUTHORIZED", "DATASET_PINNED", "G_ML_02_READY", "G_ML_03_AUTHORIZED", "AI_R02_AUTHORIZED", "T01_R_AUTHORIZED")

# item -> description, required action, required authority role, produced_by stage (None = an external decision), minimum basis
ITEMS = {
    "RIGHTS_RECEIPT": ("Purpose-specific rights receipt for the pinned release", "grant_rights_for_research_use", "RIGHTS_AUTHORITY", None, "signed"),
    "DATASET_ACCESS_AUTHORIZED": ("Lawful access path to the release authorized", "authorize_dataset_access", "PRODUCT_OWNER", None, "signed"),
    "RESEARCH_ENV_AUTHORIZED": ("Offline research environment and storage authorized", "authorize_research_environment", "PRODUCT_OWNER", None, "chat_asserted_unsigned"),
    "DATASET_PINNED": ("Per-file SHA-256 pin of the acquired release (output of S1)", "pin_release", "ML_ENGINEER", "S1_ACQUISITION_INSPECTION", "chat_asserted_unsigned"),
    "G_ML_02_READY": ("G-ML-02 readiness evidence complete (output of S2)", "declare_g_ml_02_ready", "INDEPENDENT_REVIEWER", "S2_G_ML_02_ASSESSMENT", "signed"),
    "G_ML_03_AUTHORIZED": ("G-ML-03 authorization", "authorize_g_ml_03", "PRODUCT_OWNER", None, "signed"),
    "AI_R02_AUTHORIZED": ("AI-R02 authorization", "authorize_ai_r02", "PRODUCT_OWNER", None, "signed"),
    "T01_R_AUTHORIZED": ("T01-R authority", "authorize_t01_r", "PRODUCT_OWNER", None, "signed"),
    "AVAILABILITY_POLICY_ADOPTED": ("Availability-assumption policy and reporting-delay sensitivity set adopted", "adopt_availability_policy", "PRODUCT_OWNER", None,
                                    "chat_asserted_unsigned"),
    "SPLIT_DESIGN_ADOPTED": ("Season design adopted (B/J separate, 2013 development, 2014 holdout)", "adopt_split_design", "PRODUCT_OWNER", None, "chat_asserted_unsigned"),
    "SUPPORT_LIMITS_SET": ("Support limits and margins policy set before lock", "set_support_limits", "PRODUCT_OWNER", None, "chat_asserted_unsigned"),
    "FEATURES_PREPARED": ("Target and feature preparation executed and hashed (output of S4)", "record_feature_preparation", "ML_ENGINEER",
                          "S4_TARGET_FEATURE_PREPARATION", "chat_asserted_unsigned"),
    "PARTITION_BUILT": ("Temporal partition built and hashed (output of S5)", "record_partition", "ML_ENGINEER", "S5_TEMPORAL_PARTITIONING", "chat_asserted_unsigned"),
    "PROTOCOL_LOCKED": ("Protocol locked and verified (output of S6)", "record_protocol_lock", "INDEPENDENT_REVIEWER", "S6_PROTOCOL_LOCK", "signed"),
    "MODEL_SELECTION_FROZEN": ("Model selection frozen from development evidence only (output of S7)", "freeze_model_selection", "INDEPENDENT_REVIEWER",
                               "S7_DEVELOPMENT_TRAINING", "signed"),
    "REVIEWER_AVAILABLE": ("Independent reviewer named and available", "name_independent_reviewer", "PRODUCT_OWNER", None, "chat_asserted_unsigned"),
    "SENSITIVE_REVIEWERS_AVAILABLE": ("Sensitive-evidence reviewers available", "name_sensitive_reviewers", "PRODUCT_OWNER", None, "chat_asserted_unsigned"),
    "GOVERNANCE_AMENDMENT_APPROVED": ("Owner amendment of the internal review policy (signed)", "approve_governance_amendment", "PRODUCT_OWNER", None, "signed"),
    "DEPENDENCY_AMENDMENT_APPROVED": ("Dependency amendment approved (pinned and hashed)", "approve_dependency_amendment", "PRODUCT_OWNER", None, "chat_asserted_unsigned"),
    "DICTIONARY_REVISION_APPROVED": ("Dictionary revision for exposure ratio / zero-activity coverage (only if used)", "approve_dictionary_revision", "PRODUCT_OWNER", None,
                                     "chat_asserted_unsigned"),
}
CANDIDATES = (("M0-prevalence", ()), ("M1-rule", ()), ("M2-logistic", ("DEPENDENCY_AMENDMENT_APPROVED",)), ("M3-tree", ("DEPENDENCY_AMENDMENT_APPROVED",)),
              ("M4-forest", ("DEPENDENCY_AMENDMENT_APPROVED",)), ("M5-boosting", ("DEPENDENCY_AMENDMENT_APPROVED",)))


def stage_items(stage_id, exposure_used=False, extra=()):
    spec = STAGES[STAGE_ORDER[stage_id]]
    names = []
    for n in spec[3]:
        names.extend(S3_ITEMS if n == "S3_ITEMS" else (n,))
    names.extend(extra)
    if exposure_used:
        names.append("DICTIONARY_REVISION_APPROVED")
    seen = []
    for n in names:
        if n not in seen:
            seen.append(n)
    return tuple(seen)


def check_stage_order():
    """The dependency order must be acyclic: every needed item is produced by an EARLIER stage or is an external decision."""
    problems = []
    for sid in STAGE_IDS:
        for n in stage_items(sid):
            prod = ITEMS[n][3]
            if prod is not None and STAGE_ORDER[prod] >= STAGE_ORDER[sid]:
                problems.append((sid, n, prod))
    return problems


# ---- evidence verification ---------------------------------------------------------------------------------------------------------------
def _parse_date(s):
    if not isinstance(s, str) or not ISO_DATE.fullmatch(s):
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _safe_file(root, rel):
    """Resolve rel under root without traversal or links. Returns (path, None) or (None, reason)."""
    if not isinstance(rel, str) or not rel or os.path.isabs(rel) or "\\" in rel or ":" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
        return None, "record_path_invalid"
    cur = os.path.abspath(root)
    for part in rel.split("/"):
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return None, "record_path_is_link"
    if not os.path.isfile(cur):
        return None, "record_file_missing"
    if os.path.getsize(cur) > MAX_RECORD_BYTES:
        return None, "record_too_large"
    return cur, None


LOCK_BOUND_ITEMS = ("DEPENDENCY_AMENDMENT_APPROVED",)  # v1.12 R-07: decision items that MUST be bound to the exact dependency-lock file


def _lock_binding_problem(item, rec, ctx):
    """R-07: DEPENDENCY_AMENDMENT_APPROVED is valid for EXECUTION only if its artifact_sha256 equals the SHA-256 of the dependency-lock file that is
    actually present (ctx['artifacts'][item] under ctx['artifact_root']) and that file is a structurally complete hashed lock. A record with a null
    artifact (the v1.11 form) is a decision about an unspecified lock and is not accepted for execution."""
    art = rec["artifact_sha256"]
    if art is None:
        return "dependency_amendment_not_bound_to_lock"
    if not isinstance(art, str) or not HEX64.fullmatch(art):
        return "artifact_hash_missing"
    root, rel = ctx.get("artifact_root"), (ctx.get("artifacts") or {}).get(item)
    if not isinstance(root, str) or not os.path.isdir(root):
        return "artifact_root_missing"
    path, why = _safe_file(root, rel)
    if why:
        return "artifact_" + why
    with open(path, "rb") as f:
        raw = f.read()
    if hashlib.sha256(raw).hexdigest() != art:
        return "dependency_lock_hash_mismatch"
    try:
        import research_env  # lazy: research_env imports this module
        research_env.check_lock(raw.decode("utf-8"))
    except Exception:  # structural failure of the lock (unhashed, missing closure, unparseable)
        return "dependency_lock_structurally_invalid"
    return None


def _artifact_problem(item, rec, ctx):
    """A stage-output record must be bound to the ACTUAL output artifact: its sha256 is recomputed from the file named in ctx['artifacts'][item]
    under ctx['artifact_root']. Decision-only items must not claim an artifact."""
    art = rec["artifact_sha256"]
    if item in LOCK_BOUND_ITEMS:
        if art is None and not ctx.get("require_lock_binding"):
            return None
        return _lock_binding_problem(item, rec, ctx)
    if ITEMS[item][3] is None:
        return None if art is None else "artifact_claimed_by_decision_item"
    if not isinstance(art, str) or not HEX64.fullmatch(art):
        return "artifact_hash_missing"
    root, rel = ctx.get("artifact_root"), (ctx.get("artifacts") or {}).get(item)
    if not isinstance(root, str) or not os.path.isdir(root):
        return "artifact_root_missing"
    path, why = _safe_file(root, rel)
    if why:
        return "artifact_" + why
    with open(path, "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() != art:
            return "artifact_hash_mismatch"
    return None


def artifact_json(ctx, item):
    root, rel = ctx.get("artifact_root"), (ctx.get("artifacts") or {}).get(item)
    path, why = _safe_file(root, rel) if isinstance(root, str) else (None, "x")
    if why:
        return None
    try:
        with open(path, "rb") as f:
            obj = json.loads(f.read().decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


# v1.13: the NOT_PINNED stage. Before acquisition no byte-specific version exists, so S1 cannot require one. Rules (never broader than the record's own applies_to):
#  * dataset-independent environment decisions may carry NOT_PINNED at any stage;
#  * RIGHTS_RECEIPT / DATASET_ACCESS_AUTHORIZED recorded as NOT_PINNED are valid ONLY for S1; once a release is pinned, later stages need a record naming that version.
DATASET_INDEPENDENT_ITEMS = ("RESEARCH_ENV_AUTHORIZED", "DEPENDENCY_AMENDMENT_APPROVED")
PRE_PIN_ITEMS = ("RIGHTS_RECEIPT", "DATASET_ACCESS_AUTHORIZED")
NOT_PINNED = "NOT_PINNED"


def _version_problem(item, rec_version, ctx_version, stage_id):
    if rec_version == ctx_version:
        return None
    if item in DATASET_INDEPENDENT_ITEMS and rec_version == NOT_PINNED:
        return None
    if item in PRE_PIN_ITEMS and rec_version == NOT_PINNED and stage_id == "S1_ACQUISITION_INSPECTION":
        return None
    return "dataset_or_version_mismatch"


def verify_item(item, entry, ctx, stage_id):
    """Return (None, record) if the evidence for `item` is structurally verified for this stage and context, else (reason, None).
    ctx keys: evidence_root, now (ISO date), purpose, dataset_id, dataset_version, authorities {name: [roles]}, revoked {sha256,...}."""
    if item not in ITEMS:
        return "item_unknown", None
    if not isinstance(entry, dict) or set(entry) != {"record_path", "decision_record_sha256"}:
        return "evidence_missing_or_malformed", None
    declared = entry["decision_record_sha256"]
    if not isinstance(declared, str) or not HEX64.fullmatch(declared):
        return "decision_record_hash_malformed", None
    root = ctx.get("evidence_root")
    if not isinstance(root, str) or not os.path.isdir(root):
        return "evidence_root_missing", None
    path, why = _safe_file(root, entry["record_path"])
    if why:
        return why, None
    with open(path, "rb") as f:
        raw = f.read()
    if hashlib.sha256(raw).hexdigest() != declared:
        return "decision_record_hash_mismatch", None
    if declared in (ctx.get("revoked") or ()):
        return "record_revoked", None
    try:
        rec = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "record_not_valid_json", None
    if not isinstance(rec, dict) or set(rec) != RECORD_KEYS or rec["schema"] != RECORD_SCHEMA:
        return "record_schema_invalid", None
    desc, action, role, _prod, min_basis = ITEMS[item]
    amended = rec["basis"] == AMENDMENT_BASIS
    if amended:
        if item not in AMENDABLE:
            return "amendment_basis_not_allowed_for_item", None
        if ctx.get("amendment_verified") is not True:
            return "owner_amendment_not_in_force", None
        role = AMENDED_ROLE
    if rec["item"] != item:
        return "record_for_a_different_item", None
    if rec["action"] != action:
        return "action_mismatch", None
    if rec["purpose"] != ctx.get("purpose") or not isinstance(rec["purpose"], str) or PLACEHOLDER.search(rec["purpose"]):
        return "purpose_mismatch", None
    if ctx.get("registry_problem"):
        return "authority_registry_unverifiable", None  # v1.13: a missing or corrupt registry/revocation list never means "nothing revoked / anyone may sign"
    if ctx.get("revocation_problem"):
        return "revocation_list_unverifiable", None
    if rec["dataset_id"] != ctx.get("dataset_id") or _version_problem(item, rec["dataset_version"], ctx.get("dataset_version"), stage_id):
        return "dataset_or_version_mismatch", None
    if not isinstance(rec["applies_to"], list) or stage_id not in rec["applies_to"]:
        return "stage_not_covered", None
    if rec["decision"] == "REVOKED":
        return "record_revoked", None
    if rec["decision"] != "APPROVED":
        return "decision_not_approved", None
    if not isinstance(rec["authority"], str) or PLACEHOLDER.search(rec["authority"]):
        return "authority_not_named", None
    auth = ctx.get("authorities") or {}
    if rec["authority"] not in auth or rec["authority_role"] != role or role not in auth[rec["authority"]]:
        return "authority_not_registered_for_role", None
    if rec["basis"] not in BASES and not amended:
        return "basis_not_recorded", None
    if not amended and BASES.index(rec["basis"]) > BASES.index(min_basis):
        return "basis_too_weak_for_item", None
    now = _parse_date(ctx.get("now"))
    issued, exp = _parse_date(rec["issued_on"]), (None if rec["expires_on"] is None else _parse_date(rec["expires_on"]))
    if now is None or issued is None or (rec["expires_on"] is not None and exp is None):
        return "date_invalid", None
    if issued > now:
        return "record_not_yet_valid", None
    if exp is not None and exp < now:
        return "record_expired", None
    why = _artifact_problem(item, rec, ctx)
    if why:
        return why, None
    return None, rec


def evaluate_stage(stage_id, evidence, ctx, data_kind="SYNTHETIC", exposure_used=False, extra=()):
    """Separate authorization / readiness / execution / acceptance for one stage. Never executes anything."""
    if stage_id not in STAGE_ORDER:
        raise ValueError("unknown stage")
    ev = evidence if isinstance(evidence, dict) else {}
    ctx = dict(ctx, amendment_verified=verify_item(AMENDMENT_ITEM, ev.get(AMENDMENT_ITEM), dict(ctx, amendment_verified=False), stage_id)[0] is None)  # never taken from the caller
    auth_block, ready_block, verified = [], [], {}
    for n in stage_items(stage_id, exposure_used, extra):
        why, rec = verify_item(n, ev.get(n), ctx, stage_id)
        if why is None:
            verified[n] = rec["authority"]
            continue
        b = {"item": n, "needs": ITEMS[n][0], "decided_by": ITEMS[n][2], "why": why}
        (ready_block if ITEMS[n][3] is not None else auth_block).append(b)
    # S1-S3 are governance stages that decide whether real data may be used; S4 onward process data and need data_kind REAL_AUTHORIZED
    if STAGE_ORDER[stage_id] >= STAGE_ORDER["S4_TARGET_FEATURE_PREPARATION"] and data_kind != "REAL_AUTHORIZED":
        auth_block.append({"item": "REAL_DATA", "needs": "real data lawfully released, pinned and authorized (data_kind REAL_AUTHORIZED); synthetic data is never a research result",
                           "decided_by": "PRODUCT_OWNER", "why": "data_kind_" + str(data_kind).lower()})
    return {"stage": stage_id, "milestone": STAGES[STAGE_ORDER[stage_id]][2], "authentication": AUTHENTICATION,
            "authorization": "STRUCTURALLY_VERIFIED" if not auth_block else "NOT_AUTHORIZED", "authorization_blockers": auth_block,
            "readiness": "PREREQUISITE_OUTPUTS_VERIFIED" if not ready_block else "PREREQUISITES_UNMET", "readiness_blockers": ready_block,
            "execution": "NOT_PERFORMED_BY_GATE", "may_start": not auth_block and not ready_block,
            "acceptance": "HUMAN_REVIEW_REQUIRED", "verified_items": verified}


# ---- execution boundary -------------------------------------------------------------------------------------------------------------------
class NotAuthorized(Exception):
    def __init__(self, code, blockers=()):
        super().__init__(code)
        self.code, self.blockers = code, list(blockers)


SYNTHETIC_PREFIX = "SYNTHETIC-"
BINDINGS = {  # stage -> (item whose artifact JSON is read, key inside it, request field it must equal)
    "S4_TARGET_FEATURE_PREPARATION": (("DATASET_PINNED", "dataset_manifest_sha256", "dataset_manifest_sha256"),),
    "S5_TEMPORAL_PARTITIONING": (("DATASET_PINNED", "dataset_manifest_sha256", "dataset_manifest_sha256"),),
    "S6_PROTOCOL_LOCK": (("DATASET_PINNED", "dataset_manifest_sha256", "dataset_manifest_sha256"),),
    "S7_DEVELOPMENT_TRAINING": (("DATASET_PINNED", "dataset_manifest_sha256", "dataset_manifest_sha256"), ("PROTOCOL_LOCKED", "protocol_sha256", "protocol_sha256")),
    "S8_HOLDOUT_EVALUATION": (("DATASET_PINNED", "dataset_manifest_sha256", "dataset_manifest_sha256"), ("PROTOCOL_LOCKED", "protocol_sha256", "protocol_sha256"),
                              ("MODEL_SELECTION_FROZEN", "selection_sha256", "selection_sha256")),
}


KIND_FOR_MODE = {"SYNTHETIC_TEST": ("SYNTHETIC",), "RESEARCH": ("REAL_AUTHORIZED", "RESEARCH_AUTHORIZED")}


def mode_conflict(mode, did, request, ctx, evidence):
    """R-05 (v1.12): one execution must not mix synthetic and research claims. Returns a short reason or None. Checked on the declared mode, the
    dataset id, the declared dataset kind, the provenance label and the evidence scope (any of them may be absent; none may contradict the mode)."""
    if mode not in KIND_FOR_MODE:
        return None  # mode_invalid is reported by the caller
    synthetic_id = isinstance(did, str) and did.startswith(SYNTHETIC_PREFIX)
    if mode == "SYNTHETIC_TEST" and not synthetic_id:
        return None  # existing code: synthetic_mode_requires_synthetic_dataset
    for src, v in (("request_dataset_kind", request.get("dataset_kind")), ("ctx_dataset_kind", ctx.get("dataset_kind"))):
        if v is not None and v not in KIND_FOR_MODE[mode]:
            return "%s_%s_vs_%s" % (src, str(v).lower(), mode.lower())
    for src, v in (("request_provenance", request.get("provenance")), ("ctx_provenance", ctx.get("provenance"))):
        if v is None:
            continue
        if (mode == "SYNTHETIC_TEST") != (isinstance(v, str) and v.startswith(("SYNTHETIC", "SYNTH_"))):
            return "%s_%s_vs_%s" % (src, str(v).lower()[:24], mode.lower())
    if mode == "SYNTHETIC_TEST" and isinstance(evidence, dict) and any(k in evidence for k in ("RIGHTS_RECEIPT", "DATASET_ACCESS_AUTHORIZED")):
        return "research_rights_evidence_supplied_in_synthetic_mode"
    return None


def authorize_execution(stage_id, evidence, ctx, request, extra_items=()):
    """The ONLY way to obtain permission to execute a stage. Called again at every execution boundary (training, selection, holdout opening) so that
    stale, revoked or mismatched evidence is caught at use time. Two modes:
      SYNTHETIC_TEST - synthetic datasets only (dataset_id must start with 'SYNTHETIC-'); no evidence is needed or credited; output is labelled
                       SYNTHETIC_TEST_EVIDENCE and is never a research result;
      RESEARCH       - complete verified evidence for the stage and its predecessors, artifact-bound, matching dataset manifest, protocol and selection hashes.
    Returns a plain record of what was authorized. It never authenticates a person."""
    if stage_id not in STAGE_ORDER or not isinstance(request, dict) or not isinstance(ctx, dict):
        raise NotAuthorized("request_malformed")
    mode, did = request.get("mode"), ctx.get("dataset_id")
    conflict = mode_conflict(mode, did, request, ctx, evidence)
    if conflict:
        raise NotAuthorized("mode_conflict:" + conflict)
    if any(i in LOCK_BOUND_ITEMS for i in extra_items):
        ctx = dict(ctx, require_lock_binding=True)
    if mode == "SYNTHETIC_TEST":
        if not (isinstance(did, str) and did.startswith(SYNTHETIC_PREFIX)):
            raise NotAuthorized("synthetic_mode_requires_synthetic_dataset")
        return {"mode": mode, "stage": stage_id, "dataset_id": did, "dataset_version": ctx.get("dataset_version"), "scope": "SYNTHETIC_TEST_EVIDENCE",
                "research_result": False, "authentication": AUTHENTICATION}
    if mode != "RESEARCH":
        raise NotAuthorized("mode_invalid")
    if isinstance(did, str) and did.startswith(SYNTHETIC_PREFIX):
        raise NotAuthorized("synthetic_dataset_is_never_research")
    st = evaluate_stage(stage_id, evidence, ctx, "REAL_AUTHORIZED", extra=extra_items)
    if not st["may_start"]:
        raise NotAuthorized("evidence_unmet", st["authorization_blockers"] + st["readiness_blockers"])
    for item, key, field in BINDINGS.get(stage_id, ()):
        obj = artifact_json(ctx, item)
        want = request.get(field)
        if obj is None or not isinstance(want, str) or not HEX64.fullmatch(want) or obj.get(key) != want:
            raise NotAuthorized("execution_context_mismatch:" + field)
    if request.get("dataset_version") != ctx.get("dataset_version"):
        raise NotAuthorized("execution_context_mismatch:dataset_version")
    return {"mode": mode, "stage": stage_id, "dataset_id": did, "dataset_version": ctx.get("dataset_version"), "scope": "RESEARCH_AUTHORIZED_STRUCTURAL",
            "research_result": True, "authentication": AUTHENTICATION, "acceptance": "HUMAN_REVIEW_REQUIRED", "verified_items": st["verified_items"]}


def plan(evidence, ctx, data_kind="SYNTHETIC", exposure_used=False):
    stages = [evaluate_stage(s, evidence, ctx, data_kind, exposure_used) for s in STAGE_IDS]
    cands = []
    for cid, extra in CANDIDATES:
        cctx = dict(ctx, require_lock_binding=True) if any(i in LOCK_BOUND_ITEMS for i in extra) else ctx  # same rule as authorize_execution (R-01/R-07)
        s7 = evaluate_stage("S7_DEVELOPMENT_TRAINING", evidence, cctx, data_kind, exposure_used, extra)
        cands.append({"id": cid, "may_start": s7["may_start"], "blockers": s7["authorization_blockers"] + s7["readiness_blockers"]})
    return {"order_problems": check_stage_order(), "stages": stages, "candidates": cands}


def report_markdown(p, note):
    lines = ["# Research activation readiness report v1.8 (generated by pipeline/l2/training/gate.py)", "", note, "",
             "Authentication of persons: **NOT_PERFORMED** (structural verification only). Acceptance: **HUMAN_REVIEW_REQUIRED** for every stage.", "",
             "| Stage | Milestone | Authorization | Readiness | May start |", "|---|---|---|---|---|"]
    for s in p["stages"]:
        lines.append("| %s | %s | %s | %s | %s |" % (s["stage"], s["milestone"], s["authorization"], s["readiness"], "YES" if s["may_start"] else "NO"))
    lines += ["", "| Candidate | May start | Blocking items |", "|---|---|---|"]
    for c in p["candidates"]:
        lines.append("| %s | %s | %s |" % (c["id"], "YES" if c["may_start"] else "NO", ", ".join(sorted({b["item"] for b in c["blockers"]})) or "-"))
    s1 = p["stages"][0]
    lines += ["", "## First actionable stage: %s - exact blockers" % s1["stage"], "", "| Item | Needed | Decided by | Why unmet |", "|---|---|---|---|"]
    for b in s1["authorization_blockers"] + s1["readiness_blockers"]:
        lines.append("| %s | %s | %s | %s |" % (b["item"], b["needs"], b["decided_by"], b["why"]))
    return "\n".join(lines) + "\n"
