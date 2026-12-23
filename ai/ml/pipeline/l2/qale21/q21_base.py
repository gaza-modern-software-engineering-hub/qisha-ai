"""v1.21 QALE base layer: errors, canonical hashing, safe file store, trusted tenant contexts, hash-chained events. Standard library only.

LOCAL PROTOTYPE ISOLATION (not production security): the tenant is taken ONLY from a context signed by the platform instance; no request argument can choose another tenant.
Every path component is validated, every existing component must not be a symbolic link or junction, and the resolved path must stay inside the root. Every stored file is
bound to its content hash and verified on load. A process that holds the platform object or the data directory can bypass all of this: re-verify in the real deployment."""
import hashlib
import hmac
import json
import math
import os
import re
import threading
import uuid

VERSION = "qale21/1"
MODE = "SYNTHETIC_PROTOTYPE_NOT_PRODUCTION"
EVIDENCE_CLASS = "SIMULATED"
CROSS_TENANT_LEARNING = False       # no code path accepts another tenant's rows
AUTOMATIC_ACTIVATION = False        # no code path activates a model without a reviewer
SAFE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")
ROLES = ("institution_requester", "institution_reviewer", "platform_reviewer")


class Denied(Exception):
    """Tenant boundary or authorisation violation (denied and audited)."""


class Refused(ValueError):
    """A request that fails a validity gate."""


def stable(o):
    if isinstance(o, float):
        if not math.isfinite(o):
            raise Refused("non_finite_number")
        return float("%.9g" % o)
    if isinstance(o, dict):
        return {str(k): stable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [stable(v) for v in o]
    return o


def canon(o):
    return json.dumps(stable(o), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha(o):
    return hashlib.sha256(canon(o).encode("utf-8")).hexdigest()


def safe_id(x, what="id"):
    if not isinstance(x, str) or not SAFE.match(x):
        raise Refused("%s_invalid" % what)
    return x


def is_link(p):
    if os.path.islink(p):
        return True
    j = getattr(os.path, "isjunction", None)
    return bool(j and j(p))


class FileStore:
    """Atomic, hash-bound JSON files under one root."""

    def __init__(self, root):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)
        if is_link(self.root):
            raise Denied("root_is_a_link")
        self._real = os.path.realpath(self.root)

    def path(self, *parts):
        for p in parts:
            if not isinstance(p, str) or not SAFE.match(p):
                raise Denied("path_component_invalid")
        cur = self.root
        for p in parts:
            cur = os.path.join(cur, p)
            if os.path.lexists(cur) and is_link(cur):
                raise Denied("path_is_a_link")
        real = os.path.realpath(cur)
        if os.path.commonpath([real, self._real]) != self._real:
            raise Denied("path_escapes_root")
        return cur

    def exists(self, *parts):
        return os.path.exists(self.path(*parts))

    def write(self, parts, obj, exclusive=False):
        p = self.path(*parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        text = canon({"payload": obj, "payload_sha256": sha(obj)}) + "\n"
        if exclusive:  # existence is the atomic claim; a half-written file reads as altered, which is the fail-safe outcome
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            return p
        tmp = p + ".tmp-" + uuid.uuid4().hex
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        return p

    def read(self, parts, default=None, required=False):
        p = self.path(*parts)
        if not os.path.exists(p):
            if required:
                raise Refused("missing:" + "/".join(parts[-2:]))
            return default
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            ok = isinstance(doc, dict) and set(doc) == {"payload", "payload_sha256"} and doc["payload_sha256"] == sha(doc["payload"])
        except (OSError, ValueError, TypeError, Refused):
            ok = False
        if not ok:
            raise Refused("file_altered_or_corrupt:" + parts[-1])
        return doc["payload"]

    def names(self, *parts):
        p = self.path(*parts)
        if not os.path.isdir(p):
            return []
        return sorted(n for n in os.listdir(p) if SAFE.match(n) and ".tmp-" not in n)


class Ctx:
    """Immutable authenticated tenant context. Only Platform.issue_context creates a valid one."""
    __slots__ = ("tenant", "principal", "roles", "_sig")

    def __init__(self, tenant, principal, roles, sig):
        for k, v in (("tenant", tenant), ("principal", principal), ("roles", tuple(roles)), ("_sig", sig)):
            object.__setattr__(self, k, v)

    def __setattr__(self, *a):
        raise AttributeError("context_is_immutable")

    def __delattr__(self, *a):
        raise AttributeError("context_is_immutable")


class Signer:
    def __init__(self, secret):
        self._secret = secret

    def sign(self, tenant, principal, roles):
        return hmac.new(self._secret, canon([tenant, principal, sorted(roles)]).encode("utf-8"), hashlib.sha256).hexdigest()

    def verify(self, ctx):
        return isinstance(ctx, Ctx) and hmac.compare_digest(ctx._sig, self.sign(ctx.tenant, ctx.principal, ctx.roles))


class Locks:
    def __init__(self):
        self._g = threading.Lock()
        self._l = {}

    def get(self, tenant):
        with self._g:
            return self._l.setdefault(tenant, threading.RLock())


def chain_append(store, tenant, etype, **fields):
    """Append one hash-chained event (one file per event, so an append is a single atomic file creation)."""
    names = store.names("tenants", tenant, "events")
    seq = len(names)
    prev = store.read(("tenants", tenant, "events", names[-1]), required=True)["entry_sha256"] if names else "0" * 64
    body = dict(fields, seq=seq, type=etype, prev=prev)
    store.write(("tenants", tenant, "events", "e%08d.json" % seq), dict(body, entry_sha256=sha(body)), exclusive=True)
    return seq


def chain_verify(store, tenant):
    prev = "0" * 64
    for n, name in enumerate(store.names("tenants", tenant, "events")):
        try:
            e = store.read(("tenants", tenant, "events", name), required=True)
        except Refused:
            return False
        body = {k: v for k, v in e.items() if k != "entry_sha256"}
        if name != "e%08d.json" % n or e["seq"] != n or e["prev"] != prev or sha(body) != e["entry_sha256"]:
            return False
        prev = e["entry_sha256"]
    return True
