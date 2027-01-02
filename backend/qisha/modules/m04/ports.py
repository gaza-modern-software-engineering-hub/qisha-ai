"""Composition port for M04 skill definition routes."""


def create_postgres_definitions_routes(**bindings):
    from .definitions_postgres import create_postgres_definitions_handler

    return create_postgres_definitions_handler(**bindings)
