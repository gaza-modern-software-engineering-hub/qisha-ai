"""Structured logs and Prometheus-text metrics. Logs carry identifiers of requests and jobs, never tokens, record contents, feature values or learner ids.
Metric labels are route templates and fixed categories only: no tenant, learner or model identifiers. Counters are per process."""
import json
import logging
import sys
import threading
import time
from collections import defaultdict

import svc_config

log = logging.getLogger("qisha.ml")
ALLOWED = ("correlation_id", "operation", "method", "status", "duration_ms", "category", "job_id", "job_state", "model_version", "error_code", "worker_id", "attempt", "exception_type")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        out = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)), "level": record.levelname, "event": record.getMessage(), "service_version": svc_config.SERVICE_VERSION}
        out.update({k: v for k, v in getattr(record, "fields", {}).items() if k in ALLOWED and v is not None})
        return json.dumps(out, sort_keys=True)


def setup(stream=None):
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter())
    log.handlers[:] = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False


def event(name, level=logging.INFO, **fields):
    log.log(level, name, extra={"fields": fields})


class Metrics:
    BUCKETS = (0.05, 0.25, 1.0, 5.0)

    def __init__(self):
        self._lock = threading.Lock()
        self.counts = defaultdict(float)

    def inc(self, name, value=1.0, **labels):
        with self._lock:
            self.counts[(name, tuple(sorted(labels.items())))] += value

    def observe_request(self, route, method, status, seconds):
        self.inc("qisha_ml_http_requests_total", route=route, method=method, status=str(status))
        self.inc("qisha_ml_http_request_seconds_sum", seconds, route=route)
        self.inc("qisha_ml_http_request_seconds_count", route=route)
        for b in self.BUCKETS:
            if seconds <= b:
                self.inc("qisha_ml_http_request_seconds_bucket", route=route, le=str(b))

    def render(self, gauges=()):
        with self._lock:
            rows = sorted(self.counts.items())
        lines = ["%s{%s} %g" % (n, ",".join('%s="%s"' % kv for kv in labels), v) for (n, labels), v in rows]
        lines += ["%s{%s} %g" % (n, ",".join('%s="%s"' % kv for kv in sorted(labels.items())), v) for n, labels, v in gauges]
        return "\n".join(lines) + "\n"
