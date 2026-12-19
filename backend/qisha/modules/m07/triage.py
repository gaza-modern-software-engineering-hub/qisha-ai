"""S2-BL-015 manual triage of sanitized feedback (M07, NLP OFF).

Only redacted text is readable, only by the assigned M&E role (R14);
Trainer sees suppressed theme aggregates only (R15). Labels are
append-only, single-theme, server-stamped ``label_source='manual'``
with classifier and time; theme codes come from an approved taxonomy
version, or the fixed ``unclear`` / ``no_applicable_theme`` outcomes.
Any model/confidence/suggestion input is refused and audited as an
NLP activation attempt. Aggregates suppress every cell below the
floor of five and keep no_response separate from not_applicable.
Audit events fire before mutation, so an audit failure rolls the
label back. Internal values are never exposed beyond these rules.
"""
import threading
import uuid
from dataclasses import dataclass, field

FLOOR = 5
FIXED_OUTCOMES = frozenset({"unclear", "no_applicable_theme"})
NLP_KEYS = frozenset({"label_source", "confidence", "model",
                      "suggestion"})
LABEL_KEYS = frozenset({"theme_code", "taxonomy_version"})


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
    theme_code: str
    taxonomy_version: str
    classifier_id: str
    labelled_at: str
    label_source: str = "manual"


class InMemoryTriageStore:
    """Reference store; the PostgreSQL schema mirrors these rules."""

    def __init__(self):
        self.taxonomies = {}
        self.responses = {}
        self.labels = []
        self.idempotency = {}
        self.lock = threading.RLock()

    def add_taxonomy(self, taxonomy):
        self.taxonomies[(taxonomy.tenant_id, taxonomy.version_id)] = taxonomy

    def add_response(self, response):
        self.responses[response.id] = response

    def labels_for(self, response_id):
        return tuple(label for label in self.labels
                     if label.response_id == response_id)

    def current_label(self, response_id):
        labels = self.labels_for(response_id)
        return labels[-1] if labels else None


def _cell(n):
    return {"n": n, "state": "available"} if n >= FLOOR \
        else {"state": "withheld"}


class TriageService:
    def __init__(self, store, *, permit, record_event, clock,
                 history_proof=None):
        self._store = store
        self._permit = permit
        self._record = record_event
        self._clock = clock
        # C-SUP-09: person-derived aggregate fields release only
        # under an affirmative M11 history-aware proof. Without a
        # proof callable returning True, every cell is held as a
        # fixed withheld slot.
        self._history_proof = history_proof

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

    def _require(self, principal, resource, action, scope):
        if not principal or not self._permit(
                principal, resource, action, scope):
            raise TriageError(403, "forbidden")

    def _visible(self, principal, response_id):
        response = self._store.responses.get(response_id)
        if response is None or response.tenant_id != \
                principal.get("tenant_id"):
            raise TriageError(404, "not_found")
        return response

    def list_responses(self, principal, *, cohort_id,
                       triage_state=None):
        principal = self._principal(principal)
        scope = {"tenant_id": principal.get("tenant_id"),
                 "cohort_id": cohort_id}
        self._require(principal, "R14", "R", scope)
        if triage_state not in (None, "labelled", "unlabelled"):
            raise TriageError(422, "invalid_request")
        items = []
        for response in self._store.responses.values():
            if response.tenant_id != principal["tenant_id"] \
                    or response.cohort_id != cohort_id \
                    or response.redaction_status != "redacted" \
                    or response.response_state != "responded":
                continue
            labelled = self._store.current_label(response.id) is not None
            if triage_state == "labelled" and not labelled:
                continue
            if triage_state == "unlabelled" and labelled:
                continue
            items.append(self._project(response))
        self._record({"action": "feedback.text_viewed",
                      "actor_id": principal["user_id"],
                      "cohort_id": cohort_id, "count": len(items)})
        return items

    def _project(self, response):
        label = self._store.current_label(response.id)
        return {"id": response.id, "cohort_id": response.cohort_id,
                "redacted_text": response.redacted_text,
                "redaction_status": response.redaction_status,
                "version": response.version,
                "triage_state": "labelled" if label else "unlabelled",
                "current_label": (
                    {"theme_code": label.theme_code,
                     "taxonomy_version": label.taxonomy_version}
                    if label else None)}

    def get_response(self, principal, response_id):
        principal = self._principal(principal)
        response = self._visible(principal, response_id)
        self._require(principal, "R14", "R", self._scope(response))
        if response.redaction_status != "redacted" \
                or response.response_state != "responded":
            raise TriageError(404, "not_found")
        self._record({"action": "feedback.text_viewed",
                      "actor_id": principal["user_id"],
                      "response_id": response.id})
        return self._project(response)

    def label(self, principal, response_id, body, *,
              idempotency_key, if_match):
        principal = self._principal(principal)
        response = self._visible(principal, response_id)
        if not isinstance(body, dict):
            raise TriageError(422, "invalid_request")
        # NLP attempts are refused and recorded for any actor,
        # including roles without triage permission (AC-247).
        if NLP_KEYS & body.keys():
            self._record({"action": "nlp.activation_refused",
                          "actor_id": principal["user_id"],
                          "response_id": response.id,
                          "fields": sorted(NLP_KEYS & body.keys())})
            raise TriageError(422, "field_not_permitted")
        self._require(principal, "R15", "C", self._scope(response))
        if set(body) != LABEL_KEYS or not all(
                isinstance(body[key], str) for key in LABEL_KEYS):
            raise TriageError(422, "invalid_request")
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise TriageError(428, "idempotency_key_required")
        if not isinstance(if_match, str) or not if_match:
            raise TriageError(428, "if_match_required")
        with self._store.lock:
            replay = self._store.idempotency.get(
                (principal["tenant_id"], principal["user_id"],
                 idempotency_key))
            if replay is not None:
                if replay[0] != (response_id, body["theme_code"],
                                 body["taxonomy_version"]):
                    raise TriageError(409, "idempotency_conflict")
                return self._label_project(replay[1])
            if response.redaction_status != "redacted" \
                    or response.response_state != "responded":
                raise TriageError(404, "not_found")
            if if_match.strip('"') != str(response.version):
                raise TriageError(412, "version_conflict")
            taxonomy = self._store.taxonomies.get(
                (principal["tenant_id"], body["taxonomy_version"]))
            if taxonomy is None or not taxonomy.approved:
                raise TriageError(422, "taxonomy_not_approved")
            theme = body["theme_code"]
            if theme not in taxonomy.themes \
                    and theme not in FIXED_OUTCOMES:
                raise TriageError(422, "theme_not_in_taxonomy")
            label = TriageLabel(
                id=uuid.uuid4().hex, response_id=response.id,
                theme_code=theme,
                taxonomy_version=taxonomy.version_id,
                classifier_id=principal["user_id"],
                labelled_at=self._clock().isoformat())
            # P10: label, idempotency record and the M12 success
            # event commit atomically. Audit failure rolls the whole
            # operation back and surfaces 503; a mutation failure
            # before the event leaves no success event behind.
            self._store.labels.append(label)
            response.version += 1
            self._store.idempotency[
                (principal["tenant_id"], principal["user_id"],
                 idempotency_key)] = (
                    (response_id, theme, taxonomy.version_id), label)
            try:
                self._record({"action": "triage.labelled",
                              "label_id": label.id,
                              "actor_id": principal["user_id"],
                              "response_id": response.id,
                              "theme_code": theme,
                              "taxonomy_version": taxonomy.version_id})
            except Exception:
                self._store.labels.remove(label)
                response.version -= 1
                del self._store.idempotency[
                    (principal["tenant_id"], principal["user_id"],
                     idempotency_key)]
                raise TriageError(503, "audit_unavailable") from None
            return self._label_project(label)

    @staticmethod
    def _label_project(label):
        return {"id": label.id, "response_id": label.response_id,
                "theme_code": label.theme_code,
                "taxonomy_version": label.taxonomy_version,
                "label_source": label.label_source,
                "classifier_id": label.classifier_id,
                "labelled_at": label.labelled_at}

    def aggregates(self, principal, *, cohort_id, taxonomy_version):
        principal = self._principal(principal)
        scope = {"tenant_id": principal.get("tenant_id"),
                 "cohort_id": cohort_id}
        self._require(principal, "R15", "R", scope)
        taxonomy = self._store.taxonomies.get(
            (principal["tenant_id"], taxonomy_version))
        if taxonomy is None or not taxonomy.approved:
            raise TriageError(422, "taxonomy_not_approved")
        counts = {theme: 0 for theme in taxonomy.themes}
        counts.update({outcome: 0 for outcome in FIXED_OUTCOMES})
        states = {"responded": 0, "no_response": 0,
                  "not_applicable": 0}
        for response in self._store.responses.values():
            if response.tenant_id != principal["tenant_id"] \
                    or response.cohort_id != cohort_id:
                continue
            states[response.response_state] = \
                states.get(response.response_state, 0) + 1
            label = self._store.current_label(response.id)
            if label and label.taxonomy_version == taxonomy_version:
                counts[label.theme_code] = \
                    counts.get(label.theme_code, 0) + 1
        proved = False
        if self._history_proof is not None:
            try:
                proved = self._history_proof(
                    principal, cohort_id, taxonomy_version) is True
            except Exception:
                proved = False
        if not proved:
            held = {"state": "withheld"}
            return {"cohort_id": cohort_id,
                    "taxonomy_version": taxonomy_version,
                    "respondents": dict(held),
                    "no_response": dict(held),
                    "not_applicable": dict(held),
                    "themes": {theme: dict(held)
                               for theme in sorted(counts)}}
        themes = {theme: _cell(n)
                  for theme, n in sorted(counts.items())}
        released_sum = sum(n for n in counts.values() if n >= FLOOR)
        complement = states["responded"] - released_sum
        respondents = _cell(states["responded"])
        if any(cell["state"] == "withheld" for cell in themes.values()) \
                or 0 < complement < FLOOR:
            respondents = {"state": "withheld"}
        return {"cohort_id": cohort_id,
                "taxonomy_version": taxonomy_version,
                "respondents": respondents,
                "no_response": _cell(states["no_response"]),
                "not_applicable": _cell(states["not_applicable"]),
                "themes": themes}
