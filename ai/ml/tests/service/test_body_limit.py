"""Request-body limit over real HTTP (uvicorn + raw sockets): declared length, chunked bodies, no Content-Length, lying Content-Length, interruption, and the real application."""
import json
import socket
import threading
import time
import unittest

import svc_testkit as kit

if not kit.MISSING:
    import uvicorn
    from fastapi import FastAPI, Request

    from svc_limits import BodyLimitMiddleware

LIMIT = 1000


def raw(port, data, read=True, timeout=30.0):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        for part in (data if isinstance(data, list) else [data]):
            s.sendall(part)
            time.sleep(0.05)
        out = b""
        if read:
            try:
                while True:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    out += chunk
            except (socket.timeout, ConnectionError):
                pass
        return out
    except (BrokenPipeError, ConnectionError):
        return b""
    finally:
        s.close()


def status(resp):
    return int(resp.split(b" ", 2)[1]) if resp.startswith(b"HTTP/") else None


@unittest.skipIf(kit.MISSING, kit.MISSING or "")
class RealServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app = FastAPI()
        app.add_middleware(BodyLimitMiddleware, max_bytes=LIMIT)
        cls.consumed = []

        @app.post("/echo")
        async def echo(request: Request):
            body = await request.body()
            cls.consumed.append(len(body))
            return {"n": len(body)}

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        cls.port = sock.getsockname()[1]
        sock.close()
        cls.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="error"))
        threading.Thread(target=cls.server.run, daemon=True).start()
        for _ in range(100):
            if cls.server.started:
                break
            time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        time.sleep(0.3)

    def post(self, body, headers="Content-Length: %d\r\n"):
        head = ("POST /echo HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n" + (headers % len(body) if "%d" in headers else headers) + "\r\n").encode()
        return raw(self.port, head + body)

    def chunked(self, chunks, end=True):
        head = b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
        parts = [head] + [b"%x\r\n%s\r\n" % (len(c), c) for c in chunks] + ([b"0\r\n\r\n"] if end else [])
        return raw(self.port, parts)

    def test_within_limit_is_accepted(self):
        resp = self.post(b"x" * 200)
        self.assertEqual(status(resp), 200, resp[:200])

    def test_declared_length_over_limit_is_refused_before_the_body_is_read(self):
        before = len(self.consumed)
        resp = raw(self.port, b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: 999999999\r\n\r\n")
        self.assertEqual(status(resp), 413)
        self.assertIn(b"body_too_large", resp)
        self.assertEqual(len(self.consumed), before)

    def test_chunked_body_over_limit_is_cut_off(self):
        before = len(self.consumed)
        resp = self.chunked([b"y" * 400] * 5)
        # The server may close while the client is still sending; on Windows that can reset the connection before the 413 is read. Either way the handler must never run.
        self.assertIn(status(resp), (413, None), resp[:200])
        self.assertEqual(len(self.consumed), before)
        self.assertEqual(status(self.post(b"ok")), 200)

    def test_chunked_body_within_limit_is_accepted(self):
        self.assertEqual(status(self.chunked([b"z" * 300] * 2)), 200)

    def test_streaming_without_end_is_cut_off_without_waiting_for_the_end(self):
        started = time.time()
        resp = self.chunked([b"q" * 600, b"q" * 600], end=False)
        self.assertEqual(status(resp), 413)
        self.assertLess(time.time() - started, 4.0)

    def test_invalid_content_length_values_are_refused(self):
        for value in (b"abc", b"-5", b"1e9"):
            resp = raw(self.port, b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: " + value + b"\r\n\r\n")
            self.assertIn(status(resp), (400, 413), (value, resp[:120]))

    def test_content_length_smaller_than_the_data_never_delivers_the_excess(self):
        before = list(self.consumed)
        raw(self.port, b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: 10\r\n\r\n" + b"A" * 5000)
        self.assertTrue(all(n <= 10 for n in self.consumed[len(before):]))

    def test_interrupted_request_does_not_break_the_server(self):
        raw(self.port, b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: 500\r\n\r\n" + b"B" * 50, read=False)
        self.assertEqual(status(self.post(b"ok")), 200)

    def test_malformed_request_line_does_not_break_the_server(self):
        raw(self.port, b"\x00\xffGARBAGE\r\n\r\n")
        self.assertEqual(status(self.post(b"ok")), 200)


@unittest.skipIf(kit.MISSING, kit.MISSING or "")
class RealApplication(kit.Base):
    @classmethod
    def setUpClass(cls):
        cls.env = kit.Env()
        cls.client = cls.env.client()

    def test_limit_applies_to_the_real_app_and_the_refusal_is_a_normal_error_body(self):
        limit = self.env.settings.max_body_bytes
        resp = self.client.post("/v121/tenants/T-A/record-batches", content=b"x" * (limit + 1), headers={"Content-Type": "application/json"})
        self.assertEqual(resp.status_code, 413)
        self.assertEqual(resp.json()["error"]["code"], "body_too_large")

        def stream():
            for _ in range(limit // 100000 + 2):
                yield b"y" * 100000
        resp = self.client.post("/v121/tenants/T-A/record-batches", content=stream(), headers={"Content-Type": "application/json"})
        self.assertEqual(resp.status_code, 413)
        self.assertEqual(resp.json()["error"]["code"], "body_too_large")


if __name__ == "__main__":
    unittest.main()
