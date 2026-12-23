"""Generates the static positive pipeline fixtures and fixture-hashes.tsv (deterministic; fictional data)."""
import hashlib
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline_helpers as h  # noqa: E402

FIX = h.ROOT / "fixtures" / "synthetic" / "pipeline"


def main():
    if FIX.exists():
        shutil.rmtree(FIX)
    h.make_release(FIX / "positive-enrollment", "enrollment", h.enrollment_positive())
    h.make_release(FIX / "positive-measurement", "measurement", h.measurement_positive(), domains=h.DOMAINS)
    lines = ["path\tsha256"]
    for p in sorted(FIX.rglob("*")):
        if p.is_file():
            lines.append(f"{p.relative_to(FIX).as_posix()}\t{hashlib.sha256(p.read_bytes()).hexdigest()}")
    (FIX / "fixture-hashes.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(len(lines) - 1, "fixture files")


if __name__ == "__main__":
    main()
