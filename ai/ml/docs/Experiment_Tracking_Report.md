# Experiment tracking

One immutable `experiments` row per finished job, readable at `GET .../experiments`: job and request identity, strategy requested, partition, policy hash, baselines, dataset fingerprints, feature profile, training configuration (model, parameters, grid, seed), artifact fingerprint, evaluation evidence and metrics, environment fingerprint (Python, OS family, machine, QALE code hash, dictionary version), runtime, service version, limitations.

Every row is typed `SYNTHETIC_EXPERIMENT` and `NOT_ELIGIBLE_AS_PUBLIC_BASELINE`: the service has no route that produces development, exploratory, external or institutional validation evidence. Dependency versions are fixed by `pipeline/l2/service/requirements.lock`, not repeated per row. Historical research results stay where they are; the OULAD 2014 holdout was not opened.

A rebuild-and-compare reproducibility check on a second operating system is **not** implemented.
