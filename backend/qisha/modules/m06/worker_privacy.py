"""Pre-execution privacy gate for synthetic L2 measurement jobs."""

from .contracts import field_key, is_predictive_field


_JOB_FIELDS = frozenset({"job_id", "tenant_id", "privacy_level", "data_kind", "payload"})


def _safe_payload(value, tenant_id):
    if type(value) is dict:
        for name, item in value.items():
            if type(name) is not str:
                return False
            key = field_key(name)
            if is_predictive_field(key):
                return False
            if key in ("privacylevel", "datalevel") and item != "L2":
                return False
            if key == "datakind" and item != "SYNTHETIC":
                return False
            if key == "tenantid" and item != tenant_id:
                return False
            if not _safe_payload(item, tenant_id):
                return False
        return True
    if type(value) is list:
        return all(_safe_payload(item, tenant_id) for item in value)
    return type(value) in (str, int, float, bool, type(None))


def _deny(record_denial, reason):
    try:
        record_denial(reason_code=reason)
    except Exception:
        return {"decision": "deny", "reason_code": "audit_unavailable"}
    return {"decision": "deny", "reason_code": reason}


def execute_job(*, job, tenant, lease, authorize_lease, process, persist, complete, record_denial):
    """Check current authority and input before running a measurement job.

    The dispatcher supplies tenant context independently of the job. The
    authority port checks current policy, job scope and the active lease fence.
    Processing receives the verified tenant and job identifiers. The denial
    adapter binds audit context independently and receives only a reason code.
    The effect adapter stages and completes in one transaction, using the
    same lease scope for both calls and checking the fence at commit. Adapter
    failures propagate to the dispatcher so that transaction rolls back.
    """
    if type(job) is not dict or job.keys() != _JOB_FIELDS or type(tenant) is not dict:
        return _deny(record_denial, "invalid_job")

    tenant_id, job_id = tenant.get("tenant_id"), job["job_id"]
    if (
        any(type(value) is not str or not value.strip() for value in (tenant_id, job_id, lease))
        or job["tenant_id"] != tenant_id
    ):
        return _deny(record_denial, "lease_denied")
    scope = {"lease": lease, "tenant_id": tenant_id, "job_id": job_id}
    try:
        decision = authorize_lease(**scope)
    except Exception:
        return _deny(record_denial, "lease_unavailable")
    if decision != "permit":
        return _deny(record_denial, "lease_denied")

    if (
        tenant.get("privacy_level") != "L2" or job["privacy_level"] != "L2"
        or tenant.get("data_kind") != "SYNTHETIC" or job["data_kind"] != "SYNTHETIC"
    ):
        return _deny(record_denial, "privacy_level")
    payload = job["payload"]
    try:
        payload_is_safe = type(payload) is dict and _safe_payload(payload, tenant_id)
    except RecursionError:
        payload_is_safe = False
    if not payload_is_safe:
        return _deny(record_denial, "prohibited_job_input")

    result = process(payload, tenant_id=tenant_id, job_id=job_id)
    persist(result, **scope)
    complete(**scope)
    return {"decision": "permit"}
