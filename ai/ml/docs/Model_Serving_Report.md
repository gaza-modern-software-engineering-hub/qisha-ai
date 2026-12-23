# Model serving

`POST .../objectives/{objective}/predictions` (role institution_requester): token → tenant → objective → configured domains → readiness → active model → gates (artifact fingerprint, lineage and revocation, evaluation evidence, rights, feature availability) → score only if every required feature is observed → linear Shapley explanation → typed response.

- Otherwise `score` is null with a state and reasons; measurements are returned whenever data exist. No probability or explanation is invented.
- `ML_SERVING_MODE=real` (default): every model built from simulated evidence is blocked, so a real institution gets `MODEL_UNAVAILABLE`. There is no qualified real model.
- `synthetic_demo` (development/test only) serves synthetic candidates for demonstrations.
- The response carries model version, artifact fingerprint and `measurement_snapshot_sha256`. Explanations describe the model, not causes. Global research summaries of v1.20 are documents and are not exposed by the API.
- Each served score is logged once per (learner, course, time, version); this log feeds performance monitoring when outcomes mature.
