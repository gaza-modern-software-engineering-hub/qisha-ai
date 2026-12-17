"""Bind PostgreSQL-backed M01 authority to M02's HTTP request boundary."""

from qisha.modules.m01.ports import lock_current_postgres_session, postgres_csrf_proof

from .http_request import normalized_headers, session_id
from .policy import POLICY_VERSION


def request_context(headers, session_policy):
    headers = normalized_headers(headers)
    if headers is None:
        return None, "", None, POLICY_VERSION
    return headers, session_id(headers.get("cookie", "")), postgres_csrf_proof(headers, session_policy), POLICY_VERSION


def current_session(sql, proof):
    return lock_current_postgres_session(sql, proof)
