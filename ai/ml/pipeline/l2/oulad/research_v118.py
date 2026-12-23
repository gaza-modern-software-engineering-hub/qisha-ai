"""v1.18 evaluation boundaries and the protocol freeze. Standard library only, so that the rules are testable without the research environment.
Nothing here replaces or touches the v1.16 holdout, custody or ledger: v1.18 uses 2013 development presentations only."""
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path

class Refused(RuntimeError):
    pass


def label(unregistration_day, horizon_day, withdrawn_result, cutoff=28):
    """Withdrawal after the cutoff and within the presentation: 1 / 0, or None when the record is contradictory or the horizon unknown (v1.16 semantics)."""
    if horizon_day is None or (unregistration_day is not None) != bool(withdrawn_result):
        return None
    return 1 if (unregistration_day is not None and cutoff < unregistration_day <= horizon_day) else 0


def grouped_folds(groups, y, k, seed):
    """Fold id per row. A learner (group) is wholly in one fold; folds are balanced on positives, then on size. Deterministic."""
    by = defaultdict(list)
    for i, g in enumerate(groups):
        by[g].append(i)
    if k < 2 or len(by) < k:
        raise Refused("folds_not_possible")
    keys = sorted(by, key=str)
    random.Random(seed).shuffle(keys)
    keys.sort(key=lambda g: (-sum(y[i] for i in by[g]), -len(by[g])))  # stable: the shuffle decides ties
    pos, size, out = [0] * k, [0] * k, [None] * len(groups)
    for g in keys:
        p = sum(y[i] for i in by[g])
        f = min(range(k), key=lambda j: (pos[j], size[j]) if p else (size[j], pos[j]))
        pos[f] += p
        size[f] += len(by[g])
        for i in by[g]:
            out[i] = f
    return out


def nested_splits(groups, y, outer, inner, seed):
    """[(train, test, [(inner_train, inner_valid)])]. Inner indices come from the outer TRAINING rows only."""
    of = grouped_folds(groups, y, outer, seed)
    result = []
    for o in range(outer):
        train = [i for i in range(len(y)) if of[i] != o]
        test = [i for i in range(len(y)) if of[i] == o]
        inf = grouped_folds([groups[i] for i in train], [y[i] for i in train], inner, seed + 1 + o)
        pairs = [([train[j] for j in range(len(train)) if inf[j] != f], [train[j] for j in range(len(train)) if inf[j] == f]) for f in range(inner)]
        result.append((train, test, pairs))
    return result


def at_budget(scores, y, share):
    """Alert the highest `share` of rows. Ties at the boundary are counted fractionally, so the result does not depend on row order."""
    n, positives = len(y), sum(y)
    k = max(1, int(round(share * n)))
    order = sorted(range(n), key=lambda i: -scores[i])
    edge = scores[order[k - 1]]
    above = [i for i in range(n) if scores[i] > edge]
    tied = [i for i in range(n) if scores[i] == edge]
    tp = sum(y[i] for i in above) + (k - len(above)) * sum(y[i] for i in tied) / len(tied)
    precision, recall = tp / k, (tp / positives) if positives else None
    return {"alerts": k, "alert_share": k / n, "precision": precision, "recall": recall, "lift": (precision / (positives / n)) if positives else None,
            "false_positives": k - tp, "false_negatives": positives - tp}


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def freeze(root, files, record_path, stamp):
    """Record the content of the protocol, configuration, dictionary and code BEFORE any result exists. Never overwrites an existing freeze."""
    p = Path(record_path)
    if p.exists():
        raise Refused("protocol_already_frozen")
    rec = {"decision": "PROTOCOL_FROZEN", "frozen_at": stamp, "files": {f: file_sha(Path(root) / f) for f in files}}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return rec


def require_frozen(root, files, record_path):
    """A scientific gate, not an approval: experiments on real data run only against exactly what was frozen (QISHA-OWNER-EXECUTION-AUTHORITY-001
    retired the owner-signature requirement)."""
    p = Path(record_path)
    if not p.is_file():
        raise Refused("protocol_not_frozen")
    rec = json.loads(p.read_text(encoding="utf-8"))
    now = {f: file_sha(Path(root) / f) for f in files}
    if rec.get("files") != now:
        raise Refused("protocol_changed_after_freeze:" + ",".join(sorted(f for f in set(now) | set(rec.get("files", {})) if now.get(f) != rec.get("files", {}).get(f))))
    return rec
