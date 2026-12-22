"""S3-BL-020 aggregate CSV export under an independent EXPORT grant.

The CSV is a rendering of exactly the already suppressed common
report projection (the same proved snapshot the screen shows,
spec section 19 fixture): context (run/cohort/skill/period/status),
versions, source refs, denominators, metrics (including exact
values), exclusions, labels, rows and proved decision traces
(draft/decision/state/action/follow-up id and label) are emitted
as in the JSON projection, and nothing beyond that projection is
emitted.  Withheld slots stay fixed with blank values; a withheld
exclusion code is blanked as well, and a withheld row identifier
never appears.  The renderer validates cell shape and the
disclosure floor and fails closed on any deviation: an available
percentage requires its numerator and denominator cells to be
available themselves, with exact/display values consistent with
those cells, and an available ``missing_or_insufficient`` count
(including the definitional zero) requires available E and V
cells with the count equal to E - V.  A percentage or difference
can therefore never reveal a withheld small cell.

The file is never stored.  Each call creates a new export_request
plus an ``export.executed`` audit event committed atomically by
the binder before any byte is released.  Grant, step-up, permit
and snapshot are revalidated immediately before the commit and
again after it, before release: if authority lapses during the
commit the committed metadata/audit record stands (it truthfully
records the attempt and the digest) but no CSV byte is released
and the caller is refused.  A residual race between the final
check and the return of the bytes cannot be eliminated at this
layer; binders must also revalidate inside the commit transaction
(the PostgreSQL commit function validates tenant session binding,
snapshot and grant fields/window in the same transaction).
"""

import copy
import csv
import hashlib
import io
import re
import secrets
import unicodedata
import uuid
from datetime import datetime, timezone
from fractions import Fraction

from .report import ReportError, SECRET_PATTERN, _EXCLUSIONS, _SAFE


_DENOMINATORS = ("E", "K", "V", "A")
_METRICS = ("pair_coverage_pct", "evidence_coverage_pct",
            "attainment_pct", "missing_or_insufficient")
# Catalogue ratios (M11 disclosure): metric -> (numerator, denominator).
_RATIOS = {"pair_coverage_pct": ("K", "E"),
           "evidence_coverage_pct": ("V", "E"),
           "attainment_pct": ("A", "V")}
_ARABIC_DISPLAY = str.maketrans("0123456789.", "٠١٢٣٤٥٦٧٨٩٫")
_FORMULA_HEADS = ("=", "+", "-", "@")
_FLOOR = 5
_TRACE_STATES = {"pending_review", "pending_reviewer", "accepted",
                 "modified", "rejected", "needs_re_review", "closed"}
_FOLLOW_UP_LABELS = {"descriptive", "inconclusive", "no_data"}
_VERSION_KEYS = ("roster", "definitions", "instrument", "target",
                 "skill")
_LABEL_KEYS = ("pair_coverage_pct", "evidence_coverage_pct",
               "attainment_pct", "missing_or_insufficient",
               "withheld", "unavailable")
_CONTEXT_KEYS = {"calculation_run_id", "cohort_id", "skill_code",
                 "period", "result_status", "temporal_state"}
_PROJECTION_KEYS = {"id", "state", "data_label", "report_type", "context",
                    "versions", "source_refs", "denominators",
                    "metrics", "exclusions", "labels", "rows",
                    "decision_traces"}
_EXPORT_ID = re.compile(r"export-[0-9a-f]{32}\Z")
_REPORT_ID = re.compile(r"report-[0-9a-f]{32}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_DISPLAY = re.compile(r"[0-9]+\.[0-9]{2}\Z")
_EXACT = re.compile(r"[0-9]+(/[0-9]+)?\Z")
_MAX_LOADED = 5000
_MAX_LISTED = 200
# AC-274/NFR-021: rendered output is scanned at the export
# boundary with the shared m11 secret pattern and fails closed.


def _leading_ignorable(char):
    """Whitespace/control/format characters spreadsheet parsers skip."""
    return char.isspace() or unicodedata.category(char) in (
        "Cc", "Cf", "Zl", "Zp", "Zs") or char in (
        "\ufeff", "\u200b", "\u200c", "\u200d", "\u2060", "\u00a0",
        "\u202f", "\u205f", "\u3000", "\u180e", "\u00ad")


def neutralize_cell(value):
    """Neutralize spreadsheet formula injection in a text cell.

    A cell whose first meaningful character -- after any leading
    whitespace (space, TAB, CR, LF, NBSP and other Unicode spaces),
    control characters, BOM, zero-width or other format characters
    that some parsers skip -- is one of ``= + - @``, or which starts
    with TAB/CR/LF, is prefixed with an apostrophe so it is imported
    as text.  The exact neutralization form was open in the contract
    (OQ-W03-05); the apostrophe prefix is the documented choice here.
    """
    text = "" if value is None else str(value)
    if not text:
        return text
    index = 0
    while index < len(text) and _leading_ignorable(text[index]):
        index += 1
    if text[0] in ("\t", "\r", "\n") or (
            index < len(text) and text[index] in _FORMULA_HEADS):
        return "'" + text
    return text


def _fail():
    raise ReportError(422, "validation_failed")


def _safe(value):
    return isinstance(value, str) and bool(_SAFE.fullmatch(value))


def _text(value):
    return isinstance(value, str) and bool(value) \
        and value == value.strip() and value.isprintable()


def _canonical_uuid(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return None


def _validate_count_cell(cell, *, allow_zero=False):
    """Return (state, value_text) for a count cell, failing closed.

    Available counts must meet the disclosure floor (n >= 5); the
    sole exception is the definitional zero of a complete
    ``missing_or_insufficient`` cell.  Withheld cells carry no
    value fields at all.
    """
    if not isinstance(cell, dict):
        _fail()
    state = cell.get("state")
    if state == "withheld":
        if set(cell) != {"state"}:
            _fail()
        return ("withheld", "")
    if state == "available":
        if set(cell) != {"n", "state"} or type(cell.get("n")) is not int \
                or not (cell["n"] >= _FLOOR
                        or (allow_zero and cell["n"] == 0)):
            _fail()
        return ("available", str(cell["n"]))
    _fail()


def _validate_metric_cell(field, cell):
    """(state, value, unit, display_text, exact) for a metric cell."""
    if not isinstance(cell, dict):
        _fail()
    state = cell.get("state")
    if field == "missing_or_insufficient":
        if state == "unavailable":
            if set(cell) != {"state", "unit"} \
                    or cell.get("unit") != "count":
                _fail()
            return ("unavailable", "", "count", "", "")
        state, value = _validate_count_cell(cell, allow_zero=True)
        return (state, value, "", "", "")
    if state == "withheld":
        if set(cell) != {"state"}:
            _fail()
        return ("withheld", "", "", "", "")
    if state == "unavailable":
        if set(cell) != {"state", "unit"} or cell.get("unit") != "%":
            _fail()
        return ("unavailable", "", "%", "", "")
    if state != "available" or set(cell) != {
            "exact", "unit", "display", "display_text", "state"} \
            or cell.get("unit") != "%" \
            or not isinstance(cell.get("display"), str) \
            or not _DISPLAY.fullmatch(cell["display"]) \
            or not isinstance(cell.get("exact"), str) \
            or not _EXACT.fullmatch(cell["exact"]) \
            or not _text(cell.get("display_text")):
        _fail()
    return ("available", cell["display"], "%",
            cell["display_text"], cell["exact"])


def _available_count(denominators, field):
    """The available n for a denominator cell, else None.

    Shape/floor were already validated by ``_validate_count_cell``,
    so an available cell here always carries an int n >= floor.
    """
    cell = denominators[field]
    return cell["n"] if cell.get("state") == "available" else None


def _validate_cells(denominators, metrics):
    if not isinstance(denominators, dict) \
            or set(denominators) != set(_DENOMINATORS) \
            or not isinstance(metrics, dict) \
            or set(metrics) != set(_METRICS):
        _fail()
    for field in _DENOMINATORS:
        _validate_count_cell(denominators[field])
    for field in _METRICS:
        _validate_metric_cell(field, metrics[field])
    # Metric-floor consistency: an available percentage is exact
    # arithmetic over its numerator/denominator cells, so both
    # cells must be available (never withheld) and the exact,
    # display and display_text values must be exactly the proved
    # ratio.  Otherwise the percentage would pin a withheld small
    # cell (e.g. pair coverage plus E reveals a withheld K).
    for field, (numerator_field, denominator_field) in _RATIOS.items():
        cell = metrics[field]
        if cell.get("state") != "available":
            continue
        numerator = _available_count(denominators, numerator_field)
        denominator = _available_count(
            denominators, denominator_field)
        if numerator is None or denominator is None \
                or numerator > denominator:
            _fail()
        exact = Fraction(100 * numerator, denominator)
        cents = int(exact * 100 + Fraction(1, 2))
        display = f"{cents // 100}.{cents % 100:02d}"
        if cell["exact"] != str(exact) \
                or cell["display"] != display \
                or cell["display_text"] not in (
                    display + "%",
                    display.translate(_ARABIC_DISPLAY) + "٪"):
            _fail()
    # missing_or_insufficient is the E - V difference: available
    # (including the definitional zero of a complete cell) only
    # when both E and V are available and the count is exactly
    # that difference, so it cannot reveal a withheld E or V.
    missing = metrics["missing_or_insufficient"]
    if missing.get("state") == "available":
        eligible = _available_count(denominators, "E")
        valid = _available_count(denominators, "V")
        if eligible is None or valid is None \
                or missing["n"] != eligible - valid:
            _fail()


def _validate_trace(trace):
    if not isinstance(trace, dict) \
            or not set(trace) <= {"draft_id", "state", "decision_id",
                                  "action_id", "follow_up_id",
                                  "follow_up_label"} \
            or _canonical_uuid(trace.get("draft_id")) is None \
            or trace.get("draft_id") \
            != _canonical_uuid(trace.get("draft_id")) \
            or trace.get("state") not in _TRACE_STATES:
        _fail()
    state = trace["state"]
    if state in {"pending_review", "pending_reviewer"}:
        if set(trace) != {"draft_id", "state"}:
            _fail()
        return
    if _canonical_uuid(trace.get("decision_id")) is None \
            or trace.get("decision_id") \
            != _canonical_uuid(trace.get("decision_id")):
        _fail()
    if state in {"rejected", "needs_re_review"}:
        if set(trace) != {"draft_id", "state", "decision_id"}:
            _fail()
        return
    if "action_id" in trace:
        if not _safe(trace["action_id"]):
            _fail()
        if ("follow_up_id" in trace) != ("follow_up_label" in trace) \
                or ("follow_up_id" in trace and (
                    not _safe(trace["follow_up_id"])
                    or trace["follow_up_label"]
                    not in _FOLLOW_UP_LABELS)):
            _fail()
    elif "follow_up_id" in trace or "follow_up_label" in trace:
        _fail()


def _validate_projection(projection):
    if not isinstance(projection, dict) \
            or not set(projection) <= _PROJECTION_KEYS \
            or projection.get("state") not in {
                "available", "unavailable", "withheld"}:
        _fail()
    if projection.get("data_label") not in (None, "SYNTHETIC L2"):
        _fail()
    if projection["state"] == "withheld":
        if not set(projection) <= {"id", "state"}:
            _fail()
        return
    if not {"id", "state", "report_type", "context", "versions",
            "source_refs", "denominators", "metrics", "exclusions",
            "labels", "rows"} <= set(projection) \
            or not _safe(projection["id"]) \
            or projection["report_type"] not in {
                "cohort", "decision_loop"}:
        _fail()
    context = projection["context"]
    if not isinstance(context, dict) \
            or set(context) != _CONTEXT_KEYS \
            or not _safe(context["calculation_run_id"]) \
            or not _safe(context["cohort_id"]) \
            or not (context["skill_code"] is None
                    or _safe(context["skill_code"])) \
            or not (context["period"] is None
                    or _safe(context["period"])) \
            or context["result_status"] not in {
                "OK", "NO_APPROVED_TARGET", "RAW_UNITS_ONLY"} \
            or context["temporal_state"] != "current":
        _fail()
    versions = projection["versions"]
    if not isinstance(versions, dict) \
            or not {"roster", "definitions", "instrument"} \
            <= set(versions) \
            or not set(versions) <= set(_VERSION_KEYS) \
            or not all(_safe(value) for value in versions.values()):
        _fail()
    source_refs = projection["source_refs"]
    if not isinstance(source_refs, (list, tuple)) \
            or not source_refs or len(source_refs) > 32 \
            or not all(_safe(value) for value in source_refs):
        _fail()
    labels = projection["labels"]
    if not isinstance(labels, dict) \
            or set(labels) != set(_LABEL_KEYS) \
            or not all(_text(value) for value in labels.values()):
        _fail()
    _validate_cells(projection["denominators"], projection["metrics"])
    exclusions = projection["exclusions"]
    if not isinstance(exclusions, dict) \
            or not set(exclusions) <= _EXCLUSIONS:
        _fail()
    for cell in exclusions.values():
        _validate_count_cell(cell)
    rows = projection["rows"]
    if not isinstance(rows, (list, tuple)):
        _fail()
    for raw in rows:
        if not isinstance(raw, dict):
            _fail()
        if raw.get("state") == "withheld":
            if set(raw) != {"state"}:
                _fail()
            continue
        if set(raw) != {"row_id", "denominators", "metrics"} \
                or not _safe(raw["row_id"]):
            _fail()
        _validate_cells(raw["denominators"], raw["metrics"])
    traces = projection.get("decision_traces")
    if traces is not None:
        if projection["report_type"] != "decision_loop" \
                or not isinstance(traces, (list, tuple)):
            _fail()
        for trace in traces:
            _validate_trace(trace)
    if projection["state"] == "unavailable":
        if rows or traces:
            _fail()
        if any(cell.get("state") != "withheld"
               for cell in projection["denominators"].values()) \
                or any(cell.get("state") != "unavailable"
                       for cell in projection["metrics"].values()) \
                or any(cell.get("state") != "withheld"
                       for cell in exclusions.values()):
            _fail()


def render_csv(projection):
    """Render the suppressed common projection as aggregate CSV bytes.

    Deterministic UTF-8 (Arabic preserved byte-for-byte, no BOM, no
    locale reformatting).  Every field of the proved JSON projection
    is rendered (context, versions, source refs, exact metric
    values, labels, rows, proved decision traces); nothing beyond
    the projection is emitted.  Withheld denominator/metric/row
    slots are fixed and blank, and a withheld exclusion code is
    blanked.  Any shape or floor deviation fails closed (422).
    """
    _validate_projection(projection)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")

    def row(*cells):
        writer.writerow([neutralize_cell(cell) for cell in cells])

    row("data_label", "SYNTHETIC L2")
    row("section", "group", "state", "field", "value", "unit",
        "display_text", "label")
    if projection["state"] == "withheld":
        row("report", "", "withheld", "", "", "", "", "")
        return _release(buffer)

    context = projection["context"]
    labels = projection["labels"]
    skill = context["skill_code"] or ""
    state = projection["state"]
    for field, value in (
            ("id", projection["id"]),
            ("report_type", projection["report_type"]),
            ("calculation_run_id", context["calculation_run_id"]),
            ("cohort_id", context["cohort_id"]),
            ("skill_code", skill),
            ("period", context["period"] or ""),
            ("result_status", context["result_status"]),
            ("temporal_state", context["temporal_state"])):
        row("context", skill, state, field, value, "", "", "")
    for field in _VERSION_KEYS:
        if field in projection["versions"]:
            row("versions", skill, state, field,
                projection["versions"][field], "", "", "")
    for ref in projection["source_refs"]:
        row("source_refs", skill, state, "source_ref", ref,
            "", "", "")
    for field in _LABEL_KEYS:
        row("labels", skill, state, field, labels[field], "", "", "")

    def emit(section, group, denominators, metrics):
        for field in _DENOMINATORS:
            cell_state, value = _validate_count_cell(
                denominators[field])
            row(section, group, cell_state, field, value, "", "", "")
        for field in _METRICS:
            cell_state, value, unit, display, exact = \
                _validate_metric_cell(field, metrics[field])
            label = labels[field] if cell_state == "available" \
                else labels[cell_state]
            row(section, group, cell_state, field, value, unit,
                display, label)
            if cell_state == "available" and exact:
                row(section, group, cell_state, field + ".exact",
                    exact, unit, "", label)

    emit("report", skill, projection["denominators"],
         projection["metrics"])
    for code in sorted(projection["exclusions"]):
        cell_state, value = _validate_count_cell(
            projection["exclusions"][code])
        # A withheld exclusion keeps its fixed slot but its code is
        # blanked; only an available code is named, as in the JSON.
        row("exclusions", skill, cell_state,
            code if cell_state == "available" else "",
            value, "", "", "")
    for raw in projection["rows"]:
        if raw.get("state") == "withheld":
            row("rows", "", "withheld", "", "", "", "", "")
            continue
        emit("rows", raw["row_id"], raw["denominators"],
             raw["metrics"])
    for trace in projection.get("decision_traces") or []:
        row("decision_traces", trace["draft_id"], trace["state"],
            "draft_id", trace["draft_id"], "", "", "")
        row("decision_traces", trace["draft_id"], trace["state"],
            "state", trace["state"], "", "", "")
        for field in ("decision_id", "action_id", "follow_up_id",
                      "follow_up_label"):
            if field in trace:
                row("decision_traces", trace["draft_id"],
                    trace["state"], field, trace[field], "", "", "")
    return _release(buffer)


def _release(buffer):
    text = buffer.getvalue()
    if SECRET_PATTERN.search(text):
        _fail()
    return text.encode("utf-8")


def _parse_moment(value):
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(
                value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc)


class ExportService:
    """API-RP-04/05 over a ReportService's suppressed snapshots.

    Binder ports (all required, all fail closed):
    - ``verify_grant(principal, grant_id, scope)`` returns a dict
      describing the active independent EXPORT grant (grant_id,
      grant_type, state, tenant_id, grantee_user_id, scope with
      program_id and optional cohort_id/group_id, valid_from,
      valid_to) covering the report scope for exactly this ME
      grantee, or ``None``.  The service independently revalidates
      the returned identity, scope coverage and window against the
      report scope and its own clock; a verifier answer alone is
      never trusted.
    - ``check_step_up(principal)`` is exactly ``True`` only with a
      fresh step-up for the current session.
    - ``commit_export(record, event)`` atomically persists the
      export_request metadata and the ``export.executed`` audit
      event (P10), revalidating grant fields inside its own
      transaction where the store allows; raising leaves no
      success event and no CSV is released.
    - ``record_denial(event)`` records a refused export attempt;
      if recording fails the caller gets 503 and no export, so a
      refusal is never silently unaudited.  This covers every
      refusal by a validated principal, including a 503 caused by
      a failing clock or by the atomic commit itself.  The sole
      exception is an unauthenticated attempt (401), which cannot
      be attributed to a tenant/actor at this layer; the session
      binder owns auditing those.
    - ``load_export_requests(principal)`` returns the persisted
      export_request metadata visible to the principal (RP-05);
      the binder must bound the result (LIMIT) and scope it to the
      tenant/actor.  The service re-filters, validates, orders by
      (created_at, id) and caps the listing.
    - ``clock()`` returns the current aware datetime; it is an
      obligation, not optional, because grant windows and
      created_at ordering depend on it.
    """

    def __init__(self, reports, *, verify_grant, check_step_up,
                 commit_export, record_denial, load_export_requests,
                 clock):
        ports = (verify_grant, check_step_up, commit_export,
                 record_denial, load_export_requests, clock)
        if not all(callable(port) for port in ports):
            raise ValueError("export_bindings_required")
        self.reports = reports
        self.verify_grant = verify_grant
        self.check_step_up = check_step_up
        self.commit_export = commit_export
        self.record_denial = record_denial
        self.load_export_requests = load_export_requests
        self.clock = clock

    def _now(self):
        try:
            moment = _parse_moment(self.clock())
        except Exception:
            moment = None
        if moment is None:
            raise ReportError(503, "unavailable")
        return moment

    @staticmethod
    def _canonical_principal(principal):
        principal = copy.deepcopy(principal)
        for field in ("tenant_id", "user_id", "cohort_id"):
            canonical = _canonical_uuid(principal.get(field))
            if canonical is not None:
                principal[field] = canonical
        return principal

    def _record_denial(self, principal, report_id, grant_id, code):
        try:
            self.record_denial({
                "action": "export.denied",
                "tenant_id": principal.get("tenant_id"),
                "actor_id": principal.get("user_id"),
                "report_snapshot_id": report_id,
                "grant_id": grant_id,
                "reason_code": code,
            })
        except Exception:
            # Audit completeness over refusal shape: an unaudited
            # refusal must not pass as an ordinary refusal.  The
            # denial was attempted, so callers must not retry it.
            error = ReportError(503, "unavailable")
            error.denial_attempted = True
            raise error from None

    def _deny(self, principal, report_id, grant_id, status, code):
        self._record_denial(principal, report_id, grant_id, code)
        error = ReportError(status, code)
        error.denial_attempted = True
        raise error

    def record_http_denial(self, principal, report_id, code):
        """Record an HTTP-layer refusal of an export attempt.

        Covers pre-routing refusals (bad/duplicate/extra query,
        slash report id, wrong method) as well as CSRF and
        malformed-body refusals.

        Returns True when recorded.  A principal that cannot be
        validated (unauthenticated) cannot be attributed, so False
        is returned and the HTTP layer documents that the session
        binder owns unauthenticated-attempt auditing.  A denial
        sink failure raises 503.
        """
        try:
            principal = self._canonical_principal(
                self.reports.validate_principal(principal))
        except Exception:
            return False
        self._record_denial(principal, report_id, None, code)
        return True

    def _stepped_up(self, principal):
        try:
            return self.check_step_up(
                copy.deepcopy(principal)) is True
        except Exception:
            return False

    def _grant_ok(self, principal, grant_id, scope):
        """Independently validate the verifier's grant facts."""
        canonical_grant = _canonical_uuid(grant_id)
        if canonical_grant is None:
            return None
        try:
            grant = self.verify_grant(
                copy.deepcopy(principal), canonical_grant,
                copy.deepcopy(scope))
        except Exception:
            return None
        if not isinstance(grant, dict) \
                or _canonical_uuid(grant.get("grant_id")) \
                != canonical_grant \
                or grant.get("grant_type") != "EXPORT" \
                or grant.get("state") != "active" \
                or _canonical_uuid(grant.get("tenant_id")) is None \
                or _canonical_uuid(grant.get("tenant_id")) \
                != _canonical_uuid(principal["tenant_id"]) \
                or _canonical_uuid(grant.get("grantee_user_id")) is None \
                or _canonical_uuid(grant.get("grantee_user_id")) \
                != _canonical_uuid(principal["user_id"]):
            return None
        grant_scope = grant.get("scope")
        if not isinstance(grant_scope, dict) \
                or not set(grant_scope) <= {
                    "program_id", "cohort_id", "group_id"} \
                or "program_id" not in grant_scope:
            return None
        for field in ("program_id", "cohort_id", "group_id"):
            bound = grant_scope.get(field)
            if bound is None:
                continue  # broader grant scope covers this level
            if _canonical_uuid(bound) is None \
                    or scope.get(field) is None \
                    or _canonical_uuid(bound) \
                    != _canonical_uuid(scope[field]):
                return None
        valid_from = _parse_moment(grant.get("valid_from"))
        valid_to = _parse_moment(grant.get("valid_to"))
        if valid_from is None or valid_to is None \
                or not valid_from <= self._now() < valid_to:
            return None
        return grant

    def _authorize(self, principal, report_id, grant_id, scope,
                   projection):
        """Full revalidation; returns a denial (status, code) or None."""
        recheck = self.reports.visible_snapshot(principal, report_id)
        if recheck is None or recheck[1] != projection:
            return (409, "conflict")
        if not self.reports.permit_decision(
                principal, "R23", "EXPORT", scope):
            return (403, "forbidden")
        if not self._stepped_up(principal):
            return (403, "step_up_required")
        if self._grant_ok(principal, grant_id, scope) is None:
            return (403, "forbidden")
        return None

    def export(self, principal, report_id, body):
        # Unauthenticated (401) is the documented exception to
        # denial auditing: without a validated principal the
        # attempt cannot be attributed to a tenant/actor here and
        # the session binder owns auditing it.  Every refusal
        # after principal validation records export.denied --
        # including a 503 from a failing clock or from the atomic
        # commit -- exactly once.
        principal = self._canonical_principal(
            self.reports.validate_principal(principal))
        grant_id = body.get("grant_id") if isinstance(body, dict) \
            else None
        denial_grant = grant_id if isinstance(grant_id, str) \
            and len(grant_id) <= 128 else None
        try:
            return self._export_validated(
                principal, report_id, body, grant_id)
        except ReportError as exc:
            if not getattr(exc, "denial_attempted", False):
                # Clock/commit (or any other) refusal that has not
                # recorded its denial yet: record it now.  A sink
                # failure replaces the refusal with 503.
                self._record_denial(
                    principal, report_id, denial_grant, exc.code)
            raise
        except Exception:
            self._record_denial(
                principal, report_id, denial_grant, "unavailable")
            raise ReportError(503, "unavailable") from None

    def _export_validated(self, principal, report_id, body, grant_id):
        if not isinstance(body, dict) \
                or not set(body) <= {"format", "grant_id"} \
                or body.get("format", "csv") != "csv" \
                or not isinstance(grant_id, str) \
                or not grant_id.strip() or len(grant_id) > 128:
            # Any request for individual rows, raw text or extra
            # fields is refused and denial-audited; only the
            # aggregate summary exists.
            self._deny(principal, report_id,
                       grant_id if isinstance(grant_id, str)
                       and len(grant_id) <= 128 else None,
                       422, "validation_failed")
        if principal["role"] != "MEOfficer":
            self._deny(principal, report_id, grant_id,
                       403, "forbidden")
        snapshot = self.reports.visible_snapshot(principal, report_id)
        if snapshot is None:
            # Uniform existence oracle: unknown, cross-tenant,
            # out-of-cohort and unproved reports are identical.
            self._deny(principal, report_id, grant_id,
                       404, "not_found")
        record, projection = snapshot
        scope = {
            "tenant_id": principal["tenant_id"],
            "program_id": record.get("program_id"),
            "cohort_id": record.get("cohort_id"),
            "group_id": record.get("group_id"),
            "report_id": report_id,
            "route": "API-RP-04",
        }
        denial = self._authorize(
            principal, report_id, grant_id, scope, projection)
        if denial is not None:
            self._deny(principal, report_id, grant_id, *denial)
        try:
            payload = render_csv(projection)
        except ReportError:
            self._deny(principal, report_id, grant_id,
                       422, "validation_failed")
        digest = hashlib.sha256(payload).hexdigest()
        export_id = "export-" + secrets.token_hex(16)
        request_record = {
            "id": export_id,
            "tenant_id": principal["tenant_id"],
            "actor_id": principal["user_id"],
            "report_snapshot_id": report_id,
            "grant_id": _canonical_uuid(grant_id),
            "sha256": digest,
            "state": "executed",
            "data_label": "SYNTHETIC L2",
            "created_at": self._now().isoformat(),
        }
        event = {
            "action": "export.executed",
            "tenant_id": principal["tenant_id"],
            "actor_id": principal["user_id"],
            "export_request_id": export_id,
            "report_snapshot_id": report_id,
            "grant_id": _canonical_uuid(grant_id),
            "sha256": digest,
        }
        # Revalidate permit, step-up, grant scope/window and the
        # exact proved snapshot immediately before the atomic
        # commit; a lapsed authority releases nothing.
        denial = self._authorize(
            principal, report_id, grant_id, scope, projection)
        if denial is not None:
            self._deny(principal, report_id, grant_id, *denial)
        try:
            self.commit_export(copy.deepcopy(request_record),
                               copy.deepcopy(event))
        except ReportError:
            raise
        except Exception:
            raise ReportError(503, "unavailable") from None
        # Post-commit revalidation before release: if the grant,
        # step-up or permit was revoked during the commit, the
        # committed metadata/audit record stands but no CSV byte
        # is released and the refusal is denial-audited.
        denial = self._authorize(
            principal, report_id, grant_id, scope, projection)
        if denial is not None:
            self._deny(principal, report_id, grant_id, *denial)
        return payload, request_record

    def list_export_requests(self, principal, *, limit=50):
        principal = self._canonical_principal(
            self.reports.validate_principal(principal))
        if principal["role"] not in {"MEOfficer", "OrgAdmin"}:
            raise ReportError(403, "forbidden")
        if type(limit) is not int or not 1 <= limit <= _MAX_LISTED:
            raise ReportError(422, "validation_failed")
        try:
            loaded = self.load_export_requests(
                copy.deepcopy(principal))
        except Exception:
            raise ReportError(503, "unavailable") from None
        if not isinstance(loaded, (list, tuple)) \
                or len(loaded) > _MAX_LOADED:
            raise ReportError(503, "unavailable")
        items = []
        for record in loaded:
            if not isinstance(record, dict):
                raise ReportError(503, "unavailable")
            if _canonical_uuid(record.get("tenant_id")) \
                    != _canonical_uuid(principal["tenant_id"]):
                continue
            if principal["role"] == "MEOfficer" \
                    and _canonical_uuid(record.get("actor_id")) \
                    != _canonical_uuid(principal["user_id"]):
                continue
            created_at = _parse_moment(record.get("created_at"))
            if not isinstance(record.get("id"), str) \
                    or not _EXPORT_ID.fullmatch(record["id"]) \
                    or not isinstance(
                        record.get("report_snapshot_id"), str) \
                    or not _REPORT_ID.fullmatch(
                        record["report_snapshot_id"]) \
                    or _canonical_uuid(record.get("grant_id")) is None \
                    or _canonical_uuid(record.get("actor_id")) is None \
                    or not isinstance(record.get("sha256"), str) \
                    or not _SHA256.fullmatch(record["sha256"]) \
                    or record.get("state") != "executed" \
                    or record.get("data_label") != "SYNTHETIC L2" \
                    or created_at is None:
                raise ReportError(503, "unavailable")
            items.append((created_at, record["id"], {
                "id": record["id"],
                "report_snapshot_id": record["report_snapshot_id"],
                "grant_id": _canonical_uuid(record["grant_id"]),
                "sha256": record["sha256"],
                "state": record["state"],
                "data_label": record["data_label"],
                "created_at": created_at.isoformat(),
                "actor_id": _canonical_uuid(record["actor_id"])
                if principal["role"] == "OrgAdmin" else None,
            }))
        items.sort(key=lambda item: (item[0], item[1]))
        return {"items": [item[2] for item in items[:limit]]}
