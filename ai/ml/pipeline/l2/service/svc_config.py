"""Service configuration from environment variables, validated at start-up. A configuration that would weaken production is refused, not warned about."""
import json
import os
from dataclasses import dataclass, field

import svc_paths  # noqa: F401
import q21_sim as sim

SERVICE_VERSION = "1.23.0"
ENVIRONMENTS = ("development", "test", "production")
ASYMMETRIC = ("RS256", "RS384", "RS512", "ES256", "ES384", "PS256", "EdDSA")
NON_PRODUCTION = ("development", "test")


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    environment: str
    database_url: str = field(repr=False)
    artifact_root: str
    auth_mode: str                 # "jwt" (asymmetric, identity provider) or "dev" (shared secret, never in production)
    issuer: str
    audience: str
    algorithms: tuple
    public_key: str = ""           # PEM text
    jwks_file: str = ""
    dev_secret: str = field(default="", repr=False)
    tenant_claim: str = "tenant_id"
    roles_claim: str = "roles"
    serving_mode: str = "real"     # "real" never serves a model built from simulated evidence
    policy: dict = None
    lock_timeout_ms: int = 10000
    max_body_bytes: int = 2_000_000
    metrics_token: str = field(default="", repr=False)
    jwks_min_refresh_seconds: int = 30  # unknown key id -> at most one re-read of the JWKS file per interval
    jwks_max_age_seconds: int = 300  # keys are re-read at least this often while the service is in use, so a removed (revoked) key stops being trusted
    max_token_seconds: int = 86400  # tokens whose exp - iat is longer are refused
    rate_limit_per_minute: int = 0  # requests of one tenant per process and minute; 0 = off
    ready_cache_seconds: int = 0  # how long one readiness answer is reused; 0 = always measured
    max_queued_jobs: int = 20  # unfinished training and evaluation jobs of one tenant
    max_records: int = 5_000_000  # stored plus quarantined records of one tenant; 0 = unlimited


def load(env=None):
    e = dict(os.environ if env is None else env)
    mode_env = e.get("ML_ENV", "production")  # unset means the strictest behaviour
    if mode_env not in ENVIRONMENTS:
        raise ConfigError("ML_ENV must be one of " + ", ".join(ENVIRONMENTS))
    for name in ("ML_DATABASE_URL", "ML_ARTIFACT_ROOT", "ML_AUTH_ISSUER", "ML_AUTH_AUDIENCE"):
        if not e.get(name):
            raise ConfigError(name + " is required")
    auth = e.get("ML_AUTH_MODE", "jwt")
    public_key, jwks, secret = "", e.get("ML_AUTH_JWKS_FILE", ""), e.get("ML_AUTH_DEV_SECRET", "")
    if auth == "dev":
        if mode_env not in NON_PRODUCTION:
            raise ConfigError("ML_AUTH_MODE=dev is refused when ML_ENV=production")
        if len(secret) < 32:
            raise ConfigError("ML_AUTH_DEV_SECRET must have at least 32 characters")
        algs = ("HS256",)
    elif auth == "jwt":
        if secret:
            raise ConfigError("ML_AUTH_DEV_SECRET must not be set when ML_AUTH_MODE=jwt")
        algs = tuple(a.strip() for a in e.get("ML_AUTH_ALGORITHMS", "RS256").split(",") if a.strip())
        if not algs or any(a not in ASYMMETRIC for a in algs):
            raise ConfigError("ML_AUTH_ALGORITHMS must be asymmetric: " + ", ".join(ASYMMETRIC))
        if e.get("ML_AUTH_PUBLIC_KEY_FILE"):
            with open(e["ML_AUTH_PUBLIC_KEY_FILE"], encoding="utf-8") as f:
                public_key = f.read()
        if bool(public_key) == bool(jwks):
            raise ConfigError("set exactly one of ML_AUTH_PUBLIC_KEY_FILE or ML_AUTH_JWKS_FILE")
    else:
        raise ConfigError("ML_AUTH_MODE must be jwt or dev")
    serving = e.get("ML_SERVING_MODE", "real")
    if serving not in ("real", "synthetic_demo"):
        raise ConfigError("ML_SERVING_MODE must be real or synthetic_demo")
    if serving == "synthetic_demo" and mode_env not in NON_PRODUCTION:
        raise ConfigError("ML_SERVING_MODE=synthetic_demo is refused when ML_ENV=production")
    if e.get("ML_POLICY_FILE"):
        with open(e["ML_POLICY_FILE"], encoding="utf-8") as f:
            policy = json.load(f)
    elif mode_env in NON_PRODUCTION:
        policy = dict(sim.POLICY)
    else:
        raise ConfigError("ML_POLICY_FILE is required in production (the built-in policy values are synthetic)")
    strict = mode_env == "production"
    if e.get("ML_DB_REQUIRE_TLS") == "1" and "sslmode=verify-" not in e["ML_DATABASE_URL"]:
        raise ConfigError("ML_DB_REQUIRE_TLS=1 needs sslmode=verify-full (or verify-ca) in ML_DATABASE_URL")

    def number(name, default):
        return int(e.get(name) or default)

    return Settings(environment=mode_env, database_url=e["ML_DATABASE_URL"], artifact_root=e["ML_ARTIFACT_ROOT"], auth_mode=auth, issuer=e["ML_AUTH_ISSUER"], audience=e["ML_AUTH_AUDIENCE"],
                    algorithms=algs, public_key=public_key, jwks_file=jwks, dev_secret=secret, tenant_claim=e.get("ML_AUTH_TENANT_CLAIM", "tenant_id"), roles_claim=e.get("ML_AUTH_ROLES_CLAIM", "roles"),
                    serving_mode=serving, policy=policy, lock_timeout_ms=int(e.get("ML_LOCK_TIMEOUT_MS", "10000")), max_body_bytes=int(e.get("ML_MAX_BODY_BYTES", "2000000")),
                    metrics_token=e.get("ML_METRICS_TOKEN", ""), jwks_min_refresh_seconds=int(e.get("ML_AUTH_JWKS_MIN_REFRESH_SECONDS", "30")),
                    max_token_seconds=number("ML_AUTH_MAX_TOKEN_SECONDS", 3600 if strict else 86400),
                    rate_limit_per_minute=number("ML_RATE_LIMIT_PER_MINUTE", 600 if strict else 0), ready_cache_seconds=number("ML_READY_CACHE_SECONDS", 5 if strict else 0),
                    max_queued_jobs=number("ML_MAX_QUEUED_JOBS_PER_TENANT", 20), max_records=number("ML_MAX_RECORDS_PER_TENANT", 5_000_000), jwks_max_age_seconds=int(e.get("ML_AUTH_JWKS_MAX_AGE_SECONDS", "300")))
