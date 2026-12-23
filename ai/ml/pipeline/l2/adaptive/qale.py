"""QISHA Adaptive Learning Engine (QALE) - LOCAL SYNTHETIC PROTOTYPE (v1.11). Standard library only; reuses pipeline/l2/training (models, evaluate).
Authorized scope (Q1/Q2, recorded 2026-12-06 as chat-asserted and unsigned): fictional tenants and synthetic data ONLY. Every approval is SIMULATED and never
authorizes production operation; there is no production mode, no network, no deployment. Cross-tenant learning (QALE-015) is DISABLED and has no code path.

v1.10 hardening (QA-19-01..05):
* Tenant boundary: calls carry an authenticated TenantContext issued by the platform (never a request-supplied string); a request tenant that differs is denied
  and audited. Every tenant directory must be a plain directory (no symbolic link, junction or reparse point), must resolve to exactly root/tenants/<id>,
  and must carry an identity file bound to the platform root and that tenant. Every path inside it is checked again on each access. Registry, batches, events,
  records, manifests and model artifacts are bound to their tenant and verified on load. The checks fail closed. Hard links and OS-account separation are NOT
  detectable here: this is not OS-level or production isolation and must be re-verified in the real deployment environment.
* Temporal partitions: development cohort = labels observed by dev_cutoff; evaluation cohort = predictions made at/after eval_from with labels observed by
  eval_to; learners present in development are excluded from evaluation; features must be available at the prediction tick; labels must be mature, observed
  after the prediction and never model output.
* Independent evaluation: each candidate is frozen (manifest, configuration, event) before its evaluation cohort is claimed; a cohort is single-use (exclusive
  marker + registry), later cohorts must start after every consumed one and share no record with it; candidate and current model are compared on the same
  cohort; too little fresh evaluation data DEFERS promotion and the current model stays.
* Provenance: content-addressed manifests bind tenant, full canonical record contents, source schemas, dataset version, partition, rights context and
  training configuration to every candidate; altered content under unchanged ids is detected.
* Readiness is computed per batch (dataset id) or explicitly per tenant.

v1.11 hardening (QA-20-01..04):
* QA-20-01 evaluation reservations: before an evaluation cohort is touched, its record ids and window are RESERVED in a persistent, atomically written reservation
  under a per-tenant exclusive lock. Every reservation (reserved, completed or interrupted) consumes its records and window for good: a later window must start
  after it and share no record with it, whatever its boundaries. An interrupted run is reconciled (never released) by `recover_evaluations`.
* QA-20-02 tenant context integrity: the authenticated context is immutable and carries a platform signature over (tenant, principal, roles); every call
  re-verifies the signature and the principal registry. Reviewer and requester roles come ONLY from the authenticated principal, never from a request argument.
* QA-20-03 source provenance: a record is accepted only if its source (schema id, version, mapping hash) matches a mapping registered for the tenant whose stored
  content still hashes to the registered value; altered or unregistered mappings are refused at ingestion and at training time.
* QA-20-04: values are stored and hashed with floats rounded to 9 significant digits (deterministic across platforms barring rounding-boundary cases).

v1.12 hardening (QA-21 / A-01..A-09):
* A-01 mappings are refused when a source field is a structural/label column or its name suggests an outcome, final result, maturity flag, label or future value.
* A-02 approval re-verifies the stored independent evaluation decision (hash, candidate, manifests, configuration, verdict) before anything is activated.
* A-03 rights are fail-closed per batch (missing, corrupt, expired or revoked rights make the data unusable and the model unavailable); no prediction with unverifiable lineage.
* A-04 every write is an atomic write through a unique O_EXCL temp file; link destinations are refused.
* A-05 exactly one ACTIVE model per tenant (invariant re-checked), stale candidates and stale rollbacks refused, the training-request view follows the version state.
* A-06 late-arriving outcomes: immutable feature snapshots plus an append-only, versioned outcome ledger (temporal join, idempotent, corrections, revocation).
* A-07 the complete adaptation policy is frozen in immutable evidence on first use; a different policy is refused.
* A-09 availability is MODEL_UNAVAILABLE whenever the active model's integrity or lineage cannot be verified.
This is a prototype boundary, not production security: a process holding the platform object or the data directory can bypass it; see the handover."""
import copy
import hashlib
import hmac
import json
import math
import os
import random
import re
import sys
import threading
import time

_T = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "training")
sys.path.insert(0, _T)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evaluate as ev  # noqa: E402
import models  # noqa: E402
import institution_adapter as adp  # noqa: E402
import strategy as strat  # noqa: E402

VERSION = "qale-prototype/4"
MODE = "SYNTHETIC_PROTOTYPE_NOT_PRODUCTION"
CROSS_TENANT_LEARNING = False  # QALE-015: disabled; no API accepts another tenant's rows
RIGHTS_CONTEXT = "SYNTHETIC_ONLY_NO_REAL_DATA_RIGHTS"
RECORD_SCHEMA = "qale-record/2"
TENANT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
FEATURES = tuple(sorted(adp.CANONICAL))
RECORD_KEYS = {"tenant_id", "record_id", "learner_key", "period", "features_as_of", "label_observed_tick", "features", "label", "label_source", "label_mature", "source"}
SOURCE_KEYS = {"schema_id", "schema_version", "mapping_sha256"}
STORED_EXTRA = ("batch_id", "content_sha256")
REVIEW_ROLES = ("institution_reviewer", "platform_reviewer")
REQUESTER_ROLE = "institution_requester"
ROLES = (REQUESTER_ROLE,) + REVIEW_ROLES
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
FLOAT_DIGITS = 9
LOCK_STALE_SECONDS = 600.0
LOCK_WAIT_SECONDS = 30.0
PATH_CHECK_ATTEMPTS = 10
REVOCATION_REASONS = ("RIGHTS_WITHDRAWN", "CONSENT_WITHDRAWN", "DATA_QUALITY_RECALL")
POLICY_KEYS = {"min_labelled", "min_positives", "min_negatives", "min_new_mature_labels", "min_eval_labelled", "min_eval_positives", "min_eval_negatives", "max_unknown_rate",
               "promotion_min_ap_gain", "drift_psi_threshold", "grid", "calibration", "threshold_policy", "seed", "k_folds", "bootstrap_resamples", "bootstrap_tail"}
PARTITION_KEYS = {"dev_cutoff", "eval_from", "eval_to"}
OUTCOME_KEYS = {"tenant_id", "record_id", "version", "status", "label", "label_source", "label_observed_tick", "label_mature"}
OUTCOME_STATUS = ("VALID", "REVOKED")
OUTCOME_STORED_EXTRA = ("batch_id", "content_sha256")
DEFERRED = "DEFERRED_INSUFFICIENT_EVALUATION_DATA"


class Denied(Exception):
    """Tenant boundary violation (denied and audited)."""


class Refused(ValueError):
    pass


class EvaluationReuse(Refused):
    """The requested evaluation cohort or window overlaps one that was already consumed (completed, interrupted or reserved)."""


def stable(o):
    """Floats rounded to FLOAT_DIGITS significant digits (recursively). Stored values and hashes use this form so another platform's last-digit differences do not change them."""
    if isinstance(o, float):
        return float(format(o, ".%dg" % FLOAT_DIGITS)) if math.isfinite(o) else o
    if isinstance(o, dict):
        return {k: stable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [stable(v) for v in o]
    return o


def canon(o):
    return json.dumps(stable(o), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(o):
    return hashlib.sha256(canon(o).encode("utf-8")).hexdigest()


def _h(*parts):
    return int(hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest(), 16)


def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _is_link(path):
    """Symbolic link, junction or any other reparse point."""
    if os.path.islink(path):
        return True
    if hasattr(os.path, "isjunction") and os.path.isjunction(path):
        return True
    try:
        return bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class FrozenDict(dict):
    """v1.13 (deep freeze): a dict that refuses every mutation. Equal to, and serialised like, an ordinary dict."""
    def _no(self, *a, **k):
        raise TypeError("policy_is_frozen")
    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = _no

    def __deepcopy__(self, memo):
        return {k: copy.deepcopy(v, memo) for k, v in self.items()}

    def __reduce__(self):
        return (dict, (dict(self),))


class FrozenList(list):
    def _no(self, *a, **k):
        raise TypeError("policy_is_frozen")
    __setitem__ = __delitem__ = __iadd__ = __imul__ = append = extend = insert = pop = remove = clear = sort = reverse = _no

    def __deepcopy__(self, memo):
        return [copy.deepcopy(v, memo) for v in self]

    def __reduce__(self):
        return (list, (list(self),))


def deep_freeze(o):
    if isinstance(o, dict):
        return FrozenDict({k: deep_freeze(v) for k, v in o.items()})
    if isinstance(o, (list, tuple)):
        return FrozenList(deep_freeze(v) for v in o)
    return o


def check_policy(p):
    if not isinstance(p, dict) or set(p) != POLICY_KEYS:
        raise Refused("policy_fields")
    ints = ("min_labelled", "min_positives", "min_negatives", "min_new_mature_labels", "min_eval_labelled", "min_eval_positives", "min_eval_negatives", "seed", "k_folds", "bootstrap_resamples")
    if any(not _int(p[k]) or p[k] < 0 for k in ints) or p["k_folds"] < 2 or p["bootstrap_resamples"] < 1:
        raise Refused("policy_integers")
    nums = ("max_unknown_rate", "promotion_min_ap_gain", "drift_psi_threshold", "bootstrap_tail")
    if any(not ev._num(p[k]) or p[k] < 0 for k in nums) or not 0 < p["bootstrap_tail"] < 0.5 or p["max_unknown_rate"] > 1:
        raise Refused("policy_numbers")
    if p["calibration"] not in ("none", "platt") or p["threshold_policy"] not in models.THRESHOLD_POLICIES or not isinstance(p["grid"], dict) or not p["grid"]:
        raise Refused("policy_model_settings")
    return p


def check_partition(p):
    if not isinstance(p, dict) or set(p) != PARTITION_KEYS or any(not _int(p[k]) or p[k] < 0 for k in PARTITION_KEYS):
        raise Refused("partition_fields")
    if not p["dev_cutoff"] < p["eval_from"] <= p["eval_to"]:
        raise Refused("partition_order_invalid")  # development must end strictly before the evaluation cohort starts
    return {k: p[k] for k in sorted(PARTITION_KEYS)}


class TenantContext:
    """Authenticated context. Issued only by Platform.authenticate; immutable; carries a platform signature over (tenant, principal, roles) that is re-verified on
    every call, so replacing any field (even by bypassing __setattr__) is detected and denied. It cannot be built from request input."""
    __slots__ = ("_tenant", "_principal", "_roles", "_sig", "_key")

    def __init__(self, tenant, principal, roles, sig, key):
        for n, v in (("_tenant", tenant), ("_principal", principal), ("_roles", tuple(roles)), ("_sig", sig), ("_key", key)):
            object.__setattr__(self, n, v)

    def __setattr__(self, name, value):
        raise Denied("context_is_immutable")

    def __delattr__(self, name):
        raise Denied("context_is_immutable")

    tenant = property(lambda self: self._tenant)
    principal = property(lambda self: self._principal)
    roles = property(lambda self: self._roles)


class _Lock:
    """Exclusive lock file (O_EXCL) serialising mutations of one tenant, across threads and processes. A lock older than LOCK_STALE_SECONDS belongs to a dead holder
    and is removed. Not re-entrant."""

    def __init__(self, path):
        self.path = path

    def __enter__(self):
        end = time.monotonic() + LOCK_WAIT_SECONDS
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode("ascii"))
                os.close(fd)
                return self
            except (FileExistsError, PermissionError):  # PermissionError: Windows, while the previous holder's lock file is still being deleted
                try:
                    if time.time() - os.path.getmtime(self.path) > LOCK_STALE_SECONDS:
                        os.unlink(self.path)
                        continue
                except OSError:
                    pass
                if time.monotonic() > end:
                    raise Refused("tenant_busy") from None
                time.sleep(0.005)

    def __exit__(self, *exc):
        try:
            os.unlink(self.path)
        except OSError:
            pass
        return False


class Platform:
    """Tenant-scoped local platform. One instance = one data root. `policy` is the owner-supplied policy (SYNTHETIC_CONFIG in demos)."""

    def __init__(self, root, policy, mode=MODE, nonce=None):
        if mode != MODE:
            raise Refused("only_the_synthetic_prototype_mode_exists")
        self.root = os.path.abspath(root)
        self.policy = deep_freeze(json.loads(json.dumps(check_policy(policy))))  # a private, deeply immutable copy: later changes to the caller's object cannot reach it
        self._key = object()
        self._secret = os.urandom(32)  # per-instance signing key of authenticated contexts; never persisted
        os.makedirs(self.root, exist_ok=True)
        if _is_link(self.root):
            raise Denied("root_is_a_link")
        meta = os.path.join(self.root, "platform.json")
        if not os.path.exists(meta):
            with open(meta, "w", encoding="utf-8", newline="\n") as f:
                f.write(canon({"nonce": os.urandom(16).hex() if nonce is None else str(nonce), "version": VERSION}) + "\n")
        with open(meta, encoding="utf-8") as f:
            self._nonce = json.load(f)["nonce"]
        td = os.path.join(self.root, "tenants")
        os.makedirs(td, exist_ok=True)
        if _is_link(td):
            raise Denied("tenants_dir_is_a_link")
        self._freeze_policy()

    def _freeze_policy(self):
        """A-07: the COMPLETE adaptation policy (every threshold, grid, calibration, threshold policy, seed, fold count, bootstrap setting) is frozen as immutable
        configuration evidence at first use; a different policy against the same data root is refused. Values are owner-supplied (SYNTHETIC_CONFIG in demos): no
        production threshold is invented here."""
        ev_path = os.path.join(self.root, "policy-evidence.json")
        body = {"policy": self.policy, "policy_keys": sorted(POLICY_KEYS), "values_origin": "OWNER_SUPPLIED_SYNTHETIC_CONFIG_NOT_PRODUCTION_THRESHOLDS", "frozen": True}
        doc = dict(body, policy_sha256=sha(self.policy))
        if os.path.exists(ev_path):
            try:
                with open(ev_path, encoding="utf-8") as f:
                    cur = json.load(f)
            except ValueError:
                raise Refused("policy_evidence_corrupt") from None
            if cur != json.loads(canon(doc)):
                raise Refused("policy_differs_from_frozen_evidence")
        else:
            self._write(ev_path, doc)
        self.policy_sha256 = doc["policy_sha256"]

    # ---- platform clock and fail-closed rights (A-03) ------------------------------------------------------------------------------------------
    def set_tick(self, tick):
        """Platform-operator action: the platform clock, a monotone non-decreasing integer tick (rights expiry is judged against it)."""
        if not _int(tick) or tick < 0:
            raise Refused("tick_invalid")
        dest = os.path.join(self.root, "clock.json")
        if os.path.lexists(dest) and _is_link(dest):  # v1.13: refuse BEFORE reading through the link (on POSIX the read used to fail first with clock_corrupt)
            raise Denied("write_target_is_a_link")
        cur = self._tick()
        if cur is not None and tick < cur:
            raise Refused("tick_must_not_decrease")
        self._write(os.path.join(self.root, "clock.json"), {"tick": tick})

    def _tick(self):
        p = os.path.join(self.root, "clock.json")
        if os.path.lexists(p) and _is_link(p):
            raise Denied("store_path_is_a_link")  # a store reached through a link is never read
        if not os.path.exists(p):
            return None
        try:
            with open(p, encoding="utf-8") as f:
                t = json.load(f)["tick"]
        except (ValueError, KeyError, TypeError):
            raise Refused("clock_corrupt") from None
        if not _int(t) or t < 0:
            raise Refused("clock_corrupt")
        return t

    def _rights_problem(self, b):
        """None only when the batch carries intact, unexpired rights evidence. Missing, malformed, wrong-context, expired or clock-less expiring rights all fail closed."""
        r = b.get("rights") if isinstance(b, dict) else None
        if not isinstance(r, dict) or set(r) != {"context", "expires_tick"}:
            return "rights_missing_or_corrupt"
        if r["context"] != RIGHTS_CONTEXT:
            return "rights_context_invalid"
        e = r["expires_tick"]
        if e is None:
            return None
        if not _int(e) or e < 0:
            return "rights_corrupt"
        now = self._tick()
        if now is None:
            return "rights_clock_missing"
        return "rights_expired" if now >= e else None

    # ---- tenant registry and authentication (synthetic identity provider) -------------------------------------------------------------------------
    def _binding(self, tenant):
        return hashlib.sha256(("tenant-binding|%s|%s" % (self._nonce, tenant)).encode("utf-8")).hexdigest()

    def _credential(self, tenant, principal, roles):
        return hashlib.sha256(("credential|%s|%s|%s|%s" % (self._nonce, tenant, principal, ",".join(roles))).encode("utf-8")).hexdigest()

    def _registered(self):
        p = os.path.join(self.root, "registered.json")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def _principals(self):
        p = os.path.join(self.root, "principals.json")
        if not os.path.exists(p):
            return {}
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def register_tenant(self, tenant_id):
        """Platform-operator action (not a tenant call). Registers the tenant and returns the SYNTHETIC bearer credential of its requester principal
        (role institution_requester only: it can ingest and request training, it can never review, approve, revoke or purge)."""
        if not isinstance(tenant_id, str) or not TENANT_RE.fullmatch(tenant_id):
            raise Refused("tenant_id_invalid")
        reg = self._registered()
        if tenant_id not in reg:
            reg.append(tenant_id)
            self._write(os.path.join(self.root, "registered.json"), sorted(reg))
        self._ensure_dir(tenant_id)
        return self.issue_credential(tenant_id, tenant_id + ":requester", (REQUESTER_ROLE,))

    def issue_credential(self, tenant_id, principal_id, roles):
        """Platform-operator action: bind a principal to ONE tenant and a fixed role set; returns its SYNTHETIC bearer credential. A principal is immutable:
        re-issuing with different roles or another tenant is refused. Roles are never read from a request."""
        if tenant_id not in self._registered():
            raise Refused("tenant_not_registered")
        if not isinstance(principal_id, str) or not PRINCIPAL_RE.fullmatch(principal_id):
            raise Refused("principal_id_invalid")
        if not isinstance(roles, (list, tuple)) or not roles or any(r not in ROLES for r in roles) or len(set(roles)) != len(roles):
            raise Refused("roles_invalid")
        roles = sorted(roles)
        pr = self._principals()
        cur = pr.get(principal_id)
        if cur is not None and (cur["tenant"] != tenant_id or cur["roles"] != roles):
            raise Refused("principal_is_immutable")
        pr[principal_id] = {"tenant": tenant_id, "roles": roles}
        self._write(os.path.join(self.root, "principals.json"), pr)
        return self._credential(tenant_id, principal_id, roles)

    def _sign(self, tenant, principal, roles):
        return hmac.new(self._secret, canon(["ctx", tenant, principal, list(roles)]).encode("utf-8"), hashlib.sha256).hexdigest()

    def authenticate(self, token):
        if isinstance(token, str):
            for pid, e in sorted(self._principals().items()):
                if hmac.compare_digest(token, self._credential(e["tenant"], pid, e["roles"])):
                    return TenantContext(e["tenant"], pid, e["roles"], self._sign(e["tenant"], pid, e["roles"]), self._key)
        self._audit({"event": "AUTHENTICATION_FAILED"})
        raise Denied("authentication_failed")

    # ---- tenant boundary --------------------------------------------------------------------------------------------------------------------
    def _audit(self, entry):
        path = os.path.join(self.root, "platform-audit.jsonl")
        if os.path.lexists(path) and _is_link(path):
            raise Denied("audit_log_is_a_link")
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(canon(entry) + "\n")

    def _ensure_dir(self, tenant):
        """Create (first use) or verify the tenant directory identity. Fail closed on any anomaly."""
        base = os.path.join(self.root, "tenants")
        if _is_link(base) or not _same(os.path.realpath(base), os.path.join(os.path.realpath(self.root), "tenants")):
            self._audit({"event": "TENANTS_DIR_ANOMALY_DENIED"})
            raise Denied("tenants_dir_anomaly")
        d = os.path.join(base, tenant)
        idf = os.path.join(d, "tenant.json")
        if os.path.lexists(d):
            if _is_link(d) or not os.path.isdir(d) or not _same(os.path.realpath(d), os.path.join(os.path.realpath(base), tenant)):
                self._audit({"event": "TENANT_DIR_LINK_OR_ESCAPE_DENIED", "tenant": tenant})
                raise Denied("tenant_dir_is_a_link_or_escapes")
            try:
                if _is_link(idf):
                    raise ValueError
                with open(idf, encoding="utf-8") as f:
                    ident = json.load(f)
            except (OSError, ValueError):
                self._audit({"event": "TENANT_IDENTITY_MISSING_DENIED", "tenant": tenant})
                raise Denied("tenant_identity_missing") from None
            if ident != {"tenant_id": tenant, "binding": self._binding(tenant)}:
                self._audit({"event": "TENANT_IDENTITY_MISMATCH_DENIED", "tenant": tenant})
                raise Denied("tenant_identity_mismatch")
        else:
            os.makedirs(d)
            self._write(idf, {"tenant_id": tenant, "binding": self._binding(tenant)})
        return d

    def _scope(self, ctx, tenant_id):
        if not isinstance(ctx, TenantContext) or ctx._key is not self._key or not isinstance(ctx._tenant, str) or not TENANT_RE.fullmatch(ctx._tenant):
            self._audit({"event": "NOT_AUTHENTICATED_DENIED"})
            raise Denied("not_authenticated")
        if not isinstance(ctx._principal, str) or not isinstance(ctx._roles, tuple) or not hmac.compare_digest(str(ctx._sig), self._sign(ctx._tenant, ctx._principal, ctx._roles)):
            self._audit({"event": "CONTEXT_TAMPERED_DENIED"})
            raise Denied("context_tampered")
        ent = self._principals().get(ctx._principal)
        if ent is None or ent["tenant"] != ctx._tenant or tuple(ent["roles"]) != ctx._roles:
            self._audit({"event": "PRINCIPAL_NOT_CURRENT_DENIED"})
            raise Denied("principal_not_current")
        if not isinstance(tenant_id, str) or not TENANT_RE.fullmatch(tenant_id):
            self._audit({"event": "TENANT_ID_INVALID_DENIED"})
            raise Denied("tenant_id_invalid")
        if ctx.tenant != tenant_id:
            self._audit({"event": "TENANT_MISMATCH_DENIED", "authenticated": ctx.tenant, "requested": tenant_id})
            raise Denied("tenant_mismatch")
        if tenant_id not in self._registered():
            self._audit({"event": "TENANT_NOT_REGISTERED_DENIED", "tenant": tenant_id})
            raise Denied("tenant_not_registered")
        return self._ensure_dir(tenant_id)

    def _role(self, ctx, allowed):
        """The acting role comes ONLY from the authenticated principal's roles (first match in the order of `allowed`)."""
        for r in allowed:
            if r in ctx._roles:
                return r
        self._audit({"event": "ROLE_NOT_PERMITTED_DENIED", "principal": ctx._principal, "needed": list(allowed)})
        raise Denied("role_not_permitted")

    def _lock(self, d):
        return _Lock(self._p(d, "tenant.lock"))

    def _p(self, d, *parts):
        """A path inside the tenant directory: no component may be a link, nothing may resolve outside the directory."""
        p = d
        for part in parts:
            if not isinstance(part, str) or part in ("", ".", "..") or "/" in part or "\\" in part or ":" in part:
                raise Denied("path_component_invalid")
            p = os.path.join(p, part)
            if os.path.lexists(p) and _is_link(p):
                self._audit({"event": "LINK_INSIDE_TENANT_DIR_DENIED"})
                raise Denied("link_inside_tenant_dir")
        # v1.14: on Windows a file being deleted by another thread (the tenant lock) cannot be opened for resolution, and realpath then returns another spelling of
        # the same path. Re-check a bounded number of times; a real escape stays outside on every attempt and is denied.
        for attempt in range(PATH_CHECK_ATTEMPTS):
            base = os.path.normcase(os.path.realpath(d))
            rp = os.path.normcase(os.path.realpath(p))
            if rp == base or rp.startswith(base + os.sep):
                return p
            time.sleep(0.002 * (attempt + 1))
        self._audit({"event": "PATH_ESCAPE_DENIED"})
        raise Denied("path_escape")

    @staticmethod
    def _atomic(path, data):
        """Atomic replace through a UNIQUE temp file created O_EXCL (no predictable temp name to pre-plant a link on), fsynced, then renamed over the target.
        A destination that is a symbolic link / junction is refused. The temp file is removed on failure."""
        if os.path.lexists(path) and _is_link(path):
            raise Denied("write_target_is_a_link")
        tmp = "%s.%s.tmp" % (path, os.urandom(8).hex())
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp, flags)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def _write(path, obj):
        Platform._atomic(path, (canon(obj) + chr(10)).encode("utf-8"))

    def _doc(self, d, tenant, name, default):
        """A tenant JSON document, verified to belong to this tenant."""
        p = self._p(d, name)
        if not os.path.exists(p):
            return dict(default, tenant_id=tenant)
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
        except ValueError:
            self._audit({"event": "TENANT_DOCUMENT_CORRUPT_DENIED", "document": name})
            raise Refused("store_corrupt:" + name) from None
        if not isinstance(doc, dict) or doc.get("tenant_id") != tenant:
            self._audit({"event": "TENANT_BINDING_VIOLATION_DENIED", "document": name})
            raise Denied("tenant_binding_" + name)
        return doc

    def _save(self, d, name, doc):
        self._write(self._p(d, name), doc)

    def _jsonl(self, d, tenant, name):
        p = self._p(d, name)
        if not os.path.exists(p):
            return []
        try:
            with open(p, encoding="utf-8") as f:
                rows = [json.loads(x) for x in f if x.strip()]
        except ValueError:
            self._audit({"event": "TENANT_DOCUMENT_CORRUPT_DENIED", "document": name})
            raise Refused("store_corrupt:" + name) from None
        for r in rows:
            if not isinstance(r, dict) or r.get("tenant_id") != tenant:
                self._audit({"event": "TENANT_BINDING_VIOLATION_DENIED", "document": name})
                raise Denied("tenant_binding_" + name)
        return rows

    # ---- records (content hashed) ---------------------------------------------------------------------------------------------------------
    @staticmethod
    def _body(r):
        return {k: v for k, v in r.items() if k not in STORED_EXTRA}

    def _records(self, d, tenant):
        rows = self._jsonl(d, tenant, "records.jsonl")
        for r in rows:
            if r.get("content_sha256") != sha(self._body(r)) or self._record_problem(self._body(r), None) is not None:
                raise Refused("record_store_altered")  # content no longer matches its recorded hash, or a stored record violates the schema/label rules
        return rows

    def _tombstones(self, d, tenant):
        return self._jsonl(d, tenant, "tombstones.jsonl")

    def _hash_index(self, d, tenant):
        idx = {r["record_id"]: (r["content_sha256"], r["batch_id"]) for r in self._records(d, tenant)}
        for t in self._tombstones(d, tenant):
            idx[t["record_id"]] = (t["content_sha256"], t["batch_id"])
        return idx

    def _batches(self, d, tenant):
        return self._doc(d, tenant, "batches.json", {"batches": {}})

    # ---- events (hash chained, tenant bound, no learner identifiers) -----------------------------------------------------------------------------
    def _event(self, d, tenant, typ, version=None, actor="system", **extra):
        path = self._p(d, "events.jsonl")
        prev, seq = "0" * 64, 0
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                last = [json.loads(x) for x in f if x.strip()][-1]
            prev, seq = last["entry_sha256"], last["seq"] + 1
        e = {"tenant_id": tenant, "seq": seq, "type": typ, "model_version": version, "actor_role": actor, "prev": prev}
        e.update(extra)
        e["entry_sha256"] = sha(e)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(canon(e) + "\n")
        return seq

    def _embedded_tenant(self, ctx, tenant_id, items):
        """v1.14: a body item that names a tenant must name the authenticated one; otherwise the whole request is denied and audited."""
        if isinstance(items, list) and any(isinstance(x, dict) and "tenant_id" in x and x["tenant_id"] != tenant_id for x in items):
            self._audit({"event": "BODY_FOREIGN_TENANT_DENIED", "authenticated": ctx.tenant})
            raise Denied("record_tenant_mismatch")

    # ---- 1. source mapping ------------------------------------------------------------------------------------------------------------------
    def register_source_mapping(self, ctx, tenant_id, mapping):
        """Versioned, immutable per (schema_id, schema_version). Returns the compatibility verdict; incompatible fields stay UNMAPPED (feature unknown)."""
        d = self._scope(ctx, tenant_id)
        self._role(ctx, (REQUESTER_ROLE,))
        try:
            v = adp.validate_mapping(mapping)
        except adp.MappingRefused as err:
            raise Refused("mapping_refused:" + str(err)) from err
        with self._lock(d):
            doc = self._doc(d, tenant_id, "mappings.json", {"mappings": {}})
            key = "%s@%d" % (mapping["schema_id"], mapping["schema_version"])
            if key in doc["mappings"] and doc["mappings"][key]["mapping_sha256"] != v["mapping_sha256"]:
                raise Refused("mapping_version_immutable")
            if key in doc["mappings"] and key in self._mapping_problems(doc):
                raise Refused("registered_mapping_altered")  # an altered registered entry is never silently replaced
            doc["mappings"][key] = {"mapping": mapping, "mapping_sha256": v["mapping_sha256"], "unmapped": v["unmapped"], "registry_version": v["registry_version"]}
            self._save(d, "mappings.json", doc)
        return {"schema": key, "mapping_sha256": v["mapping_sha256"], "mapped": sorted(x["canonical"] for x in v["mapped"].values()), "unmapped": v["unmapped"]}

    @staticmethod
    def _mapping_problems(doc):
        """{key: reason} for every registered mapping whose stored content no longer matches its registered identity or hash."""
        bad = {}
        for key, e in doc["mappings"].items():
            try:
                v = adp.validate_mapping(e["mapping"])
                m = e["mapping"]
                if key != "%s@%d" % (m["schema_id"], m["schema_version"]) or v["mapping_sha256"] != e["mapping_sha256"]:
                    bad[key] = "mapping_altered"
            except (adp.MappingRefused, KeyError, TypeError):
                bad[key] = "mapping_altered"
        return bad

    def _source_registry(self, d, tenant):
        """{(schema_id, schema_version): mapping_sha256} of the INTACT registered mappings, plus the set of altered ones."""
        doc = self._doc(d, tenant, "mappings.json", {"mappings": {}})
        bad = self._mapping_problems(doc)
        ok = {(e["mapping"]["schema_id"], e["mapping"]["schema_version"]): e["mapping_sha256"] for k, e in doc["mappings"].items() if k not in bad}
        altered = set()
        for k in bad:
            sid, _, ver = k.rpartition("@")
            altered.add((sid, int(ver) if ver.isdigit() else ver))
        return ok, altered

    def _source_problem(self, src, ok, altered):
        key = (src["schema_id"], src["schema_version"])
        if key in altered:
            return "source_mapping_altered"
        if key not in ok:
            return "source_mapping_unregistered"
        if ok[key] != src["mapping_sha256"]:
            return "source_mapping_hash_mismatch"
        return None

    def ingest_source(self, ctx, tenant_id, batch_id, schema_id, schema_version, rows, rights_expires_tick=None):
        d = self._scope(ctx, tenant_id)
        self._role(ctx, (REQUESTER_ROLE,))
        with self._lock(d):
            doc = self._doc(d, tenant_id, "mappings.json", {"mappings": {}})
            key = "%s@%s" % (schema_id, schema_version)
            m = doc["mappings"].get(key)
            if m is None:
                raise Refused("mapping_not_registered")
            if key in self._mapping_problems(doc):
                raise Refused("mapping_altered")
            if not isinstance(rows, list):
                raise Refused("batch_malformed")
            self._embedded_tenant(ctx, tenant_id, rows)
            recs, bad = adp.map_rows(tenant_id, m["mapping"], rows, salt=self._nonce)
            out = self._ingest(d, ctx, tenant_id, batch_id, recs, source_rejected=bad, rights_expires_tick=rights_expires_tick)
        out["unmapped_features"] = m["unmapped"]
        return out

    # ---- 2. ingestion and validation ----------------------------------------------------------------------------------------------------------
    def ingest(self, ctx, tenant_id, batch_id, records, source_rejected=None, rights_expires_tick=None):
        """Direct ingestion of canonical records. Every record's source (schema, version, mapping hash) must match an intact mapping registered for this tenant."""
        d = self._scope(ctx, tenant_id)
        self._role(ctx, (REQUESTER_ROLE,))
        with self._lock(d):
            return self._ingest(d, ctx, tenant_id, batch_id, records, source_rejected, rights_expires_tick)

    def _ingest(self, d, ctx, tenant_id, batch_id, records, source_rejected=None, rights_expires_tick=None):
        if rights_expires_tick is not None and (not _int(rights_expires_tick) or rights_expires_tick < 0):
            raise Refused("rights_expiry_invalid")
        if not isinstance(batch_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", batch_id) or not isinstance(records, list):
            raise Refused("batch_malformed")
        if any(isinstance(r, dict) and r.get("tenant_id") != tenant_id for r in records):  # a mixed batch is denied wholesale
            self._audit({"event": "BATCH_FOREIGN_TENANT_RECORD_DENIED", "authenticated": ctx.tenant})
            raise Denied("record_tenant_mismatch")
        bdoc = self._batches(d, tenant_id)
        if batch_id in bdoc["batches"]:
            raise Refused("batch_already_ingested")
        index = self._hash_index(d, tenant_id)
        rejected, ok, dup = dict(source_rejected or {}), [], 0
        rejected_total = sum(rejected.values())
        seen = {}
        logical = {}  # v1.13: one logical learner/period/as-of snapshot exists once per tenant whatever source schema delivered it
        for sr in self._records(d, tenant_id):
            logical.setdefault(self._logical_key(sr), (sr["record_id"], sr["content_sha256"], self._logical_content(sr)))
        src_ok, src_altered = self._source_registry(d, tenant_id)
        for r in records:
            why = self._record_problem(r, None)
            if why is None:
                why = self._source_problem(r["source"], src_ok, src_altered)
            if why:
                rejected[why] = rejected.get(why, 0) + 1
                rejected_total += 1
                continue
            h = sha(r)
            prior = index.get(r["record_id"], (seen.get(r["record_id"]),))[0]
            if prior is not None:
                if prior == h:
                    dup += 1  # identical re-delivery: counted, not stored again
                else:
                    rejected["conflicting_record"] = rejected.get("conflicting_record", 0) + 1  # same id, different content: never overwritten
                    rejected_total += 1
                continue
            lk = self._logical_key(r)
            if lk in logical and logical[lk][0] != r["record_id"]:
                kind = "duplicate_logical_snapshot" if logical[lk][2] == self._logical_content(r) else "conflicting_logical_snapshot"
                rejected[kind] = rejected.get(kind, 0) + 1
                rejected_total += 1
                continue
            logical[lk] = (r["record_id"], h, self._logical_content(r))
            seen[r["record_id"]] = h
            ok.append(dict(r, batch_id=batch_id, content_sha256=h))
        with open(self._p(d, "records.jsonl"), "a", encoding="utf-8", newline="\n") as f:
            for r in ok:
                f.write(canon(r) + "\n")
        hashes = sorted([r["record_id"], r["content_sha256"]] for r in ok)
        bman = sha({"tenant_id": tenant_id, "batch_id": batch_id, "records": hashes})
        bdoc["batches"][batch_id] = {"received": len(records) + sum((source_rejected or {}).values()), "accepted": len(ok), "duplicate_identical": dup, "rejected": rejected,
                                     "rejected_total": rejected_total, "batch_manifest_sha256": bman, "revoked": None, "purged": 0, "rights_context": RIGHTS_CONTEXT,
                                     "rights": {"context": RIGHTS_CONTEXT, "expires_tick": rights_expires_tick}}
        self._save(d, "batches.json", bdoc)
        self._event(d, tenant_id, "DATASET_RECEIVED", batch=batch_id)
        b = bdoc["batches"][batch_id]
        return {"dataset_id": batch_id, "state": "DATA_RECEIVED", "accepted": len(ok), "rejected": rejected, "received": b["received"], "duplicate_identical": dup,
                "dataset_manifest_sha256": bman}

    @staticmethod
    def _logical_key(r):
        return (r["tenant_id"], r["learner_key"], r["period"], r["features_as_of"])

    @staticmethod
    def _logical_content(r):
        return sha({"features": r["features"], "label": r["label"], "label_observed_tick": r["label_observed_tick"]})

    @staticmethod
    def _record_problem(r, _unused):
        if not isinstance(r, dict) or set(r) != RECORD_KEYS:
            return "schema"
        if not isinstance(r["record_id"], str) or not r["record_id"]:
            return "duplicate_or_invalid_record_id"
        if not isinstance(r["learner_key"], str) or not r["learner_key"] or not _int(r["period"]):
            return "schema"
        s = r["source"]
        if not isinstance(s, dict) or set(s) != SOURCE_KEYS or not isinstance(s["schema_id"], str) or not _int(s["schema_version"]) or not isinstance(s["mapping_sha256"], str):
            return "source_provenance_invalid"
        if not _int(r["features_as_of"]) or r["features_as_of"] < 0:
            return "features_as_of_invalid"
        f = r["features"]
        if not isinstance(f, dict) or set(f) != set(FEATURES):
            return "feature_set_not_compatible"
        if any(v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0) for v in f.values()):
            return "feature_value_invalid"  # unknown must be None, never a placeholder zero
        if r["label"] is None:
            return None if r["label_source"] is None and r["label_mature"] in (None, False) and r["label_observed_tick"] is None else "label_metadata_without_label"
        if r["label"] not in (0, 1) or isinstance(r["label"], bool):
            return "label_invalid"
        if r["label_source"] != "observed_outcome":
            return "label_not_observed_outcome"  # model predictions can never become labels
        if r["label_mature"] is not True:
            return "label_not_mature"
        if not _int(r["label_observed_tick"]) or r["label_observed_tick"] <= r["features_as_of"]:
            return "label_not_after_prediction"  # features must be available at prediction time and the outcome must come later
        return None

    # ---- readiness: batch level and tenant level ------------------------------------------------------------------------------------------------
    @staticmethod
    def _quality(rows):
        lab = [r for r in rows if r["label"] is not None]
        pos = sum(1 for r in lab if r["label"] == 1)
        unk = {f: (sum(1 for r in rows if r["features"][f] is None) / len(rows)) if rows else 1.0 for f in FEATURES}
        return {"records": len(rows), "labelled": len(lab), "positives": pos, "negatives": len(lab) - pos, "unknown_rate": unk, "learners": len({r["learner_key"] for r in rows})}

    def _readiness(self, rows, revoked=False, rights=None):
        q, p = self._quality(rows), self.policy
        blocked = revoked or rights is not None
        checks = [("schema", "PASS"), ("feature_target_compatibility", "PASS"),
                  ("dataset_authorization", "FAIL" if blocked else "PASS"),
                  ("mature_label_count", "PASS" if q["labelled"] >= p["min_labelled"] else "FAIL"),
                  ("class_support", "PASS" if q["positives"] >= p["min_positives"] and q["negatives"] >= p["min_negatives"] else "FAIL"),
                  ("unknown_rate", "PASS" if q["records"] and max(q["unknown_rate"].values()) <= p["max_unknown_rate"] else "FAIL")]
        names = {"dataset_authorization": "dataset_revoked" if revoked else "dataset_rights_unverifiable", "mature_label_count": "insufficient_mature_labels", "class_support": "insufficient_class_support", "unknown_rate": "too_many_unknown_values"}
        reasons = [names[c] for c, s in checks if s == "FAIL"]
        return {"ready": not reasons, "checks": [{"check": c, "status": s} for c, s in checks], "blocking_reasons": reasons}, q

    def dataset_readiness(self, ctx, tenant_id, dataset_id):
        """Readiness of THIS batch (dataset version) only, from the records that belong to it."""
        d = self._scope(ctx, tenant_id)
        b = self._batches(d, tenant_id)["batches"].get(dataset_id)
        if b is None:
            raise Refused("dataset_unknown")
        rows = self._with_outcomes(d, tenant_id, [r for r in self._records(d, tenant_id) if r["batch_id"] == dataset_id])
        rep, q = self._readiness(rows, revoked=b["revoked"] is not None, rights=self._rights_problem(b))
        rep.update(dataset_id=dataset_id, scope="BATCH", records=q["records"], dataset_manifest_sha256=b["batch_manifest_sha256"])
        return rep

    def tenant_readiness(self, ctx, tenant_id):
        """Readiness across every NON-REVOKED record of the tenant (explicitly tenant level, never reported as a batch result)."""
        d = self._scope(ctx, tenant_id)
        bat = self._batches(d, tenant_id)["batches"]
        rows = self._with_outcomes(d, tenant_id, [r for r in self._records(d, tenant_id) if bat[r["batch_id"]]["revoked"] is None and self._rights_problem(bat[r["batch_id"]]) is None])
        rep, q = self._readiness(rows)
        rep.update(dataset_id="TENANT", scope="TENANT", records=q["records"], dataset_manifest_sha256=sha({"tenant_id": tenant_id, "batches": sorted(k for k, v in bat.items() if v["revoked"] is None)}))
        return rep

    # ---- 2b. late-arriving outcomes (A-06): immutable feature snapshots + an append-only, versioned outcome ledger -------------------------------------------
    def _outcomes(self, d, tenant):
        rows = self._jsonl(d, tenant, "outcomes.jsonl")
        for o in rows:
            body = {k: v for k, v in o.items() if k not in OUTCOME_STORED_EXTRA}
            if o.get("content_sha256") != sha(body):
                raise Refused("outcome_store_altered")
        return rows

    @staticmethod
    def _latest_outcomes(rows):
        """{record_id: latest-version outcome}. Versions are contiguous from 1 (enforced at ingestion); a later version supersedes the earlier ones."""
        out = {}
        for o in rows:
            cur = out.get(o["record_id"])
            if cur is None or o["version"] > cur["version"]:
                out[o["record_id"]] = o
        return out

    def _with_outcomes(self, d, tenant, rows):
        """Temporal join of snapshots and outcomes. A record's EFFECTIVE label = its latest outcome version (VALID -> that label; REVOKED -> unlabelled); a record
        with no outcome keeps its own inline label. The returned rows are copies; stored snapshots are never modified. Predictions never appear here."""
        latest = self._latest_outcomes(self._outcomes(d, tenant))
        out = []
        for r in rows:
            o = latest.get(r["record_id"])
            if o is None:
                out.append(r)
                continue
            c = dict(r, outcome_version=o["version"], outcome_sha256=o["content_sha256"])
            if o["status"] == "VALID":
                c.update(label=o["label"], label_source=o["label_source"], label_observed_tick=o["label_observed_tick"], label_mature=o["label_mature"])
            else:
                c.update(label=None, label_source=None, label_observed_tick=None, label_mature=None)
            out.append(c)
        return out

    @staticmethod
    def _outcome_problem(o, rec):
        if not isinstance(o, dict) or set(o) != OUTCOME_KEYS:
            return "schema"
        if not isinstance(o["record_id"], str) or not o["record_id"]:
            return "schema"
        if not _int(o["version"]) or o["version"] < 1:
            return "outcome_version_invalid"
        if o["status"] not in OUTCOME_STATUS:
            return "outcome_status_invalid"
        if rec is None:
            return "snapshot_unknown_or_purged"  # an outcome never exists without the immutable snapshot it describes
        if o["status"] == "REVOKED":
            if o["label"] is not None or o["label_source"] is not None or o["label_observed_tick"] is not None or o["label_mature"] not in (None, False):
                return "revoked_outcome_carries_label"
            return None
        if o["label"] not in (0, 1) or isinstance(o["label"], bool):
            return "label_invalid"
        if o["label_source"] != "observed_outcome":
            return "label_not_observed_outcome"  # a model prediction can never become a label
        if o["label_mature"] is not True:
            return "label_not_mature"
        if not _int(o["label_observed_tick"]) or o["label_observed_tick"] <= rec["features_as_of"]:
            return "label_not_after_prediction"  # temporal join: the outcome must come after the snapshot's features_as_of
        return None

    def ingest_outcomes(self, ctx, tenant_id, batch_id, outcomes):
        """Late-arriving outcomes, corrections and revocations for EXISTING snapshots. Idempotent: an identical (record, version) is counted, not stored again; a
        different content under the same (record, version) is refused; a new version must be exactly previous+1. Only the requester role may deliver outcomes."""
        d = self._scope(ctx, tenant_id)
        self._role(ctx, (REQUESTER_ROLE,))
        if not isinstance(batch_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", batch_id) or not isinstance(outcomes, list):
            raise Refused("batch_malformed")
        if any(isinstance(o, dict) and o.get("tenant_id") != tenant_id for o in outcomes):
            self._audit({"event": "OUTCOME_FOREIGN_TENANT_DENIED", "authenticated": ctx.tenant})
            raise Denied("record_tenant_mismatch")
        with self._lock(d):
            bat = self._batches(d, tenant_id)["batches"]
            snaps = {r["record_id"]: r for r in self._records(d, tenant_id)}
            stored = self._outcomes(d, tenant_id)
            by_key = {(o["record_id"], o["version"]): o for o in stored}
            top = {}
            for o in stored:
                top[o["record_id"]] = max(top.get(o["record_id"], 0), o["version"])
            rejected, accepted, dup, new = {}, 0, 0, []
            for o in outcomes:
                rec = snaps.get(o.get("record_id")) if isinstance(o, dict) else None
                why = self._outcome_problem(o, rec)
                if why is None and bat[rec["batch_id"]]["revoked"] is not None:
                    why = "snapshot_batch_revoked"
                if why is None:
                    h = sha(o)
                    prior = by_key.get((o["record_id"], o["version"]))
                    if prior is not None:
                        if prior["content_sha256"] == h:
                            dup += 1
                            continue
                        why = "conflicting_outcome_version"
                    elif o["version"] != top.get(o["record_id"], 0) + 1:
                        why = "outcome_version_gap"
                if why:
                    rejected[why] = rejected.get(why, 0) + 1
                    continue
                row = dict(o, batch_id=batch_id, content_sha256=sha(o))
                new.append(row)
                by_key[(o["record_id"], o["version"])] = row
                top[o["record_id"]] = o["version"]
                accepted += 1
            if new:
                with open(self._p(d, "outcomes.jsonl"), "a", encoding="utf-8", newline=chr(10)) as f:
                    for row in new:
                        f.write(canon(row) + chr(10))
                self._event(d, tenant_id, "OUTCOMES_RECEIVED", batch=batch_id, accepted=accepted, revoked=sum(1 for r in new if r["status"] == "REVOKED"))
        return {"batch_id": batch_id, "accepted": accepted, "duplicate_identical": dup, "rejected": rejected, "received": len(outcomes)}

    # ---- 3. temporal dataset construction -------------------------------------------------------------------------------------------------------
    def _usable_rows(self, d, tenant, dataset_ids):
        if not isinstance(dataset_ids, list) or not dataset_ids or len(set(dataset_ids)) != len(dataset_ids):
            raise Refused("dataset_ids_invalid")
        bat = self._batches(d, tenant)["batches"]
        for b in dataset_ids:
            if b not in bat:
                raise Refused("dataset_unknown")
            if bat[b]["revoked"] is not None:
                raise Refused("dataset_revoked")  # a revoked dataset is unavailable for any new training
            why = self._rights_problem(bat[b])
            if why:
                raise Refused("dataset_" + why)  # A-03: fail closed on missing / corrupt / expired rights
        chosen = set(dataset_ids)
        rows = self._with_outcomes(d, tenant, [r for r in self._records(d, tenant) if r["batch_id"] in chosen])
        src_ok, src_altered = self._source_registry(d, tenant)
        for r in rows:  # defence in depth
            if r["tenant_id"] != tenant:
                raise Denied("record_tenant_mismatch")
            if self._source_problem(r["source"], src_ok, src_altered) is not None:
                raise Refused("source_provenance_unverifiable")  # stored evidence is kept, but it cannot feed training until its mapping verifies again
        return rows, [{"batch_id": b, "batch_manifest_sha256": bat[b]["batch_manifest_sha256"]} for b in sorted(chosen)]

    @staticmethod
    def _plan(rows, part):
        """Development cohort, evaluation cohort, exclusion counts. Pure function of rows and cutoffs."""
        dev, evl, ex = [], [], {}

        def x(k, n=1):
            ex[k] = ex.get(k, 0) + n
        for r in rows:
            if r["label"] is None:
                x("unlabelled")
            elif r["label_observed_tick"] <= part["dev_cutoff"]:
                dev.append(r)
            elif r["features_as_of"] >= part["eval_from"]:
                if r["label_observed_tick"] <= part["eval_to"]:
                    evl.append(r)
                else:
                    x("evaluation_label_not_observed_by_eval_to")
            else:
                x("outside_both_windows")
        devl = {r["learner_key"] for r in dev}
        keep = [r for r in evl if r["learner_key"] not in devl]
        if len(keep) != len(evl):
            x("evaluation_learner_also_in_development", len(evl) - len(keep))  # learner-group isolation
        return dev, keep, ex

    def _matrix(self, rows, tenant_id):
        return ([dict(r["features"]) for r in rows], [r["label"] for r in rows], [r["learner_key"] for r in rows],
                [_h("fold", tenant_id, r["learner_key"]) % self.policy["k_folds"] for r in rows])

    # ---- content-addressed manifests -------------------------------------------------------------------------------------------------------------
    def _manifest(self, d, tenant, role, rows, dataset_version, part, extra):
        body = {"manifest_schema": "qale-manifest/1", "tenant_id": tenant, "role": role, "record_schema": RECORD_SCHEMA, "canonical_registry_version": adp.REGISTRY_VERSION,
                "features": list(FEATURES), "source_schemas": sorted({(r["source"]["schema_id"], r["source"]["schema_version"], r["source"]["mapping_sha256"]) for r in rows}),
                "dataset_version": dataset_version, "dataset_version_sha256": sha(dataset_version), "partition": part, "rights_context": RIGHTS_CONTEXT,
                "members": sorted([r["record_id"], r["content_sha256"], r["batch_id"]] for r in rows),
                "outcomes": sorted([r["record_id"], r["outcome_version"], r["outcome_sha256"]] for r in rows if "outcome_version" in r)}
        body["source_schemas"] = [list(s) for s in body["source_schemas"]]
        body["member_count"] = len(body["members"])
        body.update(extra)
        digest = sha(body)
        os.makedirs(self._p(d, "manifests"), exist_ok=True)
        self._write(self._p(d, "manifests", digest + ".json"), dict(body, manifest_sha256=digest))
        return digest

    def _config(self, tenant, part):
        p = self.policy
        return {"tenant_id": tenant, "features": list(FEATURES), "grid": p["grid"], "calibration": p["calibration"], "threshold_policy": p["threshold_policy"], "seed": p["seed"],
                "k_folds": p["k_folds"], "partition": part, "implementation": models.VERSION, "qale": VERSION, "synthetic_config": "SYNTHETIC_CONFIG"}

    def _verify_manifest(self, d, tenant, digest):
        """[] if the manifest is intact and every member still has the recorded content hash (a record or its tombstone)."""
        p = self._p(d, "manifests", str(digest) + ".json")
        if not os.path.exists(p):
            return ["manifest_missing"]
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        body = {k: v for k, v in doc.items() if k != "manifest_sha256"}
        out = []
        if doc.get("tenant_id") != tenant:
            out.append("manifest_tenant_mismatch")
        if sha(body) != digest or doc.get("manifest_sha256") != digest:
            out.append("manifest_altered")
        ledger = self._outcomes(d, tenant)
        by_key = {(o["record_id"], o["version"]): o for o in ledger}
        latest = self._latest_outcomes(ledger)
        used = set()
        snaps = None
        for rid, ver, osha in doc.get("outcomes", []):  # the outcome versions a manifest was built from must still be the ledger's content for that version
            used.add(rid)
            hit = by_key.get((rid, ver))
            if hit is None or hit["content_sha256"] != osha:
                out.append("outcome_content_changed:" + rid)
                continue
            out += self._outcome_supersession(hit, latest[rid], rid)
        for rid, _h2, _b in doc.get("members", []):  # a member trained on its inline label: a later outcome revocation or correction withdraws that label too
            if rid not in used and rid in latest:
                if snaps is None:
                    snaps = {r["record_id"]: r for r in self._records(d, tenant)}
                base = snaps.get(rid)
                if base is not None:
                    out += self._outcome_supersession({"status": "VALID", "label": base["label"]}, latest[rid], rid)
        idx = self._hash_index(d, tenant)
        for rid, h, b in doc.get("members", []):
            cur = idx.get(rid)
            if cur is None:
                out.append("member_missing:" + rid)
            elif cur[0] != h or cur[1] != b:
                out.append("member_content_changed:" + rid)
        return out

    @staticmethod
    def _outcome_supersession(used, now, rid):
        """[] if the label a model was trained/evaluated on is still the record's effective label; a later REVOKED outcome or a corrected label invalidates the model."""
        if now["status"] == "REVOKED" and (used.get("status") != "REVOKED"):
            return ["outcome_revoked:" + rid]
        if now["status"] == "VALID" and used.get("status") == "VALID" and now["label"] != used["label"]:
            return ["outcome_corrected:" + rid]
        return []

    # ---- 8. eligibility --------------------------------------------------------------------------------------------------------------------------
    def _registry(self, d, tenant):
        return self._doc(d, tenant, "registry.json", {"versions": [], "active": None, "requests": [], "evaluation_windows": []})

    def _reasons(self, reg, kind, dev):
        p, reasons = self.policy, []
        q = self._quality(dev)
        if q["labelled"] < p["min_labelled"]:
            reasons.append("insufficient_mature_labels")
        if q["positives"] < p["min_positives"] or q["negatives"] < p["min_negatives"]:
            reasons.append("insufficient_class_support")
        if q["records"] and max(q["unknown_rate"].values()) > p["max_unknown_rate"]:
            reasons.append("too_many_unknown_values")
        if kind == "initial" and reg["active"] is not None:
            reasons.append("active_model_exists")
        if kind == "retraining":
            if reg["active"] is None:
                reasons.append("no_active_model_to_retrain")
            else:
                used = next(v for v in reg["versions"] if v["version"] == reg["active"])["train_rows"]
                if q["labelled"] - used < p["min_new_mature_labels"]:
                    reasons.append("insufficient_new_mature_labels")
        if any(v["state"] == "PENDING_REVIEW" for v in reg["versions"]):
            reasons.append("candidate_awaiting_review")
        return sorted(set(reasons))

    def eligibility(self, ctx, tenant_id, kind, dataset_ids=None, partition=None):
        """With dataset_ids and partition: eligibility of that exact temporal development cohort. Without: tenant-level data volume only (no temporal claim)."""
        d = self._scope(ctx, tenant_id)
        if kind not in ("initial", "retraining"):
            raise Refused("kind_invalid")
        reg = self._registry(d, tenant_id)
        if dataset_ids is None or partition is None:
            bat = self._batches(d, tenant_id)["batches"]
            rows = [r for r in self._with_outcomes(d, tenant_id, [x for x in self._records(d, tenant_id) if bat[x["batch_id"]]["revoked"] is None
                                                                  and self._rights_problem(bat[x["batch_id"]]) is None]) if r["label"] is not None]
            return {"eligible": not self._reasons(reg, kind, rows), "reasons": self._reasons(reg, kind, rows)}
        rows, _ = self._usable_rows(d, tenant_id, dataset_ids)
        dev, _, _ = self._plan(rows, check_partition(partition))
        reasons = self._reasons(reg, kind, dev)
        return {"eligible": not reasons, "reasons": reasons}

    # ---- 6. training, 7. independent evaluation, 9. registry -----------------------------------------------------------------------------------
    def _score(self, sel, rows):
        X = models.transform(sel["preprocessor"], [dict(r["features"]) if "features" in r else dict(r) for r in rows])
        return models.apply_calibration(sel["calibration"], models.predict_proba(sel["model"], X))

    def _metrics(self, sel, evl):
        y, L = [r["label"] for r in evl], [r["learner_key"] for r in evl]
        s = self._score(sel, evl)
        p = self.policy
        ci = ev.cluster_bootstrap(ev.average_precision, y, s, L, p["bootstrap_resamples"], p["seed"], p["bootstrap_tail"])
        return {"average_precision": ev.average_precision(y, s), "roc_auc": ev.roc_auc(y, s), "brier": ev.brier(y, s), "ap_interval": ci["interval"], "n": len(y),
                "positives": sum(y), "prevalence": sum(y) / len(y)}

    def _paired_ap_difference(self, evl, s_new, s_old):
        y = [r["label"] for r in evl]
        groups = {}
        for i, r in enumerate(evl):
            groups.setdefault(r["learner_key"], []).append(i)
        keys, rng, vals, p = sorted(groups), random.Random(self.policy["seed"]), [], self.policy
        for _ in range(p["bootstrap_resamples"]):
            idx = [i for _k in keys for i in groups[keys[rng.randrange(len(keys))]]]
            a = ev.average_precision([y[i] for i in idx], [s_new[i] for i in idx])
            b = ev.average_precision([y[i] for i in idx], [s_old[i] for i in idx])
            if a != ev.NOT_ESTIMABLE and b != ev.NOT_ESTIMABLE:
                vals.append(a - b)
        vals.sort()
        point = ev.average_precision(y, s_new) - ev.average_precision(y, s_old)
        t = p["bootstrap_tail"]
        return {"value": point, "interval": [vals[int(t * (len(vals) - 1))], vals[int(math.ceil((1 - t) * (len(vals) - 1)))]] if vals else ev.NOT_ESTIMABLE, "method": "paired_learner_clustered_percentile"}

    def request_training(self, ctx, tenant_id, dataset_ids, kind, reason, partition):
        d = self._scope(ctx, tenant_id)
        self._role(ctx, (REQUESTER_ROLE,))
        with self._lock(d):
            self._reconcile_evaluations(d, tenant_id)  # an interrupted earlier run is accounted for BEFORE anything new is decided
            return self._request_training(d, tenant_id, dataset_ids, kind, reason, partition)

    def _request_training(self, d, tenant_id, dataset_ids, kind, reason, partition, strategy_baseline=None):
        if isinstance(dataset_ids, str):
            dataset_ids = [dataset_ids]
        part = check_partition(partition)
        if kind not in ("initial", "retraining"):
            raise Refused("kind_invalid")
        rows, dsv = self._usable_rows(d, tenant_id, dataset_ids)
        reg = self._registry(d, tenant_id)
        rid = "tr-%03d" % (len(reg["requests"]) + 1)
        self._event(d, tenant_id, "TRAINING_REQUESTED", actor="institution_requester")
        dev, evl, excl = self._plan(rows, part)
        reasons = self._reasons(reg, kind, dev)
        rec = {"request_id": rid, "kind": kind, "status": "REFUSED_NOT_ELIGIBLE", "eligibility": {"eligible": not reasons, "reasons": reasons}, "candidate_version": None, "reason": reason,
               "partition": part, "exclusions": excl}
        if not reasons:
            reuse = self._window_reuse(d, tenant_id, reg, part, evl)
            if reuse:
                rec.update(status="REFUSED_EVALUATION_REUSE", eligibility={"eligible": False, "reasons": [reuse]})
                self._event(d, tenant_id, "EVALUATION_REUSE_REFUSED", actor="system", note=reuse)
            else:
                q, p = self._quality(evl), self.policy
                why = []
                if q["labelled"] < p["min_eval_labelled"]:
                    why.append("insufficient_evaluation_labels")
                if q["positives"] < p["min_eval_positives"] or q["negatives"] < p["min_eval_negatives"]:
                    why.append("insufficient_evaluation_class_support")
                if why:  # promotion is deferred, nothing is trained or consumed, the current approved model stays
                    rec.update(status=DEFERRED, eligibility={"eligible": False, "reasons": why})
                    self._event(d, tenant_id, "PROMOTION_DEFERRED", reg["active"], actor="system", note=",".join(why))
                else:
                    try:
                        rec = self._train_candidate(d, tenant_id, reg, rec, dev, evl, excl, part, dsv, strategy_baseline=strategy_baseline)
                    except EvaluationReuse as err:
                        rec.update(status="REFUSED_EVALUATION_REUSE", eligibility={"eligible": False, "reasons": [str(err)]})
                        self._event(d, tenant_id, "EVALUATION_REUSE_REFUSED", actor="system", note=str(err))
        reg = self._registry(d, tenant_id)
        reg["requests"].append(rec)
        self._save(d, "registry.json", reg)
        return self._request_view(rec, reg)

    # ---- Phase 4: public baseline registry (operator) and strategy selection (tenant) -------------------------------------------------------------
    def register_public_baseline(self, descriptor, rows):
        """Platform-operator action. A SYNTHETIC stand-in for a public dataset, stored once and immutably under the platform root (never inside a tenant). It carries no
        tenant data (rows are checked for tenant markers) and grants no rights to any real public dataset. Compatibility with a tenant is judged per request."""
        info = strat.check_public_baseline_shape(descriptor, rows, self._registered())
        d = os.path.join(self.root, "public")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, descriptor["baseline_id"] + ".json")
        doc = {"descriptor": descriptor, "rows": rows, "sha256": info["baseline_sha256"]}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                if json.load(f).get("sha256") != info["baseline_sha256"]:
                    raise Refused("public_baseline_is_immutable")
            return {"baseline_id": descriptor["baseline_id"], "sha256": info["baseline_sha256"], "rows": info["rows"], "state": "ALREADY_REGISTERED"}
        self._write(path, doc)
        return {"baseline_id": descriptor["baseline_id"], "sha256": info["baseline_sha256"], "rows": info["rows"], "state": "REGISTERED"}

    def _public_baseline(self, baseline_id):
        if not isinstance(baseline_id, str) or not baseline_id.replace("_", "").replace("-", "").isalnum():
            raise Refused("public_baseline_unknown")
        path = os.path.join(self.root, "public", baseline_id + ".json")
        if not os.path.exists(path) or _is_link(path):
            raise Refused("public_baseline_unknown")
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            ok = strat.check_public_baseline_shape(doc["descriptor"], doc["rows"], self._registered())["baseline_sha256"] == doc["sha256"]
        except (OSError, ValueError, KeyError, TypeError, strat.Refused):
            raise Refused("public_baseline_altered") from None
        if not ok:
            raise Refused("public_baseline_altered")
        return doc

    def request_strategy_selection(self, ctx, tenant_id, dataset_ids, kind, reason, partition, baseline_id):
        """Controlled strategy selection (A public transfer, B institution-only, C public+institution, D recalibration) for ONE tenant. Same gates as request_training
        (eligibility, evaluation-window reuse, evaluation-data sufficiency); strategies are compared on development data only; the selected strategy yields ONE candidate
        that is evaluated once on the independent temporal cohort against the prevalence baseline and the current model, then waits for human review. Never activates."""
        d = self._scope(ctx, tenant_id)
        self._role(ctx, (REQUESTER_ROLE,))
        base = self._public_baseline(baseline_id)
        with self._lock(d):
            self._reconcile_evaluations(d, tenant_id)
            return self._request_training(d, tenant_id, dataset_ids, kind, reason, partition, strategy_baseline=base)

    # ---- evaluation reservations (QA-20-01) -----------------------------------------------------------------------------------------------------
    def _reservations(self, d):
        out = []
        ed = self._p(d, "evaluations")
        if os.path.isdir(ed):
            for name in sorted(os.listdir(ed)):
                if name.endswith(".reservation.json"):
                    with open(self._p(d, "evaluations", name), encoding="utf-8") as f:
                        r = json.load(f)
                    if not isinstance(r, dict) or r.get("reservation_sha256") != sha({k: v for k, v in r.items() if k != "reservation_sha256"}) or name != r.get("cohort_sha256", "") + ".reservation.json":
                        raise Refused("reservation_store_altered")
                    out.append(r)
        return out

    def _window_reuse(self, d, tenant, reg, part, evl):
        """Refuses any window that does not start strictly after EVERY consumed window and any cohort sharing a record with one. Consumed = registry windows
        (completed) and every reservation (reserved, completed or interrupted); an interrupted evaluation is never released."""
        ids = {r["record_id"] for r in evl}
        consumed = [(w["eval_from"], w["eval_to"], set(w["member_ids"])) for w in reg["evaluation_windows"]]
        consumed += [(w["eval_from"], w["eval_to"], set(w["member_ids"])) for w in self._reservations(d)]
        for _f, to, members in consumed:
            if part["eval_from"] <= to:
                return "evaluation_window_not_after_consumed_window"
            if ids & members:
                return "evaluation_cohort_overlaps_consumed_window"
        return None

    def _reserve_evaluation(self, d, tenant, reg, cohort, part, evl, version):
        """Atomic check-and-reserve (the caller holds the tenant lock). The reservation file is written by write-then-rename, so it either exists completely or not at all."""
        why = self._window_reuse(d, tenant, reg, part, evl)
        if why:
            raise EvaluationReuse(why)
        os.makedirs(self._p(d, "evaluations"), exist_ok=True)
        body = {"tenant_id": tenant, "cohort_sha256": cohort, "candidate": version, "eval_from": part["eval_from"], "eval_to": part["eval_to"],
                "member_ids": sorted(r["record_id"] for r in evl), "status": "RESERVED"}
        self._write(self._p(d, "evaluations", cohort + ".reservation.json"), dict(body, reservation_sha256=sha(body)))

    def _finish_reservation(self, d, cohort, status, **extra):
        path = self._p(d, "evaluations", cohort + ".reservation.json")
        with open(path, encoding="utf-8") as f:
            r = json.load(f)
        body = {k: v for k, v in r.items() if k != "reservation_sha256"}
        body.update(status=status, **extra)
        self._write(path, dict(body, reservation_sha256=sha(body)))

    def _reconcile_evaluations(self, d, tenant):
        """Registry recovery. A reservation still RESERVED, found when no evaluation is running (the caller holds the tenant lock), belongs to an interrupted run: it stays
        consumed (never released) and is marked CONSUMED_INTERRUPTED with an event; it is not an evaluated or approved model. Returns the cohorts reconciled."""
        done = []
        reg = self._registry(d, tenant)
        known = {w["cohort_sha256"] for w in reg["evaluation_windows"]}
        for r in self._reservations(d):
            if r["status"] == "RESERVED":
                self._finish_reservation(d, r["cohort_sha256"], "CONSUMED_INTERRUPTED", completed_in_registry=r["cohort_sha256"] in known)
                self._event(d, tenant, "EVALUATION_INTERRUPTED_CONSUMED", actor="system", cohort=r["cohort_sha256"])
                done.append(r["cohort_sha256"])
        return done

    def recover_evaluations(self, ctx, tenant_id):
        """Explicit reconciliation after a crash (it also runs before every training request)."""
        d = self._scope(ctx, tenant_id)
        self._role(ctx, REVIEW_ROLES)
        with self._lock(d):
            return {"reconciled": self._reconcile_evaluations(d, tenant_id)}

    def _train_candidate(self, d, tenant_id, reg, rec, dev, evl, excl, part, dsv, strategy_baseline=None):
        p = self.policy
        n = len(reg["versions"]) + 1
        v = "v%d" % n
        cfg = self._config(tenant_id, part)
        cfg_sha = sha(cfg)
        train_man = self._manifest(d, tenant_id, "development", dev, dsv, part, {"training_config_sha256": cfg_sha, "exclusions": excl})
        self._event(d, tenant_id, "CANDIDATE_FROZEN", v, train_manifest=train_man, config=cfg_sha)  # frozen BEFORE any evaluation data is touched
        X, y, L, F = self._matrix(dev, tenant_id)  # development rows only: the evaluation cohort never enters this function
        run = {"evidence": {}, "ctx": {"dataset_id": "SYNTHETIC-" + tenant_id, "dataset_version": "prototype"}, "request": {"mode": "SYNTHETIC_TEST"}}
        comparison = None
        if strategy_baseline is None:
            out = models.develop(X, y, L, F, list(FEATURES), p["grid"], None, p["calibration"], p["threshold_policy"], p["seed"], run)
        else:  # Phase 4: strategies A/B/C/D compared on DEVELOPMENT data only; the winner is the single candidate that goes to the independent evaluation
            ev._authorize(run)
            models.authorize_candidates(run, ["M0-prevalence"] + sorted({n for n, _ in models._grid_items(p["grid"])}))
            try:
                comparison = strat.compare(dev, strategy_baseline["rows"], strategy_baseline["descriptor"], p, list(FEATURES), lambda r: _h("fold", tenant_id, r["learner_key"]) % p["k_folds"], p["seed"])
            except strat.Refused as err:
                raise Refused("strategy_comparison_refused:" + str(err)) from err
            self._event(d, tenant_id, "STRATEGY_COMPARISON_RECORDED", v, comparison=comparison["comparison_sha256"], selected=comparison["selected"])
            out = {"selected": None if comparison["selected"] is None else comparison["pipelines"][comparison["selected"]]}
        if out["selected"] is None:
            if comparison is not None:
                rec["strategy_comparison"] = comparison["strategies"]
            rec.update(status="REJECTED", note="NO_MODEL_SELECTED" if comparison is None else "NO_STRATEGY_SELECTED")
            self._event(d, tenant_id, "REVIEW_REJECTED", actor="system", note="no_model_selected")
            return rec
        sel = out["selected"]
        cohort = sha({"tenant_id": tenant_id, "partition": part, "members": sorted([r["record_id"], r["content_sha256"], r.get("outcome_sha256")] for r in evl)})
        eval_man = self._manifest(d, tenant_id, "evaluation", evl, dsv, part, {"train_manifest_sha256": train_man, "cohort_sha256": cohort})
        lineage = sorted({r["batch_id"] for r in dev + evl})
        prov = {"scope": MODE, "research_result": False, "tenant": tenant_id, "implementation": models.VERSION, "qale": VERSION, "train_rows": len(dev), "eval_rows": len(evl),
                "train_manifest_sha256": train_man, "eval_manifest_sha256": eval_man, "training_config_sha256": cfg_sha, "lineage_batches": lineage,
                "intended_use": "synthetic_prototype_only_NOT_PRODUCTION_VALIDATED", "synthetic_config": "SYNTHETIC_CONFIG"}
        sev = None
        if comparison is not None:
            sev_src = {"version": v, "strategy": comparison["selected"], "strategy_comparison": comparison["strategies"], "pooling_assessment": comparison["pooling"],
                       "strategy_compatibility": comparison["compatibility"], "strategy_comparison_sha256": comparison["comparison_sha256"], "train_manifest_sha256": train_man,
                       "public_baseline_id": strategy_baseline["descriptor"]["baseline_id"], "public_baseline_sha256": strategy_baseline["sha256"]}
            sev = self._strategy_evidence(sev_src)
            prov.update(strategy=comparison["selected"], strategy_comparison_sha256=comparison["comparison_sha256"], public_baseline_sha256=strategy_baseline["sha256"],
                        public_baseline_id=strategy_baseline["descriptor"]["baseline_id"], strategy_evidence_sha256=sev)
        # ---- single-use independent evaluation on the fresh cohort: reserve BEFORE any artifact is written or any evaluation row is scored ----
        self._reserve_evaluation(d, tenant_id, reg, cohort, part, evl, v)
        raw, digest = models.serialize(stable(sel), prov)
        sel = json.loads(raw.decode("utf-8"))["pipeline"]  # evaluate exactly what will be loaded later
        os.makedirs(self._p(d, "models"), exist_ok=True)
        with open(self._p(d, "models", v + ".json"), "wb") as f:
            f.write(raw)
        cand = self._metrics(sel, evl)
        active = next((x for x in reg["versions"] if x["version"] == reg["active"]), None)
        verdict, why, cur, diff = "PENDING_REVIEW", None, None, None
        if active is not None:
            cur_sel = self._load(d, tenant_id, active["version"])
            cur = self._metrics(cur_sel, evl)  # the current model is compared on the SAME independent cohort
            diff = self._paired_ap_difference(evl, self._score(sel, evl), self._score(cur_sel, evl))
        if cand["ap_interval"] == ev.NOT_ESTIMABLE or cand["ap_interval"][0] <= cand["prevalence"]:
            verdict, why = "REJECTED", "NOT_BETTER_THAN_PREVALENCE_ON_FRESH_EVALUATION"
        elif cur is not None and not cand["average_precision"] >= cur["average_precision"] + p["promotion_min_ap_gain"]:
            verdict, why = "REJECTED", "WORSE_OR_NOT_IMPROVED"
        decision = {"tenant_id": tenant_id, "cohort_sha256": cohort, "candidate": v, "current": active["version"] if active else None, "train_manifest_sha256": train_man,
                    "eval_manifest_sha256": eval_man, "candidate_metrics": cand, "current_metrics": cur, "ap_difference_vs_current": diff, "verdict": verdict, "reason": why,
                    "single_use": True, "policy_sha256": self.policy_sha256}
        if comparison is not None:
            decision["strategy"] = comparison["selected"]
            decision["strategy_comparison_sha256"] = comparison["comparison_sha256"]
            decision["strategy_evidence_sha256"] = sev
        decision["decision_sha256"] = sha(decision)
        self._write(self._p(d, "evaluations", cohort + ".json"), decision)
        reg["evaluation_windows"].append({"cohort_sha256": cohort, "eval_from": part["eval_from"], "eval_to": part["eval_to"], "version": v, "member_ids": sorted(r["record_id"] for r in evl)})
        self._finish_reservation(d, cohort, "COMPLETED", version=v, decision_sha256=decision["decision_sha256"])
        ver = {"version": v, "state": verdict, "previous_version": reg["active"], "artifact_sha256": digest, "provenance_sha256": sha(prov), "train_rows": len(dev), "eval_rows": len(evl),
               "metrics": cand, "current_metrics": cur, "ap_difference_vs_current": diff, "dev_oof_ap": out["selected"]["dev_oof_ap"], "model_name": sel["model_name"], "reject_reason": why,
               "train_manifest_sha256": train_man, "eval_manifest_sha256": eval_man, "training_config_sha256": cfg_sha, "evaluation_decision_sha256": decision["decision_sha256"],
               "lineage_batches": lineage, "partition": part, "train_max_tick": max(r["features_as_of"] for r in dev), "revoked_lineage": False,
               "cohort_sha256": cohort, "policy_sha256": self.policy_sha256,
               "strategy": None if comparison is None else comparison["selected"], "strategy_comparison": None if comparison is None else comparison["strategies"],
               "pooling_assessment": None if comparison is None else comparison["pooling"],
               "strategy_compatibility": None if comparison is None else comparison["compatibility"],
               "strategy_comparison_sha256": None if comparison is None else comparison["comparison_sha256"],
               "strategy_evidence_sha256": sev,
               "public_baseline_id": None if comparison is None else strategy_baseline["descriptor"]["baseline_id"],
               "public_baseline_sha256": None if comparison is None else strategy_baseline["sha256"],
               "feature_distribution": self._distribution(dev)}
        reg["versions"].append(ver)
        self._save(d, "registry.json", reg)
        self._event(d, tenant_id, "CANDIDATE_TRAINED", v)
        self._event(d, tenant_id, "EVALUATION_RECORDED", v, cohort=cohort, verdict=verdict)
        if verdict == "REJECTED":
            self._event(d, tenant_id, "REVIEW_REJECTED", v, actor="system", note=why)
        rec.update(status=verdict, candidate_version=v)
        if why:
            rec["note"] = why
        return rec

    def _load(self, d, tenant, version, full=False, check_revocation=True):
        """The fitted pipeline of a version, after verifying the artifact hash, the tenant binding, the provenance record and (lineage) revocation.
        full=True additionally verifies both manifests against the current record content."""
        reg = self._registry(d, tenant)
        v = next((x for x in reg["versions"] if x["version"] == version), None)
        if v is None:
            raise Refused("version_unknown")
        try:
            with open(self._p(d, "models", version + ".json"), "rb") as f:
                raw = f.read()
        except OSError:
            raise Refused("artifact_missing") from None
        if hashlib.sha256(raw).hexdigest() != v["artifact_sha256"]:
            raise Refused("artifact_altered")
        doc = json.loads(raw)
        prov = doc["provenance"]
        if prov.get("tenant") != tenant:
            self._audit({"event": "MODEL_TENANT_PROVENANCE_VIOLATION_DENIED", "tenant": tenant})
            raise Denied("model_tenant_provenance")
        if sha(prov) != v["provenance_sha256"] or prov.get("train_manifest_sha256") != v["train_manifest_sha256"] or prov.get("eval_manifest_sha256") != v["eval_manifest_sha256"]:
            raise Refused("model_provenance_mismatch")
        bat = self._batches(d, tenant)["batches"]
        if check_revocation and (v["revoked_lineage"] or v["state"] == "REVOKED_DATA" or any(bat.get(b, {}).get("revoked") is not None for b in prov["lineage_batches"])):
            raise Refused("model_lineage_revoked")
        if full:
            for b in prov["lineage_batches"]:
                why = self._rights_problem(bat.get(b))
                if why:
                    raise Refused("model_rights_unverifiable:" + why)  # A-03/A-09: no serving or activation on unverifiable lineage rights
            for m in (v["train_manifest_sha256"], v["eval_manifest_sha256"]):
                bad = self._verify_manifest(d, tenant, m)
                if bad:
                    raise Refused("provenance_verification_failed:" + bad[0])
            bad = self._decision_problems(d, tenant, v)  # v1.13: the evaluation decision is re-verified at every approval, serving check and rollback, not only once
            if bad:
                raise Refused("evaluation_decision_unverified:" + bad[0])
            bad = self._strategy_problems(v, prov)
            if bad:
                raise Refused("strategy_evidence_unverified:" + bad[0])
            if prov.get("public_baseline_id") is not None:
                try:  # fail closed: a model fitted with public data is not served or activated when that baseline is missing, altered or different
                    pb = self._public_baseline(prov["public_baseline_id"])
                except (Refused, OSError, ValueError, KeyError):
                    raise Refused("public_baseline_unverifiable") from None
                if pb["sha256"] != prov.get("public_baseline_sha256"):
                    raise Refused("public_baseline_unverifiable")
        return doc["pipeline"]

    @staticmethod
    def _strategy_evidence(v):
        """The evidence digest binding a strategy comparison to the candidate it selected: comparison content, selected strategy, candidate version, its training manifest
        and the public baseline."""
        return sha({"comparison_sha256": v.get("strategy_comparison_sha256"), "strategy": v.get("strategy"), "strategies": v.get("strategy_comparison"),
                    "pooling": v.get("pooling_assessment"), "compatibility": v.get("strategy_compatibility"), "candidate": v["version"],
                    "train_manifest_sha256": v["train_manifest_sha256"], "public_baseline_id": v.get("public_baseline_id"), "public_baseline_sha256": v.get("public_baseline_sha256")})

    def _strategy_problems(self, v, prov):
        if v.get("strategy") is None:
            return [] if prov.get("strategy") is None and "strategy_evidence_sha256" not in prov else ["strategy_evidence_without_strategy"]
        out = []
        if self._strategy_evidence(v) != v.get("strategy_evidence_sha256"):
            out.append("strategy_evidence_altered")
        if prov.get("strategy_evidence_sha256") != v.get("strategy_evidence_sha256") or prov.get("strategy") != v["strategy"]:
            out.append("strategy_evidence_not_bound_to_candidate")
        if v["strategy"] not in (v.get("strategy_comparison") or {}) or (v["strategy_comparison"][v["strategy"]] or {}).get("status") != "FITTED_DEVELOPMENT_ONLY":
            out.append("selected_strategy_not_fitted_in_comparison")
        return out

    def verify_provenance(self, ctx, tenant_id, version):
        d = self._scope(ctx, tenant_id)
        v = next((x for x in self._registry(d, tenant_id)["versions"] if x["version"] == version), None)
        if v is None:
            raise Refused("version_unknown")
        findings = []
        for m in (v["train_manifest_sha256"], v["eval_manifest_sha256"]):
            findings += self._verify_manifest(d, tenant_id, m)
        try:
            self._load(d, tenant_id, version, check_revocation=False)
        except (Refused, Denied) as err:
            findings.append(str(err))
        eligible = not findings and v["state"] in ("ACTIVE", "RETIRED") and self._eligible(v)  # v1.13: a pending, rejected or rolled-back model is not eligible
        if eligible:
            try:
                self._load(d, tenant_id, version, full=True)  # the same checks that serving, approval and rollback apply
            except (Refused, OSError, ValueError, KeyError):
                eligible = False
        return {"model_version": version, "verified": not findings, "findings": findings, "eligible_for_use": eligible}

    REQUEST_STATUS_BY_VERSION_STATE = {"PENDING_REVIEW": "PENDING_REVIEW", "ACTIVE": "COMPLETED", "RETIRED": "COMPLETED", "ROLLED_BACK": "COMPLETED", "REJECTED": "REJECTED",
                                       "REVOKED_DATA": "REVOKED_DATA"}

    def _request_view(self, rec, reg):
        """A-05: the status of a request that produced a candidate FOLLOWS the candidate's registry state (approval, rejection, activation, rollback, revocation)."""
        v = next((x for x in reg["versions"] if x["version"] == rec["candidate_version"]), None) if rec["candidate_version"] else None
        status = self.REQUEST_STATUS_BY_VERSION_STATE.get(v["state"], rec["status"]) if v is not None else rec["status"]
        return {"request_id": rec["request_id"], "kind": rec["kind"], "status": status, "eligibility": rec["eligibility"], "candidate_version": rec["candidate_version"],
                "candidate_state": None if v is None else v["state"]}

    def training_status(self, ctx, tenant_id, request_id):
        d = self._scope(ctx, tenant_id)
        reg = self._registry(d, tenant_id)
        rec = next((r for r in reg["requests"] if r["request_id"] == request_id), None)
        if rec is None:
            raise Refused("request_unknown")
        return self._request_view(rec, reg)

    # ---- 10. approval, activation, rollback (SIMULATED) -----------------------------------------------------------------------------------------
    @staticmethod
    def _eligible(v):
        return not v["revoked_lineage"] and v["state"] != "REVOKED_DATA"

    def review(self, ctx, tenant_id, version, decision, note):
        """APPROVE / REJECT / ROLLBACK by a reviewer. The role is taken from the authenticated principal; a principal without a review role is denied."""
        d = self._scope(ctx, tenant_id)
        reviewer_role = self._role(ctx, REVIEW_ROLES)  # the system itself, and a requester, can never approve
        with self._lock(d):
            return self._review(d, tenant_id, version, decision, reviewer_role, note)

    def _review(self, d, tenant_id, version, decision, reviewer_role, note):
        if decision not in ("APPROVE", "REJECT", "ROLLBACK"):
            raise Refused("decision_invalid")
        reg = self._registry(d, tenant_id)
        v = next((x for x in reg["versions"] if x["version"] == version), None)
        if v is None:
            raise Refused("version_unknown")
        tag = {"simulated": True, "note_len": len(str(note))}
        self._check_registry(reg)
        if decision == "APPROVE":
            if v["state"] != "PENDING_REVIEW":
                raise Refused("state_conflict")
            if v["previous_version"] != reg["active"]:
                raise Refused("candidate_is_stale")  # it was compared with a model that is no longer the active one
            bad = self._decision_problems(d, tenant_id, v)
            if bad:
                raise Refused("evaluation_decision_unverified:" + bad[0])
            self._load(d, tenant_id, version, full=True)  # artifact, tenant provenance and manifests must verify before activation
            cur = next((x for x in reg["versions"] if x["version"] == reg["active"]), None)
            if cur is not None:
                cur["state"] = "RETIRED"
            v["state"], reg["active"] = "ACTIVE", version
            seq = self._event(d, tenant_id, "REVIEW_APPROVED", version, reviewer_role, **tag)
            self._event(d, tenant_id, "ACTIVATED", version, reviewer_role, **tag)
        elif decision == "REJECT":
            if v["state"] != "PENDING_REVIEW":
                raise Refused("state_conflict")
            v["state"] = "REJECTED"
            seq = self._event(d, tenant_id, "REVIEW_REJECTED", version, reviewer_role, **tag)
        else:
            serving = v["state"] == "ACTIVE" or (v["state"] == "REVOKED_DATA" and v.get("state_before_revocation") == "ACTIVE")
            if not serving or v["previous_version"] is None:
                raise Refused("state_conflict")
            if reg["active"] not in (None, version):
                raise Refused("stale_rollback")  # another version is active now: a rollback of this one would create a second ACTIVE model
            prev = next(x for x in reg["versions"] if x["version"] == v["previous_version"])
            if prev["state"] != "RETIRED" or not self._eligible(prev):
                raise Refused("previous_version_not_recoverable")  # a rollback can never reactivate an ineligible (revoked) model
            self._load(d, tenant_id, prev["version"], full=True)
            if v["state"] == "ACTIVE":
                v["state"] = "ROLLED_BACK"
            prev["state"], reg["active"] = "ACTIVE", prev["version"]
            seq = self._event(d, tenant_id, "ROLLED_BACK", version, reviewer_role, **tag)
        self._check_registry(reg)
        self._save(d, "registry.json", reg)
        return {"model_version": version, "state": v["state"], "event_seq": seq, "simulated": True}

    @staticmethod
    def _check_registry(reg):
        """A-05 invariant: at most one ACTIVE version, and it is exactly reg['active']."""
        act = [v["version"] for v in reg["versions"] if v["state"] == "ACTIVE"]
        if len(act) > 1 or (act and act[0] != reg["active"]) or (not act and reg["active"] is not None):
            raise Denied("registry_invariant_violated")

    def _decision_problems(self, d, tenant, v):
        """A-02: [] only if the stored independent evaluation decision of this candidate is intact and matches the candidate (hash, tenant, candidate, cohort, manifests,
        metrics, verdict, single use) and the cohort's reservation is COMPLETED for the same decision."""
        cohort = v.get("cohort_sha256")
        if not isinstance(cohort, str):
            return ["evaluation_decision_reference_missing"]
        p = self._p(d, "evaluations", cohort + ".json")
        if not os.path.exists(p):
            return ["evaluation_decision_missing"]
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
        except ValueError:
            return ["evaluation_decision_corrupt"]
        if not isinstance(doc, dict):
            return ["evaluation_decision_corrupt"]
        body = {k: x for k, x in doc.items() if k != "decision_sha256"}
        if sha(body) != doc.get("decision_sha256") or doc.get("decision_sha256") != v["evaluation_decision_sha256"]:
            return ["evaluation_decision_altered"]
        out = []
        if (doc.get("tenant_id"), doc.get("candidate"), doc.get("cohort_sha256")) != (tenant, v["version"], cohort):
            out.append("evaluation_decision_for_another_candidate_or_cohort")
        if (doc.get("train_manifest_sha256"), doc.get("eval_manifest_sha256")) != (v["train_manifest_sha256"], v["eval_manifest_sha256"]):
            out.append("evaluation_decision_manifest_mismatch")
        if doc.get("verdict") != "PENDING_REVIEW" or doc.get("single_use") is not True:
            out.append("evaluation_decision_not_a_pending_review_verdict")
        if canon(doc.get("candidate_metrics")) != canon(v["metrics"]):
            out.append("evaluation_decision_metrics_mismatch")
        if v.get("policy_sha256") is not None and doc.get("policy_sha256") != v["policy_sha256"]:
            out.append("evaluation_decision_policy_mismatch")
        if v.get("strategy") is not None or doc.get("strategy") is not None:
            if doc.get("strategy") != v.get("strategy") or doc.get("strategy_comparison_sha256") != v.get("strategy_comparison_sha256") \
                    or doc.get("strategy_evidence_sha256") != v.get("strategy_evidence_sha256") or self._strategy_evidence(v) != doc.get("strategy_evidence_sha256"):
                out.append("evaluation_decision_strategy_evidence_mismatch")
        res = next((r for r in self._reservations(d) if r["cohort_sha256"] == cohort), None)
        if res is None or res.get("status") != "COMPLETED" or res.get("decision_sha256") != doc["decision_sha256"]:
            out.append("evaluation_reservation_not_completed_for_this_decision")
        return out

    # ---- QALE-012: authorization revocation and retention ----------------------------------------------------------------------------------------
    def revoke_dataset(self, ctx, tenant_id, dataset_id, reason_code):
        """SIMULATED authorization revocation of one batch. The batch becomes unavailable for training; every model whose lineage includes it is identified and
        withdrawn from serving (no automatic fallback: a reviewer must roll back to an eligible earlier version)."""
        d = self._scope(ctx, tenant_id)
        actor_role = self._role(ctx, REVIEW_ROLES)
        with self._lock(d):
            return self._revoke_dataset(d, tenant_id, dataset_id, reason_code, actor_role)

    def _revoke_dataset(self, d, tenant_id, dataset_id, reason_code, actor_role):
        if reason_code not in REVOCATION_REASONS:
            raise Refused("revocation_request_invalid")
        bdoc = self._batches(d, tenant_id)
        b = bdoc["batches"].get(dataset_id)
        if b is None:
            raise Refused("dataset_unknown")
        if b["revoked"] is not None:
            raise Refused("dataset_already_revoked")
        seq = self._event(d, tenant_id, "DATASET_REVOKED", actor=actor_role, batch=dataset_id, reason=reason_code, simulated=True)
        b["revoked"] = {"reason": reason_code, "event_seq": seq}
        self._save(d, "batches.json", bdoc)
        reg = self._registry(d, tenant_id)
        affected = []
        for v in reg["versions"]:
            if dataset_id in v["lineage_batches"]:
                v["revoked_lineage"] = True
                if v["state"] in ("PENDING_REVIEW", "ACTIVE", "RETIRED", "ROLLED_BACK"):
                    v["state_before_revocation"] = v["state"]
                    v["state"] = "REVOKED_DATA"
                if reg["active"] == v["version"]:
                    reg["active"] = None
                affected.append({"model_version": v["version"], "state": v["state"]})
                self._event(d, tenant_id, "MODEL_REVOKED", v["version"], actor_role, batch=dataset_id, simulated=True)
        self._save(d, "registry.json", reg)
        return {"dataset_id": dataset_id, "state": "REVOKED", "affected_models": affected, "simulated": True}

    def apply_retention(self, ctx, tenant_id, retention, current_tick, dry_run=True):
        """SYNTHETIC retention enforcement. `retention` = {"max_age_ticks": int, "purge_revoked": bool} (owner policy values are supplied, never defaulted).
        Purged records leave a tombstone (id, content hash, batch) so manifests stay verifiable. Records of the ACTIVE model's lineage are never purged by age."""
        d = self._scope(ctx, tenant_id)
        actor_role = self._role(ctx, REVIEW_ROLES)
        with self._lock(d):
            return self._apply_retention(d, tenant_id, retention, current_tick, actor_role, dry_run)

    def _apply_retention(self, d, tenant_id, retention, current_tick, actor_role, dry_run):
        if not isinstance(retention, dict) or set(retention) != {"max_age_ticks", "purge_revoked"} or not _int(retention["max_age_ticks"]) \
                or retention["max_age_ticks"] < 0 or not isinstance(retention["purge_revoked"], bool) or not _int(current_tick) or current_tick < 0:
            raise Refused("retention_request_invalid")
        bat = self._batches(d, tenant_id)
        reg = self._registry(d, tenant_id)
        protected = set()
        act = next((v for v in reg["versions"] if v["version"] == reg["active"]), None)
        if act is not None:
            for m in (act["train_manifest_sha256"], act["eval_manifest_sha256"]):
                with open(self._p(d, "manifests", m + ".json"), encoding="utf-8") as f:
                    protected |= {x[0] for x in json.load(f)["members"]}
        rows, plan = self._records(d, tenant_id), {"revoked_batch": [], "expired": []}
        for r in rows:
            if retention["purge_revoked"] and bat["batches"][r["batch_id"]]["revoked"] is not None:
                plan["revoked_batch"].append(r)
            elif r["features_as_of"] < current_tick - retention["max_age_ticks"] and r["record_id"] not in protected:
                plan["expired"].append(r)
        counts = {k: len(v) for k, v in plan.items()}
        if not dry_run:
            gone = {r["record_id"]: k for k, v in plan.items() for r in v}
            keep = [r for r in rows if r["record_id"] not in gone]
            with open(self._p(d, "tombstones.jsonl"), "a", encoding="utf-8", newline="\n") as f:
                for r in rows:
                    if r["record_id"] in gone:
                        f.write(canon({"tenant_id": tenant_id, "record_id": r["record_id"], "content_sha256": r["content_sha256"], "batch_id": r["batch_id"], "reason": gone[r["record_id"]]}) + "\n")
            self._atomic(self._p(d, "records.jsonl"), "".join(canon(r) + chr(10) for r in keep).encode("utf-8"))
            for r in rows:
                if r["record_id"] in gone:
                    bat["batches"][r["batch_id"]]["purged"] += 1
            self._save(d, "batches.json", bat)
            self._event(d, tenant_id, "RETENTION_PURGE", actor=actor_role, simulated=True, purged_revoked_batch=counts["revoked_batch"], purged_expired=counts["expired"])
        return {"dry_run": dry_run, "would_purge" if dry_run else "purged": counts, "simulated": True}

    # ---- lookup, availability, prediction ------------------------------------------------------------------------------------------------------
    def model_availability(self, ctx, tenant_id):
        d = self._scope(ctx, tenant_id)
        reg, _sel, why = self._serving(d, tenant_id)
        if reg["active"] is not None and why is not None:
            return {"state": "MODEL_UNAVAILABLE", "model_version": None, "reason": why}
        if reg["active"] is not None:
            return {"state": "ACTIVE", "model_version": reg["active"], "reason": None}
        if any(v["state"] == "REVOKED_DATA" for v in reg["versions"]):
            return {"state": "MODEL_UNAVAILABLE", "model_version": None, "reason": "model_revoked"}
        e = self.eligibility(ctx, tenant_id, "initial")
        return {"state": "MODEL_UNAVAILABLE", "model_version": None, "reason": (e["reasons"] or ["no_approved_model"])[0]}

    def model_version(self, ctx, tenant_id, version):
        d = self._scope(ctx, tenant_id)
        v = next((x for x in self._registry(d, tenant_id)["versions"] if x["version"] == version), None)
        if v is None:
            raise Refused("version_unknown")
        m = v["metrics"]
        out = {"model_version": v["version"], "state": v["state"], "dataset_id": "dataset-version:" + sha(v["lineage_batches"])[:16], "previous_version": v["previous_version"],
                "provenance_sha256": v["provenance_sha256"], "train_manifest_sha256": v["train_manifest_sha256"], "eval_manifest_sha256": v["eval_manifest_sha256"],
                "training_config_sha256": v["training_config_sha256"], "lineage_batches": v["lineage_batches"],
                "evaluation": {"metric": "average_precision", "value": m["average_precision"], "baseline_value": m["prevalence"], "scope": "SYNTHETIC_NOT_PRODUCTION_VALIDATED"}}
        diff = v.get("ap_difference_vs_current")
        if diff is not None:
            iv = diff["interval"]
            out["comparison_to_active"] = {"compared_version": v["previous_version"], "metric": "average_precision_difference", "value": diff["value"],
                                           "interval": iv if isinstance(iv, list) else None, "method": diff["method"]}
        return out

    def _serving(self, d, tenant):
        """(registry, fitted pipeline or None, reason or None). A-09: an active model whose artifact, provenance, manifests, lineage revocation or lineage rights cannot be
        verified is NOT served: the caller reports MODEL_UNAVAILABLE. Tenant-binding violations stay hard denials (Denied)."""
        reg = self._registry(d, tenant)
        if reg["active"] is None:
            return reg, None, None
        try:
            return reg, self._load(d, tenant, reg["active"], full=True), None
        except (Refused, OSError, ValueError, KeyError) as err:
            self._audit({"event": "ACTIVE_MODEL_UNVERIFIABLE", "tenant": tenant, "reason": str(err)[:80]})
            return reg, None, "integrity_unverifiable:" + (str(err) if isinstance(err, Refused) else type(err).__name__)

    def predict(self, ctx, tenant_id, records):
        d = self._scope(ctx, tenant_id)
        self._embedded_tenant(ctx, tenant_id, records)
        reg, sel, why = self._serving(d, tenant_id)
        if reg["active"] is None:
            return {"available": False, "state": "MODEL_UNAVAILABLE", "model_version": None, "reason": "no_approved_model", "predictions": []}
        if why is not None:
            return {"available": False, "state": "MODEL_UNAVAILABLE", "model_version": None, "reason": why, "predictions": []}  # revoked, altered, foreign or rights-unverifiable models never serve
        out = []
        for i, r in enumerate(records):
            f = r.get("features") if isinstance(r, dict) and "features" in r else r
            if not isinstance(f, dict) or set(f) != set(FEATURES) or any(v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0) for v in f.values()):
                raise Refused("record_malformed")
            if all(v is None for v in f.values()):
                out.append({"record_index": i, "score": None, "status": "UNKNOWN_INPUT"})
            else:
                out.append({"record_index": i, "score": self._score(sel, [{"features": f}])[0], "status": "SCORED"})
        return {"available": True, "state": "ACTIVE", "model_version": reg["active"], "predictions": out}

    def _events(self, d, tenant):
        return self._jsonl(d, tenant, "events.jsonl")

    def lifecycle_events(self, ctx, tenant_id):
        d = self._scope(ctx, tenant_id)
        return {"events": [{"seq": e["seq"], "type": e["type"], "model_version": e["model_version"], "actor_role": e["actor_role"]} for e in self._events(d, tenant_id)]}

    def verify_events(self, ctx, tenant_id):
        d = self._scope(ctx, tenant_id)
        prev = "0" * 64
        for n, e in enumerate(self._events(d, tenant_id)):
            body = {k: v for k, v in e.items() if k != "entry_sha256"}
            if e["prev"] != prev or e["seq"] != n or sha(body) != e["entry_sha256"]:
                return False
            prev = e["entry_sha256"]
        return True

    # ---- 11. drift monitoring ------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _distribution(rows):
        out = {}
        for f in FEATURES:
            c = {}
            for r in rows:
                v = r["features"][f]
                k = "unknown" if v is None else str(min(v // 2, 10))
                c[k] = c.get(k, 0) + 1
            out[f] = {k: n / len(rows) for k, n in sorted(c.items())}
        return out

    def monitor_drift(self, ctx, tenant_id):
        d = self._scope(ctx, tenant_id)
        reg = self._registry(d, tenant_id)
        if reg["active"] is None:
            return {"monitored": False, "reason": "no_active_model"}
        v = next(x for x in reg["versions"] if x["version"] == reg["active"])
        bat = self._batches(d, tenant_id)["batches"]
        recs = [r for r in self._records(d, tenant_id) if r["features_as_of"] > v["train_max_tick"] and bat[r["batch_id"]]["revoked"] is None]
        latest = max((r["period"] for r in recs), default=None)
        new = [r for r in recs if r["period"] == latest]  # the most recent cohort after the training snapshot
        if not new:
            return {"monitored": False, "reason": "no_new_records"}
        cur = self._distribution(new)
        psi = {}
        for f in FEATURES:
            keys = set(v["feature_distribution"][f]) | set(cur[f])
            psi[f] = sum((cur[f].get(k, 0) - v["feature_distribution"][f].get(k, 0)) * math.log((cur[f].get(k, 0) + 1e-4) / (v["feature_distribution"][f].get(k, 0) + 1e-4)) for k in keys)
        flagged = [f for f in FEATURES if psi[f] > self.policy["drift_psi_threshold"]]
        if flagged:
            self._event(d, tenant_id, "DRIFT_FLAGGED", reg["active"])
        return {"monitored": True, "psi": psi, "flagged_features": flagged, "threshold": self.policy["drift_psi_threshold"]}
