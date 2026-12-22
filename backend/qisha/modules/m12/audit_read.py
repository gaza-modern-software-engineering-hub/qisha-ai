"""Inactive audit-read boundary pending controlled production authority bindings."""


class ReviewError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


class AuditReadService:
    """Retain the proposed call surface while denying all audit disclosures.

    Supplied iterables and permit callbacks cannot establish current session,
    assignment, disclosure or persisted snapshot authority.
    """

    def __init__(self, events, *, permit):
        pass

    def list_events(self, principal, *, resource_type=None, resource_ref=None,
                    action=None, from_time=None, to_time=None):
        raise ReviewError(403, "forbidden")

    def get_event(self, principal, event_id):
        raise ReviewError(403, "forbidden")

    def chain_status(self, principal):
        raise ReviewError(403, "forbidden")
