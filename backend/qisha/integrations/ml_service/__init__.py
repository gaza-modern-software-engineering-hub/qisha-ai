"""Client for the QISHA ML service (v1.22 API, base path /v121/tenants/{tenant_id}).

LOCAL INTEGRATION PATCH, NOT AUTHORIZED PRODUCT BEHAVIOR. The repository README states that model training, evaluation and deployment are outside the current authorization and
that predictive research follows a separate authorization path; ADR-018 / FR-046 keep predictive fields out of measurement and import. This package therefore:
  * is disabled unless explicitly enabled by configuration (MlServiceConfig.enabled);
  * is not imported by any module and not wired into qisha/composition.py;
  * never feeds a prediction into measurement, import or any record the deterministic engine reads.
Import from qisha.integrations.ml_service.client (no re-exports: the boundary gate forbids them). Standard library only, so the static boundary gate (which blocks ML libraries) is unaffected.
"""
