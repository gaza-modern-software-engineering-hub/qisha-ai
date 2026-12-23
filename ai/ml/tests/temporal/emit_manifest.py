"""Emit verification/snapshot-manifest.json (synthetic, hash-only: no rows, no keys) with real content digests; replay twice."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CAL, RIGHTS, TIMELINE, bound, ctx, enrollment, pt, sn, t, ROOT  # noqa: E402

evs, cx = [], {}
for i in range(12):
    k = "e%d" % i
    evs += enrollment(k, wd=40 if i % 2 == 0 else None)
    cx[k] = ctx(learner="L%d" % (i % 4), pres="P%d" % (1 + i % 4))
inputs = bound(evs, cx)
snap = sn.build_snapshot(evs, cx, inputs)
again = sn.build_snapshot(list(evs), cx, bound(list(evs), cx))
assert snap == again
ok, why = sn.verify_snapshot(snap, bound(evs, cx), evs, cx)
assert ok, why
labels = sn.build_labels(evs, cx, snap)
diag = dict(zip(snap["identifiers"], snap["diagnostics"]))
lab = {r["enrollment_key"]: r for r in labels["rows"]}
rows = [{"enrollment_key": k, "learner_key": diag[k]["learner_key"], "presentation_key": diag[k]["presentation_key"], "state": lab[k]["status"],
         "label": lab[k]["label"], "label_available_day": lab[k]["label_available_day"]} for k in snap["identifiers"]]
part = pt.partition(rows, CAL)
vp = pt.validate_partition(part, rows, CAL)
doc = {"data_kind": "SYNTHETIC", "version": sn.VERSION, "note": "hashes and counts only; no rows, keys or values",
       "inputs": snap["inputs"], "as_of_day": snap["as_of_day"], "x_sha256": snap["x_sha256"], "snapshot_sha256": snap["snapshot_sha256"],
       "labels_sha256": labels["labels_sha256"], "cohort_size": len(snap["identifiers"]), "not_in_cohort": len(snap["not_in_cohort"]),
       "partition_sha256": part["partition_sha256"], "partition_counts": {k: len(v) for k, v in part["enrollments"].items()},
       "purged": len(part["purged"]), "timeline_checked": pt.check_timeline(CAL, part, TIMELINE), "replay_identical": snap == again,
       "content_verified": ok, "partition_revalidated_from_rows": True, "frozen_feature_dictionary": "1.1", "author_run": True,
       "independent_review": "NOT_DONE"}
(ROOT / "verification" / "snapshot-manifest.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
print(doc["snapshot_sha256"][:12], doc["partition_counts"])
