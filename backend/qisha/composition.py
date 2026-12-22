"""Composition for local QISHA fixtures and the integrated L2 authority profile."""



from dataclasses import dataclass
from typing import Callable

from qisha.modules.m01.ports import check_postgres_authority_binding, create_postgres_session_service
from qisha.modules.m02.ports import (
    create_canonical_roster_access, create_postgres_account_state_handler, create_postgres_governance_handler,
    create_postgres_teach_results_handler,
)
from qisha.modules.m03.ports import (
    create_postgres_roster_routes, create_postgres_staff_reader, create_postgres_staff_routes, create_sqlite_program_store,
)
from qisha.modules.m05.ports import create_import_profile
from qisha.modules.m06.ports import create_metrics_app
from qisha.modules.m10.ports import create_appeals_app, create_competency_app, create_passport_app
from qisha.modules.m11.ports import create_report_app
from qisha.modules.m12.ports import local_audit_binding
from qisha.modules.m15.ports import create_i18n_app
from qisha.modules.m14.ports import create_jobs_app, create_lifecycle_app
from qisha.modules.m13.ports import create_assessment_app


def create_local_program_store(directory, *, checkpoint=None):
    """Bind a new synthetic M03 store to M12's SQLite audit transaction runner."""
    initialize, run, resolve_checkpoint = local_audit_binding(checkpoint)
    return create_sqlite_program_store(
        directory, initialize_audit=initialize, run_audited=run, checkpoint=resolve_checkpoint,
    )


@dataclass(frozen=True)
class PostgresAuthorityProfile:
    sessions: object
    governance: Callable
    account_state: Callable
    staff: Callable
    teach_results: Callable


def create_postgres_authority_profile(*, application_dsn, resolve_db_proof, open_application, open_credential,
                                      session_policy, authenticate, reauthenticate_identity, verify_factor,
                                      record_staff_denial, read_run, clock, cursor_key, reason_codes,
                                      account_request_lifetime):
    """Bind participating normal operations exclusively to the durable stores.

    The two transaction factories use the same disposable cluster, trusted
    tenant proof issuer, and separate runtime and credential logins.
    """
    open_application = check_postgres_authority_binding(open_application, application_dsn, "qisha_app")
    open_credential = check_postgres_authority_binding(open_credential, application_dsn, "qisha_int001_m01")
    sessions = create_postgres_session_service(policy=session_policy, open_application=open_application,
        open_credential=open_credential, authenticate=authenticate, reauthenticate_identity=reauthenticate_identity,
        verify_factor=verify_factor)
    governance = create_postgres_governance_handler(open_application=open_application, session_policy=session_policy,
        cursor_key=cursor_key, reason_codes=reason_codes, sessions=sessions)
    account_state = create_postgres_account_state_handler(open_application=open_application, session_policy=session_policy,
        reason_codes=reason_codes, request_lifetime=account_request_lifetime)
    staff = create_postgres_staff_routes(application_dsn=application_dsn, resolve_db_proof=resolve_db_proof,
        session_policy=session_policy, record_denial=record_staff_denial, clock=clock, cursor_key=cursor_key)
    teach = create_postgres_teach_results_handler(open_application=open_application, read_run=read_run,
        staff_reader=create_postgres_staff_reader)
    return PostgresAuthorityProfile(sessions, governance, account_state, staff, teach)


def create_postgres_roster_profile(*, application_dsn, resolve_db_proof, open_application,
                                  session_policy, record_event, replay_secret, **options):
    """Compose the L2 roster with the same durable authority as its writers."""
    open_application = check_postgres_authority_binding(open_application, application_dsn, "qisha_app")
    access = create_canonical_roster_access(open_session=open_application, reader_factory=create_postgres_staff_reader,
                                            session_policy=session_policy, record_event=record_event)
    return create_postgres_roster_routes(access=access, application_dsn=application_dsn,
        resolve_db_proof=resolve_db_proof, assignment_guard=None, replay_secret=replay_secret, **options)


def create_postgres_import_profile(**bindings):
    """Compose S1-BL-025 secure import (store, HTTP app, worker runner)."""
    return create_import_profile(**bindings)


def _utf8_encodable(value):
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def create_metrics_profile(*, service, resolve_principal, permit,
                           proof_key, disclosure_proof):
    """Compose API-M-02/03/04 only from complete trusted bindings.

    The service must return tenant/cohort-scoped calculation runs;
    ``permit`` is the current R13 READ decision for an explicit
    resource/action/scope object; ``disclosure_proof`` is the M11
    history-aware proof. Missing bindings refuse composition rather
    than creating an unproved aggregate surface.
    """
    if service is None or not callable(resolve_principal) \
            or not callable(permit) or not proof_key \
            or not isinstance(proof_key, (str, bytes)) \
            or (isinstance(proof_key, str)
                and not _utf8_encodable(proof_key)) \
            or not callable(disclosure_proof):
        raise ValueError("metrics_bindings_required")
    return create_metrics_app(
        service, resolve_principal=resolve_principal, permit=permit,
        proof_key=proof_key, disclosure_proof=disclosure_proof)


def create_report_profile(*, source, resolve_principal, permit,
                          proof_key, disclosure_proof, commit_report,
                          commit_reproduction, check_unsafe,
                          verify_export_grant=None, check_step_up=None,
                          commit_export=None, record_export_denial=None,
                          load_export_requests=None, export_clock=None):
    """Compose API-RP-01/02/03 + API-M-07 only from complete bindings.

    Aggregate export (API-RP-04/05, S3-BL-020) is composed only when
    the complete export binding set is supplied: independent EXPORT
    grant verification, fresh step-up, atomic export_request+audit
    commit, denial recording, the RP-05 persisted-metadata loader
    and a clock (grant-window and ordering obligation).  A partial
    set refuses composition;
    no set leaves the export routes unbound (404).  Missing session,
    R22/R13 permit, M11 history proof, audit, released-cell ledger
    or CSRF bindings refuse composition rather than exposing a
    report surface.
    """
    export_bindings = (verify_export_grant, check_step_up, commit_export,
                       record_export_denial, load_export_requests,
                       export_clock)
    if any(binding is not None for binding in export_bindings) \
            and not all(callable(binding) for binding in export_bindings):
        raise ValueError("export_bindings_required")
    if source is None or not callable(resolve_principal) \
            or not callable(permit) or not proof_key \
            or not isinstance(proof_key, (str, bytes)) \
            or (isinstance(proof_key, str)
                and not _utf8_encodable(proof_key)) \
            or not callable(disclosure_proof) \
            or not callable(commit_report) \
            or not callable(commit_reproduction) \
            or not callable(check_unsafe):
        raise ValueError("report_bindings_required")
    return create_report_app(
        source, resolve_principal=resolve_principal, permit=permit,
        proof_key=proof_key, disclosure_proof=disclosure_proof,
        commit_report=commit_report,
        commit_reproduction=commit_reproduction,
        check_unsafe=check_unsafe,
        verify_export_grant=verify_export_grant,
        check_step_up=check_step_up, commit_export=commit_export,
        record_export_denial=record_export_denial,
        load_export_requests=load_export_requests,
        export_clock=export_clock)


def create_passport_profile(*, source, resolve_principal, permit,
                            record_event):
    """Compose API-PP-01/02 + API-M-09 + API-AU-03 from complete bindings.

    No download, share, public-link, or certificate route is composed.
    """
    if source is None or not callable(resolve_principal) \
            or not callable(permit) or not callable(record_event):
        raise ValueError("passport_bindings_required")
    return create_passport_app(
        source, resolve_principal=resolve_principal, permit=permit,
        record_event=record_event)


def create_competency_profile(*, source, resolve_principal, permit,
                              record_event, check_unsafe):
    """Compose API-PP-03/04 only from complete bindings."""
    if source is None or not callable(resolve_principal) \
            or not callable(permit) or not callable(record_event) \
            or not callable(check_unsafe):
        raise ValueError("competency_bindings_required")
    return create_competency_app(
        source, resolve_principal=resolve_principal, permit=permit,
        record_event=record_event, check_unsafe=check_unsafe)


def create_appeals_profile(*, source, resolve_principal, permit,
                           record_event, check_unsafe, commit_accept):
    """Compose API-PP-05..10 + API-I-14/17/18 from complete bindings."""
    if source is None or not callable(resolve_principal) \
            or not callable(permit) or not callable(record_event) \
            or not callable(check_unsafe) \
            or not callable(commit_accept):
        raise ValueError("appeals_bindings_required")
    return create_appeals_app(
        source, resolve_principal=resolve_principal, permit=permit,
        record_event=record_event, check_unsafe=check_unsafe,
        commit_accept=commit_accept)



def create_i18n_profile(*, resolve_principal, check_unsafe,
                        preferences=None):
    """Compose API-L-01 + API-S-09 from complete bindings."""
    if not callable(resolve_principal) or not callable(check_unsafe) \
            or preferences is None:
        raise ValueError("i18n_bindings_required")
    return create_i18n_app(
        resolve_principal=resolve_principal,
        check_unsafe=check_unsafe, preferences=preferences)


def create_lifecycle_profile(*, service, resolve_principal, check_unsafe):
    """Compose API-RT-01/02/04 from complete bindings."""
    if service is None or not callable(resolve_principal) \
            or not callable(check_unsafe):
        raise ValueError("lifecycle_bindings_required")
    return create_lifecycle_app(
        service, resolve_principal=resolve_principal,
        check_unsafe=check_unsafe)

def create_assessment_profile(*, assessment, survey=None, resolve_principal,
                              check_unsafe):
    """Compose API-AS-01..07 + API-SV-01..05 from complete bindings."""
    if assessment is None \
            or not callable(resolve_principal) \
            or not callable(check_unsafe):
        raise ValueError("assessment_bindings_required")
    return create_assessment_app(
        assessment, survey, resolve_principal=resolve_principal,
        check_unsafe=check_unsafe)


def create_jobs_profile(*, service, resolve_principal):
    """Compose API-M-10 from complete bindings."""
    if service is None or not callable(resolve_principal) \
            or getattr(service, "permit", None) is None \
            or getattr(service, "record_event", None) is None:
        raise ValueError("jobs_bindings_required")
    return create_jobs_app(service, resolve_principal=resolve_principal)


def create_postgres_export_profile(*, open_application, **report_bindings):
    """Bind report routes to canonical database exports for each HTTP session."""
    from contextvars import ContextVar
    from qisha.modules.m02.ports import request_session_id
    from qisha.modules.m11.ports import create_postgres_export_commit
    from qisha.modules.m11.contracts import ReportError

    if not callable(open_application) or 'commit_export' in report_bindings:
        raise ValueError('canonical_export_transaction_required')
    request_proof = ContextVar('qisha_export_session_proof', default=None)

    def commit(record, event):
        proof = request_proof.get()
        if not proof:
            raise ReportError(401, 'unauthenticated')
        return create_postgres_export_commit(open_application=open_application,
                                    session_proof=proof)(record, event)

    app = create_report_profile(commit_export=commit, **report_bindings)

    def bound_app(environ, start_response):
        cookie = environ.get('HTTP_COOKIE', '') if isinstance(environ, dict) else ''
        token = request_proof.set(request_session_id(cookie))
        try:
            # Consume the finite report response within its request authority.
            return list(app(environ, start_response))
        finally:
            request_proof.reset(token)
    return bound_app
