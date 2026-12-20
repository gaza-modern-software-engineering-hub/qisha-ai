"""S2-COMPLETE-BL-029 scoped audit chronology read (API-AU-01/02/04)."""
import hashlib

class ReviewError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code

CATEGORIES = {
    "TrainingManager": ("review.", "action."),
    "MEOfficer": ("import.", "triage."),
    "ExpertApprover": ("review.", "escalation.", "loop."),
}
SAFE_FIELDS = ("id", "tenant_id", "cohort_id", "action",
               "resource_type", "resource_ref", "actor_id",
               "occurred_at", "chain_seq", "event_hash")


def _parse_time(value):
    from datetime import datetime, timezone
    try:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _time_at_least(value, bound):
    parsed, limit = _parse_time(value), _parse_time(bound)
    if limit is None:
        raise ReviewError(422, "validation_failed")
    return parsed is not None and parsed >= limit


def _time_at_most(value, bound):
    parsed, limit = _parse_time(value), _parse_time(bound)
    if limit is None:
        raise ReviewError(422, "validation_failed")
    return parsed is not None and parsed <= limit


class AuditReadService:
    def __init__(self, events, *, permit):
        self._events = events
        self._permit = permit

    def _visible(self, principal, event):
        if event.get("tenant_id") != principal["tenant_id"]:
            return False
        role = principal["role"]
        if role == "OrgAdmin":
            return self._permit(
                principal, "R25", "READ",
                {"cohort_id": event.get("cohort_id")}) is True
        prefixes = CATEGORIES.get(role, ())
        if not str(event.get("action", "")).startswith(prefixes):
            return False
        if role == "ExpertApprover" and event.get(
                "actor_id") != principal["user_id"] and not str(
                event.get("action", "")).startswith("escalation."):
            return False
        return self._permit(
            principal, "R25", "READ",
            {"cohort_id": event.get("cohort_id")}) is True

    def _check(self, principal):
        if not isinstance(principal, dict) or not all(
                isinstance(principal.get(k), str) and principal[k]
                for k in ("tenant_id", "user_id", "role")):
            raise ReviewError(403, "forbidden")

    def list_events(self, principal, *, resource_type=None,
                    resource_ref=None, action=None,
                    from_time=None, to_time=None):
        self._check(principal)
        for bound in (from_time, to_time):
            if bound is not None and _parse_time(bound) is None:
                raise ReviewError(422, "validation_failed")
        out = []
        for event in sorted(
                self._events,
                key=lambda e: (e.get("chain_seq") or 0)):
            if not self._visible(principal, event):
                continue
            if resource_type and event.get(
                    "resource_type") != resource_type:
                continue
            if action and event.get("action") != action:
                continue
            if resource_ref and (event.get("resource_ref")
                    or event.get("resource_id")) != resource_ref:
                continue
            if from_time and not _time_at_least(
                    event.get("occurred_at"), from_time):
                continue
            if to_time and not _time_at_most(
                    event.get("occurred_at"), to_time):
                continue
            row = {k: event.get(k) for k in SAFE_FIELDS}
            row["resource_ref"] = row["resource_ref"] or \
                event.get("resource_id")
            out.append(row)
        return out

    def get_event(self, principal, event_id):
        self._check(principal)
        for event in self._events:
            if event.get("id") == event_id and self._visible(
                    principal, event):
                row = {k: event.get(k) for k in SAFE_FIELDS}
                row["resource_ref"] = row["resource_ref"] or \
                    event.get("resource_id")
                return row
        raise ReviewError(404, "not_found")

    def chain_status(self, principal):
        self._check(principal)
        if principal["role"] != "OrgAdmin" or self._permit(
                principal, "R25", "READ",
                {"cohort_id": None}) is not True:
            raise ReviewError(403, "forbidden")
        events = [e for e in self._events
                  if e.get("tenant_id") == principal["tenant_id"]
                  and e.get("event_hash")]
        events.sort(key=lambda e: e.get("chain_seq") or 0)
        prev = "0" * 64
        valid = True
        last_seq = None
        for event in events:
            if last_seq is not None and (
                    event.get("chain_seq") or 0) <= last_seq:
                valid = False
                break
            last_seq = event.get("chain_seq")
            if event.get("prev_hash") != prev:
                valid = False
                break
            import json as _json
            canonical = _json.dumps(
                [event.get("tenant_id"), event.get("id"),
                 event.get("action"), event.get("actor_id"),
                 event.get("resource_ref") or event.get("resource_id"),
                 event.get("outcome"), event.get("reason_code")],
                separators=(",", ":"), sort_keys=True)
            try:
                expected = hashlib.sha256(
                    bytes.fromhex(prev)
                    + canonical.encode()).hexdigest()
            except (TypeError, ValueError):
                valid = False
                break
            if event.get("event_hash") != expected:
                valid = False
                break
            prev = event.get("event_hash")
        return {"valid": valid, "events": len(events),
                "head_hash": prev}
