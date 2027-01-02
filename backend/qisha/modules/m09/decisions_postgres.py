"""C-01 to C-07 and C-10 to C-13 on the application login (migration 057)."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from hashlib import sha256
import json
from unicodedata import category
from uuid import UUID

from psycopg.types.json import Jsonb

from qisha.modules.m02.ports import postgres_current_session, run_audited_command
from qisha.modules.m06.ports import exact_metric

from .actions_postgres import _VERSIONS, _normalize
from .followup_postgres import _record_denial, _resource
from .review import ReviewError

STATES = frozenset({"open", "in_progress", "done", "archived"})
DRAFT_STATES = frozenset({"draft", "abstained", "pending_review", "pending_reviewer", "accepted", "modified",
                          "rejected", "needs_re_review", "superseded"})


def _invalid():
    return ReviewError(422, "validation_failed")


def _uuid(value):
    try:
        return str(UUID(value))
    except (AttributeError, TypeError, ValueError):
        raise _invalid() from None


def _reason(body):
    """The code, which the database judges, and the note without surrounding space."""
    reason = body.get("reason")
    if (not isinstance(reason, dict) or "code" not in reason or reason.keys() - {"code", "note"}
            or not all(isinstance(value, str) and "\x00" not in value for value in reason.values())):
        raise _invalid()
    note = reason.get("note")
    if note is not None and (not note.strip() or len(note) > 1000 or any(category(c).startswith("C") for c in note)):
        raise _invalid()
    return reason["code"], note and note.strip()


def _text(value):
    if not isinstance(value, dict) or value.keys() != {"ar", "en"} or not all(
            isinstance(item, str) and item.strip() and len(item) <= 2000 and "\x00" not in item
            for item in value.values()):
        raise _invalid()
    return value["en"], value["ar"]


def _closed(body, required, optional=frozenset()):
    if not isinstance(body, dict) or not required <= body.keys() or body.keys() - required - optional:
        raise _invalid()


class DecisionLoopApplication:
    """The decision loop on the application's own tenant-bound transaction.

    open_application(session_proof) yields it and commits on a clean exit, so a refusal
    stays audited. authorize is the canonical M02 policy. The database checks session, CSRF,
    role, step-up and exact scope again, and it alone decides and stores every fact.
    generate and link_feedback are M08's commands in the same transaction.
    """

    def __init__(self, open_application, *, authorize, generate, link_feedback):
        if not all(callable(port) for port in (open_application, authorize, generate, link_feedback)):
            raise ValueError("The decision loop requires transaction, authority and generation bindings")
        self._open_application = open_application
        self._authorize = authorize
        self._generate = generate
        self._link_feedback = link_feedback

    def _run(self, credentials, resource, action, command):
        return run_audited_command(
            lambda held: self._open_application(held["session_proof"]), credentials, command, refused=ReviewError,
            resource_type=resource, action=action, unavailable="unavailable", record_event=_record_denial)

    def refuse(self, credentials, resource, action, status, code):
        """Raise a transport refusal, with one durable denial for an authenticated caller."""
        def command(sql, _attempt):
            if postgres_current_session(sql, credentials["session_proof"]) is None:
                raise ReviewError(401, "unauthenticated")
            raise ReviewError(status, code)

        self._run(credentials, resource, action, command)

    @staticmethod
    def _accept(answer):
        refused = answer.get("refused")
        if refused is not None:
            raise ReviewError(refused["status"], refused["code"], reason=refused["reason"],
                              errors=refused.get("errors", ()))
        return answer

    def write(self, credentials, operation, resource, action, identifier, body, headers):
        """Return the answer of one command: its body, entity tag and replay marker."""
        def command(sql, attempt):
            # C-01 names its run in the body. It is judged once the caller's role is known.
            target = body.get("run_id") if operation == "API-C-01" and isinstance(body, dict) else identifier
            target = _resource(target)
            opened = sql.execute("SELECT app.m09_open_loop(%s, %s, %s, %s)", (
                credentials["session_proof"], credentials["csrf_proof"], operation, target)).fetchone()[0]
            if operation == "API-C-01" and target is None and opened["refused"]["code"] == "not_found":
                raise _invalid()
            scope = self._accept(opened)
            attempt.resource_id, attempt.reference = scope["recommendation_id"], target
            if self._authorize(sql, credentials, operation, scope, target) is not True:
                raise ReviewError(404, "not_found")
            return self._accept(getattr(self, _COMMANDS[operation])(sql, credentials, scope, target, body, headers))

        return self._run(credentials, resource, action, command)

    @staticmethod
    def _call(sql, statement, credentials, *values):
        return sql.execute(statement, (credentials["session_proof"], credentials["csrf_proof"], *values)).fetchone()[0]

    def _generation(self, sql, credentials, scope, _target, body, headers):
        return self._recommendations(self._generate, sql, credentials, scope, body,
                                     idempotency_key=headers.get("idempotency-key"))

    def _feedback(self, sql, credentials, scope, target, body, headers):
        return self._recommendations(self._link_feedback, sql, credentials, scope, body,
                                     recommendation_id=target, if_match=headers.get("if-match"))

    @staticmethod
    def _recommendations(command, *arguments, **options):
        """Report an M08 refusal as this command's own, so that it is audited once."""
        try:
            return command(*arguments, **options)
        except Exception as error:
            if type(getattr(error, "status", None)) is int and isinstance(getattr(error, "code", None), str):
                raise ReviewError(error.status, error.code) from None
            raise

    def _assignment(self, sql, credentials, _scope, target, body, headers):
        _closed(body, {"reviewer_user_id"})
        return self._coordinate(sql, credentials, "API-C-05", target, headers, _uuid(body["reviewer_user_id"]))

    def _escalation(self, sql, credentials, _scope, target, body, headers):
        # PR40 authorizes no other kind. The reason of this kind is the recorded finding itself.
        _closed(body, {"kind", "reason"})
        if body["kind"] != "no_eligible_reviewer" or _reason(body) != ("no_eligible_reviewer", None):
            raise _invalid()
        return self._coordinate(sql, credentials, "API-C-07", target, headers, None)

    def _coordinate(self, sql, credentials, operation, target, headers, reviewer):
        return self._call(sql, "SELECT app.m09_coordinate(%s, %s, %s, %s, %s, %s, %s)", credentials, operation, target,
                          headers.get("idempotency-key"), headers.get("if-match"), reviewer)

    def _review(self, sql, credentials, _scope, target, body, headers):
        _closed(body, {"decision", "draft_sha256", "reason"}, {"modified_text"})
        if not isinstance(body["decision"], str) or not isinstance(body["draft_sha256"], str) or (
                "modified_text" in body) != (body["decision"] == "modify"):
            raise _invalid()
        text = _text(body["modified_text"]) if "modified_text" in body else (None, None)
        return self._call(sql, "SELECT app.m09_decide_review(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", credentials,
                          target, headers.get("if-match"), body["decision"], body["draft_sha256"], *_reason(body), *text)

    def _loop_event(self, sql, credentials, _scope, target, body, headers):
        _closed(body, {"event", "reason"})
        if body["event"] not in ("close", "reopen"):
            raise _invalid()
        return self._call(sql, "SELECT app.m09_record_loop_event(%s, %s, %s, %s, %s, %s, %s)", credentials,
                          target, headers.get("if-match"), body["event"], *_reason(body))

    def _action(self, sql, credentials, _scope, target, body, headers):
        try:
            request = _normalize(body)
        except ReviewError:
            raise _invalid() from None
        key, indicator, window = _uuid(headers.get("idempotency-key")), request["indicator"], request["follow_up_window"]
        digest = sha256(json.dumps([target, request], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        stated = {_VERSIONS[name]: value for name, value in indicator.items() if name in _VERSIONS}
        return self._call(
            sql, "SELECT app.m09_create_action(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", credentials, target,
            key, digest, request["owner_user_id"], request["due_date"], request["basis"], indicator["metric_code"],
            Jsonb(stated), window["start"], window["end"])

    def read_action(self, credentials, identifier):
        def command(sql, attempt):
            target = _resource(identifier)
            found = self._accept(sql.execute("SELECT app.m09_read_action(%s, %s)", (
                credentials["session_proof"], target)).fetchone()[0])
            attempt.resource_id = target
            if self._authorize(sql, credentials, "API-C-13", found, target) is not True:
                raise ReviewError(404, "not_found")
            return found["body"]

        return self._run(credentials, "R18", "R", command)

    def list_actions(self, credentials, *, state=None, overdue=None, own=False, cursor=None, limit=50):
        """Return one page in identifier order. The cursor is the last identifier."""
        def command(sql, _attempt):
            if state is not None and state not in STATES:
                raise _invalid()
            proof = credentials["session_proof"]
            after = _decode(cursor)
            scopes = self._accept(sql.execute("SELECT app.m09_action_scopes(%s)", (proof,)).fetchone()[0])["scopes"]
            actor = postgres_current_session(sql, proof)
            if actor is None:
                raise ReviewError(401, "unauthenticated")
            if actor.role.value == "OrgAdmin":
                if self._authorize(sql, credentials, "API-C-12", {"group_id": None}) is not True:
                    raise ReviewError(403, "forbidden")
            else:
                scopes = [scope for scope in scopes if self._authorize(sql, credentials, "API-C-12", scope) is True]
            rows = self._accept(sql.execute("SELECT app.m09_list_actions(%s, %s, %s, %s, %s, %s, %s)", (
                proof, Jsonb(scopes), state, overdue, own, after, limit + 1)).fetchone()[0])["data"]
            return _page(rows, limit)

        return self._run(credentials, "R18", "R", command)

    def read_recommendation(self, credentials, identifier):
        """Return an undecided draft, or one that needs a new review, and its entity tag."""
        def command(sql, attempt):
            target = _resource(identifier)
            found = self._accept(sql.execute("SELECT app.m09_read_recommendation(%s, %s)", (
                credentials["session_proof"], target)).fetchone()[0])
            attempt.resource_id = target
            if self._authorize(sql, credentials, "API-C-03", found, target) is not True:
                raise ReviewError(404, "not_found")
            evidence = found.get("evidence")
            if evidence is None:  # Its result changed, so only the state is shown.
                return found["body"], found["etag"]
            metrics = {name: exact_metric(name, value) for name, value in sorted(evidence["metrics"].items())}
            return {**found["body"], "evidence": {**evidence, "metrics": metrics}}, found["etag"]

        return self._run(credentials, "R16", "R", command)

    def list_recommendations(self, credentials, *, state=None, assigned=False, cohort=None, cursor=None, limit=50):
        """Return one page of undecided drafts, and of those whose result changed, in identifier order."""
        def command(sql, _attempt):
            if state is not None and state not in DRAFT_STATES:
                raise _invalid()
            proof = credentials["session_proof"]
            after, within = _decode(cursor), None if cohort is None else _uuid(cohort)
            scopes = self._accept(sql.execute("SELECT app.m09_recommendation_scopes(%s, %s)", (
                proof, within)).fetchone()[0])["scopes"]
            scopes = [scope for scope in scopes if self._authorize(sql, credentials, "API-C-02", scope) is True]
            found = self._accept(sql.execute("SELECT app.m09_list_recommendations(%s, %s, %s, %s, %s, %s)", (
                proof, Jsonb(scopes), state, assigned, after, limit + 1)).fetchone()[0])
            page = _page(found["data"], limit)
            if found.get("after") and not page["page"]["has_more"]:
                # The scan stopped at its bound, so the next page starts after the last draft examined.
                page["page"] = {"has_more": True, "next_cursor": _encode(found["after"])}
            return page

        return self._run(credentials, "R16", "R", command)


_COMMANDS = {"API-C-01": "_generation", "API-C-04": "_feedback", "API-C-05": "_assignment", "API-C-06": "_review",
             "API-C-07": "_escalation", "API-C-10": "_loop_event", "API-C-11": "_action"}


def _page(rows, limit):
    more = len(rows) > limit
    return {"data": rows[:limit], "meta": {}, "page": {
        "has_more": more, "next_cursor": _encode(rows[limit - 1]["id"]) if more else None}}


def _encode(identifier):
    return urlsafe_b64encode(UUID(identifier).bytes).decode().rstrip("=")


def _decode(cursor):
    if cursor is None:
        return None
    try:
        identifier = str(UUID(bytes=urlsafe_b64decode(cursor + "==")))
    except (TypeError, ValueError):
        raise ReviewError(400, "malformed_request") from None
    if _encode(identifier) != cursor:
        raise ReviewError(400, "malformed_request")
    return identifier


def generation_job(open_application, credentials, identifier, *, authorize, parameters, final):
    """Return the caller's own C-01 job.

    Any other job gives None when another application may still know it, and is otherwise
    the audited not_found.
    """
    def command(sql, attempt):
        target, proof = _resource(identifier), credentials["session_proof"]
        if postgres_current_session(sql, proof) is None:
            raise ReviewError(401, "unauthenticated")
        found, = sql.execute("SELECT app.m08_generation_job(%s, %s)", (proof, target)).fetchone()
        if found is None:
            if final:
                raise ReviewError(404, "not_found")
            return None
        attempt.reference = target
        if authorize(sql, credentials, "API-C-01", found, found["run_id"]) is not True:
            raise ReviewError(404, "not_found")
        if parameters:
            raise ReviewError(400, "unknown_parameter")
        return found["body"]

    return run_audited_command(
        lambda held: open_application(held["session_proof"]), credentials, command, refused=ReviewError,
        resource_type="R16", action="R", unavailable="unavailable", record_event=_record_denial)
