"""v1.5 integration helpers: connect ML-031-B output -> ML-040-B features -> ML-032-B snapshot/labels -> partition -> protocol lock.
Synthetic L2 only, stdlib. Every hand-off re-checks the hash of the artifact it receives; nothing is trusted because it was stored."""
import hashlib
import json
import sys
from pathlib import Path

_L2 = Path(__file__).resolve().parents[1]
for _sub in ("t01", "snapshot", "partition"):
    sys.path.insert(0, str(_L2 / _sub))
import partition as pt  # noqa: E402
import snapshot as sn  # noqa: E402
import t01_target as t  # noqa: E402


class Refused(ValueError):
    pass


def _jsonl(path):
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


OUTPUT_FILES = ("clean.jsonl", "quarantine.jsonl", "taint.jsonl", "quality-report.json")
RECORD_KEYS = {"pipeline_version", "input_digest", "source_version", "rights_version", "outputs"}


class VerifiedIngest:
    """Result of load_ingest_output: events and taint that were verified against their processing record. Iterates as (events, taint)."""
    __slots__ = ("_events", "_taint", "input_digest", "record_sha256", "source_version")

    def __init__(self, events, taint, input_digest, record_sha256, source_version):
        for k, v in (("_events", json.dumps(events)), ("_taint", json.dumps({a: sorted(b) for a, b in taint.items()})), ("input_digest", input_digest),
                     ("record_sha256", record_sha256), ("source_version", source_version)):
            object.__setattr__(self, k, v)

    def __setattr__(self, k, v):
        raise Refused("immutable")

    @property
    def events(self):
        return json.loads(self._events)

    @property
    def taint(self):
        return {a: frozenset(b) for a, b in json.loads(self._taint).items()}

    def __iter__(self):
        return iter((self.events, self.taint))


def load_ingest_output(out_dir, expected_input_digest=None, expected_record_sha256=None):
    """Read an ML-031-B output directory and VERIFY it before use: the exact file set, every output file against the sha256 recorded in
    processing-record.json, the directory name against the recorded input digest, and (when given) the record itself against the digest
    returned by the ingest run. Modified clean data, taint, quarantine or quality files are refused. taint MUST accompany the events:
    a quarantined event makes the affected feature/label unknown downstream, never zero."""
    d = Path(out_dir)
    if d.is_symlink() or not d.is_dir():
        raise Refused("ingest_output_incomplete")
    expected = set(OUTPUT_FILES) | {"processing-record.json"}
    if {x.name for x in d.iterdir()} != expected or any(x.is_symlink() or not x.is_file() for x in d.iterdir()):
        raise Refused("ingest_output_incomplete")
    raw = {n: (d / n).read_bytes() for n in sorted(expected)}
    rec_sha = hashlib.sha256(raw["processing-record.json"]).hexdigest()
    try:
        rec = json.loads(raw["processing-record.json"].decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as err:
        raise Refused("processing_record_malformed") from err
    if not isinstance(rec, dict) or set(rec) != RECORD_KEYS or not isinstance(rec["outputs"], dict) or set(rec["outputs"]) != set(OUTPUT_FILES):
        raise Refused("processing_record_malformed")
    if not str(rec["pipeline_version"]).startswith("ml-031-b/") or not isinstance(rec["input_digest"], str) or d.name != rec["input_digest"][:16]:
        raise Refused("processing_record_mismatch")
    if expected_record_sha256 is not None and rec_sha != expected_record_sha256:
        raise Refused("processing_record_not_the_one_produced")
    if expected_input_digest is not None and rec["input_digest"] != expected_input_digest:
        raise Refused("processing_record_not_the_one_produced")
    for n in OUTPUT_FILES:
        if hashlib.sha256(raw[n]).hexdigest() != rec["outputs"][n]:
            raise Refused("ingest_artifact_modified")
    try:
        events = [json.loads(x) for x in raw["clean.jsonl"].decode("utf-8").splitlines() if x.strip()]
        taint = t.load_taint([json.loads(x) for x in raw["taint.jsonl"].decode("utf-8").splitlines() if x.strip()])
    except (ValueError, UnicodeDecodeError) as err:
        raise Refused("ingest_output_malformed") from err
    if not all(isinstance(e, dict) and set(e) <= t.EVENT_KEYS for e in events):
        raise Refused("ingest_output_malformed")
    return VerifiedIngest(events, taint, rec["input_digest"], rec_sha, rec["source_version"])


def partition_rows(snapshot, labels, contexts):
    """Rows for the partitioner from a snapshot and its label table. Both are recomputed/checked: the labels must belong to this snapshot,
    cover exactly its cohort, and carry the actual label-availability day; identity fields come from the snapshot diagnostics."""
    if sn.self_check(snapshot):
        raise Refused("snapshot_hash_mismatch")
    if not isinstance(labels, dict) or labels.get("snapshot_sha256") != snapshot["snapshot_sha256"] or sn.sha(labels.get("rows")) != labels.get("labels_sha256"):
        raise Refused("labels_not_bound_to_snapshot")
    ids = snapshot["identifiers"]
    if [r.get("enrollment_key") for r in labels["rows"]] != ids:
        raise Refused("labels_cohort_mismatch")
    rows = []
    for r, diag in zip(labels["rows"], snapshot["diagnostics"]):
        state = r["status"]
        lab = r["label"] if state in ("ELIGIBLE_POSITIVE", "ELIGIBLE_NEGATIVE") else None
        rows.append({"enrollment_key": r["enrollment_key"], "learner_key": diag["learner_key"], "presentation_key": diag["presentation_key"],
                     "state": state, "label": lab, "label_available_day": r["label_available_day"] if lab is not None else None})
    return rows


def build_partition(snapshot, labels, contexts, calendar):
    rows = partition_rows(snapshot, labels, contexts)
    return pt.validate_partition(pt.partition(rows, calendar), rows, calendar), rows
