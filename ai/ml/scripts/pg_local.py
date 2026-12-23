"""Portable local PostgreSQL for development and tests (no admin rights, no system service). Standard library only.
    python -I -B scripts/pg_local.py start|stop|status [--data DIR] [--port N]
Windows note: PostgreSQL 17 initdb fails when its own folder path contains non-ASCII characters (the path is embedded in SQL in the ANSI code page): keep the binaries in an ASCII-only folder and point QISHA_PG_BIN at it.
Binaries: QISHA_PG_BIN, else env/postgresql/pgsql/bin, else PATH. The superuser password is random and kept in <data>.password (never packaged)."""
import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = ".exe" if os.name == "nt" else ""


def bin_dir():
    for c in (os.environ.get("QISHA_PG_BIN"), str(ROOT / "env" / "postgresql" / "pgsql" / "bin")):
        if c and os.path.isfile(os.path.join(c, "pg_ctl" + EXE)):
            return c
    found = shutil.which("pg_ctl")
    return os.path.dirname(found) if found else None


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run(name, *args):
    b = bin_dir()
    if not b:
        raise SystemExit("PostgreSQL binaries not found (set QISHA_PG_BIN)")
    # output goes to DEVNULL/own log: a captured pipe would be inherited by the server process and never close on Windows
    return subprocess.run([os.path.join(b, name + EXE), *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL).returncode


class Cluster:
    def __init__(self, data, port=None):
        self.data = os.path.abspath(data)
        self.pwfile = self.data + ".password"
        self.port = port or free_port()

    def init(self):
        if os.path.isfile(os.path.join(self.data, "PG_VERSION")):
            return
        os.makedirs(os.path.dirname(self.data), exist_ok=True)
        template = os.environ.get("QISHA_PG_TEMPLATE")  # an already initialised data directory (initdb can take minutes on some machines): copied instead of re-running initdb
        if template and os.path.isfile(os.path.join(template, "PG_VERSION")) and os.path.isfile(template + ".password"):
            shutil.copytree(template, self.data)
            shutil.copyfile(template + ".password", self.pwfile)
            return
        with open(self.pwfile, "w", encoding="ascii") as f:
            f.write(secrets.token_urlsafe(24) + "\n")
        if _run("initdb", "-D", self.data, "-U", "postgres", "--pwfile", self.pwfile, "-A", "scram-sha-256", "-E", "UTF8", "--locale=C"):
            raise SystemExit("initdb failed for " + self.data)

    def password(self):
        return Path(self.pwfile).read_text(encoding="ascii").strip()

    def start(self):
        self.init()
        opts = "-p %d -c listen_addresses=127.0.0.1 -c max_connections=80" % self.port
        if os.name != "nt":
            opts += " -k " + self.data
        if _run("pg_ctl", "-D", self.data, "-l", self.data + ".log", "-o", opts, "-w", "-t", "60", "start"):
            raise SystemExit("PostgreSQL did not start; see " + self.data + ".log")
        return self

    def stop(self):
        _run("pg_ctl", "-D", self.data, "-m", "fast", "-w", "stop")

    def url(self, database="postgres", user="postgres", password=None):
        credentials = ":".join((user, password or self.password()))
        return "postgresql://%s@127.0.0.1:%d/%s" % (credentials, self.port, database)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("start", "stop", "status"))
    ap.add_argument("--data", default=str(ROOT / "env" / "pg-data-dev"))
    ap.add_argument("--port", type=int, default=55432)
    a = ap.parse_args(argv)
    c = Cluster(a.data, a.port)
    if a.action == "start":
        c.start()
        print("started on 127.0.0.1:%d; superuser password in %s" % (c.port, c.pwfile))
    elif a.action == "stop":
        c.stop()
        print("stopped")
    else:
        return _run("pg_ctl", "-D", c.data, "status")
    return 0


if __name__ == "__main__":
    sys.exit(main())
