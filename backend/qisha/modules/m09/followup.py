"""S2-BL-010 single follow-up and loop close/reopen."""
import copy
import hashlib
import threading
from datetime import date, datetime, timezone

from .review import ReviewError

ABSENCE = {"no_measurement", "cohort_unavailable",
           "instrument_unavailable"}


class FollowUpService:
    def __init__(self, actions, runs, *, permit, record_event,
                 clock, today=None, recommendations=None):
        self._actions = actions
        self._runs = runs
        self._permit = permit
        self._record = record_event
        self._clock = clock
        self._today = today or (lambda: datetime.now(timezone.utc).date())
        self.follow_ups = {}
        self.loop_events = []
        self._recommendations = recommendations or {}
        self._idem = {}
        self._lock = threading.RLock()

    def _check(self, p, resource, action, scope):
        if not isinstance(p, dict) or not all(
                isinstance(p.get(k), str) and p[k]
                for k in ("tenant_id", "user_id", "role")):
            raise ReviewError(403, "forbidden")
        if not self._permit(p, resource, action, scope):
            raise ReviewError(403, "forbidden")

    def _audit(self, event, rollback):
        try:
            self._record(event)
        except Exception:
            rollback()
            raise ReviewError(503, "audit_unavailable") from None

    def declare(self, principal, action_id, body, idempotency_key):
        if not idempotency_key:
            raise ReviewError(428, "precondition_required")
        action = self._actions.get(action_id)
        if action is None or action.get("tenant_id") != (
                principal or {}).get("tenant_id"):
            raise ReviewError(404, "not_found")
        if principal.get("role") != "MEOfficer":
            raise ReviewError(403, "forbidden")
        if action.get("archived"):
            raise ReviewError(409, "state_conflict")
        self._check(principal, "R18", "CREATE",
                    {"cohort_id": action["cohort_id"]})
        if not isinstance(body, dict) or set(body) != {
                "metric_code", "baseline_run_id", "window_start",
                "window_end"}:
            raise ReviewError(422, "validation_failed")
        if body["metric_code"] != action["metric_code"]:
            raise ReviewError(422, "validation_failed")
        try:
            start = date.fromisoformat(body["window_start"])
            end = date.fromisoformat(body["window_end"])
        except (TypeError, ValueError):
            raise ReviewError(422, "validation_failed")
        if start <= self._today() or end < start:
            raise ReviewError(422, "validation_failed")
        if not isinstance(body["baseline_run_id"], str):
            raise ReviewError(422, "validation_failed")
        baseline = self._runs.get(body["baseline_run_id"])
        if baseline is None or not self._versions_match(
                baseline, action):
            raise ReviewError(422, "validation_failed")
        key = (principal["tenant_id"], principal["user_id"],
               idempotency_key)
        digest = hashlib.sha256(repr(
            (action_id, sorted(body.items()))).encode()).hexdigest()
        with self._lock:
            if key in self._idem:
                old, fid = self._idem[key]
                if old != digest:
                    raise ReviewError(409, "state_conflict")
                return self._project(self.follow_ups[fid])
            if any(f["action_id"] == action_id
                   and f["metric_code"] == body["metric_code"]
                   for f in self.follow_ups.values()):
                raise ReviewError(409, "state_conflict")
            fid = "fu_" + hashlib.sha256(
                repr(key).encode()).hexdigest()[:24]
            fu = {"id": fid, "tenant_id": principal["tenant_id"],
                  "cohort_id": action["cohort_id"],
                  "action_id": action_id,
                  "metric_code": body["metric_code"],
                  "baseline_run_id": body["baseline_run_id"],
                  "window_start": start, "window_end": end,
                  "outcome_run_id": None, "absence_reason_code": None,
                  "label": None, "version": 1}
            self.follow_ups[fid] = fu
            self._idem[key] = (digest, fid)
            self._audit(
                {"action": "followup.declared", "follow_up_id": fid},
                lambda: (self.follow_ups.pop(fid, None),
                         self._idem.pop(key, None)))
            return self._project(fu)

    def _versions_match(self, run, action):
        return (run.get("tenant_id") == action["tenant_id"]
                and run.get("cohort_id") == action["cohort_id"]
                and run.get("instrument_version")
                == action["instrument_version"]
                and run.get("skill_version")
                == action["skill_version"]
                and run.get("target_version")
                == action["target_version"]
                and run.get("state") == "current")

    def _project(self, f):
        return {"id": f["id"], "action_id": f["action_id"],
                "metric_code": f["metric_code"],
                "baseline_run_id": f["baseline_run_id"],
                "window_start": f["window_start"].isoformat(),
                "window_end": f["window_end"].isoformat(),
                "outcome_run_id": f["outcome_run_id"],
                "absence_reason_code": f["absence_reason_code"],
                "label": f["label"], "version": f["version"]}

    def get(self, principal, fid):
        f = self.follow_ups.get(fid)
        if f is None or f["tenant_id"] != (
                principal or {}).get("tenant_id"):
            raise ReviewError(404, "not_found")
        self._check(principal, "R18", "READ",
                    {"cohort_id": f["cohort_id"]})
        return self._project(f)

    def outcome(self, principal, fid, body, if_match):
        if not if_match:
            raise ReviewError(428, "precondition_required")
        f = self.follow_ups.get(fid)
        if f is None or f["tenant_id"] != (
                principal or {}).get("tenant_id"):
            raise ReviewError(404, "not_found")
        if principal.get("role") != "MEOfficer":
            raise ReviewError(403, "forbidden")
        self._check(principal, "R18", "UPDATE",
                    {"cohort_id": f["cohort_id"]})
        if not isinstance(body, dict) or set(body) not in (
                {"outcome_run_id"}, {"absence_reason_code"}):
            raise ReviewError(422, "validation_failed")
        with self._lock:
            if if_match.strip('"') != str(f["version"]):
                raise ReviewError(412, "precondition_failed")
            if f["label"] is not None:
                raise ReviewError(409, "state_conflict")
            snapshot = copy.deepcopy(f)
            if "absence_reason_code" in body:
                if not isinstance(body["absence_reason_code"], str) \
                        or body["absence_reason_code"] not in ABSENCE:
                    raise ReviewError(422, "validation_failed")
                f["absence_reason_code"] = body["absence_reason_code"]
                f["label"] = "no_data"
            else:
                if not isinstance(body["outcome_run_id"], str):
                    raise ReviewError(422, "validation_failed")
                run = self._runs.get(body["outcome_run_id"])
                if run is None:
                    raise ReviewError(422, "validation_failed")
                action = self._actions[f["action_id"]]
                if run.get("tenant_id") != action["tenant_id"] \
                        or run.get("cohort_id") != action["cohort_id"]:
                    raise ReviewError(422, "validation_failed")
                try:
                    measured = date.fromisoformat(run["measured_on"])
                except (KeyError, TypeError, ValueError):
                    measured = None
                comparable = (
                    self._versions_match(run, action)
                    and measured is not None
                    and f["window_start"] <= measured <= f["window_end"])
                f["outcome_run_id"] = body["outcome_run_id"]
                f["label"] = "descriptive" if comparable \
                    else "inconclusive"
            f["version"] += 1
            self._audit(
                {"action": "followup.recorded", "follow_up_id": fid,
                 "label": f["label"]},
                lambda: f.update(snapshot))
            return self._project(f)

    def loop_event(self, principal, recommendation, body, if_match):
        if not if_match:
            raise ReviewError(428, "precondition_required")
        if not isinstance(recommendation, dict) or \
                recommendation.get("tenant_id") != (
                    principal or {}).get("tenant_id"):
            raise ReviewError(404, "not_found")
        if (principal or {}).get("step_up") is not True:
            raise ReviewError(403, "forbidden")
        self._check(principal, "R17", "APPROVE",
                    {"cohort_id": recommendation["cohort_id"]})
        if not isinstance(body, dict) or set(body) != {
                "event", "reason"} or body["event"] not in (
                "close", "reopen") or not isinstance(
                body["reason"], str) or not body["reason"]:
            raise ReviewError(422, "validation_failed")
        with self._lock:
            if if_match.strip('"') != str(
                    recommendation["version"]):
                raise ReviewError(412, "precondition_failed")
            state = recommendation["state"]
            if body["event"] == "close" and state not in (
                    "accepted", "modified", "rejected"):
                raise ReviewError(409, "state_conflict")
            if body["event"] == "reopen" and state != "closed":
                raise ReviewError(409, "state_conflict")
            snapshot = copy.deepcopy(recommendation)
            events_len = len(self.loop_events)
            if body["event"] == "close":
                recommendation["state"] = "closed"
            else:
                recommendation["state"] = "needs_re_review"
                recommendation["review_cycle"] += 1
            recommendation["version"] += 1
            event = {"recommendation_id": recommendation["id"],
                     "event": body["event"],
                     "reason_ref": hashlib.sha256(
                         body["reason"].encode()).hexdigest(),
                     "review_cycle": recommendation["review_cycle"]}
            self.loop_events.append(event)

            def rollback():
                recommendation.clear()
                recommendation.update(snapshot)
                del self.loop_events[events_len:]

            self._audit(
                {"action": f"loop.{body['event']}d"
                 if body["event"] == "close" else "loop.reopened",
                 **event}, rollback)
            return dict(event)
