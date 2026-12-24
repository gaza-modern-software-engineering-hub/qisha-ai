"""Public construction port for the recommendation evidence command."""


def create_postgres_feedback_command(connect, **bindings):
    from .evidence_postgres import EvidencePostgres

    return EvidencePostgres(connect, **bindings)
