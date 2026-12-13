"""Protected, process-local L2 recovery context supplied by a trusted fixture broker."""

from collections.abc import Mapping
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest
from http.cookies import CookieError, SimpleCookie


def _aware(value):
    try:
        return isinstance(value, datetime) and value.utcoffset() is not None
    except (TypeError, ValueError, OverflowError):
        return False


class LocalRecoveryProofs:
    """Read pre-provisioned proof facts and publish consumption under the caller's lock.

    The host owns this dict and supplies opaque, high-entropy credentials out of
    band. This fixture adapter uses SHA-256 proof digests. Durable storage uses
    the broker's keyed verifier, key version and authenticated tenant binding.
    """

    def __init__(self, records, allowed_origins):
        self._records = records
        self._allowed_origins = allowed_origins

    def resolve(self, headers, proof, now):
        if (not isinstance(headers, Mapping) or not isinstance(proof, str)
                or not proof or len(proof) > 512 or not _aware(now)):
            return None
        cookie_header = headers.get("cookie", "")
        if (not isinstance(cookie_header, str)
                or sum(part.partition("=")[0].strip() == "__Host-Qisha-Recovery"
                       for part in cookie_header.split(";")) != 1):
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
            submitted_digest = sha256(proof.encode("utf-8")).hexdigest()
        except (CookieError, UnicodeError):
            return None
        context = cookie.get("__Host-Qisha-Recovery")
        if context is None or not context.value:
            return None
        record = self._records.get(context.value)
        if type(record) is not dict:
            return None
        issued_at = record.get("issued_at")
        expires_at = record.get("expires_at")
        origin = record.get("origin")
        csrf = record.get("csrf_token")
        submitted_csrf = headers.get("x-csrf-token")
        proof_digest = record.get("proof_digest")
        if (
            record.get("consumed_at") is not None
            or record.get("revoked_at") is not None
            or not _aware(issued_at)
            or not _aware(expires_at)
            or not issued_at <= now < expires_at
            or not isinstance(origin, str) or origin not in self._allowed_origins
            or origin != headers.get("origin")
            or headers.get("sec-fetch-site") not in (None, "same-origin")
            or not isinstance(csrf, str) or not csrf or not csrf.isascii() or not csrf.isprintable()
            or not isinstance(submitted_csrf, str) or not submitted_csrf.isascii()
            or not compare_digest(csrf, submitted_csrf)
            or not isinstance(proof_digest, str) or not proof_digest.isascii()
            or not compare_digest(proof_digest, submitted_digest)
        ):
            return None
        return context.value, record

    def mark_consumed(self, context, record, now):
        self._records[context] = {**record, "consumed_at": now}
