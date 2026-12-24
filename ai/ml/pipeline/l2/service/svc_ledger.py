"""The deletion ledger: what must be applied again if an older database backup is restored. Kept OUTSIDE the database (ML_DELETION_LEDGER_FILE; unset = disabled).

It holds tenant ids, job and schedule references and the same pseudonymous learner references the database keeps, never a raw identifier. Entries are only needed while a
backup older than them exists, so prune() removes them after the backup lifetime. Lines are hash chained (and keyed when a key ring is configured): an edit or a removed middle
line is detected. Removal of the LAST lines is not detectable from the file alone. A missing or damaged ledger is an error, never treated as empty."""
import json
import os
import time

import svc_paths  # noqa: F401
import q21_base as bs
import q21_refs

SCHEMA = "qisha-ml-deletion-ledger/1"
UNAVAILABLE = "deletion_ledger_unavailable"


class Ledger:
    def __init__(self, path, ring=None):
        self.path, self.ring = path, ring

    @staticmethod
    def from_env():
        path = os.environ.get("ML_DELETION_LEDGER_FILE")
        return Ledger(path, q21_refs.load(os.environ.get("ML_LEARNER_REF_KEY_FILE"))) if path else None

    def init(self):
        """Explicit operator action; an existing ledger is never replaced."""
        try:
            with open(self.path, "x", encoding="utf-8", newline="\n") as f:
                f.write(bs.canon({"schema": SCHEMA, "base": ""}) + "\n")
        except FileExistsError:
            raise bs.Refused("deletion_ledger_exists") from None

    def _read(self):
        try:
            with open(self.path, encoding="utf-8", newline="") as f:
                lines = [json.loads(x) for x in f.read().split("\n") if x]
            head, entries = lines[0], lines[1:]
            assert head["schema"] == SCHEMA
            prev = head["base"]
            for e in entries:
                body = {k: v for k, v in e.items() if k not in ("sha", "kid", "mac")}
                assert body["prev"] == prev and bs.sha(body) == e["sha"]
                if "kid" in e:
                    assert self.ring is not None and self.ring.keyed(e["kid"], "ledger", "lr:" + e["sha"]) == e["mac"]
                prev = e["sha"]
        except (OSError, ValueError, KeyError, IndexError, TypeError, AssertionError, bs.Refused):
            raise bs.Refused(UNAVAILABLE) from None
        return head, entries

    def entries(self, tenant=None):
        return [e for e in self._read()[1] if tenant is None or e["tenant"] == tenant]

    def append(self, entry, now=None):
        """The caller serialises appends (the service holds a database advisory lock)."""
        head, entries = self._read()
        body = dict(entry, prev=entries[-1]["sha"] if entries else head["base"], at=time.time() if now is None else now)
        line = dict(body, sha=bs.sha(body))
        if self.ring is not None:
            line.update(kid=self.ring.active, mac=self.ring.keyed(self.ring.active, "ledger", "lr:" + line["sha"]))
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(bs.canon(line) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def prune(self, keep_seconds, now=None):
        """Removes the oldest entries. Run with the services stopped. keep_seconds must be at least the lifetime of the oldest backup that could be restored."""
        head, entries = self._read()
        now = time.time() if now is None else now
        cut = 0
        while cut < len(entries) and now - entries[cut]["at"] > keep_seconds:
            cut += 1
        if cut:
            tmp = self.path + ".new"
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(bs.canon(dict(head, base=entries[cut - 1]["sha"])) + "\n")
                f.writelines(bs.canon(e) + "\n" for e in entries[cut:])
            os.replace(tmp, self.path)
        return cut
