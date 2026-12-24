"""Construction port for the private review coordination commands."""


def create_postgres_coordination_command(connect, **bindings):
    from .coordination_postgres import CoordinationPostgres

    return CoordinationPostgres(connect, **bindings)
