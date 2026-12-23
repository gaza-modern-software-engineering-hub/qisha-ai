# QALE service integration

Strategies A–E, feature and target compatibility, rights, mature outcomes, temporal validity, dataset quality, independent evaluation and reviewer-only activation are executed by the unchanged v1.21 platform, now over persisted records and reached through HTTP and the worker.

- A, C, D, E require a registered baseline. Registration is an operator action in Python (`register_public_baseline`); **no HTTP or CLI route was added**, and no qualified public baseline exists. In service tests only strategy B is exercised end to end; A/C/D/E are covered by the v1.21 tests on the same code.
- Retraining: `retraining-eligibility` reports; a requester submits `kind=retraining`; a reviewer activates. Nothing is automatic.
- Target equivalences and rights are operator actions.
