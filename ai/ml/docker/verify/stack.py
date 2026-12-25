"""The two places the verification can run against. SYNTHETIC data and disposable credentials only.

ComposeStack: the real containers (needs Docker; used on a Linux runner).
LocalStack:   uvicorn and the worker as processes on a portable PostgreSQL. It exists to prove the probes themselves work; it proves NOTHING about Docker or Linux.
"""
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ML = Path(__file__).resolve().parents[2]
DOCKER = ML / "docker"
SERVICE = ML / "pipeline" / "l2" / "service"


def wait_http(url, seconds=120, want=200):
    deadline, last = time.time() + seconds, None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as r:  # noqa: S310 (loopback only)
                if r.status == want:
                    return True
        except Exception as err:  # noqa: BLE001 (any failure means "not up yet")
            last = err
        time.sleep(0.5)
    raise RuntimeError("not ready: %s (%s)" % (url, type(last).__name__))


class Stack:
    """Common interface. `env` holds the ML_* settings of the running services; `secrets` every value that must never appear in evidence."""

    name = ""
    capabilities = frozenset()

    def __init__(self):
        self.env, self.secrets = {}, []

    def secret(self, value):
        self.secrets.append(value)
        return value


class LocalStack(Stack):
    name = "local-processes"
    capabilities = frozenset({"roles", "kill_worker", "restart_db", "restore"} | ({"chmod"} if os.name == "posix" else set()))

    def __init__(self, work):
        super().__init__()
        sys.path.insert(0, str(ML / "scripts"))
        import pg_local
        self.pg_local = pg_local
        self.work = Path(work)
        self.cluster = pg_local.Cluster(str(Path(tempfile.mkdtemp(prefix="qv", dir=os.environ.get("QISHA_PG_WORK") or None)) / "data"))
        self.api, self.workers, self.database = None, [], "qisha_ml"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.base_url = "http://127.0.0.1:%d" % self.port
        self.passwords = {r: self.secret(secrets.token_urlsafe(24)) for r in ("api", "worker")}
        for sub in ("keys", "ledger", "artifacts"):
            (self.work / sub).mkdir(parents=True, exist_ok=True)

    def path(self, kind, name):
        return str(self.work / kind / name)

    def read_secret(self, path):
        return Path(path).read_text(encoding="ascii").strip()

    def url(self, role="admin"):
        if role == "admin":
            return self.cluster.url(self.database)
        return self.cluster.url(self.database, "qisha_%s_login" % role, self.passwords[role])

    def _env(self, role):
        keep = {k: v for k, v in os.environ.items() if not k.startswith(("ML_", "PG"))}
        return dict(keep, ML_DATABASE_URL=self.url(role), ML_ARTIFACT_ROOT=str(self.work / "artifacts"), PYTHONUTF8="1", **self.env)

    def admin(self, *args, service="setup", check=True):
        env = self._env("api")
        env.update(ML_ADMIN_DATABASE_URL=self.url("admin"), ML_API_DB_PASSWORD=self.passwords["api"], ML_WORKER_DB_PASSWORD=self.passwords["worker"])
        p = subprocess.run([sys.executable, "-I", "-B", str(SERVICE / "svc_admin.py")] + list(args), env=env, capture_output=True, text=True, timeout=300)
        if check and p.returncode:
            raise RuntimeError("svc_admin %s failed: %s" % (args[0], p.stderr[-600:]))
        return p

    def _spawn(self, args, role, log):
        with open(self.work / log, "ab") as out:
            return subprocess.Popen([sys.executable, "-I", "-B"] + args, env=self._env(role), stdout=out, stderr=subprocess.STDOUT)

    def setup(self):
        import psycopg
        self.cluster.start()
        self.secret(self.cluster.password())
        with psycopg.connect(self.cluster.url(), autocommit=True) as conn:
            conn.execute("CREATE DATABASE " + self.database)
        for cmd in ("migrate", "create-logins", "init"):
            self.admin(cmd)

    def start_api(self, wait=True):
        boot = "import sys; sys.path.insert(0, %r); import uvicorn, svc_api; uvicorn.run(svc_api.create_app(), host='127.0.0.1', port=%d, log_level='info')" % (str(SERVICE), self.port)
        self.api = self._spawn(["-c", boot], "api", "api.log")
        if wait:
            wait_http(self.base_url + "/health")

    def start_workers(self, n=1):
        self.workers = [self._spawn([str(SERVICE / "svc_jobs.py")], "worker", "worker.log") for _ in range(n)]

    def stop_workers(self, kill=False):
        for w in self.workers:
            w.kill() if kill else w.terminate()
            w.wait(timeout=30)
        self.workers = []

    def stop_api(self):
        if self.api:
            self.api.terminate()
            self.api.wait(timeout=30)
            self.api = None

    def restart(self, workers=1):
        """Applies the current `env`: everything that serves is stopped and started again; the database and artifacts stay."""
        self.stop_workers()
        self.stop_api()
        self.start_api()  # /health answers even when the service cannot work; readiness is checked by the callers
        if workers:
            self.start_workers(workers)

    def restart_db(self):
        self.cluster.stop()
        self.cluster.start()

    def sql(self, query, role="admin", tenant=None, password=None):
        import psycopg
        url = self.url(role) if password is None else self.cluster.url(self.database, "qisha_%s_login" % role, password)
        with psycopg.connect(url, autocommit=True) as conn:
            if tenant is not None:
                conn.execute("SELECT set_config('app.tenant_id', %s, false)", (tenant,))
            cur = conn.execute(query)
            while cur.nextset():  # several statements: the answer of the last one
                pass
            return [["" if v is None else str(v) for v in row] for row in cur.fetchall()] if cur.description else []

    def set_artifacts_writable(self, writable):
        subprocess.run(["chmod", "-R", "u+w" if writable else "u-w", str(self.work / "artifacts")], check=True)

    def _tool(self, name, *args):
        subprocess.run([os.path.join(self.pg_local.bin_dir(), name + self.pg_local.EXE)] + list(args), check=True, capture_output=True, timeout=300)

    def backup(self):
        self._tool("pg_dump", "-Fc", "-f", str(self.work / "backup.dump"), "-d", self.url("admin"))

    def restore(self):
        import psycopg
        with psycopg.connect(self.cluster.url(), autocommit=True) as conn:
            conn.execute("DROP DATABASE %s WITH (FORCE)" % self.database)
            conn.execute("CREATE DATABASE %s" % self.database)
        self._tool("pg_restore", "--exit-on-error", "-d", self.url("admin"), str(self.work / "backup.dump"))

    def logs(self):
        return {n: (self.work / n).read_text(encoding="utf-8", errors="replace") for n in ("api.log", "worker.log") if (self.work / n).exists()}

    def teardown(self):
        self.stop_workers(kill=True)
        self.stop_api()
        self.cluster.stop()
        shutil.rmtree(os.path.dirname(self.cluster.data), ignore_errors=True)


class ComposeStack(Stack):
    """The repository's compose file plus docker/verify/compose.verify.yaml. Writes docker/.env with random disposable passwords and removes it afterwards."""

    name = "docker-compose"
    capabilities = frozenset({"roles", "kill_worker", "restart_db", "restore", "chmod", "containers"})
    base_url = "http://127.0.0.1:8000"
    database = "qisha_ml"

    def __init__(self, work):
        super().__init__()
        self.work = Path(work)
        self.runtime = DOCKER / "verify" / "runtime"
        if (DOCKER / ".env").exists():
            raise SystemExit("docker/.env already exists: refusing to overwrite it")
        self.passwords = {r: self.secret(secrets.token_hex(24)) for r in ("admin", "api", "worker")}
        for sub in ("keys", "ledger", "certs"):
            (self.runtime / sub).mkdir(parents=True, exist_ok=True)
        self.extra = {}  # settings of the compose file itself (not ML_*)

    def path(self, kind, name):
        """Path as the containers see it."""
        return {"keys": "/run/keys", "ledger": "/var/lib/qisha/ledger", "certs": "/run/certs"}[kind] + "/" + name

    def host_path(self, kind, name):
        return self.runtime / kind / name

    def give(self, host_path, uid, mode):
        """A mounted secret must belong to the user that reads it (needs passwordless sudo, as on hosted runners)."""
        subprocess.run(["sudo", "chown", "-R", "%d:%d" % (uid, uid), str(host_path)], check=True)
        subprocess.run(["sudo", "chmod", mode, str(host_path)], check=True)

    def compose(self, *args, check=True, timeout=900, stdin=None):
        cmd = ["docker", "compose", "-f", str(DOCKER / "compose.yaml"), "-f", str(DOCKER / "verify" / "compose.verify.yaml")] + list(args)
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=stdin, errors="replace")
        if check and p.returncode:
            raise RuntimeError("compose %s failed: %s" % (" ".join(args[:3]), (p.stderr or p.stdout)[-1500:]))
        return p

    def write_env(self):
        lines = dict(POSTGRES_PASSWORD=self.passwords["admin"], ML_API_DB_PASSWORD=self.passwords["api"], ML_WORKER_DB_PASSWORD=self.passwords["worker"], **self.extra)
        lines.update(self.env)
        (DOCKER / ".env").write_text("".join("%s=%s\n" % kv for kv in sorted(lines.items())), encoding="utf-8", newline="\n")

    def setup(self):
        self.write_env()
        self.give(self.runtime / "keys", 10001, "0700")
        self.give(self.runtime / "ledger", 10001, "0700")
        self.compose("build", timeout=1800)
        self.compose("up", "-d", "db")
        self.compose("run", "--rm", "setup")

    def read_secret(self, path):
        return subprocess.run(["sudo", "cat", str(self.runtime / "keys" / path.rsplit("/", 1)[1])], capture_output=True, text=True, check=True).stdout.strip()

    def admin(self, *args, service="setup", check=True):
        self.write_env()  # one-off containers read the settings from .env, so it must be current
        return self.compose("run", "--rm", "-T", "--no-deps", service, "python", "pipeline/l2/service/svc_admin.py", *args, check=check)

    def restart(self, workers=1):
        self.write_env()
        # without a worker only the API is recreated: the one-off setup must not decide whether a deliberately broken API configuration starts
        self.compose("up", "-d", "--force-recreate", *(["--scale", "worker=%d" % workers, "api", "worker"] if workers else ["--no-deps", "api"]))
        if not workers:
            self.compose("stop", "worker")
        wait_http(self.base_url + "/health")

    def start_workers(self, n=1):
        self.compose("up", "-d", "--scale", "worker=%d" % n, "worker")

    def stop_workers(self, kill=False):
        self.compose("kill" if kill else "stop", "worker")

    def restart_db(self):
        self.compose("restart", "db")

    def sql(self, query, role="admin", tenant=None, password=None):
        user = "postgres" if role == "admin" else "qisha_%s_login" % role
        if tenant is not None:
            query = "SELECT set_config('app.tenant_id', '%s', false) \\g /dev/null\n%s" % (tenant.replace("'", ""), query)
        p = self.compose("exec", "-T", "-e", "PGPASSWORD=" + (password or self.passwords[role]), "db", "psql", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", user, "-d", self.database,
                         "-tA", "-F", "\t", stdin=query + "\n")
        return [line.split("\t") for line in p.stdout.splitlines() if line]

    def set_artifacts_writable(self, writable):
        self.compose("exec", "-T", "api", "chmod", "-R", "u+w" if writable else "u-w", "/var/lib/qisha/artifacts")

    def backup(self):
        self.compose("exec", "-T", "db", "sh", "-c", "pg_dump -U postgres -Fc -f /tmp/backup.dump qisha_ml")

    def restore(self):
        self.compose("stop", "api", "worker")
        self.compose("exec", "-T", "db", "sh", "-c", "psql -U postgres -d postgres -c 'DROP DATABASE qisha_ml WITH (FORCE)' -c 'CREATE DATABASE qisha_ml' "
                                                     "&& pg_restore -U postgres --exit-on-error -d qisha_ml /tmp/backup.dump")

    def down_up(self):
        """Containers removed, volumes kept."""
        self.compose("down")
        self.compose("up", "-d", "db", "api", "worker")
        wait_http(self.base_url + "/health", 180)

    def logs(self):
        return {s + ".log": self.compose("logs", "--no-color", s, check=False).stdout for s in ("db", "setup", "api", "worker", "proxy")}

    def inspect(self, service):
        cid = self.compose("ps", "-q", service).stdout.split()[0]
        return json.loads(subprocess.run(["docker", "inspect", cid], capture_output=True, text=True, check=True).stdout)[0]

    def teardown(self):
        self.compose("down", "-v", "--remove-orphans", check=False)
        (DOCKER / ".env").unlink(missing_ok=True)
        subprocess.run(["sudo", "rm", "-rf", str(self.runtime)], check=False)
