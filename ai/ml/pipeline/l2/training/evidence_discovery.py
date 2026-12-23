"""Evidence discovery for the research activation gate (v1.11, QA-20-05). Standard library only; reads decision records, trains nothing, touches no research data.

v1.10 passed hard-coded EMPTY evidence and an empty authority registry to the gate, so no record could ever count. This module replaces that:
  * it SCANS the evidence directories for decision-record files (`*.record.json`), computes each file's sha256 itself, and builds the gate's evidence entries;
  * it reads the authority registry and the revocation list from files (never from code);
  * for every item it verifies EVERY candidate through `gate.verify_item` (path safety, recomputed hash, strict schema, item/action/stage/purpose/dataset/version,
    authority registered for the required role, APPROVED, validity dates, revocation, minimum basis) for each stage that needs the item, and picks the valid
    candidate with the widest stage coverage (latest `issued_on` wins ties);
  * it reports every file it saw, accepted or not, with the exact reason - including files that are not decision records at all (prose, templates).
It cannot authenticate a person: results carry authentication = NOT_PERFORMED, and a `chat_asserted_unsigned` basis is reported as such."""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate  # noqa: E402

EVIDENCE_DIRS = ("planning/decisions/records", "planning/decisions/received", "planning/decisions/pending")
AUTHORITY_REGISTRY = "planning/decisions/authority_registry.json"
REVOCATIONS = "planning/decisions/revocations.json"
SUFFIX = ".record.json"
LOCK_ARTIFACTS = {"DEPENDENCY_AMENDMENT_APPROVED": "env/research-v1.8.PROPOSED.requirements.txt"}


def _read_json(path):
    try:
        with open(path, "rb") as f:
            raw = f.read()
        return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest(), None
    except OSError:
        return None, None, "file_missing"
    except (UnicodeDecodeError, ValueError):
        return None, None, "not_valid_json"


def load_authorities(root):
    doc, _h, why = _read_json(os.path.join(root, AUTHORITY_REGISTRY))
    if why or not isinstance(doc, dict) or doc.get("schema") != "qisha-authority-registry/1" or not isinstance(doc.get("authorities"), dict):
        return {}, {"present": why is None, "valid": False, "reason": why or "authority_registry_malformed", "basis": None}
    auth = {n: list(r) for n, r in doc["authorities"].items() if isinstance(n, str) and isinstance(r, list) and all(isinstance(x, str) for x in r)}
    return auth, {"present": True, "valid": True, "reason": None, "basis": doc.get("basis")}


def load_revoked(root):
    doc, _h, why = _read_json(os.path.join(root, REVOCATIONS))
    if why or not isinstance(doc, dict) or doc.get("schema") != "qisha-revocations/1" or not isinstance(doc.get("revoked_record_sha256"), list):
        return set(), {"present": why is None, "valid": False, "reason": why or "revocation_list_malformed"}
    return {h for h in doc["revoked_record_sha256"] if isinstance(h, str)}, {"present": True, "valid": True, "reason": None}


ENV_ITEMS = ("RESEARCH_ENV_AUTHORIZED", "DEPENDENCY_AMENDMENT_APPROVED")  # research_env.authorization() verifies these at S3_RESEARCH_AUTHORIZATION


def needed_stages(item):
    st = [s for s in gate.STAGE_IDS if item in gate.stage_items(s)]
    if item in ENV_ITEMS and "S3_RESEARCH_AUTHORIZATION" not in st:
        st.append("S3_RESEARCH_AUTHORIZATION")
    return st


def discover(root, now, purpose, dataset_id, dataset_version, dirs=EVIDENCE_DIRS, artifact_root=None, artifacts=None):
    """Returns {"ctx", "evidence", "files", "authority_registry", "revocations"}. `files` lists every file seen with its verdict."""
    root = os.path.abspath(root)
    authorities, areg = load_authorities(root)
    revoked, rrev = load_revoked(root)
    ctx = {"evidence_root": root, "now": now, "purpose": purpose, "dataset_id": dataset_id, "dataset_version": dataset_version, "authorities": authorities, "revoked": revoked}
    if not areg["valid"]:
        ctx["registry_problem"] = areg["reason"]
    if not rrev["valid"]:
        ctx["revocation_problem"] = rrev["reason"]
    if artifact_root:
        ctx["artifact_root"], ctx["artifacts"] = artifact_root, dict(artifacts or {})
    ctx["amendment_verified"] = False  # v1.16: set only by a verified owner-amendment record (pre-pass, so the amended-basis records can be verified in the main pass)
    for d in dirs:
        full = os.path.join(root, *d.split("/"))
        if os.path.isdir(full) and not os.path.islink(full):
            for name in sorted(os.listdir(full)):
                path = os.path.join(full, name)
                if name.endswith(SUFFIX) and os.path.isfile(path) and not os.path.islink(path):
                    rec, h, why = _read_json(path)
                    if not why and isinstance(rec, dict) and rec.get("item") == gate.AMENDMENT_ITEM:
                        if gate.verify_item(gate.AMENDMENT_ITEM, {"record_path": d + "/" + name, "decision_record_sha256": h}, ctx, "S3_RESEARCH_AUTHORIZATION")[0] is None:
                            ctx["amendment_verified"] = True
    files, cands = [], {}
    for d in dirs:
        full = os.path.join(root, *d.split("/"))
        if not os.path.isdir(full) or os.path.islink(full):
            continue
        for name in sorted(os.listdir(full)):
            rel = d + "/" + name
            path = os.path.join(full, name)
            if not os.path.isfile(path) or os.path.islink(path):
                files.append({"path": rel, "kind": "not_a_regular_file", "accepted": False, "why": "not_a_regular_file_or_is_a_link"})
                continue
            if not name.endswith(SUFFIX):
                files.append({"path": rel, "kind": "other_document", "accepted": False, "why": "not_a_decision_record_file (only *.record.json is machine-verifiable evidence; prose is not evidence)"})
                continue
            rec, h, why = _read_json(path)
            if why or not isinstance(rec, dict):
                files.append({"path": rel, "kind": "decision_record_file", "accepted": False, "why": why or "record_not_an_object"})
                continue
            item = rec.get("item")
            entry = {"record_path": rel, "decision_record_sha256": h}
            info = {"path": rel, "kind": "decision_record_file", "sha256": h, "item": item, "decision": rec.get("decision"), "basis": rec.get("basis"), "authority": rec.get("authority"),
                    "accepted": False, "why": None, "stage_results": {}}
            files.append(info)
            if item not in gate.ITEMS:
                info["why"] = "item_unknown"
                continue
            ok_stages = []
            for st in needed_stages(item) or ["S3_RESEARCH_AUTHORIZATION"]:
                why_st, _r = gate.verify_item(item, entry, ctx, st)
                info["stage_results"][st] = why_st or "VERIFIED"
                if why_st is None:
                    ok_stages.append(st)
            if ok_stages:
                info["accepted"] = True
                info["accepted_stages"] = ok_stages
                cands.setdefault(item, []).append((len(ok_stages), rec.get("artifact_sha256") is not None, str(rec.get("issued_on")), rel, entry))  # v1.13: an artifact-bound record outranks an unbound one
            else:
                reasons = sorted(set(info["stage_results"].values()))
                info["why"] = reasons[0] if len(reasons) == 1 else ",".join(reasons)
    evidence = {}
    for item, lst in cands.items():
        lst.sort(key=lambda t: t[:4])
        evidence[item] = lst[-1][4]
    # v1.14: one item may have several records with different stage scopes (a rights receipt for S1, a later one bound to the pinned version for S2).
    # For each stage, take the best record that VERIFIES for that stage; every record still passed gate.verify_item for it.
    ok_by_rel = {f["path"]: set(f.get("accepted_stages", ())) for f in files}
    by_stage = {}
    for sid in [st[0] for st in gate.STAGES]:
        chosen = dict(evidence)
        for item, lst in cands.items():
            hit = [t for t in lst if sid in ok_by_rel.get(t[3], ())]
            if hit:
                chosen[item] = hit[-1][4]
        by_stage[sid] = chosen
    return {"ctx": ctx, "evidence": evidence, "evidence_by_stage": by_stage, "files": files, "authority_registry": areg, "revocations": rrev}


def report(root, now, purpose="retrospective_portability_withdrawal_day28", dataset_id="OULAD", dataset_version="NOT_PINNED", **kw):
    """Dynamic activation report: what evidence exists, what verifies, and the exact remaining blockers per stage and per candidate model."""
    from research_env import authorization  # noqa: E402  (imports gate itself)
    kw.setdefault("artifact_root", os.path.abspath(root))
    kw.setdefault("artifacts", dict(LOCK_ARTIFACTS))  # v1.13: the actual lock file, so a lock-bound dependency record is checked against it (v1.12 passed none)
    found = discover(root, now, purpose, dataset_id, dataset_version, **kw)
    ctx, ev = found["ctx"], found["evidence"]
    real = gate.plan(ev, ctx, "REAL_AUTHORIZED")
    real["stages"] = [next(x for x in gate.plan(found["evidence_by_stage"][st["stage"]], ctx, "REAL_AUTHORIZED")["stages"] if x["stage"] == st["stage"]) for st in real["stages"]]
    env = authorization(ev, ctx)
    verified_items = sorted(ev)
    missing = sorted({b["item"] for s in real["stages"] for b in s["authorization_blockers"] + s["readiness_blockers"]})
    return {"generated_for_date": now, "authentication": gate.AUTHENTICATION,
            "scan": {"directories": list(EVIDENCE_DIRS), "files_seen": len(found["files"]), "decision_records_seen": sum(1 for f in found["files"] if f["kind"] == "decision_record_file"),
                     "authority_registry": found["authority_registry"], "revocations": found["revocations"]},
            "files": found["files"], "verified_items": {i: {"basis": _basis(found, i), "record": ev[i]["record_path"]} for i in verified_items},
            "environment_authorization": env,
            "stages": [{"stage": s["stage"], "may_start": s["may_start"], "authorization_blockers": [{"item": b["item"], "why": b["why"]} for b in s["authorization_blockers"]],
                        "readiness_blockers": [{"item": b["item"], "why": b["why"]} for b in s["readiness_blockers"]]} for s in real["stages"]],
            "candidates": [{"id": c["id"], "may_start": c["may_start"], "blocking_items": sorted({b["item"] for b in c["blockers"]})} for c in real["candidates"]],
            "items_still_unmet": missing}


def _basis(found, item):
    for f in found["files"]:
        if f.get("accepted") and f.get("item") == item:
            return f.get("basis")
    return None
