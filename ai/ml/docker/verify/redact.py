"""Removes credential-shaped text from every file of a folder before it is uploaded as evidence."""
import re
import sys
from pathlib import Path


def redact(text, values=()):
    for value in sorted({x for x in values if x}, key=len, reverse=True):
        text = text.replace(value, "<redacted>")
    text = re.sub(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "<redacted-token>", text)
    text = re.sub(r"(postgresql://[^:/\s]+:)[^@\s]+@", r"\1<redacted>@", text)
    return re.sub(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", "<redacted-key>", text, flags=re.S)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    for f in (p for p in root.rglob("*") if p.is_file()) if root.is_dir() else ():
        f.write_text(redact(f.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
