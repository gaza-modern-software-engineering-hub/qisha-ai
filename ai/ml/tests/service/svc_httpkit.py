"""A real HTTP client and a real uvicorn server for the service tests (the other service tests use Starlette's in-process TestClient)."""
import http.client
import json
import socket
import threading
import time

import uvicorn


class Reply:
    def __init__(self, status, body):
        self.status_code, self.text = status, body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.text)


class HttpClient:
    """Same `request` signature as the TestClient calls the Institution helper makes, but over a TCP socket."""

    def __init__(self, port):
        self.port = port

    def request(self, method, path, json=None, headers=None, **kw):
        import json as _json
        body = None if json is None else _json.dumps(json).encode("utf-8")
        hdrs = dict(headers or {})
        if body is not None:
            hdrs["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        try:
            conn.request(method, path, body=body, headers=hdrs)
            r = conn.getresponse()
            return Reply(r.status, r.read())
        finally:
            conn.close()


class Server:
    def __init__(self, app):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("server did not start")

    def client(self):
        return HttpClient(self.port)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(timeout=10)
