# Model registry and artifacts

The v1.21 registry, made durable. Each version record binds: tenant, domains, objective, target, version, request id, base-model provenance, strategy, dataset ids and row fingerprints, training partition, feature profile with semantic signatures, training configuration and seed, calibration evidence, explanation configuration, rights context, artifact fingerprint, limitations, requester, evidence class; the evaluation decision is bound by hash; the environment fingerprint is in the experiment record of its request.

- States and gates are unchanged from v1.21; every gate is re-run at activation, rollback and **every prediction** (no model is cached, so revocation takes effect on the next request).
- One ACTIVE model per tenant and objective is enforced by the registry logic and by a database unique index.
- Artifacts: canonical JSON, no pickle or joblib, content addressed, verified on every load, one directory per tenant. No upload route exists. `LocalArtifactStore` is the interface an object store would implement; removal is an explicit operator action and no automatic clean-up policy exists.
- Simulated-evidence models (every model the service can currently build) are not servable with `ML_SERVING_MODE=real`.
- No exploratory research model (OULAD, UCI 697, UPV) was imported or promoted.
