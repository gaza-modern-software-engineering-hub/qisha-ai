"""Request-body size limit enforced on the bytes actually received (not only on the Content-Length header).

Pure ASGI so it sees every body chunk: a declared Content-Length above the limit is refused before the body is read; a body without Content-Length (chunked transfer) or one that
sends more than it declared is cut off the moment the running total exceeds the limit; memory use per request is therefore bounded by the limit plus one server read chunk.
The refusal uses the service's normal error body. It is installed inside the observability middleware so refusals are still logged and counted."""
import json
import threading
import time


class BodyTooLarge(BaseException):
    """BaseException on purpose: FastAPI turns any Exception raised while reading a JSON body into a generic 400, which would hide the 413."""


class BodyLimitMiddleware:
    def __init__(self, app, max_bytes):
        self.app, self.max_bytes = app, int(max_bytes)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > self.max_bytes):
            return await self._refuse(scope, send, "body_too_large")
        state = {"seen": 0, "started": False}

        async def counted():
            message = await receive()
            if message["type"] == "http.request":
                state["seen"] += len(message.get("body", b""))
                if state["seen"] > self.max_bytes:
                    raise BodyTooLarge()
            return message

        async def tracked(message):
            if message["type"] == "http.response.start":
                state["started"] = True
            await send(message)

        try:
            await self.app(scope, counted, tracked)
        except BodyTooLarge:
            if state["started"]:
                raise  # a response is already on the wire; closing the connection is the only safe outcome
            await self._refuse(scope, send, "body_too_large")

    @staticmethod
    async def _refuse(scope, send, code):
        state = scope.get("state") or {}
        cid = state.get("correlation_id", "") if isinstance(state, dict) else ""
        raw = json.dumps({"error": {"code": code, "category": "validation", "message": "request body exceeds the configured limit", "retryable": False, "correlation_id": cid}}).encode()
        await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode()), (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": raw})


class TooManyRequests(RuntimeError):
    def __init__(self, code, retry_after):
        super().__init__(code)
        self.retry_after = int(retry_after)


class RateLimiter:
    """Fixed one-minute window per key, in this process only: several API processes each allow the limit. It protects the shared connection pool from one noisy tenant; it is
    not a defence against a network flood, which belongs to the reverse proxy."""

    def __init__(self, per_minute, clock=time.monotonic):
        self.limit, self._clock, self._lock, self._windows = int(per_minute), clock, threading.Lock(), {}

    def check(self, key):
        if self.limit <= 0:
            return
        now = self._clock()
        with self._lock:
            start, count = self._windows.get(key, (now, 0))
            if now - start >= 60:
                start, count = now, 0
            if count >= self.limit:
                raise TooManyRequests("rate_limited", 60 - (now - start) + 1)
            self._windows[key] = (start, count + 1)
