"""Checks that need the real containers: what each one receives and runs as, and transport security with disposable certificates."""
import datetime
import ipaddress
import json
import os
import subprocess
import sys
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


def _run(*args):
    return subprocess.run(list(args), capture_output=True, text=True, timeout=600, errors="replace")


def inspect(v, measurements):
    s = v.s
    admin, api_pw, worker_pw = s.passwords["admin"], s.passwords["api"], s.passwords["worker"]
    info = {name: s.inspect(name) for name in ("db", "api", "worker")}
    env = {name: "\n".join(i["Config"]["Env"]) for name, i in info.items()}
    v.check("api container has no administrator password", admin not in env["api"])
    v.check("worker container has no administrator password", admin not in env["worker"])
    v.check("api has no worker password and worker no api password", worker_pw not in env["api"] and api_pw not in env["worker"])
    v.check("administrator password is held by the database container", admin in env["db"])
    for name in ("api", "worker"):
        uid = s.compose("exec", "-T", name, "id", "-u").stdout.strip()
        status = s.compose("exec", "-T", name, "cat", "/proc/1/status").stdout
        v.check(name + " runs as uid 10001", uid == "10001", uid)
        v.check(name + " has no effective capabilities", "CapEff:\t0000000000000000" in status)
        v.check(name + " cannot gain privileges", "NoNewPrivs:\t1" in status)
        v.check(name + " has a memory limit", info[name]["HostConfig"]["Memory"] > 0)
    ports = {name: [b["HostIp"] for bindings in (i["NetworkSettings"]["Ports"] or {}).values() for b in (bindings or [])] for name, i in info.items()}
    v.check("API published on loopback only", set(ports["api"]) == {"127.0.0.1"}, ports)
    v.check("database and worker publish no port", not ports["db"] and not ports["worker"], ports)

    image = info["api"]["Image"]
    measurements["images"] = {name: i["Image"] for name, i in info.items()}
    measurements["image_bytes"] = json.loads(_run("docker", "image", "inspect", image).stdout)[0]["Size"]
    history = _run("docker", "history", "--no-trunc", image).stdout
    v.check("no password in the image history", not any(p in history for p in s.passwords.values()))
    found = _run("docker", "run", "--rm", "--network", "none", "--entrypoint", "sh", image, "-c",
                 "find /app -iname '*.env*' -o -iname '*w03*' -o -iname '*restricted*' -o -iname '*.pem' -o -iname '*.key' -o -iname '*.dump'; ls /app").stdout.split()
    v.check("image holds only the pipeline source and the lock file", sorted(found) == ["pipeline", "requirements.lock"], found[:20])
    measurements["container_stats"] = _run("docker", "stats", "--no-stream", "--format", "{{.Name}} cpu={{.CPUPerc}} mem={{.MemUsage}}").stdout.splitlines()

    started = time.time()
    s.compose("stop", "api", "worker")
    measurements["stop_seconds"] = round(time.time() - started, 1)
    for name in ("api", "worker"):
        cid = s.compose("ps", "-a", "-q", name).stdout.split()[0]
        code = _run("docker", "inspect", "-f", "{{.State.ExitCode}}", cid).stdout.strip()
        v.check(name + " stops cleanly on SIGTERM", code == "0", "exit code " + code)
    s.restart()


def _certificate(name, key, issuer_name, issuer_key, sans=()):
    now = datetime.datetime.now(datetime.timezone.utc)
    b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])).issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_name)]))
         .public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=1)))
    if sans:
        b = b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(x)) if x[0].isdigit() else x509.DNSName(x) for x in sans]), critical=False)
        b = b.add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        b = b.add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
    else:
        b = b.add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        b = b.add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
    b = b.add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
    b = b.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False)
    return b.sign(issuer_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)


def _make_certificates(s):
    new = lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = lambda k: k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    ca, other, db, proxy = new(), new(), new(), new()
    files = {"ca.crt": _certificate("verify-ca", ca, "verify-ca", ca), "wrong_ca.crt": _certificate("other-ca", other, "other-ca", other),
             "db.crt": _certificate("db", db, "verify-ca", ca, ["db"]), "db.key": pem(db),
             "proxy.crt": _certificate("localhost", proxy, "verify-ca", ca, ["localhost", "127.0.0.1"]), "proxy.key": pem(proxy)}
    for name, data in files.items():
        target = str(s.host_path("certs", name))
        subprocess.run(["sudo", "tee", target], input=data, stdout=subprocess.DEVNULL, check=True)
        subprocess.run(["sudo", "chmod", "0600" if name.endswith(".key") else "0644", target], check=True)
    subprocess.run(["sudo", "chown", "999:999", str(s.host_path("certs", "db.key"))], check=True)  # the postgres user of the official image
    subprocess.run(["sudo", "chmod", "0755", str(s.runtime / "certs")], check=True)
    s.secrets.extend(files[n].decode().splitlines()[1] for n in ("db.key", "proxy.key"))


CLIENT = """import sys, json
sys.path.insert(0, sys.argv[1])
import ml_service_client as c
token = sys.stdin.read()
try:
    client = c.MlServiceClient(c.MlServiceConfig(base_url=sys.argv[2], enabled=True), lambda tenant: token)
    print("OK " + json.dumps(client.model_availability(sys.argv[3], "WITHDRAWAL_RISK")))
except c.MlServiceError as err:
    print("ERROR %s %s" % (err.status, err.code))
except ValueError as err:
    print("REFUSED %s" % err)
"""


def _client(v, url, ca):
    env = dict(os.environ, SSL_CERT_FILE=str(v.s.host_path("certs", ca)))
    p = subprocess.run([sys.executable, "-I", "-B", "-c", CLIENT, os.path.dirname(os.path.abspath(__file__)), url, v.a], input=v.token(v.a), env=env, capture_output=True, text=True, timeout=120)
    return (p.stdout or p.stderr[-300:]).strip()


def tls(v, settings, dev):
    import httpx
    s = v.s
    _make_certificates(s)
    try:
        s.extra = {"VERIFY_DB_SSL": "on", "VERIFY_DB_QUERY": "?sslmode=verify-full&sslrootcert=/run/certs/ca.crt"}
        s.env = dict(dev, ML_DB_REQUIRE_TLS="1")
        s.write_env()
        s.compose("up", "-d", "--wait", "--force-recreate", "db")
        s.restart()
        ready = v.client.get("/ready")
        v.check("service works over verified database TLS", ready.status_code == 200, ready.text[:300])
        rows = s.sql("SELECT a.usename, s.ssl, s.version FROM pg_stat_ssl s JOIN pg_stat_activity a USING (pid) WHERE a.usename LIKE 'qisha%'")
        v.check("database connections of the services are encrypted", bool(rows) and all(r[1] == "t" for r in rows), rows)
        s.extra["VERIFY_DB_QUERY"] = "?sslmode=verify-full&sslrootcert=/run/certs/wrong_ca.crt"
        s.restart(workers=0)
        v.check("a database certificate from another authority is rejected", v.client.get("/ready").status_code == 503)

        s.extra = {}
        s.env = dict(dev)
        s.write_env()
        s.compose("up", "-d", "--wait", "--force-recreate", "db")
        s.restart()
        s.compose("--profile", "tls", "up", "-d", "proxy")
        ca = str(s.host_path("certs", "ca.crt"))
        for _ in range(60):
            try:
                r = httpx.get("https://localhost:8443/health", verify=ca, timeout=5)
                break
            except httpx.HTTPError:
                time.sleep(1)
        v.check("HTTPS through the proxy with the right authority", r.status_code == 200 and "strict-transport-security" in r.headers, r.status_code)
        try:
            httpx.get("https://localhost:8443/health", verify=str(s.host_path("certs", "wrong_ca.crt")), timeout=5)
            v.check("HTTPS with another authority is rejected", False, "accepted")
        except httpx.ConnectError:
            v.check("HTTPS with another authority is rejected", True)
        v.check("plain HTTP on the TLS port is refused", httpx.get("http://localhost:8443/health", timeout=5).status_code == 400)
        out = _client(v, "https://localhost:8443", "ca.crt")
        v.check("backend ML client (proposal) calls the running service over HTTPS", out.startswith("OK ") and '"state"' in out, out)
        out = _client(v, "https://localhost:8443", "wrong_ca.crt")
        v.check("backend ML client rejects an untrusted certificate", out == "ERROR 503 ml_service_unreachable", out)
        out = _client(v, "http://ml.internal:8000", "ca.crt")
        v.check("backend ML client will not send a token over plain HTTP", out == "REFUSED ml_service_requires_https", out)
    finally:
        s.extra = {}
        s.env = dict(dev)
        s.compose("--profile", "tls", "rm", "-s", "-f", "proxy", check=False)
        s.restart()
