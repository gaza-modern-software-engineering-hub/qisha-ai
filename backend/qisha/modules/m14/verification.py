"""S4-BL-032 engineering verification and owner gate.

Aggregates S1-S3 evidence and BL-030 blockers into an acceptance
matrix. Historical reference evidence is never presented as live,
self-review never counts as independent review, and the owner
decision is requested, never taken, inside this card. No pilot,
deployment, or performance value is authorized here.
"""
import copy
import json

STATUSES = ("verified_local", "windows_verified", "blocked",
            "not_run", "historical_reference", "owner_decision")

# Card evidence as delivered and independently verified. Counts are
# the actual reported results; merge state is tracked separately
# because Ahmed merges the stacked chain in order.
CARDS = (
    ("S1", "BL-022..BL-029 foundations", "windows_verified"),
    ("S2", "BL-015..BL-014, BL-016, BL-031", "windows_verified"),
    ("S2", "checkpoints BL-003/004/005/026/028/029",
     "windows_verified"),
    ("S3", "BL-018 + BL-019 (Group 3, 38081ba)", "windows_verified"),
    ("S3", "BL-020 aggregate export (147f1c0)", "windows_verified"),
    ("S4", "BL-030 readiness local L2", "verified_local"),
    ("S4", "BL-030 restore/performance/hosting", "blocked"),
    ("S5", "BL-021 descriptive factors", "owner_decision"),
)

BLOCKERS = (
    ("production_binder", "blocked",
     "session/permit/CSRF/same-transaction audit+persistence, "
     "M11 history proof provider"),
    ("restore_drill", "blocked",
     "TP-170 staging drill, deletion-ledger replay, RPO/RTO TUA"),
    ("performance_targets", "blocked",
     "NFR-032/033/034 TUA, no SLA claimed"),
    ("hosting_pilot", "blocked",
     "OD-03/15 hosting, GOV-07, PD-09, institutional data"),
    ("owner_decisions", "owner_decision",
     "I-09/R10, API-F-04/R15, API-C-04/R16, OD-17/20, PD-06"),
    ("human_review_merge", "owner_decision",
     "two qualified reviewers, module owner, Ahmed merge order"),
    ("retention_durations", "blocked",
     "NFR-025/031 durations TUA, no automatic deletion"),
    ("manual_accessibility", "not_run",
     "keyboard/screen-reader/grayscale/zoom evidence (Ahmed)"),
    ("historical_reference", "historical_reference",
     "19 offline historical AC references are not live evidence"),
)


class VerificationError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def acceptance_matrix(cards=CARDS, blockers=BLOCKERS):
    rows = []
    for stage, name, status in cards:
        if status not in STATUSES:
            raise VerificationError(422, "invalid_status")
        rows.append({"stage": stage, "item": name, "status": status,
                     "live": status in ("verified_local",
                                        "windows_verified")})
    for name, status, basis in blockers:
        if status not in STATUSES:
            raise VerificationError(422, "invalid_status")
        rows.append({"stage": "gate", "item": name, "status": status,
                     "basis": basis, "live": False})
    return rows


def owner_gate(matrix, *, reviewer, author, lock_present):
    """Refuse transition on missing AC, historical-as-live,
    self-review, or missing lock; otherwise request owner decision.
    """
    if not isinstance(matrix, list) or not matrix:
        raise VerificationError(422, "matrix_required")
    canonical = acceptance_matrix()
    def _key(row):
        return json.dumps(row, sort_keys=True, ensure_ascii=False) \
            if isinstance(row, dict) else None
    if sorted(filter(None, map(_key, matrix))) != \
            sorted(map(_key, canonical)) or len(matrix) != \
            len(canonical):
        raise VerificationError(422, "matrix_incomplete")
    def _id(v):
        return v.strip().lower() if isinstance(v, str) else ""
    if not _id(reviewer) or not _id(author) \
            or _id(reviewer) == _id(author):
        raise VerificationError(403, "independent_review_required")
    expected = {name: status for name, status, _ in BLOCKERS}
    present = {r.get("item"): r.get("status") for r in matrix
               if isinstance(r, dict)}
    if any(present.get(name) != status
           for name, status in expected.items()):
        raise VerificationError(422, "matrix_incomplete")
    expected_cards = {(stage, name): status
                      for stage, name, status in CARDS}
    present_cards = {(r.get("stage"), r.get("item")): r.get("status")
                     for r in matrix if isinstance(r, dict)}
    if any(present_cards.get(k) != v
           for k, v in expected_cards.items()):
        raise VerificationError(422, "matrix_incomplete")
    items = [r.get("item") for r in matrix if isinstance(r, dict)]
    if len(items) != len(set(items)):
        raise VerificationError(422, "matrix_incomplete")
    if lock_present is not True:
        raise VerificationError(409, "lock_required")
    for row in matrix:
        if not isinstance(row, dict):
            raise VerificationError(422, "invalid_status")
        if type(row.get("live")) is not bool:
            raise VerificationError(422, "invalid_status")
        if row.get("status") in ("historical_reference", "blocked",
                                 "owner_decision", "not_run") \
                and row.get("live"):
            raise VerificationError(422, "historical_not_live")
        if row.get("status") not in STATUSES:
            raise VerificationError(422, "invalid_status")
    blocked = [r["item"] for r in matrix
               if r["status"] in ("blocked", "owner_decision",
                                  "not_run")]
    return {"decision": "owner_decision_required",
            "pilot_authorized": False,
            "deployment_authorized": False,
            "s5_authorized": False,
            "open_items": blocked,
            "matrix": copy.deepcopy(matrix)}
