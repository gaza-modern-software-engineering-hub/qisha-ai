"""Shared HTTP request binding for local handlers that use M01 sessions."""

from collections.abc import Mapping
from contextlib import contextmanager
from http.cookies import CookieError, SimpleCookie
from re import fullmatch

from qisha.modules.m01.contracts import RequestProof, SessionCheck


from .policy import Principal


_HEADER_NAME = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"


def normalized_headers(headers):
    if not isinstance(headers, Mapping):
        return None
    normalized = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not fullmatch(_HEADER_NAME, name):
            return None
        name = name.lower()
        if (name in normalized or not isinstance(value, str)
                or any((ord(char) < 32 and char != "\t") or ord(char) == 127 for char in value)):
            return None
        normalized[name] = value
    return normalized


def session_id(cookie_header):
    cookie = SimpleCookie()
    try:
        cookie.load(cookie_header)
    except CookieError:
        return ""
    morsel = cookie.get("__Host-qisha_session")
    return morsel.value if morsel else ""


def unsafe_request_problem(sessions, identifier, headers):
    proof = RequestProof(
        headers.get("x-csrf-token"), headers.get("origin"),
        headers.get("referer"), headers.get("sec-fetch-site"),
    )
    check = sessions.check_unsafe(identifier, proof)
    if check is SessionCheck.ALLOWED:
        return None
    if check is SessionCheck.CSRF_REJECTED:
        return "csrf_rejected"
    return "unauthenticated"


@contextmanager
def local_request_principal(sessions, headers, *, unsafe):
    identifier = session_id(headers.get("cookie", ""))
    with sessions.credential_change():
        problem = unsafe_request_problem(sessions, identifier, headers) if unsafe else None
        identity = sessions.current(identifier) if problem is None else None
        if identity is None:
            yield None, problem or "unauthenticated"
            return
        yield Principal(
            identity.tenant_id, identity.user_id, identity.role, identifier, identity.auth_epoch
        ), None
