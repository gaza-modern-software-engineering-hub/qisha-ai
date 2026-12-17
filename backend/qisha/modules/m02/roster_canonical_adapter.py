"""Bind R05 to the canonical PostgreSQL session and authority fence."""

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar

from psycopg import Error as DatabaseError
from psycopg.rows import tuple_row

from qisha.modules.m01.contracts import SessionCheck
from qisha.modules.m01.ports import lock_current_postgres_session, postgres_csrf_proof

from .ports import RosterAuthorityUnavailable
from .roster_access import LocalRosterAccess


class _RosterAuthority:
    def __init__(self, open_session, reader_factory, session_policy):
        self.open_session = open_session
        self.reader_factory = reader_factory
        self.session_policy = session_policy
        self.context = ContextVar("roster_authority_transaction", default=None)

    @contextmanager
    def bind(self, sql, proof):
        token = self.context.set((sql, proof))
        try:
            yield
        finally:
            self.context.reset(token)

    @contextmanager
    def sql(self, proof):
        bound = self.context.get()
        if bound is None:
            try:
                with self.open_session(proof) as connection:
                    yield connection
            except (DatabaseError, OSError):
                raise RosterAuthorityUnavailable from None
        else:
            sql, expected = bound
            yield sql if proof == expected else None

    def current(self, proof, *, allow_scoped=False):
        with self.sql(proof) as sql:
            return lock_current_postgres_session(sql, proof) if sql is not None else None

    def check_unsafe(self, identifier, request, *, allow_scoped=False):
        token = postgres_csrf_proof({"origin": request.origin, "referer": request.referer,
                                     "sec-fetch-site": request.fetch_site, "x-csrf-token": request.token},
                                    self.session_policy)
        with self.sql(identifier) as sql:
            if sql is None or lock_current_postgres_session(sql, identifier) is None:
                return SessionCheck.UNAUTHENTICATED
            with sql.cursor(row_factory=tuple_row) as cursor:
                valid, = cursor.execute("SELECT app.int001_csrf_valid(%s, %s)", (identifier, token)).fetchone()
            return SessionCheck.ALLOWED if valid else SessionCheck.CSRF_REJECTED

    def role_covers(self, actor, scope):
        current = self.current(actor.session_id)
        return current is not None and current.covers(scope)

    def has_fresh_step_up(self, proof):
        actor = self.current(proof)
        return actor is not None and actor.fresh_step_up

    def assignments(self, **kwargs):
        bound = self.context.get()
        return () if bound is None else self.reader_factory(*bound).assignments(**kwargs)

    def credential_change(self):
        return nullcontext()


class CanonicalRosterAccess(LocalRosterAccess):
    def __init__(self, *, open_session, reader_factory, session_policy, record_event):
        self.authority = _RosterAuthority(open_session, reader_factory, session_policy)
        super().__init__(sessions=self.authority, assignments=self.authority, record_event=record_event)

    def bind_transaction(self, sql, actor):
        return self.authority.bind(sql, actor.session_id)
