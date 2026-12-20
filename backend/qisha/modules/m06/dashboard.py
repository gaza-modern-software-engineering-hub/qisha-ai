"""S2-COMPLETE-BL-005 completeness dashboard (API-M-02/03/04)."""
import hashlib
import hmac

from .completion import coverage


def completeness_dashboard(denominators, *, tenant_id=None,
                           cohort_id=None, run_id=None,
                           proof_key=None,
                           disclosure_proof=None):
    if not isinstance(denominators, dict) or not tenant_id \
            or not cohort_id or not run_id \
            or not proof_key:
        return {"state": "withheld"}
    e, v = denominators.get("E"), denominators.get("V")
    if not isinstance(e, int) or not isinstance(v, int) \
            or isinstance(e, bool) or isinstance(v, bool) \
            or e < 0 or v < 0 or v > e:
        return {"state": "withheld"}
    result = coverage(e, v)
    digest = hmac.new(
        proof_key if isinstance(proof_key, bytes)
        else str(proof_key).encode(),
        repr((e, v, str(result.get("value")))).encode(),
        hashlib.sha256).hexdigest()
    try:
        proved = disclosure_proof is not None \
            and disclosure_proof(
                (tenant_id, cohort_id, run_id, "evidence_coverage",
                 digest)) is True
    except Exception:
        proved = False
    if not proved:
        return {"state": "withheld"}
    if result["state"] != "available":
        return result
    return {"state": "available",
            "evidence_coverage": result["value"]}
