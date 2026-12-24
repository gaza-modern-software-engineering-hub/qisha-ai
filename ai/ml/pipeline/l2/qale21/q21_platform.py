"""v1.21 QALE platform: institutional adaptive learning over the v1.20 canonical data layer. LOCAL SYNTHETIC PROTOTYPE. Standard library only.

Scope and honesty: every approval and activation is SIMULATED; there is no production mode, no network, no deployment, no automatic activation and no cross-tenant learning.
The tenant of every call comes from a platform-signed context, never from a request argument. Canonical records live in memory (their persistence is the Full-Stack track);
datasets, model versions, evaluations, requests, monitoring reports and the hash-chained lifecycle log live in hash-bound files under the data root.

Reused (not rebuilt): the v1.20 canonical store/features/profiles/readiness/prediction gate (pipeline/l2/canonical, xai), the stdlib model and evaluation code
(pipeline/l2/training) and the v1.9-v1.11 QALE ideas (tenant contexts, evaluation reservations, versioned outcomes, lineage revocation, rollback gates)."""
import hashlib
import os
import platform as _platform
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import q21_base as bs  # noqa: E402
import q21_objectives as ob  # noqa: E402
import q21_data as dt  # noqa: E402
import q21_refs  # noqa: E402
import q21_train as tr  # noqa: E402
import q21_drift as dr  # noqa: E402
import canon_features as cf  # noqa: E402
import canon_profiles as pf  # noqa: E402
import canon_readiness as rd  # noqa: E402
import canon_schema as cs  # noqa: E402
import canon_store as st  # noqa: E402
import paired as skill  # noqa: E402
import prediction_response as pr  # noqa: E402
import models  # noqa: E402
from q21_base import Denied, Refused  # noqa: E402

REQUESTER, INST_REV, PLAT_REV = bs.ROLES
REVIEWERS = (INST_REV, PLAT_REV)
REVOCATION_REASONS = ("RIGHTS_WITHDRAWN", "CONSENT_WITHDRAWN", "DATA_QUALITY_RECALL")
TERMINAL = ("REJECTED", "REVOKED", "RETIRED", "INTERRUPTED_NOT_EVALUATED")
LIMITATIONS = ["synthetic/simulated evidence only; no real institutional validation", "an explanation describes the model, not a cause", "calibration and threshold come from development data",
               "the model is bound to one institution, one objective and one feature profile"]


class EvaluationReuse(Refused):
    """The evaluation window or cohort overlaps one that was already consumed."""


def _env_fingerprint():
    files = sorted(n for n in os.listdir(_HERE) if n.endswith(".py"))
    code = hashlib.sha256()
    for n in files:
        with open(os.path.join(_HERE, n), "rb") as f:
            code.update(n.encode() + f.read())
    return {"python": sys.version.split()[0], "os_family": _platform.system(), "machine": _platform.machine(), "models_implementation": models.VERSION, "qale21": bs.VERSION,
            "qale21_code_sha256": code.hexdigest(), "dictionary_version": pf.DICTIONARY_VERSION}


class Platform:
    def __init__(self, root, policy, nonce=None, store=None, canon=None, locks=None):
        """v1.22: store, canon and locks are the persistence seams; the defaults keep the v1.21 file/in-memory behaviour."""
        self.fs = store if store is not None else bs.FileStore(root)
        self.policy = bs.stable(tr.check_policy(policy))
        self.policy_sha256 = bs.sha(self.policy)
        self._signer = bs.Signer(os.urandom(32))
        self._locks = locks if locks is not None else bs.Locks()
        self.canon = canon if canon is not None else st.CanonicalStore()
        self.refs = None  # PROPOSAL: a q21_refs.KeyRing; None keeps the unkeyed references
        self._fault = None
        self._vc = {}
        meta = self.fs.read(("platform.json",))
        if meta is None:
            meta = {"nonce": nonce or os.urandom(16).hex(), "version": bs.VERSION, "policy": self.policy, "policy_sha256": self.policy_sha256, "mode": bs.MODE}
            self.fs.write(("platform.json",), meta)
        elif meta["policy_sha256"] != self.policy_sha256:
            raise Refused("policy_differs_from_frozen_evidence")  # the whole policy is frozen at first use
        self._nonce = meta["nonce"]
        self._env = _env_fingerprint()

    # ================================================================== operator actions =====================================================================
    def register_tenant(self, tenant_id):
        bs.safe_id(tenant_id, "tenant_id")
        p = ("tenants", tenant_id, "identity.json")
        if not self.fs.exists(*p):
            self.fs.write(p, {"tenant_id": tenant_id, "binding": bs.sha(["binding", self._nonce, tenant_id])}, exclusive=True)
            bs.chain_append(self.fs, tenant_id, "TENANT_REGISTERED", actor_role="platform_operator")
        return {"tenant_id": tenant_id, "state": "REGISTERED"}

    def issue_context(self, tenant_id, principal, roles):
        self._tenant_ok(tenant_id)
        bs.safe_id(principal, "principal")
        roles = tuple(sorted(set(roles)))
        if not roles or any(r not in bs.ROLES for r in roles):
            raise Refused("roles_invalid")
        return bs.Ctx(tenant_id, principal, roles, self._signer.sign(tenant_id, principal, roles))

    def set_clock(self, now):
        if isinstance(now, bool) or not isinstance(now, (int, float)) or now < 0:
            raise Refused("clock_invalid")
        cur = self.clock()
        if now < cur:
            raise Refused("clock_must_not_decrease")
        self.fs.write(("clock.json",), {"now": now})

    def clock(self):
        c = self.fs.read(("clock.json",))
        return c["now"] if c else 0.0

    def set_rights(self, tenant_id, context, expires_at=None):
        self._tenant_ok(tenant_id)
        if context not in cs.RIGHTS:
            raise Refused("rights_context_invalid")
        self.fs.write(("tenants", tenant_id, "rights.json"), {"context": context, "expires_at": expires_at})
        bs.chain_append(self.fs, tenant_id, "RIGHTS_SET", actor_role="platform_operator", context=context, expires_at=expires_at)

    def register_equivalence(self, model_target, objective_name, evidence_id):
        ob.prediction_objective(objective_name)
        bs.safe_id(evidence_id, "evidence_id")
        cur = self.fs.read(("public", "equivalences.json"), {})
        cur["%s>%s" % (model_target, objective_name)] = evidence_id
        self.fs.write(("public", "equivalences.json"), cur)

    def register_public_baseline(self, descriptor, rows):
        """A baseline is usable for A, C, D and E only if it is QUALIFIED (independent external validation, resolved target, rights, calibration evidence: checked by the v1.20
        eligibility function) or an explicitly SYNTHETIC mechanism-only artifact. OULAD, UPV and UCI 697 research models fail this check and cannot be registered."""
        keys = {"baseline_id", "origin", "domains", "objective", "target_id", "feature_ids", "semantic_signatures", "dictionary_version", "card"}
        if not isinstance(descriptor, dict) or set(descriptor) != keys:
            raise Refused("baseline_descriptor_invalid")
        bid = bs.safe_id(descriptor["baseline_id"], "baseline_id")
        o = ob.prediction_objective(descriptor["objective"])
        reasons = []
        if descriptor["origin"] == "SYNTHETIC_MECHANISM_ONLY":
            qual = "MECHANISM_ONLY_SYNTHETIC"
        elif descriptor["origin"] == "PUBLIC_QUALIFIED":
            card = descriptor["card"] or {}
            el = rd.model_eligibility(card, o["target_id"], {f: {"status": "AVAILABLE"} for f in card.get("feature_ids", [])})
            reasons += el["reasons"]
            if card.get("evaluation") != "EXTERNAL_VALIDATION":
                reasons.append("public_baseline_needs_external_validation")
            qual = "QUALIFIED"
        else:
            reasons.append("origin_not_allowed:%s" % descriptor["origin"])
            qual = "NOT_QUALIFIED"
        tc = ob.target_route(descriptor["target_id"], descriptor["objective"], self.fs.read(("public", "equivalences.json"), {}))
        if tc["status"] not in ("COMPATIBLE", "COMPATIBLE_BY_DOCUMENTED_EQUIVALENCE"):
            reasons.append("target:" + tc["status"])
        if reasons:
            raise Refused("baseline_not_registered:" + ";".join(sorted(set(reasons))))
        feats = list(descriptor["feature_ids"])
        if not feats or any(f not in pf.FEATURES for f in feats):
            raise Refused("baseline_features_invalid")
        for r in rows:
            if not isinstance(r, dict) or set(r) != {"features", "label"} or r["label"] not in (0, 1) or isinstance(r["label"], bool) or set(r["features"]) != set(feats):
                raise Refused("baseline_row_invalid")
            if any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))) for v in r["features"].values()):
                raise Refused("baseline_row_invalid")
        if len({r["label"] for r in rows}) < 2:
            raise Refused("baseline_needs_both_classes")
        body = dict(descriptor, qualification=qual, rows=rows, domains=list(descriptor["domains"]))
        body["sha256"] = bs.sha({"descriptor": descriptor, "rows": rows})
        body["pipeline"] = tr.baseline_pipeline([{"features": r["features"], "label": r["label"]} for r in rows], feats, self.policy["seed"])
        path = ("public", bid + ".json")
        if self.fs.exists(*path):
            if self.fs.read(path, required=True)["sha256"] != body["sha256"]:
                raise Refused("public_baseline_is_immutable")
            return {"baseline_id": bid, "state": "ALREADY_REGISTERED", "qualification": qual, "sha256": body["sha256"]}
        self.fs.write(path, body)
        return {"baseline_id": bid, "state": "REGISTERED", "qualification": qual, "sha256": body["sha256"], "evidence_class": bs.EVIDENCE_CLASS}

    def _baseline(self, bid):
        bs.safe_id(bid, "baseline_id")
        b = self.fs.read(("public", bid + ".json"), required=True)
        if bs.sha({"descriptor": {k: b[k] for k in ("baseline_id", "origin", "domains", "objective", "target_id", "feature_ids", "semantic_signatures", "dictionary_version", "card")},
                   "rows": b["rows"]}) != b["sha256"]:
            raise Refused("public_baseline_altered")
        return b

    # ================================================================== authentication and tenant scope ==========================================================
    def _tenant_ok(self, tenant_id):
        bs.safe_id(tenant_id, "tenant_id")
        ident = self.fs.read(("tenants", tenant_id, "identity.json"))
        if not ident or ident["binding"] != bs.sha(["binding", self._nonce, tenant_id]):
            raise Denied("tenant_unknown_or_identity_altered")
        return tenant_id

    def _audit_denial(self, tenant, reason, claimed=None):
        try:
            bs.chain_append(self.fs, tenant, "DENIED", reason=reason, claimed_tenant=str(claimed)[:64] if claimed is not None else None)
        except (Denied, Refused, OSError):
            pass

    def _auth(self, ctx, tenant_id=None, roles=None):
        if not self._signer.verify(ctx):
            raise Denied("context_not_authentic")
        t = self._tenant_ok(ctx.tenant)
        if tenant_id is not None and tenant_id != t:
            self._audit_denial(t, "request_tenant_differs_from_context", tenant_id)
            raise Denied("request_tenant_differs_from_authenticated_tenant")
        if roles is not None and not set(ctx.roles) & set(roles):
            self._audit_denial(t, "role_not_permitted")
            raise Denied("role_not_permitted")
        return t

    def _event(self, tenant, etype, **f):
        return bs.chain_append(self.fs, tenant, etype, **f)

    # ================================================================== institution config, ingestion ==============================================================
    def configure_institution(self, ctx, domains, objectives, offset_days, tenant_id=None):
        t = self._auth(ctx, tenant_id, (REQUESTER,) + REVIEWERS)
        if not isinstance(domains, list) or not domains or any(d not in cs.DOMAINS for d in domains):
            raise Refused("domains_invalid")
        if not isinstance(objectives, list) or not objectives or any(o not in ob.OBJECTIVES for o in objectives):
            raise Refused("objectives_invalid")
        if isinstance(offset_days, bool) or not isinstance(offset_days, (int, float)) or offset_days < 0:
            raise Refused("offset_days_invalid")
        with self._locks.get(t):
            cur = self.fs.read(("tenants", t, "config.json"))
            ver = (cur["config_version"] + 1) if cur else 1
            cfg = {"tenant_id": t, "config_version": ver, "domains": domains, "objectives": sorted(objectives), "offset_days": offset_days, "dictionary_version": pf.DICTIONARY_VERSION}
            self.fs.write(("tenants", t, "config.json"), cfg)
            self._event(t, "CONFIG_SET", actor_role=ctx.roles[0], config_version=ver)
        return cfg

    def config(self, ctx, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        return self.fs.read(("tenants", t, "config.json"), required=True)

    def _cfg(self, t, objective_name):
        cfg = self.fs.read(("tenants", t, "config.json"))
        if cfg is None:
            raise Refused("institution_not_configured")
        if objective_name not in cfg["objectives"]:
            raise Refused("objective_not_configured")
        return cfg

    def ingest(self, ctx, entity, record, tenant_id=None):
        t = self._auth(ctx, tenant_id, (REQUESTER,))
        try:
            with self._locks.get(t):
                return self.canon.ingest(entity, record, t)
        except st.TenantViolation:
            self._audit_denial(t, "record_tenant_differs_from_context", record.get("tenant_id") if isinstance(record, dict) else None)
            raise Denied("record_tenant_differs_from_authenticated_tenant") from None
        except st.ImmutableSnapshot as err:
            raise Refused(str(err)) from None

    def ingest_many(self, ctx, items, tenant_id=None):
        counts = {}
        for entity, rec in items:
            r = self.ingest(ctx, entity, rec, tenant_id)
            counts[r] = counts.get(r, 0) + 1
        return counts

    def quarantine_summary(self, ctx):
        t = self._auth(ctx)
        q = [e for e in self.canon.quarantine if e["tenant_id"] == t]
        out = {}
        for e in q:
            k = "%s:%s" % (e["entity"], e["reason"])
            out[k] = out.get(k, 0) + 1
        return {"tenant_id": t, "quarantined": out}

    # ================================================================== revocation and rights ===================================================================
    def _revocations(self, t):
        doc = self.fs.read(("tenants", t, "revocations.json"), {"learners": [], "sources": [], "datasets": [], "log": []})
        doc = dt.hide_revocations(self._nonce, t, doc)  # also covers a document written before references were introduced
        self._need_keys(doc["learners"])
        return doc

    def _enrolled(self):
        return self.fs.read(("public", "learner_ref_keys.json"), {})

    def enrol_learner_ref_keys(self):
        """Operator action: record a verifier for every configured key. A key id that was enrolled with another key is refused."""
        cur = self._enrolled()
        for kid in self.refs.ids():
            if cur.setdefault(kid, self.refs.verifier(kid)) != self.refs.verifier(kid):
                raise Refused(q21_refs.UNAVAILABLE)
        self.fs.write(("public", "learner_ref_keys.json"), cur)

    def _usable(self, kid):
        return self.refs is not None and kid in self.refs.ids() and self._enrolled().get(kid) == self.refs.verifier(kid)

    def _need_keys(self, stored):
        """Fails closed: a keyed reference that cannot be recomputed would let a revoked learner or a consumed window pass."""
        if not all(self._usable(kid) for kid in {r.split(":")[1] for r in stored if r.startswith(q21_refs.MARKS)}):
            raise Refused(q21_refs.UNAVAILABLE)

    def _written(self, t, unkeyed):
        if self.refs is None:
            return unkeyed
        if not self._usable(self.refs.active):
            raise Refused(q21_refs.UNAVAILABLE)
        return self.refs.keyed(self.refs.active, t, unkeyed)

    def _candidates(self, t, unkeyed):
        """Every form under which a value may be stored: unkeyed (older rows) and one per configured key."""
        return [unkeyed] + [self.refs.keyed(k, t, unkeyed) for k in (self.refs.ids() if self.refs else ())]

    def _row_candidates(self, t, row):
        return self._candidates(t, dt.row_ref(self._nonce, t, dt.row_key(row)))

    def _learner_revoked(self, t, learner_id, revoked):
        return any(c in revoked for c in self._candidates(t, dt.learner_ref(self._nonce, t, learner_id)))

    def _learner_ref(self, t, learner_id):
        return self._written(t, dt.learner_ref(self._nonce, t, learner_id))

    def _row_ref(self, t, row):
        return self._written(t, dt.row_ref(self._nonce, t, dt.row_key(row)))

    def _view(self, t):
        rv = self._revocations(t)
        sizes = tuple(sorted((e, len(b)) for (tn, e), b in self.canon._records.items() if tn == t))
        key = (bs.sha(rv), sizes)
        c = self._vc.get(t)
        if c and c[0] == key:
            return c[1]
        v = dt.FilteredView(self.canon.view(t), rv["sources"], rv["learners"], is_revoked=lambda i, held: self._learner_revoked(t, i, held))
        self._vc[t] = (key, v)
        return v

    def _rights_problem(self, t, contexts=()):
        r = self.fs.read(("tenants", t, "rights.json"))
        if r is None:
            return "rights_record_missing"
        if r["expires_at"] is not None and self.clock() >= r["expires_at"]:
            return "rights_expired"
        extra = [c for c in contexts if c != r["context"]]
        if extra:
            return "records_outside_rights_context:" + ",".join(sorted(extra))
        return None

    def revoke(self, ctx, scope, ids, reason, tenant_id=None):
        """scope: learners | sources | datasets. Propagates to every dataset and model version whose lineage touches the revoked items; a revoked model is unavailable at once."""
        t = self._auth(ctx, tenant_id, REVIEWERS)
        if scope not in ("learners", "sources", "datasets") or reason not in REVOCATION_REASONS or not isinstance(ids, list) or not ids:
            raise Refused("revocation_invalid")
        for i in ids:
            bs.safe_id(i, "revoked_id")
        with self._locks.get(t):
            rv = self._revocations(t)
            kept = [self._learner_ref(t, i) for i in ids] if scope == "learners" else ids
            rv[scope] = sorted(set(rv[scope]) | set(kept))
            rv["log"].append({"scope": scope, "ids": sorted(kept), "reason": reason, "tick": self.clock(), "by": ctx.principal})
            self.fs.write(("tenants", t, "revocations.json"), rv)
            self._event(t, "REVOCATION", actor_role=ctx.roles[0], scope=scope, count=len(ids), reason=reason)
            hit = self._propagate_revocation(t)
        return {"revoked": {scope: sorted(ids)}, "models_revoked": hit}

    def _lineage_revoked(self, t, dataset_ids):
        rv = self._revocations(t)
        for dsid in dataset_ids:
            if dsid in rv["datasets"]:
                return "dataset_revoked:" + dsid
            ds = self.fs.read(("tenants", t, "datasets", dsid + ".json"))
            if ds is None:
                return "dataset_missing:" + dsid
            if set(ds["manifest"]["source_ids"]) & set(rv["sources"]):
                return "dataset_source_revoked:" + dsid
            if rv["learners"] and any(self._learner_revoked(t, i, set(rv["learners"])) for i in {r["learner_id"] for r in ds["rows"]}):
                return "dataset_learner_revoked:" + dsid
        return None

    def _propagate_revocation(self, t):
        reg, hit = self._registry(t), []
        for obj, e in reg["objectives"].items():
            for vid in e["versions"]:
                rec = self.fs.read(("tenants", t, "models", vid + ".json"), required=True)
                if rec["state"] in ("REVOKED",):
                    continue
                if self._lineage_revoked(t, [d["dataset_id"] for d in rec["dataset_manifests"]]):
                    self._set_state(t, rec, "REVOKED", "lineage_revoked")
                    hit.append(vid)
                    if e["active"] == vid:
                        e["active"] = None
        self.fs.write(("tenants", t, "registry.json"), reg)
        if hit:
            self._event(t, "REVOCATION_PROPAGATED", models=hit)
        return hit

    # ================================================================== data: availability, readiness, datasets ===================================================
    def _availability(self, t, domains, as_of=None):
        v = self._view(t)
        return v.availability(pf.select_profiles(domains), as_of), ob.semantic_signatures(v, as_of)

    def feature_compatibility(self, ctx, as_of=None, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        cfg = self.fs.read(("tenants", t, "config.json"), required=True)
        av, sg = self._availability(t, cfg["domains"], as_of)
        return {"tenant_id": t, "dictionary_version": pf.DICTIONARY_VERSION, "as_of": as_of, "features": {f: dict(a, signature=sg[f]) for f, a in sorted(av.items())},
                "summary": pf.profile_summary(av)}

    def build_dataset(self, ctx, objective_name, offset_days=None, label_known_at=None, tenant_id=None):
        t = self._auth(ctx, tenant_id, (REQUESTER,))
        cfg = self._cfg(t, objective_name)
        off = cfg["offset_days"] if offset_days is None else offset_days
        known = self.clock() if label_known_at is None else label_known_at
        if isinstance(known, bool) or not isinstance(known, (int, float)) or known > self.clock():
            raise Refused("label_known_at_after_the_platform_clock")
        with self._locks.get(t):
            view = self._view(t)
            rows, snaps, excl = dt.build_rows(view, objective_name, cfg["domains"], off, known, now=known)
            for s in snaps:
                try:
                    self.canon.ingest("feature_snapshot", s, t)
                except st.ImmutableSnapshot as err:
                    raise Refused(str(err)) from None
            if not rows:
                raise Refused("no_labelled_rows")
            existing = sorted((self.fs.read(("tenants", t, "datasets", n), required=True) for n in self.fs.names("tenants", t, "datasets")
                               if n.startswith("DS-" + objective_name + "-")), key=lambda d: d["manifest"]["version"])
            parent = existing[-1] if existing else None
            if parent and parent["manifest"]["row_fingerprint"] == dt.fingerprint(rows):
                return {"status": "UNCHANGED", "manifest": parent["manifest"]}
            man = dt.manifest(t, objective_name, (parent["manifest"]["version"] + 1) if parent else 1, rows, excl, cfg["domains"], off, known, view,
                              parent["manifest"]["dataset_id"] if parent else None, dt.diff_rows(parent["rows"], rows) if parent else None)
            problem = self._rights_problem(t, man["rights_contexts"])
            if problem:
                raise Refused(problem)
            self.fs.write(("tenants", t, "datasets", man["dataset_id"] + ".json"), {"manifest": man, "rows": rows}, exclusive=True)
            self._event(t, "DATASET_BUILT", actor_role=ctx.roles[0], dataset_id=man["dataset_id"], rows=len(rows), fingerprint=man["row_fingerprint"])
        return {"status": "BUILT", "manifest": man}

    def _dataset(self, t, dsid):
        bs.safe_id(dsid, "dataset_id")
        ds = self.fs.read(("tenants", t, "datasets", dsid + ".json"), required=True)
        if ds["manifest"]["tenant_id"] != t or dt.fingerprint(ds["rows"]) != ds["manifest"]["row_fingerprint"]:
            raise Refused("dataset_altered_or_foreign")
        return ds

    def datasets(self, ctx, objective_name=None, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        out = []
        for n in self.fs.names("tenants", t, "datasets"):
            m = self.fs.read(("tenants", t, "datasets", n), required=True)["manifest"]
            if objective_name is None or m["objective"] == objective_name:
                out.append(m)
        return sorted(out, key=lambda m: (m["objective"], m["version"]))

    def dataset_readiness(self, ctx, dataset_id, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        m = self._dataset(t, dataset_id)["manifest"]
        p, c = self.policy, m["classes"]
        why = []
        if c["labelled"] < p["min_labelled"]:
            why.append("labelled_rows_below_policy")
        if c["positives"] < p["min_positives"]:
            why.append("positives_below_policy")
        if c["negatives"] < p["min_negatives"]:
            why.append("negatives_below_policy")
        revoked = self._lineage_revoked(t, [dataset_id])
        if revoked:
            why.append(revoked)
        return {"dataset_id": dataset_id, "classes": c, "supports_training": not why, "reasons": why, "policy_origin": p["policy_origin"], "row_fingerprint": m["row_fingerprint"],
                "rights_problem": self._rights_problem(t, m["rights_contexts"])}

    # ================================================================== registry ================================================================================
    def _registry(self, t):
        return self.fs.read(("tenants", t, "registry.json"), {"objectives": {}})

    def _set_state(self, t, rec, state, why=""):
        old = rec["state"]
        rec = dict(rec, state=state)
        rec["state_history"] = rec.get("state_history", []) + [{"from": old, "to": state, "tick": self.clock(), "why": why}]
        self.fs.write(("tenants", t, "models", rec["version"] + ".json"), rec)
        self._event(t, "STATE_" + state, model_version=rec["version"], previous=old, why=why)
        return rec

    def _rec(self, t, vid):
        bs.safe_id(vid, "version")
        return self.fs.read(("tenants", t, "models", vid + ".json"), required=True)

    def _pipeline(self, t, rec):
        a = self.fs.read(("tenants", t, "models", rec["version"] + ".artifact.json"), required=True)
        if bs.sha(a) != rec["artifact_fingerprint"]:
            raise Refused("artifact_fingerprint_mismatch")
        return a

    def _card(self, rec, rights_ok):
        ev = rec["evaluation"]
        return {"model_id": rec["version"], "version": rec["version"], "target_id": rec["target_id"], "semantics_status": "RESOLVED",
                "evaluation": "INSTITUTION_HOLDOUT" if ev and ev.get("decision") == "PASS" else "NONE", "calibration_evidence": bool(rec["calibration_evidence"]),
                "rights_cleared": rights_ok, "feature_ids": rec["feature_profile"]["required"], "registry_state": "CANDIDATE"}

    def _gates(self, t, rec, activation=False):
        """Reasons why this version may NOT serve (empty = it may). Used for activation, rollback and every prediction."""
        why = []
        allowed = ("APPROVED", "SUPERSEDED") if activation else ("ACTIVE",)
        if rec["state"] not in allowed:
            why.append("state_not_%s:%s" % ("activatable" if activation else "serving", rec["state"]))
        try:
            pipe = self._pipeline(t, rec)
        except (Refused, Denied) as err:
            return ["artifact_unverifiable:" + str(err)[:60]], None, None
        if bs.sha({k: v for k, v in rec.items() if k not in ("state", "state_history", "evaluation", "record_core_sha256")}) != rec["record_core_sha256"]:
            why.append("record_altered")
        lin = self._lineage_revoked(t, [d["dataset_id"] for d in rec["dataset_manifests"]])
        if lin:
            why.append("lineage:" + lin)
        for d in rec["dataset_manifests"]:
            try:
                if self._dataset(t, d["dataset_id"])["manifest"]["row_fingerprint"] != d["row_fingerprint"]:
                    why.append("dataset_fingerprint_differs")
            except Refused as err:
                why.append("dataset_unverifiable:" + str(err)[:40])
        ev = rec["evaluation"]
        if not ev:
            why.append("no_evaluation_evidence")
        else:
            e = self.fs.read(("tenants", t, "evaluations", ev["evidence_id"] + ".json"))
            if e is None or bs.sha(e) != ev["evidence_sha256"]:
                why.append("evaluation_evidence_unverifiable")
            elif e["decision"] != "PASS" or e["candidate_artifact_fingerprint"] != rec["artifact_fingerprint"]:
                why.append("evaluation_not_a_pass_for_this_artifact")
            else:
                lin2 = self._lineage_revoked(t, e.get("evaluation_dataset_ids", []))
                if lin2:
                    why.append("evaluation_" + lin2)
        cfg = self.fs.read(("tenants", t, "config.json"))
        if not cfg or rec["objective"] not in cfg["objectives"]:
            why.append("objective_not_configured")
            return why, pipe, None
        if ob.OBJECTIVES[rec["objective"]]["target_id"] != rec["target_id"]:
            why.append("target_unresolved_or_changed")
        rp = self._rights_problem(t, rec["rights"]["covered_contexts"])
        if rp:
            why.append(rp)
        av, sg = self._availability(t, cfg["domains"])
        pc = ob.profile_compatibility(rec["feature_profile"], av, sg)
        why += pc["reasons"]
        el = rd.model_eligibility(self._card(rec, rp is None), ob.OBJECTIVES[rec["objective"]]["target_id"], av)
        if not el["eligible"]:
            why += ["eligibility:" + r for r in el["reasons"]]
        return sorted(set(why)), pipe, el

    # ================================================================== retraining eligibility ==================================================================
    def _lineage_rows(self, t, rec):
        rows = {}
        for d in rec["dataset_manifests"]:
            for r in self._dataset(t, d["dataset_id"])["rows"]:
                rows[dt.row_key(r)] = r
        return rows

    def retraining_eligibility(self, ctx, objective_name, dataset_id, tenant_id=None):
        """May a retraining REQUEST be filed? All required checks must pass; at least one trigger must exist. Never starts training and never activates."""
        t = self._auth(ctx, tenant_id)
        self._cfg(t, objective_name)
        p = self.policy
        ds = self._dataset(t, dataset_id)
        m, rows = ds["manifest"], ds["rows"]
        reg = self._registry(t)["objectives"].get(objective_name, {"versions": [], "active": None})
        active = self._rec(t, reg["active"]) if reg["active"] else None
        checks, triggers = {}, []
        lineage = self._lineage_rows(t, active) if active else {}
        part = active["training_partition"] if active else {"dev_cutoff": -1}
        new = [r for r in rows if dt.row_key(r) not in lineage and r["as_of"] > part["dev_cutoff"]]
        changed = sum(1 for r in rows if dt.row_key(r) in lineage and lineage[dt.row_key(r)]["label"] != r["label"])
        checks["mature_outcomes"] = {"pass": len(new) >= p["min_new_mature_labels"], "value": len(new), "policy": p["min_new_mature_labels"]}
        feats = [f for f in ob.usable_features(m["domains"]) if m["unknown_rate"].get(f, 1.0) < 1.0]
        worst = max((dt.unknown_rates(new, feats).values()), default=1.0) if new else 1.0
        checks["quality"] = {"pass": bool(new) and worst <= p["max_unknown_rate"], "value": worst, "policy": p["max_unknown_rate"], "note": "worst unknown rate over observable features in the new rows"}
        cfg = self.fs.read(("tenants", t, "config.json"), required=True)
        if active:
            av, sg = self._availability(t, cfg["domains"])
            pc = ob.profile_compatibility(active["feature_profile"], av, sg)
            checks["compatibility"] = {"pass": pc["compatible"], "reasons": pc["reasons"]}
        else:
            checks["compatibility"] = {"pass": True, "reasons": [], "note": "no active model: compatibility is checked at training"}
        allr = {dt.row_key(r): r for r in rows}
        c = dt.class_counts(list(allr.values()))
        checks["class_support"] = {"pass": c["positives"] >= p["min_positives"] and c["negatives"] >= p["min_negatives"] and c["labelled"] >= p["min_labelled"], "value": c}
        periods = sorted({int(r["as_of"] // p["period_length"]) for r in new})
        checks["temporal_coverage"] = {"pass": len(periods) >= p["min_distinct_periods"], "value": len(periods), "policy": p["min_distinct_periods"]}
        rp = self._rights_problem(t, m["rights_contexts"])
        checks["rights"] = {"pass": rp is None, "reasons": [rp] if rp else []}
        lr = self._lineage_revoked(t, [dataset_id])
        checks["dataset_not_revoked"] = {"pass": lr is None, "reasons": [lr] if lr else []}
        consumed = [w["eval_to"] for w in self._reservations(t)]
        last_to = max(consumed, default=-1)
        dev_learners = {r["learner_id"] for r in rows if r["as_of"] <= part["dev_cutoff"]}
        fresh = [r for r in new if r["as_of"] > last_to and r["learner_id"] not in dev_learners]
        fc = dt.class_counts(fresh)
        checks["independent_evaluation_evidence"] = {"pass": fc["labelled"] >= p["min_eval_labelled"] and fc["positives"] >= p["min_eval_positives"] and fc["negatives"] >= p["min_eval_negatives"],
                                                    "value": fc, "note": "rows that could form a fresh, learner-disjoint evaluation cohort after every consumed window"}
        if len(new) >= p["min_new_mature_labels"]:
            triggers.append("new_mature_outcomes")
        if changed:
            triggers.append("outcome_corrections:%d" % changed)
        last_mon = self.fs.read(("tenants", t, "monitoring", "latest-%s.json" % objective_name))
        if last_mon:
            if last_mon["distribution"].get("flagged"):
                triggers.append("drift_flagged")
            if (last_mon["performance"] or {}).get("flagged"):
                triggers.append("performance_degradation")
        checks["previous_performance"] = {"pass": True, "value": (last_mon or {}).get("recommendation", {}).get("action"), "note": "reported; degradation is a trigger, not a requirement"}
        ok = all(c_["pass"] for c_ in checks.values())
        reasons = [k for k, c_ in checks.items() if not c_["pass"]] + ([] if triggers else ["no_trigger"])
        return {"eligible": ok and bool(triggers), "reasons": reasons, "checks": checks, "triggers": triggers, "policy_origin": p["policy_origin"], "automatic_training": False,
                "automatic_activation": False, "request_may_be_filed": ok and bool(triggers)}

    # ================================================================== readiness / cold start =================================================================
    def readiness(self, ctx, objective_name, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        o = ob.objective(objective_name)
        base = {"objective": objective_name, "evidence_class": bs.EVIDENCE_CLASS, "deterministic_measurement_available": True, "invented_risk_predictions": False}
        if o["kind"] != "PREDICTION":
            return dict(base, state="MODEL_UNAVAILABLE", reasons=["measurement_only_objective"], note="descriptive measurement stays available")
        cfg = self.fs.read(("tenants", t, "config.json"))
        if cfg is None or objective_name not in cfg["objectives"]:
            return dict(base, state="MODEL_UNAVAILABLE", reasons=["objective_not_configured"])
        e = self._registry(t)["objectives"].get(objective_name, {"versions": [], "active": None})
        if e["active"]:
            rec = self._rec(t, e["active"])
            why, _, _ = self._gates(t, rec)
            if not why:
                return dict(base, state="MODEL_ELIGIBLE", reasons=[], model_version=rec["version"])
        recs = [self._rec(t, v) for v in e["versions"]]
        live = [r for r in recs if r["state"] not in TERMINAL]
        if any(r["state"] in ("EVALUATED_ELIGIBLE", "APPROVED") for r in live):
            return dict(base, state="CANDIDATE_AVAILABLE", reasons=["awaiting_review_or_activation"], candidates=[r["version"] for r in live if r["state"] in ("EVALUATED_ELIGIBLE", "APPROVED")])
        if any(r["state"] in ("EVALUATION_REQUIRED", "CANDIDATE_REGISTERED") for r in live):
            return dict(base, state="EVALUATION_REQUIRED", reasons=["independent_evaluation_not_completed"])
        av, sg = self._availability(t, cfg["domains"])
        view = self._view(t)
        if not any(a["status"] == "AVAILABLE" for a in av.values()):
            return dict(base, state="INCOMPATIBLE_FEATURE_PROFILE", reasons=["no_feature_of_the_domain_profiles_is_available"])
        out_types = {r["outcome_type"] for r in view.records("outcome_event")}
        if out_types and o["outcome_type"] not in out_types:
            return dict(base, state="INCOMPATIBLE_TARGET", reasons=["institution_records_%s_but_objective_needs_%s" % (",".join(sorted(out_types)), o["outcome_type"])])
        now = self.clock()
        learners = len({r["learner_id"] for r in view.records("enrollment")})
        rows, _, excl = dt.build_rows(view, objective_name, cfg["domains"], cfg["offset_days"], now, now=now)
        c = dt.class_counts(rows)
        p = self.policy
        extra = {"learners_enrolled": learners, "mature_labelled_rows": c["labelled"], "positives": c["positives"], "negatives": c["negatives"], "policy_origin": p["policy_origin"], "excluded": excl}
        if learners < p["min_labelled"]:
            return dict(base, state="INSUFFICIENT_DATA", reasons=["enrolled_learners_below_policy"], **extra)
        if c["labelled"] < p["min_labelled"] or c["positives"] < p["min_positives"] or c["negatives"] < p["min_negatives"]:
            return dict(base, state="INSUFFICIENT_MATURE_OUTCOMES", reasons=["mature_outcomes_or_class_support_below_policy"], **extra)
        prior = sorted({"%s:%s" % (r["version"], r["state"]) for r in recs if r["state"] in TERMINAL or r["state"] in ("SUPERSEDED", "ROLLED_BACK_FROM", "INTERRUPTED_NOT_EVALUATED")})
        reasons = ["no_trained_model_yet" if not recs else "no_version_may_serve:" + ",".join(prior)] + (["active_model_gate:" + ",".join(self._gates(t, self._rec(t, e["active"]))[0])] if e["active"] else [])
        return dict(base, state="MODEL_UNAVAILABLE", reasons=reasons, training_may_be_requested=True, **extra)

    def model_availability(self, ctx, objective_name, tenant_id=None):
        r = self.readiness(ctx, objective_name, tenant_id)
        return {"objective": objective_name, "state": r["state"], "available": r["state"] == "MODEL_ELIGIBLE", "model_version": r.get("model_version"), "reasons": r["reasons"]}

    # ================================================================== evaluation reservations ==================================================================
    def _reservations(self, t):
        out = []
        for n in self.fs.names("tenants", t, "evaluations"):
            if n.endswith(".reservation.json"):
                out.append(self.fs.read(("tenants", t, "evaluations", n), required=True))
        return out

    def _window_problem(self, t, part, evl):
        keys = {c for r in evl for c in self._row_candidates(t, r)}
        for w in self._reservations(t):
            if part["eval_from"] <= w["eval_to"]:
                return "evaluation_window_not_after_consumed_window"
            member = dt.hide_reservation(self._nonce, t, w)["member_keys"]
            self._need_keys(member)
            if keys & set(member):
                return "evaluation_cohort_overlaps_consumed_window"
        return None

    def _reserve(self, t, cohort_sha, part, evl, version):
        keys = {self._row_ref(t, r) for r in evl}
        why = self._window_problem(t, part, evl)
        if why:
            raise EvaluationReuse(why)
        body = {"tenant_id": t, "cohort_sha256": cohort_sha, "candidate": version, "eval_from": part["eval_from"],
                "eval_to": min(part["eval_to"], max([max(r["as_of"], r["outcome_available_at"]) for r in evl] + [part["eval_from"]])), "requested_eval_to": part["eval_to"], "member_keys": sorted(keys), "status": "RESERVED"}
        try:
            self.fs.write(("tenants", t, "evaluations", cohort_sha + ".reservation.json"), body, exclusive=True)
        except FileExistsError:
            raise EvaluationReuse("evaluation_cohort_already_reserved") from None
        return body

    def _finish_reservation(self, t, cohort_sha, status, **extra):
        p = ("tenants", t, "evaluations", cohort_sha + ".reservation.json")
        r = self.fs.read(p, required=True)
        r.update(status=status, **extra)
        self.fs.write(p, r)

    # ================================================================== training request =======================================================================
    def _plan_baselines(self, t, objective_name, cfg, bids):
        av, sg = self._availability(t, cfg["domains"])
        eq = self.fs.read(("public", "equivalences.json"), {})
        bl, cp = {}, {}
        for bid in bids:
            b = self._baseline(bid)
            bl[bid] = b
            cp[bid] = tr.baseline_compat(b, objective_name, {"availability": av, "signatures": sg}, self.policy, cfg["domains"], eq)
        return bl, cp, av, sg

    def request_training(self, ctx, objective_name, dataset_ids, strategy, partition, reason, kind="initial", baseline_ids=(), tenant_id=None):
        """strategy: AUTO (the declared selection rule) or one of tr.STRATEGIES (A/C/D/E need a baseline id in baseline_ids). Returns the request outcome; never activates."""
        t = self._auth(ctx, tenant_id, (REQUESTER,))
        o = ob.prediction_objective(objective_name)
        cfg = self._cfg(t, objective_name)
        if kind not in ("initial", "retraining") or not isinstance(dataset_ids, list) or not dataset_ids:
            raise Refused("request_invalid")
        if strategy != "AUTO" and strategy not in tr.STRATEGIES:
            raise Refused("strategy_unknown")
        with self._locks.get(t):
            self._recover_locked(t)
            if o["target_id"] is None:
                raise Refused("no_target")
            dsets = [self._dataset(t, d) for d in dataset_ids]
            if any(d["manifest"]["objective"] != objective_name for d in dsets):
                raise Refused("dataset_objective_differs")
            if any(d["manifest"]["offset_days"] != cfg["offset_days"] or sorted(d["manifest"]["domains"]) != sorted(cfg["domains"]) for d in dsets):
                raise Refused("dataset_built_with_other_offset_or_domains_than_the_configuration")
            lin = self._lineage_revoked(t, dataset_ids)
            if lin:
                raise Refused(lin)
            contexts = sorted({c for d in dsets for c in d["manifest"]["rights_contexts"]})
            rp = self._rights_problem(t, contexts)
            if rp:
                raise Refused(rp)
            merged = {}
            for d in dsets:
                for r in d["rows"]:
                    k = dt.row_key(r)
                    if k not in merged or r["outcome_version"] > merged[k]["outcome_version"]:
                        merged[k] = r
            rows = sorted(merged.values(), key=dt.row_key)
            dev, evl, pex = dt.partition(rows, partition)
            c = dt.class_counts(dev)
            p = self.policy
            if c["labelled"] < p["min_labelled"] or c["positives"] < p["min_positives"] or c["negatives"] < p["min_negatives"]:
                raise Refused("development_support_below_policy:%s" % bs.canon(c))
            reg = self._registry(t)
            e = reg["objectives"].get(objective_name, {"versions": [], "active": None, "next": 1})
            if kind == "retraining":
                if not e["active"]:
                    raise Refused("retraining_needs_an_active_model")
                el = self.retraining_eligibility(ctx, objective_name, dataset_ids[-1])
                if not el["eligible"]:
                    raise Refused("retraining_not_eligible:" + ",".join(el["reasons"]))
            rid = "R-" + bs.sha({"t": t, "o": objective_name, "ds": sorted(d["manifest"]["row_fingerprint"] for d in dsets), "s": strategy, "part": partition, "kind": kind,
                                 "bl": sorted(baseline_ids), "pol": self.policy_sha256})[:16]
            prev = self.fs.read(("tenants", t, "requests", rid + ".json"))
            if prev and prev["status"] == "COMPLETED":
                return dict(prev["result"], replayed=True, request_id=rid)
            yv = [r["label"] for r in evl]
            if len(yv) >= p["min_eval_labelled"] and sum(yv) >= p["min_eval_positives"] and len(yv) - sum(yv) >= p["min_eval_negatives"]:
                why = self._window_problem(t, partition, evl)
                if why:
                    raise EvaluationReuse(why)  # refused BEFORE anything is fitted or registered
            started = time.perf_counter()
            req = {"request_id": rid, "tenant_id": t, "objective": objective_name, "kind": kind, "strategy_requested": strategy, "dataset_ids": sorted(dataset_ids), "partition": partition,
                   "baseline_ids": sorted(baseline_ids), "requested_by": ctx.principal, "reason": str(reason)[:200], "status": "IN_PROGRESS", "seed": p["seed"],
                   "policy_sha256": self.policy_sha256, "environment": self._env, "dataset_fingerprints": sorted(d["manifest"]["row_fingerprint"] for d in dsets), "tick": self.clock()}
            self.fs.write(("tenants", t, "requests", rid + ".json"), req)
            self._event(t, "TRAINING_REQUESTED", actor_role=ctx.roles[0], request_id=rid, kind=kind)
            if self._fault == "after_journal":
                raise RuntimeError("simulated_crash_after_journal")
            av, sg = self._availability(t, cfg["domains"])
            cands = [f for f in ob.usable_features(cfg["domains"]) if av.get(f, {}).get("status") == "AVAILABLE"]
            plan = tr.feature_plan(dev, cands, p["max_unknown_rate"])
            if not plan["required"] and not plan["optional"]:
                return self._finish_request(t, req, "REFUSED", {"status": "NO_USABLE_FEATURES", "plan": plan}, started)
            bl, cp, _, _ = self._plan_baselines(t, objective_name, cfg, list(baseline_ids))
            try:
                comp = tr.compare_strategies(dev, plan, bl, cp, p, p["seed"])
            except Refused as err:
                return self._finish_request(t, req, "REFUSED", {"status": "STRATEGY_COMPARISON_REFUSED", "reason": str(err)}, started)
            report = {k: v for k, v in comp.items() if k != "pipelines"}
            if strategy == "AUTO":
                chosen = comp["selected"]
            else:
                chosen = next((n for n in comp["pipelines"] if n.split("[")[0] == strategy), None)
                if chosen is None:
                    return self._finish_request(t, req, "REFUSED", {"status": "STRATEGY_NOT_AVAILABLE", "strategy": strategy, "comparison": report["strategies"]}, started)
            if chosen is None:
                return self._finish_request(t, req, "COMPLETED", {"status": "NO_STRATEGY_SELECTED", "comparison": report}, started)
            pipe = comp["pipelines"][chosen]
            n = e.get("next", 1)
            vid = "M-%s-v%d" % (objective_name, n)
            base_bid = chosen.split("[")[1].rstrip("]") if "[" in chosen else None
            used_features = pipe["required"] + pipe["optional"]
            prof = ob.make_profile(pipe["required"], pipe["optional"], pf.DICTIONARY_VERSION, sg, cfg["offset_days"], {f: w for f, w in plan["excluded"].items()})
            core = {"tenant_id": t, "domains": cfg["domains"], "objective": objective_name, "target_id": o["target_id"], "version": vid, "request_id": rid,
                    "base_provenance": {"baseline_id": base_bid, "baseline_sha256": bl[base_bid]["sha256"], "qualification": bl[base_bid]["qualification"]} if base_bid else None,
                    "strategy": chosen.split("[")[0], "strategy_full_name": chosen, "dataset_manifests": [{"dataset_id": d["manifest"]["dataset_id"], "row_fingerprint": d["manifest"]["row_fingerprint"],
                                                                                                         "rows": d["manifest"]["rows"]} for d in dsets],
                    "training_partition": partition, "feature_profile": prof,
                    "training_config": {"policy_sha256": self.policy_sha256, "grid": p["grid"], "seed": p["seed"], "calibration": p["calibration"], "threshold_policy": p["threshold_policy"],
                                        "model": pipe["model_name"], "params": pipe["params"], "strategy_selection_sha256": comp["comparison_sha256"], "development_rows": len(dev)},
                    "calibration_evidence": {"method": pipe["calibration"].get("method"), "dev_oof_ap": pipe["oof_ap"], "data": "development out-of-fold scores only"},
                    "explanation_config": {"method": "linear_shapley" if pipe["model"]["type"] == "M2-logistic" else None, "explains": "logit before calibration", "dictionary_version": pf.DICTIONARY_VERSION,
                                           "supports_explanation": pipe["model"]["type"] == "M2-logistic", "non_causal": True},
                    "rights": {"context": self.fs.read(("tenants", t, "rights.json"))["context"], "covered_contexts": contexts},
                    "artifact_fingerprint": bs.sha(pipe), "limitations": LIMITATIONS + (["transfer/pooling was not shown to help; see the comparison"] if base_bid else []),
                    "requested_by": ctx.principal, "created_tick": self.clock(), "simulated": True, "evidence_class": bs.EVIDENCE_CLASS}
            rec = dict(core, record_core_sha256=bs.sha(core), state="CANDIDATE_REGISTERED", state_history=[], evaluation=None)
            self.fs.write(("tenants", t, "models", vid + ".artifact.json"), pipe, exclusive=True)
            self.fs.write(("tenants", t, "models", vid + ".json"), rec, exclusive=True)
            e["versions"] = e["versions"] + [vid]
            e["next"] = n + 1
            reg["objectives"][objective_name] = e
            self.fs.write(("tenants", t, "registry.json"), reg)  # the commit point of the candidate
            self._event(t, "CANDIDATE_REGISTERED", actor_role=ctx.roles[0], model_version=vid, strategy=rec["strategy"])
            if self._fault == "after_commit":
                raise RuntimeError("simulated_crash_after_commit")
            result = self._evaluate_locked(t, rec, pipe, evl, partition, pex, dataset_ids)
            result.update(strategy_comparison=report, request_id=rid, version=vid, selected_strategy=chosen)
            req["comparison_summary"] = {"selected": chosen, "sha256": comp["comparison_sha256"]}
            return self._finish_request(t, req, "COMPLETED", result, started)

    def _finish_request(self, t, req, status, result, started):
        req = dict(req, status=status, result=result, runtime_seconds=round(time.perf_counter() - started, 3))
        self.fs.write(("tenants", t, "requests", req["request_id"] + ".json"), req)
        self._event(t, "TRAINING_" + status, request_id=req["request_id"])
        return dict(result, request_id=req["request_id"], status_of_request=status)

    def _evaluate_locked(self, t, rec, pipe, evl, part, pex, eval_ds=()):
        reg = self._registry(t)["objectives"][rec["objective"]]
        active_rec = self._rec(t, reg["active"]) if reg["active"] else None
        active_pipe = self._pipeline(t, active_rec) if active_rec else None
        p = self.policy
        y = [r["label"] for r in evl]
        support = len(y) >= p["min_eval_labelled"] and sum(y) >= p["min_eval_positives"] and len(y) - sum(y) >= p["min_eval_negatives"]
        cohort_sha = bs.sha(sorted(dt.row_key(r) for r in evl))
        if not support:
            ev = tr.independent_evaluation(pipe, active_pipe, evl, p)
            cons = None
        else:
            self._reserve(t, cohort_sha, part, evl, rec["version"])
            if self._fault == "after_reservation":
                raise RuntimeError("simulated_crash_after_reservation")
            ev = tr.independent_evaluation(pipe, active_pipe, evl, p)
            cons = True
        evid = "EV-%s-%s" % (rec["version"], cohort_sha[:10] if cons else "deferred")
        ev = dict(ev, evidence_id=evid, tenant_id=t, candidate=rec["version"], candidate_artifact_fingerprint=rec["artifact_fingerprint"], active_version=active_rec["version"] if active_rec else None,
                  partition=part, cohort_sha256=cohort_sha, excluded_from_cohort=pex, dataset_fingerprints=[d["row_fingerprint"] for d in rec["dataset_manifests"]],
                  evaluation_dataset_ids=sorted(eval_ds), evaluation_dataset_fingerprints=sorted(self._dataset(t, d)["manifest"]["row_fingerprint"] for d in eval_ds), frozen_before_evaluation=True, evidence_class=bs.EVIDENCE_CLASS, policy_origin=p["policy_origin"])
        self.fs.write(("tenants", t, "evaluations", evid + ".json"), ev)
        if cons:
            self._finish_reservation(t, cohort_sha, "COMPLETED", evidence_id=evid)
        cur = self._rec(t, rec["version"])
        cur["evaluation"] = {"evidence_id": evid, "evidence_sha256": bs.sha(ev), "decision": ev["decision"]}
        self.fs.write(("tenants", t, "models", rec["version"] + ".json"), cur)
        new_state = {"PASS": "EVALUATED_ELIGIBLE", "REJECT": "REJECTED"}.get(ev["decision"], "EVALUATION_REQUIRED")
        self._set_state(t, cur, new_state, ev["decision"])
        self._event(t, "EVALUATION_" + ("DEFERRED" if new_state == "EVALUATION_REQUIRED" else "COMPLETED"), model_version=rec["version"], decision=ev["decision"], evidence_id=evid)
        return {"status": new_state, "decision": ev["decision"], "evidence_id": evid, "criteria": {k: v["pass"] for k, v in ev["criteria"].items()}}

    def evaluate_candidate(self, ctx, version, dataset_ids, partition, tenant_id=None):
        """Evaluate a candidate that is still EVALUATION_REQUIRED on a NEW later cohort."""
        t = self._auth(ctx, tenant_id, (REQUESTER,))
        with self._locks.get(t):
            self._recover_locked(t)
            rec = self._rec(t, version)
            if rec["state"] != "EVALUATION_REQUIRED":
                raise Refused("candidate_not_awaiting_evaluation")
            dsets = [self._dataset(t, d) for d in dataset_ids]
            if self._lineage_revoked(t, dataset_ids):
                raise Refused("dataset_revoked")
            cfg = self._cfg(t, rec["objective"])
            for d in dsets:
                m = d["manifest"]
                if m["objective"] != rec["objective"] or m["offset_days"] != cfg["offset_days"] or sorted(m["domains"]) != sorted(cfg["domains"]):
                    raise Refused("dataset_does_not_match_objective_or_configuration")
            rp = self._rights_problem(t, sorted({c for d in dsets for c in d["manifest"]["rights_contexts"]}))
            if rp:
                raise Refused(rp)
            dt.partition([], partition)  # validates numeric keys and ordering
            merged = {}
            for d in dsets:
                for r in d["rows"]:
                    merged[dt.row_key(r)] = r
            dev_rows, _, _ = dt.partition(sorted(self._lineage_rows(t, rec).values(), key=dt.row_key), dict(rec["training_partition"], eval_from=max(rec["training_partition"]["eval_from"], rec["training_partition"]["dev_cutoff"] + 1),
                                                                                                  eval_to=1e18))
            dev_keys = {dt.row_key(r) for r in dev_rows}
            dev_learners = {r["learner_id"] for r in dev_rows}
            evl = [r for k, r in sorted(merged.items()) if r["as_of"] >= partition["eval_from"] and r["outcome_available_at"] <= partition["eval_to"] and k not in dev_keys and r["learner_id"] not in dev_learners]
            return self._evaluate_locked(t, rec, self._pipeline(t, rec), evl, partition, {}, dataset_ids)

    # ================================================================== lifecycle ================================================================================
    def review(self, ctx, version, decision, note="", tenant_id=None):
        """Controlled lifecycle. APPROVE and ACTIVATE need a reviewer who is not the requester. Every approval is SIMULATED. Activation re-runs every gate."""
        t = self._auth(ctx, tenant_id, REVIEWERS)
        with self._locks.get(t):
            rec = self._rec(t, version)
            reg = self._registry(t)
            e = reg["objectives"][rec["objective"]]
            st_ = rec["state"]
            if decision in ("APPROVE", "ACTIVATE", "ROLLBACK") and rec["requested_by"] == ctx.principal:
                self._audit_denial(t, "requester_cannot_review_own_request")
                raise Denied("requester_cannot_review_own_request")
            if decision == "APPROVE":
                if st_ != "EVALUATED_ELIGIBLE":
                    raise Refused("approve_needs_evaluated_eligible_candidate:%s" % st_)
                self._set_state(t, rec, "APPROVED", "SIMULATED_APPROVAL:" + note[:60])
                self._event(t, "APPROVED_SIMULATED", actor_role=ctx.roles[0], model_version=version)
            elif decision == "REJECT":
                if st_ in TERMINAL:
                    raise Refused("already_terminal")
                if st_ in ("ACTIVE", "SUPERSEDED", "ROLLED_BACK_FROM") or e["active"] == version:
                    raise Refused("reject_not_allowed_for_a_model_that_has_served_use_RETIRE_or_REVOKE")
                self._set_state(t, rec, "REJECTED", note[:60])
            elif decision == "ACTIVATE":
                if st_ != "APPROVED":
                    raise Refused("activate_needs_approved_candidate:%s" % st_)
                why, _, _ = self._gates(t, rec, True)
                if why:
                    raise Refused("activation_blocked:" + ";".join(why))
                evd = self.fs.read(("tenants", t, "evaluations", rec["evaluation"]["evidence_id"] + ".json"), required=True)
                if evd.get("active_version") != e["active"]:
                    raise Refused("activation_blocked:evaluation_was_not_against_the_current_active_model(evaluated_against=%s,current=%s)" % (evd.get("active_version"), e["active"]))
                self._activate(t, reg, e, rec, ctx)
            elif decision == "RETIRE":
                if st_ not in ("ACTIVE", "APPROVED", "SUPERSEDED", "EVALUATED_ELIGIBLE", "EVALUATION_REQUIRED"):
                    raise Refused("retire_not_allowed:%s" % st_)
                if e["active"] == version:
                    e["active"] = None
                self._set_state(t, rec, "RETIRED", note[:60])
            elif decision == "ROLLBACK":
                if st_ != "SUPERSEDED":
                    raise Refused("rollback_target_must_be_a_superseded_version:%s" % st_)
                why, _, _ = self._gates(t, rec, True)
                if why:
                    raise Refused("rollback_blocked_ineligible_model:" + ";".join(why))
                if e["active"]:
                    self._set_state(t, self._rec(t, e["active"]), "ROLLED_BACK_FROM", "rollback_to:" + version)
                self._activate(t, reg, e, rec, ctx, rollback=True)
            elif decision == "REVOKE":
                if st_ == "REVOKED":
                    raise Refused("already_revoked")
                if e["active"] == version:
                    e["active"] = None
                self._set_state(t, rec, "REVOKED", note[:60])
            else:
                raise Refused("decision_unknown")
            reg["objectives"][rec["objective"]] = e
            self.fs.write(("tenants", t, "registry.json"), reg)
            return {"version": version, "state": self._rec(t, version)["state"], "active": e["active"], "simulated": True}

    def _activate(self, t, reg, e, rec, ctx, rollback=False):
        if e["active"] and e["active"] != rec["version"]:
            old = self._rec(t, e["active"])
            if old["state"] == "ACTIVE":
                self._set_state(t, old, "SUPERSEDED", "replaced_by:" + rec["version"])
        e["active"] = rec["version"]
        reg["objectives"][rec["objective"]] = e
        self.fs.write(("tenants", t, "registry.json"), reg)  # the registry pointer is committed first; states follow; recovery reconciles and fails closed
        self._set_state(t, self._rec(t, rec["version"]), "ACTIVE", "SIMULATED_ROLLBACK" if rollback else "SIMULATED_ACTIVATION")
        self._event(t, "ACTIVATED_SIMULATED", actor_role=ctx.roles[0], model_version=rec["version"], rollback=rollback)
        actives = [v for v in e["versions"] if self._rec(t, v)["state"] == "ACTIVE"]
        if len(actives) != 1 or actives[0] != e["active"]:
            raise Refused("single_active_invariant_violated")

    def model_version(self, ctx, version, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        rec = self._rec(t, version)
        why, _, _ = self._gates(t, rec)
        return dict(rec, serving_blockers=why, verified=not why)

    def versions(self, ctx, objective_name, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        e = self._registry(t)["objectives"].get(objective_name, {"versions": [], "active": None})
        return {"active": e["active"], "versions": [{"version": v, "state": self._rec(t, v)["state"], "strategy": self._rec(t, v)["strategy"]} for v in e["versions"]]}

    def lifecycle_events(self, ctx, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        return [{k: v for k, v in self.fs.read(("tenants", t, "events", n), required=True).items() if k not in ("prev",)} for n in self.fs.names("tenants", t, "events")]

    def verify_events(self, ctx, tenant_id=None):
        return bs.chain_verify(self.fs, self._auth(ctx, tenant_id))

    # ================================================================== crash recovery ===========================================================================
    def recover(self, ctx, tenant_id=None):
        t = self._auth(ctx, tenant_id, REVIEWERS + (REQUESTER,))
        with self._locks.get(t):
            return self._recover_locked(t)

    def _recover_locked(self, t):
        done = {"requests_failed": [], "reservations_consumed": [], "versions_marked": []}
        for n in self.fs.names("tenants", t, "requests"):
            r = self.fs.read(("tenants", t, "requests", n), required=True)
            if r["status"] == "IN_PROGRESS":
                self.fs.write(("tenants", t, "requests", n), dict(r, status="FAILED_INTERRUPTED", failure_reason="process_interrupted"))
                done["requests_failed"].append(r["request_id"])
        for r in self._reservations(t):
            if r["status"] == "RESERVED":
                self._finish_reservation(t, r["cohort_sha256"], "CONSUMED_INTERRUPTED")
                done["reservations_consumed"].append(r["cohort_sha256"])
        reg = self._registry(t)
        for obj, e in reg["objectives"].items():
            for vid in e["versions"]:
                rec = self._rec(t, vid)
                if rec["state"] in ("CANDIDATE_REGISTERED",) and rec["evaluation"] is None:
                    self._set_state(t, rec, "INTERRUPTED_NOT_EVALUATED", "recovered_after_interruption")
                    done["versions_marked"].append(vid)
                elif rec["state"] == "CANDIDATE_REGISTERED":  # evidence was bound but the state change was lost: apply the transition the stored decision calls for
                    new_state = {"PASS": "EVALUATED_ELIGIBLE", "REJECT": "REJECTED"}.get(rec["evaluation"]["decision"], "EVALUATION_REQUIRED")
                    self._set_state(t, rec, new_state, "recovered:" + rec["evaluation"]["decision"])
                    done["versions_marked"].append(vid)
        for n in self.fs.names("tenants", t, "models"):  # artifacts committed without a registry entry
            if n.endswith(".json") and not n.endswith(".artifact.json"):
                vid = n[:-5]
                rec = self.fs.read(("tenants", t, "models", n), required=True)
                e = reg["objectives"].setdefault(rec["objective"], {"versions": [], "active": None, "next": 1})
                if vid not in e["versions"]:
                    e["versions"].append(vid)
                    e["next"] = max(e["next"], int(vid.rsplit("v", 1)[1]) + 1)
                    self.fs.write(("tenants", t, "registry.json"), reg)
                    self._set_state(t, rec, "INTERRUPTED_NOT_EVALUATED", "orphan_artifact_registered_blocked")
                    done["versions_marked"].append(vid)
        reg = self._registry(t)
        for obj, e in reg["objectives"].items():  # registry pointer and record states must agree; otherwise fail closed
            for vid in e["versions"]:
                rec = self._rec(t, vid)
                if rec["state"] == "ACTIVE" and e["active"] != vid:
                    self._set_state(t, rec, "SUPERSEDED", "recovered:active_state_without_registry_pointer")
                    done["versions_marked"].append(vid)
            if e["active"] and self._rec(t, e["active"])["state"] != "ACTIVE":
                e["active"] = None
                self.fs.write(("tenants", t, "registry.json"), reg)
                done["versions_marked"].append("active_pointer_cleared_" + obj)
        if any(done.values()):
            self._event(t, "RECOVERED", **{k: len(v) for k, v in done.items()})
        return done

    # ================================================================== prediction, measurement, explanation ====================================================
    def measure(self, ctx, learner_id, course_id, as_of, tenant_id=None):
        """Deterministic measurement: always available when the data exist, whatever the state of any model."""
        t = self._auth(ctx, tenant_id)
        cfg = self.fs.read(("tenants", t, "config.json"), required=True)
        _, feats = cf.compute(self._view(t), learner_id, course_id, as_of, cfg["domains"])
        return {"tenant_id": t, "learner_id": learner_id, "course_id": course_id, "as_of": as_of, "dictionary_version": pf.DICTIONARY_VERSION, "features": feats, "evidence_class": bs.EVIDENCE_CLASS}

    def skill_measurement(self, ctx, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        sk = self._view(t).records("skill_assessment")
        if not sk:
            return {"status": "UNAVAILABLE", "reason": "no skill assessments for this tenant"}
        groups = {}
        for r in sk:
            groups.setdefault((r["skill_id"], r["instrument_id"], r["instrument_version"], r["assessor_basis"], r["scale_min"], r.get("scale_max")), []).append(r)
        out = {}
        for g, items in sorted(groups.items(), key=lambda kv: str(kv[0])):
            pre = {r["learner_id"]: r["score"] for r in items if r["occasion"] == "PRE"}
            post = {r["learner_id"]: r["score"] for r in items if r["occasion"] == "POST"}
            ident = (g[1], g[2], g[3])
            rep = skill.check_pairs(pre, post, ident, ident, g[4], g[5])
            out[g[0]] = {"pairs": rep, "cohort_gain": skill.cohort_gain(pre, post, 200, 1) if rep.get("comparable") else None}
        return {"status": "OK", "skills": out, "evidence_level": "OBSERVED_IMPROVEMENT_NOT_CAUSAL"}

    def _factors(self, pipe, feats):
        row = {f: (feats[f]["value"] if feats.get(f, {}).get("state") in dt.OBSERVED_STATES else None) for f in pipe["features"]}
        return tr.contributions(pipe, row), row

    def predict(self, ctx, objective_name, learner_id, course_id, as_of, tenant_id=None):
        t = self._auth(ctx, tenant_id, (REQUESTER,))
        o = ob.objective(objective_name)
        if isinstance(as_of, bool) or not isinstance(as_of, (int, float)) or as_of > self.clock():
            raise Refused("as_of_after_the_platform_clock")
        meas = self.measure(ctx, learner_id, course_id, as_of)
        base = {"schema": "qale21-prediction/1", "evidence_class": bs.EVIDENCE_CLASS, "objective": objective_name, "learner_id": learner_id, "course_id": course_id, "as_of": as_of,
                "measurements": meas["features"], "automatic_activation": False}
        if o["kind"] != "PREDICTION":
            return dict(base, readiness_state="MODEL_UNAVAILABLE", prediction=None, note="measurement-only objective")
        rd_ = self.readiness(ctx, objective_name)
        e = self._registry(t)["objectives"].get(objective_name, {"active": None})
        if rd_["state"] != "MODEL_ELIGIBLE" or not e["active"]:
            card = {"model_id": "none", "version": "none", "feature_ids": []}
            resp = pr.prediction_response(card, {"eligible": False, "state": "MODEL_UNAVAILABLE", "reasons": rd_["reasons"]}, {}, pf.DICTIONARY_VERSION)
            return dict(base, readiness_state=rd_["state"], prediction=resp, model_version=None)
        rec = self._rec(t, e["active"])
        why, pipe, el = self._gates(t, rec)
        if why or pipe is None:  # the model changed state between the readiness check and serving (for example a revocation committed): abstain
            card = {"model_id": "none", "version": "none", "feature_ids": []}
            resp = pr.prediction_response(card, {"eligible": False, "state": "MODEL_UNAVAILABLE", "reasons": list(why)}, {}, pf.DICTIONARY_VERSION)
            return dict(base, readiness_state="MODEL_UNAVAILABLE", prediction=resp, model_version=None)
        feats = meas["features"]
        factors, row = (None, None)
        score, flag = None, None
        required_ok = all(feats.get(f, {}).get("state") in dt.OBSERVED_STATES for f in rec["feature_profile"]["required"])
        if required_ok:
            factors, row = self._factors(pipe, feats)
            score = tr.score_pipeline(pipe, [{"features": row}])[0]
            flag = None if score is None else score >= pipe["threshold"]["threshold"]
        card = self._card(rec, True)
        resp = pr.prediction_response(card, el, feats, pf.DICTIONARY_VERSION, score=score, factors=factors, method="linear_shapley",
                                      provenance={"strategy": rec["strategy"], "artifact_fingerprint": rec["artifact_fingerprint"], "evidence_class": bs.EVIDENCE_CLASS})
        if score is not None and resp["score"] is not None:
            self._log_prediction(t, objective_name, [learner_id, course_id, as_of, rec["version"]], score, pipe["threshold"]["threshold"])
        return dict(base, readiness_state="MODEL_ELIGIBLE", model_version=rec["version"], prediction=resp, at_or_above_threshold=flag,
                    threshold_note="the threshold was chosen on development data; it is not a business rule")

    def _log_prediction(self, t, objective_name, key, score, threshold):
        with self._locks.get(t):
            lp = ("tenants", t, "predictions", objective_name + ".json")
            log = self.fs.read(lp, [])
            if not any(x[:4] == key for x in log):
                log.append(key + [score, threshold, self.clock()])
                self.fs.write(lp, log)

    def _logged_predictions(self, t, objective_name):
        return self.fs.read(("tenants", t, "predictions", objective_name + ".json"), [])

    def explanation_stability(self, ctx, objective_name, versions, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        recs = {v: self._rec(t, v) for v in versions}
        pipes = {v: self._pipeline(t, r) for v, r in recs.items()}
        rows = []
        for v, r in recs.items():
            for d in r["dataset_manifests"]:
                if self._lineage_revoked(t, [d["dataset_id"]]):
                    continue
                rows += [{f: x["features"].get(f) for f in set().union(*(set(p["features"]) for p in pipes.values()))} for x in self._dataset(t, d["dataset_id"])["rows"][:200]]
        return tr.explanation_stability(pipes, rows)

    # ================================================================== monitoring ==============================================================================
    def monitor(self, ctx, objective_name, now=None, tenant_id=None):
        t = self._auth(ctx, tenant_id, (REQUESTER,) + REVIEWERS)
        cfg = self._cfg(t, objective_name)
        o = ob.prediction_objective(objective_name)
        now = self.clock() if now is None else now
        e = self._registry(t)["objectives"].get(objective_name, {"active": None})
        if not e["active"]:
            return {"monitored": False, "reason": "no_active_model"}
        rec = self._rec(t, e["active"])
        part = rec["training_partition"]
        view = self._view(t)
        lineage = self._lineage_rows(t, rec)
        ref = [r for r in lineage.values() if r["as_of"] <= part["dev_cutoff"]]
        cur, _, _ = dt.build_rows(view, objective_name, cfg["domains"], cfg["offset_days"], now, now=now, include_unlabelled=True)
        cur = [r for r in cur if r["as_of"] > part["dev_cutoff"]]
        feats = sorted(set(rec["feature_profile"]["required"]) | set(rec["feature_profile"]["optional"]))

        def delays(lo, hi):
            out = []
            for ent in ("attendance_event", "engagement_event", "assessment_submission"):
                out += [r["availability_time"] - r["event_time"] for r in view.records(ent) if lo < r["event_time"] <= hi]
            return out
        av, sg = self._availability(t, cfg["domains"])
        dist = dr.distribution_report(ref, cur, feats, self.policy, self.policy["seed"], delays(-1, part["dev_cutoff"]), delays(part["dev_cutoff"], now), rec["feature_profile"]["semantic_signatures"], sg,
                                      {f: {"status": "AVAILABLE"} for f in feats}, av)
        log = self._logged_predictions(t, objective_name)
        pairs = []
        for lid, cid, as_of, vid, score, _thr, _tick in log:
            if vid != rec["version"]:
                continue
            out = view.outcome_as_of(lid, cid, o["outcome_type"], now)
            if out is not None and out["maturity"] == "MATURE" and out["event_time"] > as_of:
                pairs.append((score, 1 if out["value"] == o["adverse_value"] else 0, lid))
        evd = self.fs.read(("tenants", t, "evaluations", rec["evaluation"]["evidence_id"] + ".json"), required=True)
        cm = evd["metrics"]["candidate"]
        perf = dr.performance_report(pairs, {"average_precision": cm.get("average_precision"), "brier": cm.get("brier"), "ece": cm.get("ece")}, self.policy)
        now_rows, _, _ = dt.build_rows(view, objective_name, cfg["domains"], cfg["offset_days"], now, now=now)
        now_map = {dt.row_key(r): r for r in now_rows}
        corrections = sum(1 for k, r in lineage.items() if k in now_map and now_map[k]["label"] != r["label"])
        rec_ = dr.recommend(dist, perf, corrections)
        report = {"monitored": True, "objective": objective_name, "model_version": rec["version"], "now": now, "distribution": dist, "performance": perf, "label_corrections_since_training": corrections,
                  "recommendation": rec_, "evidence_class": bs.EVIDENCE_CLASS, "separation_note": "distribution change and performance degradation are reported separately"}
        with self._locks.get(t):
            n = len(self.fs.names("tenants", t, "monitoring"))
            self.fs.write(("tenants", t, "monitoring", "M%06d.json" % n), report)
            self.fs.write(("tenants", t, "monitoring", "latest-%s.json" % objective_name), report)
            self._event(t, "DRIFT_MONITORED", model_version=rec["version"], action=rec_["action"], flags=len(dist.get("flags", [])) + len(perf.get("flags", [])))
        return report

    def compare_updates(self, ctx, objective_name, dataset_id, train_cutoff, validation_from, validation_to, window_start, tenant_id=None):
        """Full retraining vs periodic batch vs incremental vs recalibration on a validation cohort that is disjoint (learners and time) from the training rows."""
        t = self._auth(ctx, tenant_id, (REQUESTER,) + REVIEWERS)
        cfg = self._cfg(t, objective_name)
        e = self._registry(t)["objectives"].get(objective_name, {"active": None})
        active = self._rec(t, e["active"]) if e["active"] else None
        if self._lineage_revoked(t, [dataset_id]):
            raise Refused("dataset_revoked")
        for k in (train_cutoff, validation_from, validation_to):
            if isinstance(k, bool) or not isinstance(k, (int, float)):
                raise Refused("window_invalid")
        if not train_cutoff < validation_from <= validation_to:
            raise Refused("update_comparison_windows_not_temporally_ordered")
        rows = self._dataset(t, dataset_id)["rows"]
        train = [r for r in rows if r["as_of"] <= train_cutoff and r["outcome_available_at"] <= train_cutoff]
        tl = {r["learner_id"] for r in train}
        active_dev = set()
        if active:
            adev, _, _ = dt.partition(sorted(self._lineage_rows(t, active).values(), key=dt.row_key), dict(active["training_partition"], eval_from=active["training_partition"]["dev_cutoff"] + 1, eval_to=1e18))
            active_dev = {r["learner_id"] for r in adev}
        val = [r for r in rows if r["as_of"] >= validation_from and r["outcome_available_at"] <= validation_to and r["learner_id"] not in tl and r["learner_id"] not in active_dev]
        part = active["training_partition"]["dev_cutoff"] if active else -1
        new = [r for r in train if r["as_of"] > part]
        old = [r for r in train if r["as_of"] <= part]
        av, _ = self._availability(t, cfg["domains"])
        plan = tr.feature_plan(train, [f for f in ob.usable_features(cfg["domains"]) if av.get(f, {}).get("status") == "AVAILABLE"], self.policy["max_unknown_rate"])
        res = tr.compare_update_modes(self._pipeline(t, active) if active else None, old, new, val, plan, self.policy, self.policy["seed"], window_start)
        res.pop("full_pipeline")
        res.update(evidence_class=bs.EVIDENCE_CLASS, dataset_id=dataset_id, train_rows=len(train), new_rows=len(new), validation_cohort="separate learners and later time; not the evaluation cohort")
        self.fs.write(("tenants", t, "updates", "U-%s.json" % bs.sha(res)[:12]), res)
        return res

    # ================================================================== integration views ==========================================================================
    def training_status(self, ctx, request_id, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        r = self.fs.read(("tenants", t, "requests", bs.safe_id(request_id, "request_id") + ".json"), required=True)
        return {"request_id": r["request_id"], "status": r["status"], "objective": r["objective"], "kind": r["kind"], "result_status": (r.get("result") or {}).get("status"),
                "decision": (r.get("result") or {}).get("decision"), "version": (r.get("result") or {}).get("version"), "runtime_seconds": r.get("runtime_seconds"),
                "failure_reason": r.get("failure_reason")}

    def candidate_comparison(self, ctx, version, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        rec = self._rec(t, version)
        if not rec["evaluation"]:
            return {"version": version, "evaluation": None}
        e = self.fs.read(("tenants", t, "evaluations", rec["evaluation"]["evidence_id"] + ".json"), required=True)
        return {"version": version, "decision": e["decision"], "criteria": e["criteria"], "metrics": e["metrics"], "paired": e["paired"], "cohort": e["cohort"], "active_version": e["active_version"],
                "rule": e["rule"]}

    def mlops_evidence(self, ctx, request_id, tenant_id=None):
        t = self._auth(ctx, tenant_id)
        r = self.fs.read(("tenants", t, "requests", bs.safe_id(request_id, "request_id") + ".json"), required=True)
        res = r.get("result") or {}
        rec = self._rec(t, res["version"]) if res.get("version") else None
        return {"request_identity": r["request_id"], "experiment_config": {"strategy": r["strategy_requested"], "partition": r["partition"], "policy_sha256": r["policy_sha256"], "kind": r["kind"],
                                                                         "baseline_ids": r["baseline_ids"]}, "dataset_fingerprints": r["dataset_fingerprints"],
                "feature_config": rec["feature_profile"] if rec else None, "artifact_fingerprint": rec["artifact_fingerprint"] if rec else None,
                "evaluation_evidence": rec["evaluation"] if rec else None, "runtime_seconds": r.get("runtime_seconds"), "seed": r["seed"], "environment_fingerprint": r["environment"],
                "failure_reason": r.get("failure_reason"), "status": r["status"], "lifecycle_events": [x for x in self.lifecycle_events(ctx) if x.get("request_id") == request_id or x.get("model_version") == (rec or {}).get("version")]}
