"""S2-BL-015 manual triage of sanitized feedback (M07, NLP OFF).

This in-memory reference service is not mounted in production. Only
redacted text is readable, by the assigned M&E role (R14). Labels are
append-only, single-theme, server-stamped ``label_source='manual'``
with classifier and time; theme codes come from an approved taxonomy
version, or the fixed ``unclear`` / ``no_applicable_theme`` outcomes.
Any model/confidence/suggestion input is refused and audited as an
NLP activation attempt. Aggregates remain withheld until a canonical
M11 binder can prove the scope, cell populations, and release history.
"""
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import timedelta, timezone

FIXED_OUTCOMES = frozenset({"unclear", "no_applicable_theme"})
NLP_KEYS = frozenset({"label_source", "confidence", "model",
                      "suggestion"})
_VERSION_TAG = re.compile(r'"[1-9][0-9]*"')
_ME_ROLE = "MEOfficer"


class TriageError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class TaxonomyVersion:
    tenant_id: str
    version_id: str
    themes: frozenset
    approved: bool = False


@dataclass
class FeedbackResponse:
    id: str
    tenant_id: str
    program_id: str
    cohort_id: str
    redacted_text: str | None
    redaction_status: str
    response_state: str  # responded | no_response | not_applicable
    version: int = 1


@dataclass(frozen=True)
class TriageLabel:
    id: str
    response_id: str
    tenant_id: str
    theme_code: str
    taxonomy_version: str
    classifier_id: str
    labelled_at: str
    labelled_by_role: str
    label_source: str = "manual"


class InMemoryTriageStore:
    """Reference store; the PostgreSQL schema mirrors these rules."""

    def __init__(self):
        self.taxonomies = {}
        self.cohorts = {}
        self.responses = {}
        self.labels = []
        self.idempotency = {}
        self.lock = threading.RLock()

    def add_taxonomy(self, taxonomy):
        with self.lock:
            self.taxonomies[(taxonomy.tenant_id, taxonomy.version_id)] = taxonomy

    def add_response(self, response):
        with self.lock:
            if self.cohorts.get((response.tenant_id, response.cohort_id)) != response.program_id:
                raise ValueError("Response scope must match a registered cohort")
            self.responses[(response.tenant_id, response.id)] = response

    def add_cohort(self, tenant_id, program_id, cohort_id):
        with self.lock:
            if self.cohorts.setdefault((tenant_id, cohort_id), program_id) != program_id:
                raise ValueError("Cohort scope is already registered")

    def labels_for(self, response_id, tenant_id):
        return tuple(label for label in self.labels
                     if label.response_id == response_id and label.tenant_id == tenant_id)

    def current_label(self, response):
        labels = self.labels_for(response.id, response.tenant_id)
        return labels[-1] if labels else None


class TriageService:
    def __init__(self, store, *, permit, record_event, clock, replay_ttl=timedelta(minutes=5)):
        if not isinstance(replay_ttl, timedelta) or replay_ttl <= timedelta(0):
            raise ValueError("A positive triage replay lifetime is required")
        self._store = store
        self._permit = permit
        self._record = record_event
        self._clock = clock
        self._replay_ttl = replay_ttl

    @staticmethod
    def _principal(principal):
        if not isinstance(principal, dict) or not all(
                isinstance(principal.get(key), str)
                and principal[key]
                for key in ("tenant_id", "user_id", "role")):
            raise TriageError(403, "forbidden")
        return principal

    def _scope(self, response):
        return {"tenant_id": response.tenant_id,
                "program_id": response.program_id,
                "cohort_id": response.cohort_id}

    def _cohort_scope(self, principal, cohort_id):
        program_id = self._store.cohorts.get((principal["tenant_id"], cohort_id))
        if program_id is None:
            raise TriageError(404, "not_found")
        return {"tenant_id": principal["tenant_id"],
                "program_id": program_id, "cohort_id": cohort_id}

    def _require(self, principal, resource, action, scope):
        if self._permit(principal, resource, action, scope) is not True:
            raise TriageError(404, "not_found")

    def _record_event(self, principal, action, **evidence):
        try:
            self._record({"action": action, "tenant_id": principal["tenant_id"],
                          "actor_id": principal["user_id"], **evidence})
        except Exception:
            raise TriageError(503, "unavailable") from None

    def _visible(self, principal, response_id):
        response = self._store.responses.get((principal["tenant_id"], response_id))
        if (response is None or response.redaction_status != "redacted"
                or response.response_state != "responded"
                or not isinstance(response.redacted_text, str)):
            raise TriageError(404, "not_found")
        return response

    def list_responses(self, principal, *, cohort_id, triage_state=None,
                       after=None, limit=50):
        principal = self._principal(principal)
        if principal["role"] != _ME_ROLE:
            raise TriageError(403, "forbidden")
        if triage_state not in (None, "labelled", "unlabelled"):
            raise TriageError(422, "validation_failed")
        with self._store.lock:
            scope = self._cohort_scope(principal, cohort_id)
            self._require(principal, "R14", "R", {**scope, "redaction_status": "redacted"})
            rows = sorted(self._store.responses.values(), key=lambda response: response.id)
            items = []
            has_more = False
            for response in rows:
                if (self._scope(response) != scope
                        or response.redaction_status != "redacted"
                        or response.response_state != "responded"
                        or not isinstance(response.redacted_text, str)
                        or (after is not None and response.id <= after)):
                    continue
                label = self._store.current_label(response)
                state = "labelled" if label else "unlabelled"
                if triage_state is not None and triage_state != state:
                    continue
                if len(items) == limit:
                    has_more = True
                    break
                items.append(self._project(response, label))
            self._record_event(principal, "feedback.text_viewed", cohort_id=cohort_id,
                               count=len(items))
            return items, has_more

    def _project(self, response, label):
        projection = {"id": response.id, "cohort_id": response.cohort_id,
                      "redacted_text": response.redacted_text,
                      "redaction_status": response.redaction_status,
                      "response_state": "respondent", "version": response.version}
        if label is not None:
            projection["current_label"] = self._label_project(label)
        return projection

    def get_response(self, principal, response_id):
        principal = self._principal(principal)
        if principal["role"] != _ME_ROLE:
            raise TriageError(403, "forbidden")
        with self._store.lock:
            response = self._visible(principal, response_id)
            self._require(principal, "R14", "R",
                          {**self._scope(response), "redaction_status": response.redaction_status})
            self._record_event(principal, "feedback.text_viewed", response_id=response.id)
            return self._project(response, self._store.current_label(response))

    def label(self, principal, response_id, body, *,
              idempotency_key, if_match):
        principal = self._principal(principal)
        if not isinstance(body, dict):
            raise TriageError(422, "validation_failed")
        nlp_fields = NLP_KEYS & body.keys()
        if nlp_fields:
            # Refuse uniformly, without looking up the untrusted target.
            self._record_event(principal, "nlp.activation_refused", fields=sorted(nlp_fields))
            raise TriageError(422, "field_not_permitted")
        if principal["role"] != _ME_ROLE:
            raise TriageError(403, "forbidden")
        kind = body.get("label_kind")
        version = body.get("taxonomy_version_id")
        theme = body.get("theme_code")
        required = {"label_kind", "taxonomy_version_id"}
        if (not isinstance(version, str) or not version
                or not isinstance(kind, str)
                or kind not in FIXED_OUTCOMES | {"theme"}
                or set(body) != (required | {"theme_code"} if kind == "theme" else required)
                or (kind == "theme" and (not isinstance(theme, str) or not theme))):
            raise TriageError(422, "validation_failed")
        if not idempotency_key:
            raise TriageError(428, "precondition_required")
        if not if_match:
            raise TriageError(428, "precondition_required")
        try:
            idempotency_key = str(uuid.UUID(idempotency_key))
        except (ValueError, AttributeError, TypeError):
            raise TriageError(422, "validation_failed") from None
        if not isinstance(if_match, str) or not _VERSION_TAG.fullmatch(if_match):
            raise TriageError(412, "precondition_failed")

        with self._store.lock:
            response = self._visible(principal, response_id)
            self._require(principal, "R15", "C", self._scope(response))
            now = self._clock()
            replay_key = (principal["tenant_id"], principal["user_id"], idempotency_key)
            fingerprint = (response_id, kind, theme, version, if_match)
            replay = self._store.idempotency.get(replay_key)
            if replay is not None:
                if replay[0] != fingerprint or now >= replay[2]:
                    raise TriageError(409, "idempotency_key_reused")
                return self._label_project(replay[1]), replay[3], True
            if if_match != f'"{response.version}"':
                raise TriageError(412, "precondition_failed")
            taxonomy = self._store.taxonomies.get((principal["tenant_id"], version))
            if taxonomy is None or not taxonomy.approved:
                raise TriageError(422, "taxonomy_not_approved")
            if kind == "theme" and (theme not in taxonomy.themes or theme in FIXED_OUTCOMES):
                raise TriageError(422, "theme_not_in_taxonomy")
            label = TriageLabel(
                id=str(uuid.uuid4()), response_id=response.id, tenant_id=response.tenant_id,
                theme_code=theme if kind == "theme" else kind, taxonomy_version=version,
                classifier_id=principal["user_id"], labelled_by_role=principal["role"],
                labelled_at=now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))
            self._store.labels.append(label)
            response.version += 1
            self._store.idempotency[replay_key] = (
                fingerprint, label, now + self._replay_ttl, response.version)
            try:
                self._record_event(principal, "triage.labelled", label_id=label.id,
                                   response_id=response.id, theme_code=label.theme_code,
                                   taxonomy_version=version)
            except TriageError:
                self._store.labels.pop()
                response.version -= 1
                del self._store.idempotency[replay_key]
                raise
            return self._label_project(label), response.version, False

    @staticmethod
    def _label_project(label):
        fixed = label.theme_code in FIXED_OUTCOMES
        return {"id": label.id, "label_kind": label.theme_code if fixed else "theme",
                "theme_code": None if fixed else label.theme_code,
                "label_source": label.label_source,
                "labelled_by_role": label.labelled_by_role, "labelled_at": label.labelled_at}

    def aggregates(self, principal, *, cohort_id, taxonomy_version):
        principal = self._principal(principal)
        if principal["role"] == _ME_ROLE:
            raise TriageError(403, "forbidden")
        with self._store.lock:
            scope = self._cohort_scope(principal, cohort_id)
            self._require(principal, "R15", "R", scope)
        # The entire contract projection is a fixed slot. Even taxonomy-specific
        # slot existence must not be inferred from an unproved release.
        return {"state": "withheld"}
