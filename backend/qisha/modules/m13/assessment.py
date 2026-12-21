"""S3-BL-018 internal assessment (M13).

Approved instrument/occurrence/attempt-policy/purpose-notice context is
server-derived through the injected source; clients never supply scores,
weights, or attempt sequence. Submission writes observations only through
the injected atomic commit (M06.ingest_committed binder obligation).
Locked or out-of-window entry is refused; assessor scores stay separate
per indicator and are never averaged into competency.
"""
import copy
import hashlib
import json
import math
import re
import threading
from datetime import datetime, timezone

_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA = re.compile(r"^[0-9a-fA-F]{64}$")
_ROLES = {"Trainer", "MEOfficer", "Trainee", "TrainingManager",
          "ExpertApprover", "OrgAdmin"}


def _safe(v):
    return isinstance(v, str) and bool(_SAFE.match(v)) \
        and not _SHA.match(v)


class AssessmentError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def _err(status, code):
    raise AssessmentError(status, code)


class AssessmentService:
    def __init__(self, source, *, permit=None, record_event=None,
                 commit_attempt=None, clock=None):
        self.source, self.permit = source, permit
        self.record_event, self.commit_attempt = record_event, commit_attempt
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._sessions, self._attempts, self._scores = {}, {}, {}
        self._idem = {}
        self._lock = threading.RLock()

    def _principal(self, p):
        if not isinstance(p, dict) or not _safe(p.get("user_id")) \
                or not _safe(p.get("tenant_id")) \
                or p.get("role") not in _ROLES:
            _err(401, "unauthenticated")
        return copy.deepcopy(p)

    def _permit(self, p, action, scope):
        if self.permit is None:
            _err(403, "forbidden")
        try:
            ok = self.permit(copy.deepcopy(p), {
                "resource": "assessment", "action": action,
                "scope": copy.deepcopy(scope)})
        except Exception:
            ok = False
        if ok is not True:
            _err(403, "forbidden")

    def _audit(self, event):
        if self.record_event is None:
            _err(503, "unavailable")
        try:
            self.record_event(copy.deepcopy(event))
        except Exception:
            _err(503, "unavailable")

    def _idem_get(self, p, op, key, payload):
        if not _safe(key):
            _err(422, "validation_failed")
        fp = hashlib.sha256(json.dumps(
            payload, sort_keys=True, default=str).encode()).hexdigest()
        slot = (p["tenant_id"], p["user_id"], op, key)
        if slot in self._idem:
            old_fp, result = self._idem[slot]
            if old_fp != fp:
                _err(409, "conflict")
            return slot, fp, copy.deepcopy(result)
        return slot, fp, None

    def _context(self, kind, payload, p):
        if self.source is None:
            _err(503, "unavailable")
        try:
            ctx = self.source(kind, copy.deepcopy(payload),
                              copy.deepcopy(p))
        except AssessmentError:
            raise
        except Exception:
            _err(503, "unavailable")
        if not isinstance(ctx, dict):
            _err(503, "unavailable")
        return copy.deepcopy(ctx)

    def _state(self, s):
        if s["state"] == "locked" or self.clock() >= s["_ends"]:
            return "locked"
        return "open"

    def _view(self, s):
        return {"id": s["id"], "cohort_id": s["cohort_id"],
                "instrument_version": s["instrument_version"],
                "occurrence_id": s["occurrence_id"],
                "purpose_notice_version": s["purpose_notice_version"],
                "state": self._state(s), "version": s["version"],
                "window_start": s["window_start"],
                "window_end": s["window_end"]}

    def create_session(self, principal, payload, idempotency_key):
        with self._lock:
            p = self._principal(principal)
            if p["role"] != "Trainer":
                _err(403, "forbidden")
            if not isinstance(payload, dict) or set(payload) != {
                    "cohort_id", "instrument_version", "occurrence_id",
                    "window_start", "window_end"} \
                    or not all(_safe(payload[k]) for k in (
                        "cohort_id", "instrument_version",
                        "occurrence_id")):
                _err(422, "validation_failed")
            try:
                start = datetime.fromisoformat(
                    payload["window_start"].replace("Z", "+00:00"))
                end = datetime.fromisoformat(
                    payload["window_end"].replace("Z", "+00:00"))
            except Exception:
                _err(422, "validation_failed")
            if start.tzinfo is None or end.tzinfo is None or end <= start:
                _err(422, "validation_failed")
            slot, fp, replay = self._idem_get(
                p, "create", idempotency_key, payload)
            self._permit(p, "CREATE", {
                "tenant_id": p["tenant_id"],
                "cohort_id": payload["cohort_id"]})
            if replay is not None:
                return replay
            ctx = self._context("session", payload, p)
            items = ctx.get("items")
            if ctx.get("tenant_id") != p["tenant_id"] \
                    or ctx.get("cohort_id") != payload["cohort_id"] \
                    or ctx.get("instrument_version") != \
                    payload["instrument_version"] \
                    or ctx.get("occurrence_id") != payload["occurrence_id"] \
                    or ctx.get("instrument_approved") is not True \
                    or ctx.get("instrument_type") not in {
                        "knowledge", "observed_performance"} \
                    or ctx.get("occurrence_approved") is not True \
                    or ctx.get("attempt_policy_approved") is not True \
                    or not isinstance(ctx.get("max_attempts"), int) \
                    or isinstance(ctx.get("max_attempts"), bool) \
                    or not 1 <= ctx["max_attempts"] <= 10 \
                    or ctx.get("purpose_notice_channel") != \
                    "internal_assessment" \
                    or ctx.get("purpose_notice_approved") is not True \
                    or not _safe(ctx.get("purpose_notice_version")) \
                    or not isinstance(items, list) or not items \
                    or len(items) > 200 \
                    or not isinstance(ctx.get("trainee_ids"), list) \
                    or not ctx["trainee_ids"] \
                    or not all(_safe(t) for t in ctx["trainee_ids"]) \
                    or len(set(ctx["trainee_ids"])) != len(ctx["trainee_ids"]):
                _err(422, "validation_failed")
            seen = set()
            for it in items:
                if not isinstance(it, dict) or set(it) != {
                        "item_id", "item_version", "min_value",
                        "max_value"} \
                        or not _safe(it["item_id"]) \
                        or not _safe(it["item_version"]) \
                        or isinstance(it["min_value"], bool) \
                        or isinstance(it["max_value"], bool) \
                        or not isinstance(it["min_value"], (int, float)) \
                        or not isinstance(it["max_value"], (int, float)) \
                        or not it["min_value"] <= it["max_value"] \
                        or it["item_id"] in seen:
                    _err(422, "validation_failed")
                seen.add(it["item_id"])
            sid = "as-" + hashlib.sha256(json.dumps(
                [p["tenant_id"], p["user_id"], idempotency_key],
                ).encode()).hexdigest()[:24]
            if sid in self._sessions:
                _err(409, "conflict")
            session = {
                "id": sid, "tenant_id": p["tenant_id"],
                "cohort_id": payload["cohort_id"],
                "instrument_version": payload["instrument_version"],
                "occurrence_id": payload["occurrence_id"],
                "purpose_notice_version": ctx["purpose_notice_version"],
                "state": "open", "version": 1,
                "window_start": payload["window_start"],
                "window_end": payload["window_end"],
                "_starts": start, "_ends": end,
                "_items": {i["item_id"]: i for i in items},
                "_trainees": set(ctx["trainee_ids"]),
                "_max": ctx["max_attempts"]}
            self._audit({"event_type": "assessment.session_opened",
                         "tenant_id": p["tenant_id"], "actor_id": p["user_id"],
                         "resource_id": sid})
            self._sessions[sid] = session
            result = self._view(session)
            self._idem[slot] = (fp, copy.deepcopy(result))
            return result

    def _get(self, p, sid):
        s = self._sessions.get(sid) if _safe(sid) else None
        if s is None or s["tenant_id"] != p["tenant_id"]:
            _err(404, "not_found")
        return s

    def get_session(self, principal, sid):
        with self._lock:
            p = self._principal(principal)
            if p["role"] not in {"Trainer", "MEOfficer"}:
                _err(403, "forbidden")
            s = self._get(p, sid)
            self._permit(p, "READ", {"tenant_id": p["tenant_id"],
                                     "cohort_id": s["cohort_id"]})
            return self._view(s)

    def lock_session(self, principal, sid, if_match):
        with self._lock:
            p = self._principal(principal)
            if p["role"] != "Trainer":
                _err(403, "forbidden")
            s = self._get(p, sid)
            self._permit(p, "UPDATE", {"tenant_id": p["tenant_id"],
                                       "cohort_id": s["cohort_id"]})
            if if_match is None:
                _err(428, "precondition_required")
            if if_match != s["version"]:
                _err(412, "precondition_failed")
            if self._state(s) == "locked" and s["state"] == "locked":
                _err(409, "conflict")
            self._audit({"event_type": "assessment.session_locked",
                         "tenant_id": p["tenant_id"], "actor_id": p["user_id"],
                         "resource_id": sid})
            s["state"] = "locked"
            s["version"] += 1
            return self._view(s)

    def _trainee(self, p):
        if p["role"] != "Trainee" or not _safe(p.get("trainee_id")):
            _err(403, "forbidden")
        return p["trainee_id"]

    def my_assessments(self, principal):
        with self._lock:
            p = self._principal(principal)
            tid = self._trainee(p)
            self._permit(p, "READ", {"tenant_id": p["tenant_id"],
                                     "trainee_id": tid})
            items = []
            for s in self._sessions.values():
                if s["tenant_id"] == p["tenant_id"] \
                        and tid in s["_trainees"] \
                        and self._state(s) == "open" \
                        and self.clock() >= s["_starts"]:
                    view = self._view(s)
                    view["items"] = [
                        {"item_id": k,
                         "item_version": v["item_version"],
                         "min_value": v["min_value"],
                         "max_value": v["max_value"]}
                        for k, v in sorted(s["_items"].items())]
                    items.append(view)
            return {"items": sorted(items, key=lambda x: x["id"])}

    def start_attempt(self, principal, sid, payload, idempotency_key):
        with self._lock:
            p = self._principal(principal)
            tid = self._trainee(p)
            if not isinstance(payload, dict) or set(payload) != {
                    "purpose_notice_version"}:
                _err(422, "validation_failed")
            s = self._get(p, sid)
            if tid not in s["_trainees"]:
                _err(404, "not_found")
            self._permit(p, "CREATE", {"tenant_id": p["tenant_id"],
                                       "cohort_id": s["cohort_id"],
                                       "trainee_id": tid})
            slot, fp, replay = self._idem_get(
                p, "start:" + sid, idempotency_key, payload)
            if replay is not None:
                return replay
            if self._state(s) == "locked" or self.clock() < s["_starts"]:
                _err(409, "assessment_locked")
            if payload["purpose_notice_version"] != \
                    s["purpose_notice_version"]:
                _err(422, "validation_failed")
            mine = [a for a in self._attempts.values()
                    if a["session_id"] == sid and a["trainee_id"] == tid]
            if len(mine) >= s["_max"]:
                _err(409, "conflict")
            seq = len(mine) + 1
            aid = "at-" + hashlib.sha256(json.dumps(
                [sid, tid, seq]).encode()).hexdigest()[:24]
            attempt = {"id": aid, "session_id": sid, "trainee_id": tid,
                       "tenant_id": p["tenant_id"], "attempt_seq": seq,
                       "state": "started", "version": 1}
            self._audit({"event_type": "assessment.attempt_started",
                         "tenant_id": p["tenant_id"], "actor_id": p["user_id"],
                         "resource_id": aid})
            self._attempts[aid] = attempt
            result = {k: attempt[k] for k in (
                "id", "session_id", "attempt_seq", "state", "version")}
            self._idem[slot] = (fp, copy.deepcopy(result))
            return result

    def submit_attempt(self, principal, sid, aid, payload,
                       if_match, idempotency_key):
        with self._lock:
            p = self._principal(principal)
            tid = self._trainee(p)
            if not isinstance(payload, dict) or set(payload) != {"answers"} \
                    or not isinstance(payload["answers"], dict) \
                    or not payload["answers"]:
                _err(422, "validation_failed")
            s = self._get(p, sid)
            a = self._attempts.get(aid) if _safe(aid) else None
            if tid not in s["_trainees"] or a is None \
                    or a["session_id"] != sid or a["trainee_id"] != tid:
                _err(404, "not_found")
            self._permit(p, "CREATE", {"tenant_id": p["tenant_id"],
                                       "cohort_id": s["cohort_id"],
                                       "trainee_id": tid})
            slot, fp, replay = self._idem_get(
                p, "submit:" + aid, idempotency_key, payload)
            if replay is not None:
                return replay
            if if_match is None:
                _err(428, "precondition_required")
            if if_match != a["version"]:
                _err(412, "precondition_failed")
            if self._state(s) == "locked":
                _err(409, "assessment_locked")
            if a["state"] != "started":
                _err(409, "conflict")
            observations = []
            for item_id, value in sorted(payload["answers"].items()):
                if item_id not in s["_items"] \
                        or isinstance(value, bool) \
                        or not isinstance(value, (int, float)) \
                        or not math.isfinite(value) \
                        or not s["_items"][item_id]["min_value"] <= value \
                        <= s["_items"][item_id]["max_value"]:
                    _err(422, "validation_failed")
                observations.append({
                    "tenant_id": p["tenant_id"], "cohort_id": s["cohort_id"],
                    "trainee_id": tid, "item_id": item_id,
                    "item_version": s["_items"][item_id]["item_version"],
                    "instrument_version": s["instrument_version"],
                    "occurrence_id": s["occurrence_id"],
                    "attempt_seq": a["attempt_seq"],
                    "value": repr(value) if isinstance(value, float)
                    else str(value)})
            if self.commit_attempt is None:
                _err(503, "unavailable")
            record = {"attempt_id": aid, "session_id": sid,
                      "attempt_seq": a["attempt_seq"],
                      "observations": observations}
            event = {"event_type": "assessment.attempt_submitted",
                     "tenant_id": p["tenant_id"], "actor_id": p["user_id"],
                     "resource_id": aid}
            try:
                self.commit_attempt(copy.deepcopy(record),
                                    copy.deepcopy(event))
            except Exception:
                _err(503, "unavailable")
            a["state"] = "submitted"
            a["version"] += 1
            result = {"id": aid, "session_id": sid,
                      "attempt_seq": a["attempt_seq"],
                      "state": "submitted", "version": a["version"],
                      "observation_count": len(observations)}
            self._idem[slot] = (fp, copy.deepcopy(result))
            return result

    def create_assessor_score(self, principal, payload, idempotency_key):
        with self._lock:
            p = self._principal(principal)
            if p["role"] != "Trainer":
                _err(403, "forbidden")
            keys = {"membership_id", "indicator", "instrument_version",
                    "occurrence_id", "rubric_version", "cohort_id", "score"}
            if not isinstance(payload, dict) or set(payload) != keys \
                    or not all(_safe(payload[k]) for k in keys - {"score"}) \
                    or isinstance(payload["score"], bool) \
                    or not isinstance(payload["score"], (int, float)) \
                    or not math.isfinite(payload["score"]):
                _err(422, "validation_failed")
            slot, fp, replay = self._idem_get(
                p, "assessor", idempotency_key, payload)
            self._permit(p, "CREATE", {
                "tenant_id": p["tenant_id"],
                "cohort_id": payload["cohort_id"]})
            if replay is not None:
                return replay
            ctx = self._context("assessor", payload, p)
            if ctx.get("tenant_id") != p["tenant_id"] \
                    or ctx.get("cohort_id") != payload["cohort_id"] \
                    or ctx.get("assessor_id") != p["user_id"] \
                    or ctx.get("assessor_duty") is not True \
                    or ctx.get("rubric_approved") is not True \
                    or ctx.get("rubric_version") != payload["rubric_version"] \
                    or ctx.get("agreement_plan") is not True \
                    or ctx.get("membership_id") != payload["membership_id"] \
                    or ctx.get("indicator") != payload["indicator"] \
                    or ctx.get("instrument_version") != \
                    payload["instrument_version"] \
                    or ctx.get("occurrence_id") != payload["occurrence_id"] \
                    or not isinstance(ctx.get("score_min"), (int, float)) \
                    or isinstance(ctx.get("score_min"), bool) \
                    or not isinstance(ctx.get("score_max"), (int, float)) \
                    or isinstance(ctx.get("score_max"), bool) \
                    or not ctx["score_min"] <= payload["score"] \
                    <= ctx["score_max"] \
                    or ctx.get("instrument_type") != "observed_performance":
                _err(422, "validation_failed")
            grain = (p["tenant_id"], p["user_id"], payload["membership_id"],
                     payload["indicator"], payload["instrument_version"],
                     payload["occurrence_id"])
            if grain in self._scores:
                _err(409, "conflict")
            score_id = "sc-" + hashlib.sha256(json.dumps(
                list(grain)).encode()).hexdigest()[:24]
            record = {"id": score_id, "assessor_id": p["user_id"],
                      **{k: payload[k] for k in keys}}
            self._audit({"event_type": "assessment.assessor_scored",
                         "tenant_id": p["tenant_id"], "actor_id": p["user_id"],
                         "resource_id": score_id})
            self._scores[grain] = record
            self._idem[slot] = (fp, copy.deepcopy(record))
            return copy.deepcopy(record)
