"""HTTP client for the ML service. The backend authenticates itself to the ML service with a bearer token it obtains from an injected provider (the token carries the tenant and the
roles; the ML service trusts nothing else). The client never mints, stores, logs or echoes a token. Tenant identity must come from the backend's verified context, never from a request."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

_TENANT = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")
_SEGMENT = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
BASE = "/v121/tenants/"


class MlServiceDisabled(RuntimeError):
    """The integration is switched off (the default)."""


class MlServiceError(Exception):
    """A refused or failed call. Carries only the service's own error fields, never a token or a submitted value."""

    def __init__(self, status, code, category="", retryable=False, correlation_id="", retry_after=None):
        super().__init__("ml_service_error:%s:%s" % (status, code))
        self.status, self.code, self.category, self.retryable, self.correlation_id = status, code, category, retryable, correlation_id
        self.retry_after = retry_after  # seconds, from a Retry-After header; the caller decides whether and when to try again


@dataclass(frozen=True)
class MlServiceConfig:
    base_url: str = ""
    enabled: bool = False
    timeout_seconds: float = 10.0
    allow_insecure_loopback: bool = False  # plain http is accepted only for a loopback host, and only when this is set (local development)

    def validate(self):
        parts = urllib.parse.urlsplit(self.base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query or parts.fragment:
            raise ValueError("ml_service_url_invalid")
        if parts.scheme == "http" and not (self.allow_insecure_loopback and parts.hostname in _LOOPBACK):
            raise ValueError("ml_service_requires_https")
        if not 0 < self.timeout_seconds <= 120:
            raise ValueError("ml_service_timeout_invalid")


class MlServiceClient:
    def __init__(self, config: MlServiceConfig, token_for_tenant: Callable[[str], str]):
        self._config, self._token_for_tenant = config, token_for_tenant
        if config.enabled:
            config.validate()

    def __repr__(self):
        return "MlServiceClient(enabled=%s)" % self._config.enabled

    # ------------------------------------------------------------------------------------------------------------------------------ transport
    def _call(self, tenant_id, method, suffix, body=None, query=None):
        if not self._config.enabled:
            raise MlServiceDisabled("ml_service_disabled")
        if not isinstance(tenant_id, str) or not _TENANT.match(tenant_id):
            raise ValueError("tenant_id_invalid")
        url = self._config.base_url.rstrip("/") + BASE + tenant_id + suffix
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Authorization": "Bearer " + self._token_for_tenant(tenant_id), "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self._config.timeout_seconds) as response:  # noqa: S310 (scheme validated above)
                return json.loads(response.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as err:
            raise self._error(err) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise MlServiceError(503, "ml_service_unreachable", "unavailable", True) from None

    @staticmethod
    def _error(err):
        wait = (err.headers.get("Retry-After") or "").strip() if err.headers else ""
        retry_after = min(int(wait), 3600) if wait.isascii() and wait.isdigit() else None
        try:
            detail = json.loads(err.read().decode("utf-8"))["error"]
            return MlServiceError(err.code, str(detail.get("code", "error"))[:80], str(detail.get("category", ""))[:40], bool(detail.get("retryable", False)),
                                  str(detail.get("correlation_id", ""))[:64], retry_after)
        except (ValueError, KeyError, TypeError, AttributeError):
            return MlServiceError(err.code, "unparseable_error", "", err.code >= 500 or err.code == 429, retry_after=retry_after)

    @staticmethod
    def _seg(value):
        if not isinstance(value, str) or not _SEGMENT.match(value):
            raise ValueError("path_segment_invalid")
        return value

    # ------------------------------------------------------------------------------------------------------------------------------ operations
    def model_availability(self, tenant_id, objective):
        return self._call(tenant_id, "GET", "/objectives/%s/model-availability" % self._seg(objective))

    def objective_readiness(self, tenant_id, objective):
        return self._call(tenant_id, "GET", "/objectives/%s/readiness" % self._seg(objective))

    def predict(self, tenant_id, objective, learner_id, course_id, as_of):
        return self._call(tenant_id, "POST", "/objectives/%s/predictions" % self._seg(objective), {"learner_id": learner_id, "course_id": course_id, "as_of": as_of})

    def request_training(self, tenant_id, objective, dataset_ids, partition, strategy="B_INSTITUTION_ONLY", reason="requested", **extra):
        body = dict({"dataset_ids": list(dataset_ids), "strategy": strategy, "partition": partition, "reason": reason}, **extra)
        return self._call(tenant_id, "POST", "/objectives/%s/training-requests" % self._seg(objective), body)

    def training_status(self, tenant_id, job_or_request_id):
        return self._call(tenant_id, "GET", "/training-requests/%s" % self._seg(job_or_request_id))

    def monitoring(self, tenant_id, objective):
        return self._call(tenant_id, "GET", "/objectives/%s/monitoring" % self._seg(objective))

    def lifecycle_events(self, tenant_id):
        return self._call(tenant_id, "GET", "/lifecycle-events")

    def ingest_records(self, tenant_id, items):
        return self._call(tenant_id, "POST", "/record-batches", {"items": [{"entity": e, "record": r} for e, r in items]})
