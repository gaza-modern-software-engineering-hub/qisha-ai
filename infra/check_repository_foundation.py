"""QISHA bootstrap check: tracked path policy, no product or full security certification."""
import argparse
import subprocess
from pathlib import Path, PurePosixPath
import sys
from urllib.parse import urlsplit

EXPECTED_ORIGIN = "github.com/gaza-modern-software-engineering-hub/qisha-ai"

def git(prefix, *args):
    return subprocess.run([*prefix, *args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=True).stdout

def git_prefix(root):
    root = root.resolve()
    if (root / ".git").exists():
        return ["git", "-C", str(root)]
    if (root / ".qisha-git" / "HEAD").is_file():
        return ["git", "--git-dir=" + str(root / ".qisha-git"),
                "--work-tree=" + str(root)]
    raise ValueError("No existing .git or .qisha-git/HEAD. Do not initialize automatically.")

def prohibited(name):
    p = PurePosixPath(name)
    parts = [s.casefold() for s in p.parts]
    if not parts:
        return "invalid path"
    basename = parts[-1]
    if parts[0] == "docs" or basename in {"agents.md", "claude.md"}:
        return "local-only documentation"
    if set(parts) & {".qisha-git", ".qisha-local", ".governance", ".agents", ".claude", ".codex",
                     ".venv", "node_modules", "__pycache__", ".pytest_cache",
                     "private-data", "raw-data", "raw_data", "datasets", "data",
                     "models", "model-artifacts", "artifacts", "checkpoints",
                     "notebook-outputs", "secrets", "credentials"}:
        return "local-only tool, data, credentials or generated artifacts"
    if basename == ".mcp.json" or (basename.startswith(".env") and
                                   basename not in {".env.example", ".env.template"}):
        return "private configuration"
    if p.suffix.casefold() in {".zip", ".7z", ".rar", ".tar", ".gz", ".pdf", ".docx",
                              ".pptx", ".xlsx", ".pkl", ".pickle", ".joblib", ".pt",
                              ".pth", ".onnx", ".safetensors", ".pem", ".key",
                              ".p12", ".pfx", ".kdbx", ".sqlite", ".sqlite3", ".db",
                              ".ipynb"}:
        return "archive, private document, model, key, data store or notebook"
    if basename in {"id_rsa", "id_ed25519", "credentials.json", "secrets.json"}:
        return "credentials"
    return None

def names(raw):
    return [s.decode("utf-8", errors="surrogateescape") for s in raw.split(b"\0") if s]

def safe_origin(raw):
    raw = raw.strip()
    if not raw:
        return "MISSING"
    if raw.startswith("git@github.com:"):
        canonical = "github.com/" + raw.split(":", 1)[1]
    else:
        try:
            u = urlsplit(raw)
            if u.hostname != "github.com":
                return "OTHER_HOST_OR_LOCAL"
            canonical = u.hostname + u.path
        except ValueError:
            return "UNRECOGNIZED"
    canonical = canonical.removesuffix(".git").rstrip("/").lower()
    return "MATCH" if canonical == EXPECTED_ORIGIN else "DIFFERENT_REPOSITORY"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path.cwd())
    ap.add_argument("--local-preflight", action="store_true")
    a = ap.parse_args()
    try:
        prefix = git_prefix(a.root)
        # Index (including staged changes). NUL-separated paths avoid line and space ambiguity.
        tracked = names(git(prefix, "ls-files", "-z"))
        bad = sorted((n, prohibited(n)) for n in tracked if prohibited(n))
        print("Tracked path policy:", "FAIL" if bad else "PASS", "tracked_count=" + str(len(tracked)))
        for path, reason in bad:
            print(repr(path), ":", reason)
        if a.local_preflight:
            head = git(prefix, "rev-parse", "--verify", "HEAD").decode().strip()
            branch = git(prefix, "rev-parse", "--abbrev-ref", "HEAD").decode().strip()
            print("HEAD:", head)
            print("Branch:", branch)
            status = git(prefix, "status", "--porcelain=v1", "-z")
            print("Working tree:", "CHANGES_PRESENT" if status else "CLEAN")
            try:
                raw = git(prefix, "remote", "get-url", "origin").decode()
            except subprocess.CalledProcessError:
                raw = ""
            print("Origin identity:", safe_origin(raw))  # never print credential-bearing URLs
            # All refs currently present locally; not an exhaustive server history audit.
            hist = set(names(git(prefix, "log", "--all", "--format=", "--name-only", "-z")))
            historical = sorted(n for n in hist if prohibited(n))
            print("Local reachable history path policy:", "REVIEW" if historical else "PASS",
                  "prohibited_unique_paths=" + str(len(historical)))
            for n in historical:
                print(repr(n), ": historical path; do not rewrite or push pending review")
            if historical or safe_origin(raw) != "MATCH" or status:
                print("Local preflight: REVIEW_REQUIRED. No commit or push was performed.")
                return 2
        print("Scope: tracked path policy only; secrets/content scanning, full governance, application AC and runtime NOT RUN.")
        return 1 if bad else 0
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print("BLOCKED: existing repository or Git query unavailable.", type(exc).__name__)
        return 2

if __name__ == "__main__":
    sys.exit(main())
