"""M01 interfaces for consumers of the bound PostgreSQL session."""


def lock_current_postgres_session(sql, proof):
    """Resolve current actor evidence while holding the transaction fence."""
    from .authority_postgres import lock_current_session

    return lock_current_session(sql, proof)


def postgres_csrf_proof(headers, session_policy):
    """Return the submitted proof only for a trusted browser request context."""
    from .authority_postgres import trusted_csrf_proof

    return trusted_csrf_proof(headers, session_policy)


def create_postgres_session_service(**bindings):
    """Compose only the durable M01 writers for the PostgreSQL profile."""
    from .session_postgres import PostgresSessionService

    return PostgresSessionService(**bindings)


def check_postgres_authority_binding(open_transaction, application_dsn, expected_login):
    """Bind participating transaction factories to the same disposable authority database."""
    from .authority_postgres import checked_transaction_factory

    return checked_transaction_factory(open_transaction, application_dsn, expected_login)


def resolve_staff_person(sql, *, tenant_id, account_id):
    """Resolve the verified M01 staff identity under the authority fence."""
    from .staff_identity_postgres import resolve_staff_person as resolve

    return resolve(sql, tenant_id=tenant_id, account_id=account_id)


def resolve_staff_party(sql, *, tenant_id, account_id):
    """Resolve the last verified identity of a party that is not acting."""
    from .staff_identity_postgres import resolve_staff_party as resolve

    return resolve(sql, tenant_id=tenant_id, account_id=account_id)


def postgres_step_up_deadline(sql, authority):
    """Resolve the step-up expiry of a current PostgreSQL session authority."""
    from .authority_postgres import current_step_up_deadline

    return current_step_up_deadline(sql, authority)