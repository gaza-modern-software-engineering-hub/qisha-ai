"""Bind R05 to the canonical PostgreSQL session and authority fence."""

from .ports import RosterAuthorityUnavailable
from .postgres_authority import PostgresRequestAuthority
from .roster_access import LocalRosterAccess


class CanonicalRosterAccess(LocalRosterAccess):
    def __init__(self, *, open_session, reader_factory, session_policy, record_event):
        self.authority = PostgresRequestAuthority(
            open_session, reader_factory, session_policy, RosterAuthorityUnavailable,
        )
        super().__init__(sessions=self.authority, assignments=self.authority, record_event=record_event)

    def bind_transaction(self, sql, actor):
        return self.authority.bind(sql, actor.session_id)
