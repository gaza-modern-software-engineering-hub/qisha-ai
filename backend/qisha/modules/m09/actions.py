"""S2-BL-009 corrective actions (FR-022/023, AC-022/023)."""
import copy
import hashlib
import threading
from datetime import date

from .review import ReviewError as RecommendationError

METRICS = {"improvement", "gap", "coverage"}


class ActionService:
    def __init__(self, reviews, *, permit, record_event, clock,
                 today=None):
        self._reviews = reviews
        self._permit = permit
        self._record = record_event
        self._clock = clock
        self._today = today or date.today
        self.actions = {}
        self._idem = {}
        self._lock = threading.RLock()

    def _check(self, p, action, scope):
        if not isinstance(p, dict) or not all(
                isinstance(p.get(k), str) and p[k]
                for k in ("tenant_id", "user_id", "role")):
            raise RecommendationError(403, "forbidden")
        if not self._permit(p, "R18", action, scope):
            raise RecommendationError(403, "forbidden")

    def _audit(self, event, rollback):
        try:
            self._record(event)
        except Exception:
            rollback()
            raise RecommendationError(
                503, "audit_unavailable") from None

    def create(self, principal, review_id, body, idempotency_key):
        if not idempotency_key:
            raise RecommendationError(428, "precondition_required")
        if not isinstance(body, dict) or set(body) != {
                "owner_id", "due_date", "metric_code",
                "instrument_version", "skill_version",
                "target_version", "follow_up_window"}:
            raise RecommendationError(422, "validation_failed")
        review = self._reviews.get(review_id)
        if review is None or review.get("tenant_id") != (
                principal or {}).get("tenant_id"):
            raise RecommendationError(404, "not_found")
        if principal.get("role") != "TrainingManager":
            raise RecommendationError(403, "forbidden")
        self._check(principal, "CREATE",
                    {"cohort_id": review["cohort_id"]})
        if review.get("decision") not in ("accept", "modify"):
            raise RecommendationError(409, "state_conflict")
        # Only the current-cycle decision on a currently
        # accepted/modified recommendation authorizes an action;
        # a superseded historical accept must not.
        cycle, current = (review.get("review_cycle"),
                          review.get("current_cycle"))
        if type(cycle) is not int or type(current) is not int \
                or cycle != current \
                or cycle < 1 \
                or review.get("recommendation_state") != {
                    "accept": "accepted",
                    "modify": "modified"}[review["decision"]]:
            raise RecommendationError(409, "state_conflict")
        window = body["follow_up_window"]
        try:
            due = date.fromisoformat(body["due_date"])
            start = date.fromisoformat(window["start"])
            end = date.fromisoformat(window["end"])
        except (TypeError, ValueError, KeyError):
            raise RecommendationError(422, "validation_failed")
        if (not isinstance(body["metric_code"], str)
                or body["metric_code"] not in METRICS
                or not all(isinstance(body[k], str) and body[k]
                           for k in ("owner_id",
                                     "instrument_version",
                                     "skill_version",
                                     "target_version"))
                or end < start):
            raise RecommendationError(422, "validation_failed")
        key = (principal["tenant_id"], principal["user_id"],
               idempotency_key)
        digest = hashlib.sha256(repr(
            (review_id, sorted(body.items()))).encode()).hexdigest()
        with self._lock:
            if key in self._idem:
                old_digest, action_id = self._idem[key]
                if old_digest != digest:
                    raise RecommendationError(409, "state_conflict")
                return self._project(self.actions[action_id])
            action_id = "act_" + hashlib.sha256(repr(key).encode()).hexdigest()[:24]
            action = {
                "id": action_id, "tenant_id": principal["tenant_id"],
                "cohort_id": review["cohort_id"],
                "review_id": review_id,
                "owner_id": body["owner_id"], "due_date": due,
                "metric_code": body["metric_code"],
                "instrument_version": body["instrument_version"],
                "skill_version": body["skill_version"],
                "target_version": body["target_version"],
                "follow_up_window": {"start": start, "end": end},
                "state": "open", "version": 1, "archived": False,
            }
            self.actions[action_id] = action
            self._idem[key] = (digest, action_id)
            self._audit(
                {"action": "action.created", "action_id": action_id,
                 "review_id": review_id},
                lambda: (self.actions.pop(action_id, None),
                         self._idem.pop(key, None)))
            return self._project(action)

    def _project(self, a, principal=None):
        if principal and principal.get("role") == "OrgAdmin":
            overdue = (a["state"] != "done" and not a["archived"]
                       and a["due_date"] < self._today())
            return {"id": a["id"], "state": a["state"],
                    "overdue": overdue, "archived": a["archived"],
                    "version": a["version"]}
        overdue = (a["state"] != "done" and not a["archived"]
                   and a["due_date"] < self._today())
        return {
            "id": a["id"], "cohort_id": a["cohort_id"],
            "review_id": a["review_id"], "owner_id": a["owner_id"],
            "due_date": a["due_date"].isoformat(),
            "metric_code": a["metric_code"],
            "instrument_version": a["instrument_version"],
            "skill_version": a["skill_version"],
            "target_version": a["target_version"],
            "follow_up_window": {
                "start": a["follow_up_window"]["start"].isoformat(),
                "end": a["follow_up_window"]["end"].isoformat()},
            "state": a["state"], "overdue": overdue,
            "version": a["version"], "archived": a["archived"],
        }

    def list_actions(self, principal, *, state=None, overdue=None,
                     owner_me=False):
        self._check(principal, "READ", {"cohort_id": None})
        out = []
        for a in self.actions.values():
            if a["tenant_id"] != principal["tenant_id"]:
                continue
            if not self._permit(principal, "R18", "READ",
                                {"cohort_id": a["cohort_id"]}):
                continue
            p = self._project(a, principal)
            if state and p["state"] != state:
                continue
            if overdue is not None and p["overdue"] != overdue:
                continue
            if owner_me and a["owner_id"] != principal["user_id"]:
                continue
            out.append(p)
        return out

    def get(self, principal, action_id):
        a = self.actions.get(action_id)
        if a is None or a["tenant_id"] != (
                principal or {}).get("tenant_id"):
            raise RecommendationError(404, "not_found")
        self._check(principal, "READ",
                    {"cohort_id": a["cohort_id"]})
        return self._project(a, principal)

    def patch(self, principal, action_id, body, if_match):
        if not if_match:
            raise RecommendationError(428, "precondition_required")
        a = self.actions.get(action_id)
        if a is None or a["tenant_id"] != (
                principal or {}).get("tenant_id"):
            raise RecommendationError(404, "not_found")
        if not isinstance(body, dict) or not body or not set(body) <= {
                "state", "owner_id", "due_date"}:
            raise RecommendationError(422, "validation_failed")
        is_tm = principal.get("role") == "TrainingManager"
        is_owner = (a["owner_id"] == principal.get("user_id")
                    and principal.get("role")
                    in ("Trainer", "MEOfficer"))
        if not is_tm and not (is_owner and set(body) == {"state"}):
            raise RecommendationError(403, "forbidden")
        self._check(principal, "UPDATE",
                    {"cohort_id": a["cohort_id"]})
        with self._lock:
            if if_match.strip('"') != str(a["version"]):
                raise RecommendationError(412, "precondition_failed")
            if a["archived"]:
                raise RecommendationError(409, "state_conflict")
            if "owner_id" in body and (
                    not isinstance(body["owner_id"], str)
                    or not body["owner_id"]):
                raise RecommendationError(422, "validation_failed")
            parsed_due = None
            if "due_date" in body:
                try:
                    parsed_due = date.fromisoformat(body["due_date"])
                except (TypeError, ValueError):
                    raise RecommendationError(422, "validation_failed")
            snapshot = copy.deepcopy(a)
            if "state" in body:
                allowed = {("open", "in_progress"),
                           ("in_progress", "done")}
                if not isinstance(body["state"], str) or \
                        (a["state"], body["state"]) not in allowed:
                    raise RecommendationError(409, "state_conflict")
                a["state"] = body["state"]
            if "owner_id" in body:
                a["owner_id"] = body["owner_id"]
            if parsed_due is not None:
                a["due_date"] = parsed_due
            a["version"] += 1
            self._audit(
                {"action": "action.updated", "action_id": action_id},
                lambda: a.update(snapshot))
            return self._project(a)

    def archive(self, principal, action_id, body, if_match):
        if not if_match:
            raise RecommendationError(428, "precondition_required")
        a = self.actions.get(action_id)
        if a is None or a["tenant_id"] != (
                principal or {}).get("tenant_id"):
            raise RecommendationError(404, "not_found")
        if principal.get("role") != "TrainingManager":
            raise RecommendationError(403, "forbidden")
        self._check(principal, "DELETE",
                    {"cohort_id": a["cohort_id"]})
        if not isinstance(body, dict) or set(body) != {"reason"} \
                or not isinstance(body["reason"], str) \
                or not body["reason"]:
            raise RecommendationError(422, "validation_failed")
        with self._lock:
            if if_match.strip('"') != str(a["version"]):
                raise RecommendationError(412, "precondition_failed")
            if a["archived"]:
                raise RecommendationError(409, "state_conflict")
            snapshot = copy.deepcopy(a)
            a["archived"] = True
            a["version"] += 1
            self._audit(
                {"action": "action.archived", "action_id": action_id,
                 "reason_ref": hashlib.sha256(
                     body["reason"].encode()).hexdigest()},
                lambda: a.update(snapshot))
            return self._project(a)
