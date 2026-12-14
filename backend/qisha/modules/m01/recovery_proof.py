"""Protected, process-local L2 recovery context supplied by a trusted fixture broker."""

from collections.abc import Mapping
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest

from .contracts import recovery_context_cookie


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
        context = recovery_context_cookie(headers.get("cookie"))
        if context is None:
            return None
        try:
            submitted_digest = sha256(proof.encode("utf-8")).hexdigest()
        except UnicodeError:
            return None
        record = self._records.get(context)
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
        return context, record

    def mark_consumed(self, context, record, now):
        self._records[context] = {**record, "consumed_at": now}
