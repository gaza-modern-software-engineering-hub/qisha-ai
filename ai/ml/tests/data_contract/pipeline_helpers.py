"""Helpers for ML-031-B tests: build synthetic release directories (fictional data only)."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "normalize"))
import ingest  # noqa: E402

DOMAINS = {"skill_post": {"instrument": "INS-1", "unit": "pts", "min": "0", "max": "100"}}


def enc(obj):
    return (json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


def make_release(base, family, records, domains=None, files=None, rel_over=None, rights_over=None, raw_override=None):
    """Create base/release.json, rights.json and data files. `files` maps relative path -> dataset dict (default one file).
    `raw_override` maps path -> raw bytes written instead (digest computed over the raw bytes)."""
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    files = files or {"data/records.json": {"family": family, "records": records}}
    entries = []
    for p, ds in sorted(files.items()):
        data = (raw_override or {}).get(p, enc(ds))
        (base / p).parent.mkdir(parents=True, exist_ok=True)
        (base / p).write_bytes(data)
        entries.append({"path": p, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
    rel = {"source_id": "SYN-SRC-1", "namespace": "SYN", "version": "v1", "sha256": hashlib.sha256(b"synthetic").hexdigest(),
           "files": entries, "data_kind": "SYNTHETIC", "rights_version": "RV-1"}
    if domains:
        rel["instrument_domains"] = domains
    rel.update(rel_over or {})
    rights = {"source_id": "SYN-SRC-1", "version": "v1", "purpose": "l2_pipeline_test", "action": "research_use",
              "rights_version": "RV-1", "authorizing_party": "SYN-PARTY", "decision": "SYNTHETIC_ONLY"}
    rights.update(rights_over or {})
    (base / "release.json").write_bytes(enc(rel))
    (base / "rights.json").write_bytes(enc(rights))
    return base


def ev(key, typ, et, at, grain, value=None, transport=None):
    r = {"enrollment_key": key, "event_type": typ, "event_time": et, "available_time": at, "source_grain_key": grain, "value": value}
    if transport:
        r["transport_id"] = transport
    return r


def ms(pk, outcome, occ, rep, value, unit="pts", instrument="INS-1", transport=None):
    r = {"participant_key": pk, "outcome": outcome, "occasion": occ, "representation": rep, "value": value, "unit": unit, "instrument": instrument}
    if transport:
        r["transport_id"] = transport
    return r


def enrollment_positive():
    return [ev("e1", "registration", -3, -3, "g-reg"), ev("e1", "vle_activity", 5, 5, "g-a5", 3), ev("e1", "vle_opportunity", 5, 5, "g-o5", 4),
            ev("e1", "vle_activity", 5, 5, "g-a5", 3),  # identical replay
            ev("e2", "registration", 0, 0, "g-reg"), ev("e2", "vle_activity", None, 7, "g-a7", 0), ev("e2", "vle_opportunity", 7, 7, "g-o7", None)]


def measurement_positive():
    return [ms("p1", "skill_post", "post", "wide", "50"), ms("p1", "skill_post", "post", "tidy", "50.0"),
            ms("p2", "skill_post", "post", "wide", None), ms("p3", "skill_post", "post", "tidy", "0"), ms("p4", "skill_post", "post", "tidy", "70")]
