"""Protected, process-local L2 recovery context supplied by a trusted fixture broker."""

from datetime import datetime
from hashlib import sha256
from hmac import compare_digest
from http.cookies import CookieError, SimpleCookie


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


class LocalRecoveryProofs:
    """Read pre-provisioned proof facts and publish consumption under the caller's lock.

    The host owns this dict and supplies opaque, high-entropy credentials out of
    band. This fixture adapter uses SHA-256 proof digests. Durable storage uses
    the broker's keyed verifier, key version and authenticated tenant binding.
    """

    def __init__(self, records):
        self._records = records

    def resolve(self, headers, proof, now):
        cookie = SimpleCookie()
        try:
            cookie.load(headers.get("cookie", ""))
        except CookieError:
            return None
        context = cookie.get("__Host-Qisha-Recovery")
        if context is None:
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
        submitted_digest = sha256(proof.encode("utf-8")).hexdigest().encode("ascii")
        if (
            record.get("consumed_at") is not None
            or record.get("revoked_at") is not None
            or not _aware(issued_at)
            or not _aware(expires_at)
            or not issued_at <= now < expires_at
            or not isinstance(origin, str) or not origin or origin != headers.get("origin")
            or headers.get("sec-fetch-site") not in (None, "same-origin")
            or not isinstance(csrf, str) or not csrf
            or not isinstance(submitted_csrf, str)
            or not compare_digest(csrf.encode("utf-8", "surrogatepass"),
                                      submitted_csrf.encode("utf-8", "surrogatepass"))
            or not isinstance(proof_digest, str)
            or not compare_digest(proof_digest.encode("utf-8", "surrogatepass"), submitted_digest)
        ):
            return None
        return context.value, record

    def mark_consumed(self, context, record, now):
        self._records[context] = {**record, "consumed_at": now}
