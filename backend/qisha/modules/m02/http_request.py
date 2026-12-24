"""Shared HTTP request binding for local handlers that use M01 sessions."""

from collections.abc import Mapping
from re import fullmatch

from qisha.modules.m01.contracts import RequestProof, SessionCheck


_HEADER_NAME = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_SESSION_COOKIE = "__Host-qisha_session"
_SESSION_TOKEN = r"[A-Za-z0-9_-]{1,512}"
_COOKIE_OCTET = r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]"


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
    # SimpleCookie overwrites duplicate names. Authenticate only an
    # unambiguous server-issued session token in a well-formed Cookie header.
    if not isinstance(cookie_header, str) or not cookie_header:
        return ""
    identifier = ""
    for pair in cookie_header.split(";"):
        name, separator, value = pair.strip(" \t").partition("=")
        if not separator or not fullmatch(_HEADER_NAME, name):
            return ""
        if name == _SESSION_COOKIE:
            if identifier or not fullmatch(_SESSION_TOKEN, value):
                return ""
            identifier = value
        elif not fullmatch(fr'{_COOKIE_OCTET}*|"{_COOKIE_OCTET}*"', value):
            return ""
    return identifier


def unsafe_request_problem(sessions, identifier, headers, *, allow_scoped=False):
    proof = RequestProof(
        headers.get("x-csrf-token"), headers.get("origin"),
        headers.get("referer"), headers.get("sec-fetch-site"),
    )
    check = (sessions.check_unsafe(identifier, proof, allow_scoped=True) if allow_scoped
             else sessions.check_unsafe(identifier, proof))
    if check is SessionCheck.ALLOWED:
        return None
    if check is SessionCheck.CSRF_REJECTED:
        return "csrf_rejected"
    return "unauthenticated"
