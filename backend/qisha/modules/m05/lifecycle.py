"""Pure import decisions. Call inside an authorized, locked transaction."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from json import dumps
from uuid import uuid4


class Conflict(Exception):
    """The current resource cannot accept this command."""


def fingerprint(context, body):
    envelope = dumps([context, sha256(body).hexdigest()], sort_keys=True,
                     separators=(",", ":"), allow_nan=False)
    return sha256(envelope.encode()).hexdigest()


@dataclass(frozen=True)
class Finding:
    """Server-resolved business key and normalized value including time."""
    key: tuple | str | None
    value: tuple | str | None
    status: str = "accepted"
    reason: str | None = None
    column: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Result:
    fates: tuple
    representatives: tuple
    counts: tuple

    @property
    def eligible(self):
        return tuple(i for i, fate in enumerate(self.fates, 1)
                     if fate in ("accepted", "missing_incomplete"))


def reconcile(rows, *, read, trailing):
    if any(type(n) is not int or n < 0 for n in (read, trailing)) or read != len(rows) + trailing:
        raise Conflict
    groups = defaultdict(list)
    fates = []
    representatives = []
    for i, row in enumerate(rows):
        if row.status not in ("accepted", "missing_incomplete", "rejected", "quarantined_conflict"):
            raise Conflict
        if row.status != "rejected":
            if not row.key or (row.status == "accepted" and row.value is None):
                raise Conflict
            groups[row.key].append(i)
        fates.append(row.status)
        representatives.append(i + 1)
    for indices in groups.values():
        first = indices[0]
        if any(rows[i] != rows[first] or fates[i] == "quarantined_conflict" for i in indices):
            for i in indices:
                fates[i] = "quarantined_conflict"
        else:
            for i in indices[1:]:
                fates[i] = "duplicate_collapsed"
                representatives[i] = first + 1
    counts = Counter(fates)
    names = ("accepted", "rejected", "missing_incomplete", "quarantined_conflict", "duplicate_collapsed")
    return Result(tuple(fates), tuple(representatives), tuple((k, counts[k]) for k in names))


@dataclass(frozen=True)
class Batch:
    state: str
    version: int
    result: Result | None = None
    job: str | None = None

    @property
    def eligible(self):
        return self.result.eligible if self.state == "committed" else ()


def _check(batch, version, states):
    if type(version) is not int or version != batch.version or batch.state not in states:
        raise Conflict


def request(batch, action, version, counts=None):
    if action == "validate" and counts is None:
        _check(batch, version, ("staged", "validated", "commit_failed", "validation_failed"))
        return Batch("validating", version + 1, job=str(uuid4()))
    _check(batch, version, ("validated",))
    if (action != "commit" or not batch.result or type(counts) is not dict
            or any(type(n) is not int for n in counts.values())
            or counts != dict(batch.result.counts)):
        raise Conflict
    return Batch("commit_pending", version + 1, batch.result, str(uuid4()))


def finish(batch, job, version, result=None, *, failed=False):
    _check(batch, version, ("validating", "commit_pending"))
    if not job or batch.job != job:
        raise Conflict
    if batch.state == "validating":
        if failed:
            return Batch("validation_failed", version + 1)
        if not isinstance(result, Result):
            raise Conflict
        return Batch("validated", version + 1, result)
    if result is not None or not batch.result:
        raise Conflict
    return Batch("commit_failed" if failed else "committed", version + 1, batch.result)


def cancel(batch, version):
    _check(batch, version, ("awaiting_upload", "staged", "validating", "validated", "commit_failed", "validation_failed"))
    return Batch("discarded", version + 1)
