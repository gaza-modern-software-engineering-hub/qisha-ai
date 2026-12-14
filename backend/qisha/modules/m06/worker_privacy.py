"""Pre-execution privacy gate for synthetic L2 measurement jobs."""

from unicodedata import name as unicode_name

from .contracts import is_predictive_field, policy_field_key


_JOB_FIELDS = frozenset({"job_id", "tenant_id", "privacy_level", "data_kind", "payload"})
_MAX_PAYLOAD_DEPTH = 32


class WorkerJobAborted(RuntimeError):
    """Signals the dispatcher to abort the worker's effect transaction."""

    def __init__(self, reason_code):
        self.reason_code = reason_code
        super().__init__(reason_code)


def _visible_text(value):
    return (type(value) is str and value.isprintable() and not any(
        char == "\u034f" or "\ufe00" <= char <= "\ufe0f" or "\U000e0100" <= char <= "\U000e01ef"
        for char in value
    ))


def _identifier(value):
    return _visible_text(value) and bool(value) and not any(char.isspace() for char in value)


def _unambiguous_field(value):
    if not _visible_text(value):
        return False
    scripts = {unicode_name(char, "").partition(" ")[0] for char in value if char.isalpha()}
    return len(scripts) <= 1 or scripts.isdisjoint({"LATIN", "GREEK", "CYRILLIC"})


def _consistent_marker(key, value, tenant_id):
    if key in ("privacylevel", "datalevel"):
        return type(value) is str and value == "L2"
    if key == "datakind":
        return type(value) is str and value == "SYNTHETIC"
    if key == "tenantid":
        return type(value) is str and value == tenant_id
    if key == "synthetic":
        return value is True
    return key != "tenantcode"


def _safe_payload(value, tenant_id, depth=0):
    """Detach and validate JSON-shaped evidence without coercing exact values."""
    if depth > _MAX_PAYLOAD_DEPTH:
        raise ValueError
    if type(value) is dict:
        detached, keys = {}, set()
        for name, item in value.copy().items():
            if not _unambiguous_field(name):
                raise ValueError
            key = policy_field_key(name)
            if not key or key in keys or is_predictive_field(name):
                raise ValueError
            keys.add(key)
            if not _consistent_marker(key, item, tenant_id):
                raise ValueError
            detached[name] = _safe_payload(item, tenant_id, depth + 1)
        return detached
    if type(value) is list:
        return [_safe_payload(item, tenant_id, depth + 1) for item in value.copy()]
    if type(value) is str:
        value.encode("utf-8", errors="strict")
        return value
    if type(value) in (int, bool, type(None)):
        return value
    raise ValueError


def _same_payload(left, right):
    if type(left) is not type(right):
        return False
    if type(left) is dict:
        return left.keys() == right.keys() and all(_same_payload(left[key], right[key]) for key in left)
    if type(left) is list:
        return len(left) == len(right) and all(_same_payload(a, b) for a, b in zip(left, right))
    return left == right


def _deny(record_denial, reason):
    try:
        if record_denial(reason_code=reason) is False:
            return {"decision": "deny", "reason_code": "audit_unavailable"}
    except Exception:
        return {"decision": "deny", "reason_code": "audit_unavailable"}
    return {"decision": "deny", "reason_code": reason}


def _lease_error(authorize_lease, scope):
    try:
        decision = authorize_lease(**scope)
    except Exception:
        return "lease_unavailable"
    if not isinstance(decision, str):
        return "lease_unavailable"
    return None if str.__eq__(decision, "permit") is True else "lease_denied"


def _run_effect(callback, failure, *args, **kwargs):
    try:
        return callback(*args, **kwargs)
    except Exception:
        pass
    raise WorkerJobAborted(failure)


def _apply_effect(callback, failure, *args, **kwargs):
    if _run_effect(callback, failure, *args, **kwargs) is False:
        raise WorkerJobAborted(failure)


def execute_job(*, job, tenant, lease, authorize_lease, process, persist, complete, record_denial):
    """Check current authority and input before running a measurement job.

    The dispatcher supplies tenant context independently of the job. The
    authority port checks current policy, job scope and the active lease fence.
    Processing receives detached exact input and verified tenant/job identifiers.
    It must be side-effect free, treat input as read-only and return a trusted
    measurement result. The denial adapter binds audit context independently
    and receives only a reason code.
    The effect adapter stages and completes in one transaction, using the
    same lease scope for both calls and checking the fence at commit. The
    dispatcher must roll back on WorkerJobAborted and withhold success until
    its transaction commits. An exception or explicit False signals failure
    from a persistence, completion or denial-audit adapter.
    """
    if type(job) is not dict or type(tenant) is not dict:
        return _deny(record_denial, "invalid_job")
    job, tenant = job.copy(), tenant.copy()
    if any(type(key) is not str for key in (*job, *tenant)) or job.keys() != _JOB_FIELDS:
        return _deny(record_denial, "invalid_job")

    tenant_id, job_id = tenant.get("tenant_id"), job["job_id"]
    if (
        not all(_identifier(value) for value in (tenant_id, job_id, lease, job["tenant_id"]))
        or job["tenant_id"] != tenant_id
    ):
        return _deny(record_denial, "lease_denied")
    scope = {"lease": lease, "tenant_id": tenant_id, "job_id": job_id}
    if (
        any(type(context.get(key)) is not str or context[key] != expected
            for context in (tenant, job)
            for key, expected in (("privacy_level", "L2"), ("data_kind", "SYNTHETIC")))
        or any(not _unambiguous_field(key) or not _consistent_marker(policy_field_key(key), value, tenant_id)
               for key, value in tenant.items())
        or ("label" in tenant and (type(tenant["label"]) is not str or tenant["label"] != "SYNTHETIC"))
    ):
        return _deny(record_denial, "privacy_level")
    payload = job["payload"]
    try:
        if type(payload) is not dict:
            raise ValueError
        evidence = _safe_payload(payload, tenant_id)
        processing_input = _safe_payload(evidence, tenant_id)
    except ValueError:
        return _deny(record_denial, "prohibited_job_input")

    if reason := _lease_error(authorize_lease, scope):
        return _deny(record_denial, reason)
    result = _run_effect(process, "processing_failed", processing_input, tenant_id=tenant_id, job_id=job_id)
    if reason := _lease_error(authorize_lease, scope):
        return _deny(record_denial, reason)
    try:
        unchanged = _same_payload(evidence, _safe_payload(processing_input, tenant_id))
    except ValueError:
        unchanged = False
    if not unchanged:
        return _deny(record_denial, "prohibited_job_input")

    _apply_effect(persist, "persistence_failed", result, **scope)
    if reason := _lease_error(authorize_lease, scope):
        raise WorkerJobAborted(_deny(record_denial, reason)["reason_code"])
    _apply_effect(complete, "completion_failed", **scope)
    return {"decision": "permit"}
