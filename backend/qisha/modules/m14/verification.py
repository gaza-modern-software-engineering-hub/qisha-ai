"""S4-BL-032 engineering verification and owner gate.

Aggregates S1-S3 evidence and BL-030 blockers into an acceptance
matrix. Historical reference evidence is never presented as live,
self-review never counts as independent review, and the owner
decision is requested, never taken, inside this card. No pilot,
deployment, or performance value is authorized here.
"""
import copy
import json
import re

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


# --- Detailed RTM / AC verification (S4-BL-032 completion) ---
# The approved source matrix (368 rows: 156 FR/NFR + 180 AC + 32 BL)
# is a private design record and is never stored in Git. This verifier
# runs against rows supplied by the holder of that source; without the
# source it reports BLOCKED instead of claiming completion.
RTM_EXPECTED = {"requirement": 156, "ac": 180, "backlog": 32}
RTM_TOTAL = 368
HISTORICAL_EXPECTED = 19
AC_STATUSES = ("verified", "partial", "blocked", "not_run",
               "owner_decision", "frontend", "institutional",
               "historical_reference")
SOURCE_FILES = (
    "QISHA_W04_11_Design_Requirements_Traceability_Matrix.csv",
    "requirements_ac_backlog.csv",
    "verification/backlog_crosswalk.json",
)


def verify_rtm(rows, ac_evidence, historical_ids):
    """Verify completeness/uniqueness and per-AC evidence.

    rows: iterable of {"id", "kind"} with kind in RTM_EXPECTED.
    ac_evidence: {ac_id: {"status", "evidence", "reason"}} covering
    exactly the AC ids in rows. Verified and partial ACs need a
    per-AC evidence reference (partial also a remaining-gap
    reason); card-suite success alone is refused. Blocked,
    not-run, owner-decision, frontend, and institutional entries
    need a reason and never count as verified. historical_ids: exactly 19 AC ids that are a
    subset of the 180 AC rows (OFFLINE HISTORICAL REFERENCE in the
    source matrix); they must carry historical_reference status and
    are never counted as current/live evidence. Rows may carry a
    "historical" flag or source "disposition"; when present it must
    match historical_ids exactly.
    """
    if rows is None:
        return {"status": "blocked", "reason": "source_unavailable",
                "required_files": list(SOURCE_FILES),
                "rtm_rows": 0, "ac_rows": 0, "historical": 0}
    if not isinstance(rows, (list, tuple)):
        raise VerificationError(422, "rtm_rows_invalid")
    rows = list(rows)
    if len(rows) != RTM_TOTAL:
        raise VerificationError(422, "rtm_row_count")
    ids = [r.get("id") if isinstance(r, dict) else None for r in rows]
    if any(not isinstance(i, str) or not i.strip() for i in ids):
        raise VerificationError(422, "rtm_id_invalid")
    norm = [i.strip().upper() for i in ids]
    if len(set(norm)) != len(norm):
        raise VerificationError(422, "rtm_duplicate_id")
    for r, nid in zip(rows, norm):
        prefix = nid.split("-", 1)[0]
        if r.get("kind") == "ac" and prefix != "AC":
            raise VerificationError(422, "rtm_kind_prefix")
        if r.get("kind") == "backlog" and prefix not in ("BL", "S1", "S2", "S3", "S4", "S5"):
            raise VerificationError(422, "rtm_kind_prefix")
        if r.get("kind") == "requirement" and prefix not in ("FR", "NFR"):
            raise VerificationError(422, "rtm_kind_prefix")
    kinds = {}
    for r in rows:
        kinds[r.get("kind")] = kinds.get(r.get("kind"), 0) + 1
    if kinds != RTM_EXPECTED:
        raise VerificationError(422, "rtm_kind_counts")
    prefixes = {}
    for nid in norm:
        prefixes[nid.split("-", 1)[0]] = \
            prefixes.get(nid.split("-", 1)[0], 0) + 1
    if prefixes.get("FR") != 120 or prefixes.get("NFR") != 36 \
            or prefixes.get("AC") != 180 \
            or prefixes.get("BL", 0) + sum(
                prefixes.get(k, 0)
                for k in ("S1", "S2", "S3", "S4", "S5")) != 32:
        raise VerificationError(422, "rtm_kind_counts")
    ac_ids = {r["id"] for r in rows if r["kind"] == "ac"}
    if not isinstance(ac_evidence, dict) \
            or set(ac_evidence) != ac_ids:
        raise VerificationError(422, "ac_evidence_incomplete")
    if not isinstance(historical_ids, (list, tuple)):
        raise VerificationError(422, "historical_invalid")
    hist = list(historical_ids)
    if any(not isinstance(h, str) or not h.strip() for h in hist):
        raise VerificationError(422, "historical_invalid")
    hist_norm = [h.strip().upper() for h in hist]
    ac_norm = {i.strip().upper() for i in ac_ids}
    if any("historical" in r and type(r["historical"]) is not bool
           for r in rows):
        raise VerificationError(422, "historical_invalid")
    flagged = {r["id"].strip().upper() for r in rows
               if r.get("historical") is True
               or re.match(r"OFFLINE[\s_-]+HISTORICAL",
                           str(r.get("disposition", ""))
                           .strip().upper())}
    if len(hist) != HISTORICAL_EXPECTED \
            or len(set(hist_norm)) != len(hist_norm) \
            or not set(hist_norm) <= ac_norm \
            or flagged != set(hist_norm):
        raise VerificationError(422, "historical_count")
    counts = {s: 0 for s in AC_STATUSES}
    seen_evidence = set()
    for ac_id, entry in ac_evidence.items():
        if not isinstance(entry, dict) \
                or entry.get("status") not in AC_STATUSES:
            raise VerificationError(422, "ac_status_invalid")
        counts[entry["status"]] += 1
        is_hist = ac_id.strip().upper() in set(hist_norm)
        if is_hist != (entry["status"] == "historical_reference"):
            raise VerificationError(422, "historical_status")
        if entry["status"] in ("verified", "partial"):
            ev = entry.get("evidence")
            # Structured per-AC evidence naming the AC itself;
            # card-suite or generic references are refused, and one
            # evidence reference cannot prove two ACs.
            if not isinstance(ev, str) \
                    or not ev.strip().lower().startswith(
                        ("test:", "evidence:", "report:")) \
                    or not re.search(
                        r"(?<![A-Z0-9-])"
                        + re.escape(ac_id.strip().upper())
                        + r"(?![A-Z0-9-])", ev.upper()):
                raise VerificationError(422, "ac_evidence_required")
            canon = re.sub(r"[^a-z0-9]+", " ",
                           ev.lower()).strip()
            if canon in seen_evidence:
                raise VerificationError(422, "ac_evidence_duplicate")
            seen_evidence.add(canon)
            if entry["status"] == "partial" and (
                    not isinstance(entry.get("reason"), str)
                    or not entry["reason"].strip()):
                raise VerificationError(422, "ac_reason_required")
        elif not isinstance(entry.get("reason"), str) \
                or not entry["reason"].strip():
            raise VerificationError(422, "ac_reason_required")
    # Shape/evidence consistency only: binding to the approved
    # source requires its canonical digest held outside Git, so the
    # verdict is shape_ok/incomplete, never source-verified.
    complete = counts["verified"] + counts["historical_reference"] \
        == len(ac_ids)
    return {"status": "shape_ok" if complete else "incomplete",
            "source_bound": False, "rtm_rows": len(rows),
            "ac_rows": len(ac_ids), "historical": len(hist),
            "ac_counts": counts,
            "live_historical": 0, "historical_subset_of_ac": True}
