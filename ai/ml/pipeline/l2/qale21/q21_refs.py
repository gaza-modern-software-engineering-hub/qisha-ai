"""PROPOSAL, not approved: keyed learner references. Disabled unless ML_LEARNER_REF_KEY_FILE names a key file.

The file is JSON {"active": id, "keys": {id: hex, at least 32 bytes}} and lives OUTSIDE the database and the repository (a secret store or a root-only file). This module never
creates a key: a missing or unknown key stops work, because a new key would silently stop recognising learners who were already revoked.
A keyed reference is HMAC(tenant key, unkeyed reference), so references written before the key existed can be upgraded without knowing the raw identifier.
This is pseudonymisation, not anonymisation: whoever holds the key can still test a guessed identifier."""
import hashlib
import hmac
import json
import os

from q21_base import SAFE, Refused

MARKS = ("lr1:", "rr1:")
UNAVAILABLE = "learner_ref_key_unavailable"


def _mac(key, text):
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).hexdigest()


class KeyRing:
    def __init__(self, active, keys):
        self.active, self._keys = active, keys

    def ids(self):
        return list(self._keys)

    def verifier(self, kid):
        """Proves later that the same key is configured, without storing it."""
        return _mac(self._keys[kid], "qisha-ml/learner-ref/verify")

    def keyed(self, kid, tenant, unkeyed):
        if kid not in self._keys:
            raise Refused(UNAVAILABLE)
        tenant_key = bytes.fromhex(_mac(self._keys[kid], "qisha-ml/learner-ref/v1|" + tenant))
        return "%s:%s:%s" % (unkeyed.split(":")[0] + "1", kid, _mac(tenant_key, unkeyed))


def load(path):
    if not path:
        return None
    try:
        if os.name == "posix" and os.stat(path).st_mode & 0o077:
            raise Refused("learner_ref_key_file_readable_by_others")
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        keys = {k: bytes.fromhex(v) for k, v in doc["keys"].items()}
        active = doc["active"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused(UNAVAILABLE) from None
    if active not in keys or not all(SAFE.match(k) and len(v) >= 32 for k, v in keys.items()):
        raise Refused(UNAVAILABLE)
    return KeyRing(active, keys)


def provision(path, kid, previous=None):
    """Explicit operator action, the only place a key is ever generated. Writes a NEW file (the previous keys plus the new one, which becomes active); an existing file or
    key id is refused, so a key that references depend on cannot be replaced."""
    if not SAFE.match(kid):
        raise Refused(UNAVAILABLE)
    keys = {}
    if previous:
        load(previous)  # must be a valid ring
        with open(previous, encoding="utf-8") as f:
            keys = json.load(f)["keys"]
    if kid in keys:
        raise Refused("learner_ref_key_id_exists")
    keys[kid] = os.urandom(32).hex()
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise Refused("learner_ref_key_file_exists") from None
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"active": kid, "keys": keys}, f)
