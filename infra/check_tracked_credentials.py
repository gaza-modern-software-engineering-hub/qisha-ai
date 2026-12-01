"""Bootstrap credential-pattern check over index blobs only; not a comprehensive scanner."""
from hashlib import sha256
from io import BytesIO
import re
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from check_repository_foundation import REVIEWED_SHOWCASE, git, git_prefix

PATTERNS = {
    "private-key marker": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "GitHub token": re.compile(rb"gh[pousr]_[A-Za-z0-9]{36,}"),
    "fine-grained GitHub token": re.compile(rb"github_pat_[A-Za-z0-9_]{40,}"),
    "AWS key identifier": re.compile(rb"AKIA[0-9A-Z]{16}"),
    "API key pattern": re.compile(rb"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}"),
    "credential-bearing database URI": re.compile(rb"(?:postgres(?:ql)?|mysql|mongodb|redis)://[^:\s/]+:[^@\s/]+@"),
    "literal credential assignment": re.compile(rb"\b(?:password|passwd|secret|api_?key|auth_token)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]", re.I),
}

def matches_showcase_format(data, kind):
    if kind == "png":
        return (data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR")
                and data.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82"))
    if kind == "pdf":
        return (re.match(rb"%PDF-[12]\.[0-9](?:\r\n|\r|\n)", data) is not None
                and data.rstrip().endswith(b"%%EOF"))
    if kind == "pptx":
        if not data.startswith(b"PK\x03\x04"):
            return False
        try:
            with ZipFile(BytesIO(data)) as package:
                return {"[Content_Types].xml", "_rels/.rels",
                        "ppt/presentation.xml"}.issubset(package.namelist())
        except BadZipFile:
            return False
    return False


def main():
    try:
        prefix = git_prefix(Path.cwd())
        entries = git(prefix, "ls-files", "--stage", "-z").split(b"\0")
        scanned = 0
        issues = []
        for entry in entries:
            if not entry:
                continue
            meta, path = entry.split(b"\t", 1)
            mode, oid, stage = meta.decode("ascii").split()
            if stage != "0" or mode not in {"100644", "100755"}:
                issues.append((path, "unresolved/non-regular index entry"))
                continue
            size = int(git(prefix, "cat-file", "-s", oid))
            if size > 5 * 1024 * 1024:
                issues.append((path, "blob exceeds bootstrap review limit"))
                continue
            data = git(prefix, "cat-file", "blob", oid)
            reviewed = REVIEWED_SHOWCASE.get(path.decode("utf-8", errors="surrogateescape"))
            if reviewed is not None:
                digest, length, kind = reviewed
                if size != length or sha256(data).hexdigest() != digest:
                    issues.append((path, "showcase blob differs from reviewed bytes"))
                elif not matches_showcase_format(data, kind):
                    issues.append((path, "showcase blob format mismatch"))
            elif b"\0" in data or data.startswith((b"%PDF-", b"\x89PNG\r\n\x1a\n", b"PK\x03\x04")):
                issues.append((path, "binary content requires explicit review"))
                continue
            # Keep every raw pattern check for reviewed paths, including pinned binaries.
            scanned += 1
            for label, pattern in PATTERNS.items():
                if pattern.search(data):
                    issues.append((path, label))
        for path, label in issues:
            print(repr(path.decode("utf-8", errors="backslashreplace")), ":", label)
        print("Tracked credential patterns:", "FAIL" if issues else "PASS", f"scanned={scanned}")
        print("Limited pattern check; full secret scanning, governance, and application verification are NOT RUN.")
        return 1 if issues else 0
    except Exception as e:
        print("BLOCKED: index credential check failed:", type(e).__name__)
        return 2

if __name__ == "__main__":
    sys.exit(main())
