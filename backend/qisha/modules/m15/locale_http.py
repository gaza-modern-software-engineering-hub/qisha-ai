"""API-L-01 catalogue read and API-S-09 display preferences.

The account is always the one behind the session proof. Preferences are
display settings: no stored or calculated value is read or written here.
"""

import json
import logging
import re
import secrets
from hashlib import sha256
from http import HTTPStatus
from urllib.parse import parse_qs

from psycopg.rows import tuple_row

from .catalogue import LOCALES, PROBLEM_TITLES, message_catalogue

_log = logging.getLogger(__name__)
_CATALOGUE = "/api/v1/i18n/catalog"
_PREFERENCES = "/api/v1/me/preferences"
_METHODS = {_CATALOGUE: "GET", _PREFERENCES: "PATCH"}
_ALLOWED = {"locale": LOCALES, "digits": ("western", "arabic_indic")}
_DEFAULT_DIGITS = "western"  # W04-07 section 11, for both languages
_MAX_BODY = 64 * 1024


class _Refused(Exception):
    def __init__(self, status, code, errors=()):
        super().__init__(code)
        self.status, self.code, self.errors = status, code, list(errors)


def _language(environ):
    first = environ.get("HTTP_ACCEPT_LANGUAGE", "").split(",", 1)[0].split(";", 1)[0]
    return "ar" if first.strip().lower().split("-", 1)[0] == "ar" else "en"


def _query(environ, allowed=()):
    query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
    if not set(query) <= set(allowed):
        raise _Refused(400, "unknown_parameter")
    return query


def _unique_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate field")
    return value


def _pointer(name):
    # An unknown name is repeated only when it is a plain field name.
    return "/" + name if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) else ""


def _patch(environ):
    """Parse the closed PreferencesPatch schema."""
    _query(environ)
    if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
        raise _Refused(415, "unsupported_media_type")
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
        if length > _MAX_BODY:
            raise _Refused(413, "payload_too_large")
        raw = environ["wsgi.input"].read(length) if length > 0 else b""
        if len(raw) != length:
            raise ValueError("truncated body")
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        raise _Refused(400, "malformed_request") from None
    if not isinstance(body, dict):
        raise _Refused(422, "validation_failed")
    unknown = sorted(set(body) - set(_ALLOWED))
    if unknown:
        raise _Refused(422, "field_not_permitted",
                       [{"pointer": _pointer(name), "code": "not_permitted"} for name in unknown[:10]])
    invalid = [name for name, value in body.items() if value not in _ALLOWED[name]]
    if invalid:
        raise _Refused(422, "validation_failed",
                       [{"pointer": _pointer(name), "code": "not_permitted"} for name in invalid])
    return body


def _matches(header, etag):
    tags = [tag.strip().removeprefix("W/") for tag in header.split(",")]
    return "*" in tags or etag in tags


def create_locale_app(*, open_application, request_context, current_session):
    """Bind both routes to the injected session boundary and tenant transaction."""
    if not all(callable(item) for item in (open_application, request_context, current_session)):
        raise ValueError("locale_bindings_required")

    def session(environ):
        headers = {key[5:].replace("_", "-").lower(): value
                   for key, value in environ.items() if key.startswith("HTTP_")}
        normalized, proof, csrf = request_context(headers)
        if normalized is None or not proof:
            raise _Refused(401, "unauthenticated")
        return proof, csrf

    def catalogue(environ, language):
        proof, _ = session(environ)
        with open_application(proof) as sql:
            actor = current_session(sql, proof)
        if actor is None:
            raise _Refused(401, "unauthenticated")
        values = _query(environ, ("locale",)).get("locale", [language])
        if len(values) != 1 or values[0] not in LOCALES:
            raise _Refused(422, "validation_failed", [{"pointer": "locale", "code": "not_permitted"}])
        return message_catalogue(values[0])

    def preferences(environ, language):
        proof, csrf = session(environ)
        # The body is read before the transaction opens, but a session or CSRF
        # refusal still takes precedence over anything wrong with it.
        refused, patch = None, {}
        try:
            patch = _patch(environ)
        except _Refused as error:
            refused = error
        with open_application(proof) as sql, sql.cursor(row_factory=tuple_row) as cursor:
            code, locale, digits = cursor.execute(
                "SELECT * FROM app.m15_patch_preference(%s,%s,%s,%s,%s)",
                (proof, csrf, patch.get("locale"), patch.get("digits"),
                 refused is not None and refused.code == "field_not_permitted")).fetchone()
        # The transaction, with any denial event, is committed at this point.
        if code == "unauthenticated":
            raise _Refused(401, code)
        if code == "csrf_rejected":
            raise _Refused(403, code)
        if refused is not None:
            raise refused
        if code != "ok":
            raise OSError("unexpected preference outcome")
        return {"locale": locale or language, "digits": digits or _DEFAULT_DIGITS}

    def app(environ, start_response):
        language = _language(environ)
        request_id = environ.get("qisha.request_id") or secrets.token_hex(16)
        path = environ.get("PATH_INFO", "")
        status, content, headers = 200, language, [("Cache-Control", "no-store")]
        try:
            if path not in _METHODS:
                raise _Refused(404, "not_found")
            if environ.get("REQUEST_METHOD") != _METHODS[path]:
                raise _Refused(405, "method_not_allowed")
            payload = (catalogue if path == _CATALOGUE else preferences)(environ, language)
        except _Refused as error:
            status, code, errors = error.status, error.code, error.errors
        except Exception as error:
            # Type name only: the message may carry request or database detail.
            _log.error("locale_request_failed type=%s", type(error).__name__)
            status, code, errors = 503, "unavailable", []
        if status != 200:
            payload = {"type": f"urn:qisha:problem:{code}", "title": PROBLEM_TITLES[code][language == "ar"],
                       "status": status, "code": code, "request_id": request_id}
            if errors:
                payload["errors"] = errors
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if status == 200 and path == _CATALOGUE:
            content = payload["locale"]
            etag = f'"{sha256(data).hexdigest()}"'
            # Reusable only after the session has been checked again.
            headers = [("Cache-Control", "private, no-cache"), ("ETag", etag)]
            if _matches(environ.get("HTTP_IF_NONE_MATCH", ""), etag):
                status, data = 304, b""
        if status != 304:
            kind = "application/json" if status == 200 else "application/problem+json"
            headers += [("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(data)))]
        if status == 405:
            headers.append(("Allow", _METHODS[path]))
        start_response(f"{status} {HTTPStatus(status).phrase}", [
            *headers, ("Content-Language", content), ("Vary", "Accept-Language"), ("X-Request-Id", request_id)])
        return [data]

    return app
