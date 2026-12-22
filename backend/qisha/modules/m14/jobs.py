"""S4-BL-030 L2 job reliability and readiness checks.

Local synthetic scope only: job lease/heartbeat/reaper semantics,
failure states that never present stale values as current, the L3
gate held closed without a complete GOV-07 record, secret/formula
output scanning, and a per-NFR readiness matrix. Production backup,
restore, performance targets and hosting remain BLOCKED pending
institutional authorization; nothing here activates them.
"""
import copy
import re
import threading
import time

STATES = ("ready", "leased", "succeeded", "failed", "dead", "cancelled")
_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SECRET = re.compile(
    r"(?i)(password|passwd|secret|api[_-]?key|access[_-]?token|token\s*[:=]|"
    r"bearer\s|-----BEGIN|eyJ[A-Za-z0-9_-]{8,}\.|AKIA[0-9A-Z]{16}|"
    r"(?:postgres|mysql)://[^\s]+:[^\s]+@|ghp_[A-Za-z0-9]{20,}|"
    r"authorization:\s*basic\s|private[_-]?key\s*[:=])")
_FORMULA = ("=", "+", "-", "@")


class JobError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def _safe(v):
    return isinstance(v, str) and bool(_SAFE.fullmatch(v))


class JobService:
    """Job lease/retry semantics over in-memory state.

    Binder obligation: persist jobs in core.job in the same
    transaction as each state change and audit event before
    exposure; restart loses in-memory state until then. This
    service enforces lease fencing, reauthorization, bounded
    retries and safe status projection.
    """

    def __init__(self, *, permit=None, record_event=None, clock=None):
        self.permit, self.record_event = permit, record_event
        self.clock = clock or time.time
        self._jobs = {}
        self._lock = threading.RLock()

    def _principal(self, p):
        if not isinstance(p, dict) or not _safe(p.get("user_id")) \
                or not _safe(p.get("tenant_id")) \
                or p.get("role") not in {
                    "OrgAdmin", "MEOfficer", "ExpertApprover",
                    "TrainingManager", "Trainer", "Trainee"}:
            raise JobError(401, "unauthenticated")
        return p

    def _audit(self, event):
        if self.record_event is None:
            raise JobError(503, "unavailable")
        try:
            self.record_event(copy.deepcopy(event))
        except Exception:
            raise JobError(503, "unavailable")

    def enqueue(self, principal, *, job_id, job_type, resource_ref,
                idempotency_key, max_attempts=3):
        p = self._principal(principal)
        if p["role"] == "Trainee":
            raise JobError(403, "forbidden")
        try:
            allowed = self.permit is not None and self.permit(
                copy.deepcopy(p), "CREATE",
                {"tenant_id": p["tenant_id"], "job_type": job_type,
                 "resource_ref": resource_ref}) is True
        except Exception:
            allowed = False
        if not allowed:
            raise JobError(403, "forbidden")
        if not all(_safe(v) for v in
                   (job_id, job_type, resource_ref, idempotency_key)) \
                or type(max_attempts) is not int \
                or not 1 <= max_attempts <= 10:
            raise JobError(422, "invalid_request")
        with self._lock:
            for job in self._jobs.values():
                if job["tenant_id"] == p["tenant_id"] \
                        and job["actor_id"] == p["user_id"] \
                        and job["type"] == job_type \
                        and job["idempotency_key"] == idempotency_key:
                    return self._view(job)
            if (p["tenant_id"], job_id) in self._jobs:
                raise JobError(409, "conflict")
            job = {
                "id": job_id, "tenant_id": p["tenant_id"],
                "type": job_type, "resource_ref": resource_ref,
                "actor_id": p["user_id"], "state": "ready",
                "attempts": 0, "max_attempts": max_attempts,
                "idempotency_key": idempotency_key,
                "lease_owner": None, "lease_expires_at": None, "lease_epoch": 0,
                "last_error_code": None, "checkpoint": None}
            self._audit({"type": "job.enqueued", "job_id": job_id,
                         "tenant_id": p["tenant_id"]})
            self._jobs[(p["tenant_id"], job_id)] = job
            return self._view(job)

    def _find(self, job_id, tenant_id=None):
        if tenant_id is not None:
            return self._jobs.get((tenant_id, job_id))
        matches = [j for (t, i), j in self._jobs.items()
                   if i == job_id]
        return matches[0] if len(matches) == 1 else None

    def lease(self, job_id, *, worker_id, ttl=60, reauthorize=None,
              tenant_id=None):
        if not _safe(worker_id) or type(ttl) not in (int, float) \
                or not 0 < ttl <= 3600:
            raise JobError(422, "invalid_request")
        with self._lock:
            job = self._find(job_id, tenant_id)
            if job is None:
                raise JobError(404, "not_found")
            now = self.clock()
            if job["state"] == "leased" \
                    and job["lease_expires_at"] > now:
                raise JobError(409, "conflict")
            if job["state"] not in ("ready", "leased"):
                raise JobError(409, "conflict")
            # An expired lease may be acquired without running the reaper.
            # Enforce the same terminal retry bound on this path as on reaping.
            if job["attempts"] >= job["max_attempts"]:
                self._audit({"type": "job.reaped", "job_id": job_id,
                             "tenant_id": job["tenant_id"],
                             "error_code": "lease_expired"})
                job["state"] = "dead"
                job["last_error_code"] = "lease_expired"
                job["lease_owner"] = None
                job["lease_expires_at"] = None
                raise JobError(409, "conflict")
            try:
                authorized = reauthorize is not None and reauthorize(
                    copy.deepcopy(job)) is True
            except Exception:
                authorized = False
            if not authorized:
                self._audit({"type": "job.cancelled",
                             "job_id": job_id,
                             "tenant_id": job["tenant_id"],
                             "error_code": "authorization_lost"})
                job["state"] = "cancelled"
                job["last_error_code"] = "authorization_lost"
                job["lease_owner"] = None
                job["lease_expires_at"] = None
                raise JobError(403, "forbidden")
            self._audit({"type": "job.leased", "job_id": job_id,
                         "tenant_id": job["tenant_id"]})
            job["state"] = "leased"
            job["lease_epoch"] += 1
            job["lease_owner"] = worker_id
            job["lease_expires_at"] = now + ttl
            job["attempts"] += 1
            return self._view(job)

    def heartbeat(self, job_id, *, worker_id, ttl=60,
                  tenant_id=None, lease_epoch=None):
        if type(ttl) not in (int, float) or isinstance(ttl, bool) \
                or not 0 < ttl <= 3600:
            raise JobError(422, "invalid_request")
        with self._lock:
            job = self._leased(job_id, worker_id, tenant_id, lease_epoch)
            job["lease_expires_at"] = self.clock() + ttl
            return self._view(job)

    def _leased(self, job_id, worker_id, tenant_id=None,
                lease_epoch=None):
        job = self._find(job_id, tenant_id)
        if job is None:
            raise JobError(404, "not_found")
        if job["state"] != "leased" \
                or job["lease_owner"] != worker_id \
                or lease_epoch != job["lease_epoch"] \
                or job["lease_expires_at"] <= self.clock():
            raise JobError(409, "conflict")
        return job

    def complete(self, job_id, *, worker_id, tenant_id=None,
                 lease_epoch=None):
        with self._lock:
            job = self._leased(job_id, worker_id, tenant_id, lease_epoch)
            self._audit({"type": "job.succeeded", "job_id": job_id,
                         "tenant_id": job["tenant_id"]})
            job["state"] = "succeeded"
            job["lease_owner"] = None
            job["lease_expires_at"] = None
            return self._view(job)

    def fail(self, job_id, *, worker_id, error_code, retryable=True,
             tenant_id=None, lease_epoch=None):
        if not _safe(error_code) or type(retryable) is not bool:
            raise JobError(422, "invalid_request")
        with self._lock:
            job = self._leased(job_id, worker_id, tenant_id, lease_epoch)
            self._audit({"type": "job.failed", "job_id": job_id,
                         "tenant_id": job["tenant_id"],
                         "error_code": error_code})
            job["last_error_code"] = error_code
            job["lease_owner"] = None
            job["lease_expires_at"] = None
            if not retryable:
                job["state"] = "failed"
            elif job["attempts"] >= job["max_attempts"]:
                job["state"] = "dead"
            else:
                job["state"] = "ready"
            return self._view(job)

    def reap_expired(self):
        """Return expired leases to ready, or dead past max attempts."""
        reaped = []
        with self._lock:
            now = self.clock()
            for job in self._jobs.values():
                if job["state"] == "leased" \
                        and job["lease_expires_at"] <= now:
                    dead = job["attempts"] >= job["max_attempts"]
                    self._audit({"type": "job.reaped",
                                 "job_id": job["id"],
                                 "tenant_id": job["tenant_id"],
                                 "error_code": "lease_expired"
                                 if dead else None})
                    if dead:
                        job["last_error_code"] = "lease_expired"
                    job["lease_owner"] = None
                    job["lease_expires_at"] = None
                    job["state"] = "dead" if job["attempts"] \
                        >= job["max_attempts"] else "ready"
                    reaped.append(job["id"])
        return reaped

    def status(self, principal, job_id):
        """API-M-10: actor or same-scope role; uniform 404 otherwise."""
        p = self._principal(principal)
        with self._lock:
            job = self._find(job_id, p["tenant_id"])
            if job is None:
                raise JobError(404, "not_found")
            if job["actor_id"] != p["user_id"]:
                scope = {"tenant_id": job["tenant_id"],
                         "resource_ref": job["resource_ref"],
                         "job_type": job["type"]}
                try:
                    allowed = self.permit is not None and \
                        self.permit(copy.deepcopy(p), "READ",
                                    copy.deepcopy(scope)) is True
                except Exception:
                    allowed = False
                if not allowed:
                    raise JobError(404, "not_found")
            return self._view(job)

    def _view(self, job):
        job = dict(job)
        if job["state"] == "leased" and job["lease_expires_at"] \
                and job["lease_expires_at"] <= self.clock():
            job["state"] = "ready"
        view = {k: job[k] for k in (
            "id", "type", "resource_ref", "state", "attempts",
            "max_attempts", "last_error_code", "lease_epoch")}
        if job["state"] in ("failed", "dead", "cancelled"):
            # NFR-027: failure is visible with a reason; no stale
            # value is ever presented as current.
            view["result"] = {"state": "unavailable",
                              "reason_code": job["last_error_code"]
                              or "job_failed"}
        return view


def l3_gate(record):
    """AC-231: L3 stays closed without a complete GOV-07 record."""
    required = ("jurisdiction", "pia", "dsa", "retention",
                "safeguards")
    if not isinstance(record, dict) or any(
            not _safe(record.get(k)) for k in required):
        raise JobError(403, "l3_not_authorized")
    # Even a complete record does not enable L3 in this release;
    # institutional authorization is a separate owner decision.
    raise JobError(403, "l3_not_authorized")


def scan_output(text):
    """NFR-021: no secret patterns; formula cells are neutralized."""
    if not isinstance(text, str):
        raise JobError(422, "invalid_request")
    if _SECRET.search(text):
        raise JobError(422, "secret_in_output")
    lines = []
    for line in re.split(r"[\r\n]+", text):
        cells = []
        for cell in re.split(r"[,;\t]", line):
            stripped = cell.lstrip("\t\r \"'")
            if stripped[:1] in _FORMULA and len(stripped) > 1:
                cell = "'" + cell
            cells.append(cell)
        lines.append(",".join(cells))
    return "\n".join(lines)


# Per-NFR readiness: local evidence vs institutional blockers.
READINESS = (
    ("NFR-020", "blocked_institutional", "AC-231 L3 gate closed"),
    ("NFR-021", "verified_local", "AC-274 formula neutralization and secret-pattern scan at m11 report/export boundary; denial audit carries no matched value"),
    ("NFR-026", "verified_local", "AC-275 job/import atomicity"),
    ("NFR-027", "partial_local", "AC-276 job failure unavailable+reason; calculation-result surface failure untested"),
    ("NFR-028", "blocked_institutional", "AC-259 restore drill"),
    ("NFR-029", "blocked_institutional", "AC-259 deletion replay"),
    ("NFR-032", "blocked_institutional", "AC-277 targets TUA"),
    ("NFR-033", "blocked_institutional", "AC-277 capacity TUA"),
    ("NFR-034", "blocked_institutional", "AC-277 availability TUA"),
)


# Complete NFR-001..036 disposition. Only NFRs with per-NFR card
# evidence are verified_local; institutional targets stay blocked and
# the rest are honestly not_run at per-NFR level (card-suite success
# is not per-NFR proof).
_NFR_BLOCKED = {
    "NFR-020": "AC-231 L3 gate closed",
    "NFR-025": "retention durations TUA",
    "NFR-028": "AC-259 restore drill",
    "NFR-029": "AC-259 deletion replay",
    "NFR-031": "retention durations TUA",
    "NFR-032": "AC-277 targets TUA",
    "NFR-033": "AC-277 capacity TUA",
    "NFR-034": "AC-277 availability TUA",
}
_NFR_VERIFIED = {n: e for n, s, e in READINESS
                 if s == "verified_local"}
_NFR_PARTIAL = {n: e for n, s, e in READINESS
                if s == "partial_local"}


def readiness_matrix():
    rows = []
    for i in range(1, 37):
        nfr = "NFR-%03d" % i
        if nfr in _NFR_VERIFIED:
            rows.append({"nfr": nfr, "status": "verified_local",
                         "evidence": _NFR_VERIFIED[nfr]})
        elif nfr in _NFR_PARTIAL:
            rows.append({"nfr": nfr, "status": "partial_local",
                         "evidence": _NFR_PARTIAL[nfr]})
        elif nfr in _NFR_BLOCKED:
            rows.append({"nfr": nfr,
                         "status": "blocked_institutional",
                         "evidence": _NFR_BLOCKED[nfr]})
        else:
            rows.append({"nfr": nfr, "status": "not_run",
                         "evidence": "no per-NFR evidence recorded; "
                                     "card evidence is not per-NFR "
                                     "proof"})
    return rows
