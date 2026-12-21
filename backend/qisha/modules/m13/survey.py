"""S3-BL-019 internal survey with purpose notice (M13/M07/M11).

Closed choices only: free text is refused, one response per invited
trainee, non-respondents are derived separately from not-applicable and
never counted as negative. Aggregate counts release only under
affirmative M11 disclosure proof and the floor-5 rule; otherwise fixed
withheld cells. No NLP, download, or consent guessing.
"""
import copy
import hashlib
import json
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


class SurveyError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def _err(status, code):
    raise SurveyError(status, code)


class SurveyService:
    def __init__(self, source, *, permit=None, record_event=None,
                 disclosure_proof=None, clock=None, commit_response=None):
        self.source, self.permit = source, permit
        self.record_event = record_event
        self.disclosure_proof = disclosure_proof
        self.commit_response = commit_response
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._surveys, self._responses, self._idem = {}, {}, {}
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
                "resource": "survey", "action": action,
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

    def _state(self, s):
        return "closed" if self.clock() >= s["_closes"] else "open"

    def _view(self, s):
        return {"id": s["id"], "cohort_id": s["cohort_id"],
                "instrument_version": s["instrument_version"],
                "purpose_notice_version": s["purpose_notice_version"],
                "state": self._state(s), "version": s["version"],
                "closes_at": s["closes_at"]}

    def create_survey(self, principal, payload, idempotency_key):
        with self._lock:
            p = self._principal(principal)
            if p["role"] != "MEOfficer":
                _err(403, "forbidden")
            if not isinstance(payload, dict) or set(payload) != {
                    "cohort_id", "instrument_version", "closes_at"} \
                    or not _safe(payload["cohort_id"]) \
                    or not _safe(payload["instrument_version"]):
                _err(422, "validation_failed")
            try:
                closes = datetime.fromisoformat(
                    payload["closes_at"].replace("Z", "+00:00"))
            except Exception:
                _err(422, "validation_failed")
            if closes.tzinfo is None:
                _err(422, "validation_failed")
            slot, fp, replay = self._idem_get(
                p, "create", idempotency_key, payload)
            self._permit(p, "CREATE", {
                "tenant_id": p["tenant_id"],
                "cohort_id": payload["cohort_id"]})
            if replay is not None:
                return replay
            if closes <= self.clock():
                _err(422, "validation_failed")
            if self.source is None:
                _err(503, "unavailable")
            try:
                ctx = self.source("survey", copy.deepcopy(payload),
                                  copy.deepcopy(p))
            except Exception:
                _err(503, "unavailable")
            if not isinstance(ctx, dict):
                _err(503, "unavailable")
            ctx = copy.deepcopy(ctx)
            items = ctx.get("items")
            if ctx.get("tenant_id") != p["tenant_id"] \
                    or ctx.get("cohort_id") != payload["cohort_id"] \
                    or ctx.get("instrument_version") != \
                    payload["instrument_version"] \
                    or ctx.get("instrument_approved") is not True \
                    or ctx.get("instrument_type") not in {
                        "satisfaction", "self_report"} \
                    or ctx.get("purpose_notice_channel") != "survey" \
                    or ctx.get("purpose_notice_approved") is not True \
                    or not _safe(ctx.get("purpose_notice_version")) \
                    or not isinstance(ctx.get("invited_ids"), list) \
                    or not ctx["invited_ids"] \
                    or not all(_safe(t) for t in ctx["invited_ids"]) \
                    or len(set(ctx["invited_ids"])) != \
                    len(ctx["invited_ids"]) \
                    or not isinstance(items, list) or not items \
                    or len(items) > 100:
                _err(422, "validation_failed")
            parsed = {}
            for it in items:
                if not isinstance(it, dict) or set(it) != {
                        "item_id", "choices"} \
                        or not _safe(it["item_id"]) \
                        or it["item_id"] in parsed \
                        or not isinstance(it["choices"], list) \
                        or not 2 <= len(it["choices"]) <= 20 \
                        or not all(_safe(c) for c in it["choices"]) \
                        or len(set(it["choices"])) != len(it["choices"]):
                    _err(422, "validation_failed")
                parsed[it["item_id"]] = set(it["choices"])
            sid = "sv-" + hashlib.sha256(json.dumps(
                [p["tenant_id"], p["user_id"], idempotency_key]
                ).encode()).hexdigest()[:24]
            if sid in self._surveys:
                _err(409, "conflict")
            survey = {
                "id": sid, "tenant_id": p["tenant_id"],
                "cohort_id": payload["cohort_id"],
                "instrument_version": payload["instrument_version"],
                "purpose_notice_version": ctx["purpose_notice_version"],
                "version": 1, "closes_at": payload["closes_at"],
                "_closes": closes, "_items": parsed,
                "_invited": set(ctx["invited_ids"])}
            self._audit({"event_type": "survey.opened",
                         "tenant_id": p["tenant_id"],
                         "actor_id": p["user_id"], "resource_id": sid})
            self._surveys[sid] = survey
            result = self._view(survey)
            self._idem[slot] = (fp, copy.deepcopy(result))
            return result

    def _get(self, p, sid):
        s = self._surveys.get(sid) if _safe(sid) else None
        if s is None or s["tenant_id"] != p["tenant_id"]:
            _err(404, "not_found")
        return s

    def _cell(self, n, releasable):
        if releasable:
            return {"state": "available", "n": n}
        return {"state": "withheld"}

    def get_survey(self, principal, sid):
        with self._lock:
            p = self._principal(principal)
            if p["role"] not in {"MEOfficer", "TrainingManager",
                                 "Trainer", "ExpertApprover"}:
                _err(403, "forbidden")
            s = self._get(p, sid)
            self._permit(p, "READ", {"tenant_id": p["tenant_id"],
                                     "cohort_id": s["cohort_id"]})
            invited = len(s["_invited"])
            mine = [r for r in self._responses.values()
                    if r["survey_id"] == sid]
            respondents = len(mine)
            na = sum(1 for r in mine if all(
                v == "not_applicable" for v in r["answers"].values()))
            non = invited - respondents
            counts = {"respondents": respondents,
                      "non_respondents": non, "not_applicable": na}
            substantive = respondents - na
            floor_ok = invited >= 5 and all(
                n == 0 or n >= 5 for n in counts.values()) \
                and respondents >= 5 \
                and (substantive == 0 or substantive >= 5)
            proof_ok = False
            if floor_ok and self.disclosure_proof is not None:
                digest = hashlib.sha256(json.dumps(
                    [p["tenant_id"], s["cohort_id"], sid, counts],
                    sort_keys=True).encode()).hexdigest()
                try:
                    proof_ok = self.disclosure_proof((
                        p["tenant_id"], s["cohort_id"], sid,
                        p["user_id"], "survey-counts", digest)) is True
                except Exception:
                    proof_ok = False
            result = self._view(s)
            for name, n in counts.items():
                result[name] = self._cell(n, proof_ok)
            return result

    def _trainee(self, p):
        if p["role"] != "Trainee" or not _safe(p.get("trainee_id")):
            _err(403, "forbidden")
        return p["trainee_id"]

    def my_surveys(self, principal):
        with self._lock:
            p = self._principal(principal)
            tid = self._trainee(p)
            self._permit(p, "READ", {"tenant_id": p["tenant_id"],
                                     "trainee_id": tid})
            items = []
            for s in self._surveys.values():
                if s["tenant_id"] == p["tenant_id"] \
                        and tid in s["_invited"] \
                        and self._state(s) == "open":
                    view = self._view(s)
                    view["items"] = [
                        {"item_id": k, "choices": sorted(v)}
                        for k, v in sorted(s["_items"].items())]
                    items.append(view)
            return {"items": sorted(items, key=lambda x: x["id"])}

    def submit_response(self, principal, sid, payload, idempotency_key):
        with self._lock:
            p = self._principal(principal)
            tid = self._trainee(p)
            if not isinstance(payload, dict) or set(payload) != {
                    "purpose_notice_version", "answers"} \
                    or not isinstance(payload["answers"], dict) \
                    or not payload["answers"]:
                _err(422, "validation_failed")
            s = self._get(p, sid)
            if tid not in s["_invited"]:
                _err(404, "not_found")
            self._permit(p, "CREATE", {"tenant_id": p["tenant_id"],
                                       "cohort_id": s["cohort_id"],
                                       "trainee_id": tid})
            slot, fp, replay = self._idem_get(
                p, "respond:" + sid, idempotency_key, payload)
            if replay is not None:
                return replay
            if self._state(s) == "closed":
                _err(409, "conflict")
            if payload["purpose_notice_version"] != \
                    s["purpose_notice_version"]:
                _err(422, "validation_failed")
            if set(payload["answers"]) != set(s["_items"]):
                _err(422, "validation_failed")
            for item_id, choice in payload["answers"].items():
                if choice not in s["_items"][item_id]:
                    _err(422, "validation_failed")
            grain = (sid, tid)
            if grain in self._responses:
                _err(409, "conflict")
            rid = "sr-" + hashlib.sha256(json.dumps(
                [sid, tid]).encode()).hexdigest()[:24]
            record = {"id": rid, "survey_id": sid, "trainee_id": tid,
                      "tenant_id": p["tenant_id"],
                      "answers": dict(payload["answers"]),
                      "state": "recorded"}
            if self.commit_response is None:
                _err(503, "unavailable")
            try:
                self.commit_response(copy.deepcopy(record), {
                    "event_type": "survey.response_recorded",
                    "tenant_id": p["tenant_id"],
                    "actor_id": p["user_id"], "resource_id": rid})
            except Exception:
                _err(503, "unavailable")
            self._responses[grain] = record
            result = {"id": rid, "survey_id": sid, "state": "recorded"}
            self._idem[slot] = (fp, copy.deepcopy(result))
            return result

    def my_responses(self, principal):
        with self._lock:
            p = self._principal(principal)
            tid = self._trainee(p)
            self._permit(p, "READ", {"tenant_id": p["tenant_id"],
                                     "trainee_id": tid})
            items = [{"id": r["id"], "survey_id": r["survey_id"],
                      "answers": dict(r["answers"]),
                      "state": r["state"]}
                     for r in self._responses.values()
                     if r["tenant_id"] == p["tenant_id"]
                     and r["trainee_id"] == tid]
            return {"items": sorted(items, key=lambda x: x["id"])}
