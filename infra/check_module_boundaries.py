"""F05-01: Static Python module dependency boundary checker."""

import argparse
import ast
from pathlib import Path

ALLOWED_IMPORTS = {
    "m00": set(),
    "m01": {"m00", "m12"},
    "m02": {"m01", "m12"},
    "m03": {"m00", "m02", "m12"},
    "m04": {"m02", "m03", "m12"},
    "m05": {"m02", "m03", "m04", "m06", "m12", "m14"},
    "m06": {"m00", "m03", "m04", "m12"},
    "m07": {"m02", "m03", "m12"},
    "m08": {"m02", "m04", "m06", "m07", "m12"},
    "m09": {"m02", "m06", "m08", "m12"},
    "m10": {"m02", "m05", "m06", "m09", "m12"},
    "m11": {"m02", "m06", "m07", "m09", "m12", "m15"},
    "m12": {"m00"},
    "m13": {"m02", "m04", "m06", "m07", "m12", "m15"},
    "m14": {"m02", "m12"},
    "m15": {"m00"},
}


def referenced_modules(node, package):
    """Return known and unknown QISHA module references."""
    if isinstance(node, ast.Import):
        qualified = [alias.name for alias in node.names]

    elif isinstance(node, ast.ImportFrom):
        if node.level:
            if node.level > len(package):
                return set(), set()

            base = ".".join(
                package[:len(package) - node.level + 1]
            )
            if node.module:
                base += "." + node.module
        else:
            base = node.module or ""

        qualified = [base] if base else []

        if base == "qisha.modules":
            qualified.extend(
                base + "." + alias.name
                for alias in node.names
            )
    else:
        return set(), set()

    known = set()
    unknown = set()

    for name in qualified:
        parts = name.split(".")

        if len(parts) >= 3 and parts[:2] == ["qisha", "modules"]:
            target = parts[2]

            if target in ALLOWED_IMPORTS:
                known.add(target)
            else:
                unknown.add(target)

    return known, unknown


def scan(modules_root):
    graph = {module: set() for module in ALLOWED_IMPORTS}
    errors = []

    for module in ALLOWED_IMPORTS:
        directory = modules_root / module

        if not directory.is_dir():
            continue

        for file in directory.rglob("*.py"):
            relative = file.relative_to(modules_root)
            package = ("qisha", "modules") + relative.parts[:-1]

            try:
                tree = ast.parse(
                    file.read_text(encoding="utf-8-sig"),
                    filename=str(file),
                )
            except (SyntaxError, UnicodeError) as exc:
                errors.append("PARSE_ERROR: {}: {}".format(relative, exc))
                continue

            for node in ast.walk(tree):
                known, unknown = referenced_modules(node, package)

                for target in sorted(unknown):
                    errors.append(
                        "UNKNOWN_MODULE: {}:{} -> {}".format(
                            relative, node.lineno, target
                        )
                    )

                for target in sorted(known):
                    if target == module:
                        continue

                    graph[module].add(target)

                    if target not in ALLOWED_IMPORTS[module]:
                        errors.append(
                            "FORBIDDEN_IMPORT: {}:{} {} -> {}".format(
                                relative, node.lineno, module, target
                            )
                        )

    return graph, errors


def find_cycle(graph):
    visited = set()
    active = []

    def visit(source):
        if source in active:
            index = active.index(source)
            return active[index:] + [source]

        if source in visited:
            return None

        visited.add(source)
        active.append(source)

        for target in sorted(graph[source]):
            result = visit(target)
            if result:
                return result

        active.pop()
        return None

    for source in sorted(graph):
        result = visit(source)
        if result:
            return result

    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--modules-root",
        type=Path,
        default=(
            Path(__file__).resolve().parents[1]
            / "backend" / "qisha" / "modules"
        ),
    )
    args = parser.parse_args()

    if not args.modules_root.is_dir():
        parser.error("Modules directory does not exist.")

    graph, errors = scan(args.modules_root)
    cycle = find_cycle(graph)

    if cycle:
        errors.append("CYCLE: " + " -> ".join(cycle))

    for error in errors:
        print(error)

    if errors:
        print("F05-01 DEPENDENCY CHECK: FAIL")
        return 1

    print("F05-01 DEPENDENCY CHECK: PASS (static Python imports only)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())