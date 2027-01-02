"""QISHA bootstrap check: tracked path policy, no product or full security certification."""
import argparse
import subprocess
from pathlib import Path, PurePosixPath
import sys
from urllib.parse import urlsplit

EXPECTED_ORIGIN = "github.com/gaza-modern-software-engineering-hub/qisha-ai"

# Exact normalized Git index paths, SHA-256, byte length and format.
# Replace a pin only after an independent artifact review under ENGINEERING.md.
REVIEWED_SHOWCASE = {
    "assets/branding/qisha-logo.png": (
        "15033dda3605b5f5bc118a718a1a92477ede7e76fcff4060e05c685e841b2c0e", 12366, "png",
    ),
    "assets/readme/qisha-capabilities.png": (
        "3d1455ef85793120c02f7861411ff00646728d03efd46051d63b853c15744af8", 64511, "png",
    ),
    "assets/readme/qisha-engineering-workflow.png": (
        "e1ed5115dceb07f3367e9977f53f6d46d7d974407e9c6c44b25ee041062916ad", 32682, "png",
    ),
    "assets/readme/qisha-hero.png": (
        "c9f713d7e4c37236d743469eb09b83bea3759c85457a9c128aa022f6ed20c766", 60546, "png",
    ),
    "assets/readme/qisha-workflow.png": (
        "e8496f4ca15fb2c20926a3b3579058cf3816895aa0519761966e9ca4030e96c1", 48128, "png",
    ),
    "frontend/public/favicon.png": (
        "894ba848d793db58acbb1a34e8befa5a9e6d3338bdbeb27fd362c9079d5b90c0", 2847, "png",
    ),
    "frontend/src/assets/brand/qisha-logo-dark.png": (
        "5e03e6e9d0db728d4f539bdd42af91169c3180eb8fd5a364dd398feda9da93e0", 7324, "png",
    ),
    "frontend/src/assets/brand/qisha-logo-transparent-light.png": (
        "5d83d634c7374f77a60452866c51bf60d43e2c5f8789d7aa35eedefbd8cb090c", 17401, "png",
    ),
    "frontend/src/assets/brand/qisha-logo.png": (
        "15033dda3605b5f5bc118a718a1a92477ede7e76fcff4060e05c685e841b2c0e", 12366, "png",
    ),
    "frontend/src/assets/brand/qisha-symbol-dark.png": (
        "390dba899e3479b1cef54a897a4dbdf94040a413e0c99c95bb02774d5a73b48b", 2182, "png",
    ),
    "project-overview/QISHA_Concept_and_Problem.pdf": (
        "e65f0b198c335dc9b01645371f27f4efaa93c4106ab11e0892964041d341fb02", 127181, "pdf",
    ),
    "project-overview/QISHA_Project_Presentation.pptx": (
        "53cc5b783f28ab982da1e6758c35ce3b1d3a9d7d960fecc148b418ce7232a4b3", 75706, "pptx",
    ),
}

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
        if p.suffix.casefold() not in {".pdf", ".pptx"} or name not in REVIEWED_SHOWCASE:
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
