"""C-16, C-17 and C-18 on the application login, through the functions of migration 056."""

from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
import json
from uuid import UUID

from psycopg.types.json import Jsonb

from qisha.modules.m02.ports import (
    postgres_current_session, read_postgres_aggregate_inputs, run_audited_command,
)
from qisha.modules.m06.ports import canonical_run_evidence
from qisha.modules.m12.ports import append_postgres_event

from .actions_postgres import _METRICS
from .followup import ABSENCE_CATALOGUE, ABSENCE_CODES, COMPARED, etag, measured_label, projection
from .review import ReviewError

_OPERATIONS = {"C": "API-C-16", "U": "API-C-17", "R": "API-C-18"}
_READERS = frozenset({"TrainingManager", "Trainer", "MEOfficer", "ExpertApprover"})
_VERSIONS = {"instrument_version_id": "instruments", "skill_version_id": "skills", "target_version_id": "targets"}


def _invalid(reason=None):
    return ReviewError(422, "validation_failed", reason=reason)


def _identifier(value):
    try:
        return str(UUID(value))
    except (AttributeError, TypeError, ValueError):
        raise _invalid() from None


def _resource(value):
    """A malformed identifier names nothing, exactly like an unknown one."""
    try:
        return _identifier(value)
    except ReviewError:
        return None


def _declaration(body, key):
    if not isinstance(body, dict) or body.keys() != {"indicator", "window", "baseline_run_id"}:
        raise _invalid()
    indicator, window = body["indicator"], body["window"]
    if (not isinstance(indicator, dict) or not {"metric_code", "instrument_version_id"} <= indicator.keys()
            or indicator.keys() - _VERSIONS.keys() - {"metric_code"}
            or not isinstance(indicator["metric_code"], str) or indicator["metric_code"] not in _METRICS
            or not isinstance(window, dict) or window.keys() != {"start", "end"}):
        raise _invalid()
    try:
        window = {name: date.fromisoformat(value).isoformat() for name, value in window.items()}
    except (TypeError, ValueError):
        raise _invalid() from None
    if window["end"] < window["start"]:
        raise _invalid()
    return {
        "indicator": {"metric_code": indicator["metric_code"], **{
            name: _identifier(indicator[name]) for name in _VERSIONS if name in indicator}},
        "window": window, "baseline_run_id": _identifier(body["baseline_run_id"]),
    }, _identifier(key)


def _outcome(body):
    if not isinstance(body, dict) or body.keys() not in ({"outcome_run_id"}, {"absence_reason_code"}):
        raise _invalid()
    if "outcome_run_id" in body:
        return _identifier(body["outcome_run_id"]), None
    code = body["absence_reason_code"]
    if not isinstance(code, str) or code not in ABSENCE_CODES:
        raise _invalid()
    return None, code


def read_canonical_run(sql, session_proof, request):
    """Lock and verify a run from its committed source (M06, R13)."""
    return canonical_run_evidence(request, read_postgres_aggregate_inputs(sql, session_proof, [request]))


def _record_denial(sql, event):
    """The application login may only append access decisions."""
    return append_postgres_event(sql, replace(event, event_type="access.decision"))


class FollowUpPostgres:
    """Follow-up commands on the application's own tenant-bound transaction.

    open_application(session_proof) yields it and commits on a clean exit, so a
    refusal stays audited. authorize is the canonical M02 R19 policy; the database
    checks session, CSRF, role and exact group again. Rows are locked as in C-06
    and C-11: the recommendation, then the run. No command touches the M11 release
    history, which M11 locks before a run. credentials holds the session_proof and,
    for a write, the csrf_proof.
    """

    def __init__(self, open_application, *, authorize, read_run=read_canonical_run):
        if not all(callable(port) for port in (open_application, authorize, read_run)):
            raise ValueError("Follow-up requires transaction, authority and evidence bindings")
        self._open_application = open_application
        self._authorize = authorize
        self._read_run = read_run

    def _run(self, credentials, verb, command):
        def checked(sql, attempt):
            self._require_actor(sql, credentials, verb)
            return command(sql, attempt)

        return run_audited_command(
            lambda held: self._open_application(held["session_proof"]), credentials, checked,
            refused=ReviewError, resource_type="R19", action=verb, unavailable="unavailable",
            record_event=_record_denial,
        )

    @staticmethod
    def _require_actor(sql, credentials, verb):
        proof, csrf = credentials["session_proof"], credentials.get("csrf_proof")
        actor = postgres_current_session(sql, proof) if isinstance(proof, str) else None
        if actor is None:
            raise ReviewError(401, "unauthenticated")
        if verb == "R":
            if actor.role.value not in _READERS:
                raise ReviewError(404, "not_found")
            return
        if not isinstance(csrf, str) or sql.execute(
                "SELECT app.int001_csrf_valid(%s, %s)", (proof, csrf)).fetchone() != (True,):
            raise ReviewError(403, "csrf_rejected")
        if actor.role.value != "MEOfficer":
            raise ReviewError(403, "forbidden")

    def authorize_write(self, credentials, verb):
        """Refuse a wrong session, CSRF proof or role before the request body is read."""
        self._run(credentials, verb, lambda *_: None)

    def refuse(self, credentials, verb, status, code):
        """Raise a transport refusal, with one durable denial for an authenticated caller."""
        def command(sql, _attempt):
            proof = credentials["session_proof"]
            if not isinstance(proof, str) or postgres_current_session(sql, proof) is None:
                raise ReviewError(401, "unauthenticated")
            raise ReviewError(status, code)

        run_audited_command(
            lambda held: self._open_application(held["session_proof"]), credentials, command,
            refused=ReviewError, resource_type="R19", action=verb, unavailable="unavailable",
            record_event=_record_denial,
        )

    def declare(self, credentials, action_id, body, *, idempotency_key):
        """Return the follow-up, its entity tag and whether this is a replay."""
        return self._run(credentials, "C", lambda sql, attempt: self._declare(
            sql, attempt, credentials, _resource(action_id), body, idempotency_key))

    def record(self, credentials, follow_up_id, body, *, if_match):
        return self._run(credentials, "U", lambda sql, attempt: self._record(
            sql, attempt, credentials, _resource(follow_up_id), body, if_match))

    def read(self, credentials, follow_up_id):
        """Return the follow-up, or the same not_found for every other case."""
        def command(sql, attempt):
            opened = self._opened(sql, credentials, "R", _resource(follow_up_id))
            attempt.resource_id = opened["follow_up"]["id"]
            return self._answer(opened["follow_up"])

        return self._run(credentials, "R", command)

    def _opened(self, sql, credentials, verb, identifier, run_id=None, key=None):
        opened, = sql.execute("SELECT app.m09_open_follow_up(%s, %s, %s, %s, %s, %s)", (
            credentials["session_proof"], credentials.get("csrf_proof"), verb, identifier, run_id, key)).fetchone()
        if opened is None or self._authorize(sql, credentials, _OPERATIONS[verb], {
                name: opened["action"][name] for name in ("tenant_id", "program_id", "cohort_id", "group_id")
        }, identifier) is not True:
            raise ReviewError(404, "not_found")
        return opened

    @staticmethod
    def _answer(state):
        response = projection(
            identifier=state["id"], action_id=state["action_id"],
            declared_at=datetime.fromisoformat(state["declared_at"]), start=date.fromisoformat(state["start"]),
            end=date.fromisoformat(state["end"]), baseline_run_id=state["baseline_run_id"],
            recorded=state["recorded"])
        return response, etag(response)

    def _evidence(self, sql, credentials, run):
        """Return the verified definitions, result and measurement span of a run of the action's group."""
        if run is None:
            raise ReviewError(404, "not_found")
        if run["current"] is not True:
            raise ReviewError(409, "state_conflict")
        try:
            definitions, result, measured = self._read_run(sql, credentials["session_proof"], run["request"])
            return {kind: definitions[kind] for kind in COMPARED if kind in definitions}, result, measured
        except (AttributeError, KeyError, PermissionError, TypeError, ValueError):
            raise ReviewError(409, "state_conflict") from None

    def _declare(self, sql, attempt, credentials, action_id, body, key):
        # A request is judged only after its caller is known to have the action in scope.
        problem = request = None
        try:
            request, key = _declaration(body, key)
        except ReviewError as error:
            problem, key = error, None
        opened = self._opened(sql, credentials, "C", action_id,
                              request["baseline_run_id"] if request else None, key)
        attempt.reference = action_id
        if problem is not None:
            raise problem
        digest = sha256(json.dumps([action_id, request], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        receipt = opened["receipt"]
        if receipt is not None:
            if receipt["digest"] != digest:
                raise ReviewError(409, "idempotency_key_reused")
            return (*self._answer(receipt["follow_up"]), True)
        if opened["open_cycle"] is not True:
            raise ReviewError(409, "state_conflict")
        action = opened["action"]
        definitions, _, _ = self._evidence(sql, credentials, opened["run"])
        metric, window = request["indicator"]["metric_code"], request["window"]
        own = metric == action["metric_code"]
        stated = {_VERSIONS[name]: value for name, value in request["indicator"].items() if name in _VERSIONS}
        # A version that the action left out is the one that its own run pinned.
        if any(definitions.get(kind, {}).get("id") != value for kind, value in stated.items()) or (
                own and definitions != action["definitions"]):
            raise _invalid("indicator_version_mismatch")
        today = datetime.fromisoformat(opened["now"]).astimezone(UTC).date().isoformat()
        # The action already declared the window of its own indicator.
        moved = own and window != {"start": action["start"], "end": action["end"]}
        if window["start"] <= today or moved:
            raise _invalid()
        # A baseline without a value for the metric is accepted like any other: a refusal
        # would tell what M11 has not released. Its outcome can only be inconclusive.
        state, = sql.execute("SELECT app.m09_declare_follow_up(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", (
            credentials["session_proof"], credentials["csrf_proof"], action_id, key, digest,
            request["baseline_run_id"], Jsonb(definitions), metric, Jsonb(stated), window["start"], window["end"])).fetchone()
        if state is None:
            raise ReviewError(409, "state_conflict")
        return (*self._answer(state), False)

    def _record(self, sql, attempt, credentials, identifier, body, if_match):
        problem = run_id = code = None
        try:
            run_id, code = _outcome(body)
        except ReviewError as error:
            problem = error
        opened = self._opened(sql, credentials, "U", identifier, run_id)
        attempt.resource_id = identifier
        declared = opened["follow_up"]
        if not if_match:
            raise ReviewError(428, "precondition_required")
        if problem is not None:
            raise problem
        if declared["recorded"] or if_match != self._answer(declared)[1]:
            raise ReviewError(412, "precondition_failed")
        catalogue = definitions = measured = None
        if code is not None:
            label, catalogue = "no_data", list(ABSENCE_CATALOGUE)
        else:
            definitions, result, measured = self._evidence(sql, credentials, opened["run"])
            # The comparison uses the run that stands for the baseline today (W04-05 section 14.5).
            if declared["standing_baseline"] is None:
                raise ReviewError(409, "state_conflict")
            # The baseline cannot be its own follow-up, recomputed or not.
            label = "inconclusive" if run_id in (declared["baseline_run_id"], declared[
                "standing_baseline"]) or not declared["comparable"] else measured_label(
                baseline=declared["definitions"], outcome=definitions, value=result.get(declared["metric_code"]),
                measured=measured, start=date.fromisoformat(declared["start"]),
                end=date.fromisoformat(declared["end"]))
        state, = sql.execute("SELECT app.m09_record_follow_up(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", (
            credentials["session_proof"], credentials["csrf_proof"], identifier, run_id, code, label, catalogue,
            None if definitions is None else Jsonb(definitions), *(measured or (None, None)))).fetchone()
        response, tag = self._answer(state)
        if code is not None:
            # The recorder supplied this absence. It is not a measured value.
            response |= {"outcome_run_id": None, "label": label, "label_reason_code": code}
        return response, tag
