"""F05-01: Static Python source boundaries for the QISHA modular monolith."""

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


PUBLIC_CHILDREN = {"contracts", "ports"}
MODULE_PREFIX = ("qisha", "modules")
COMPOSITION_ROOT = "qisha/composition.py"
BLOCKED_IMPORT_ROOTS = {
    "ai", "anthropic", "flair", "gensim", "keras", "langchain", "nltk",
    "onnx", "onnxruntime", "openai", "sentence_transformers", "sklearn",
    "spacy", "tensorflow", "torch", "transformers", "xgboost",
}
DYNAMIC_IMPORT_ROOTS = {"builtins", "importlib", "runpy", "zipimport"}
DYNAMIC_NAMES = {"__import__", "__builtins__", "eval", "exec"}
DYNAMIC_ATTRIBUTES = {"__import__", "import_module", "exec_module", "load_module"}


def import_names(node, package):
    """Yield a qualified target and the local name bound by each import."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            parts = tuple(alias.name.split("."))
            yield parts, alias.asname or parts[0]
    elif isinstance(node, ast.ImportFrom):
        base = tuple(node.module.split(".")) if node.module else ()
        if node.level:
            if node.level > len(package):
                yield ("<invalid-relative>",), ""
                return
            base = package[:len(package) - node.level + 1] + base
        for alias in node.names:
            yield base + (alias.name,), alias.asname or alias.name


def exported_source(path):
    """Public declarations may not re-export any local project code."""
    if len(path.parts) < 4 or path.parts[:2] != MODULE_PREFIX:
        return False
    child = path.parts[3]
    return (
        (len(path.parts) == 4 and child == "__init__.py")
        or child in PUBLIC_CHILDREN
        or (len(path.parts) == 4 and path.stem in PUBLIC_CHILDREN)
    )


def local_delegate(owner, binding, parents):
    """An interface delegate may call a private symbol through a local binding."""
    for node in ast.walk(owner):
        if isinstance(node, (ast.Global, ast.Nonlocal)) and binding in node.names:
            return False
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id in {"globals", "locals", "vars"}:
                return False
            if node.id == binding:
                call = parents.get(node)
                if not isinstance(call, ast.Call) or call.func is not node:
                    return False
    return True


def check_source(tree, path, project_names, graph):
    errors = []
    module = None
    if path.parts[:2] == MODULE_PREFIX and len(path.parts) >= 4:
        candidate = path.parts[2]
        if candidate in ALLOWED_IMPORTS:
            module = candidate
    package = path.parts[:-1]
    composition = path.as_posix() == COMPOSITION_ROOT
    public = exported_source(path)
    namespace_bindings = set()
    permitted_qisha_access = set()
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}

    def report(code, node, detail):
        errors.append(f"{code}: {path}:{node.lineno} {detail}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in DYNAMIC_NAMES:
            report("DYNAMIC_IMPORT", node, node.id)
        if isinstance(node, ast.Attribute) and node.attr in DYNAMIC_ATTRIBUTES:
            report("DYNAMIC_IMPORT", node, node.attr)
        for qualified, binding in import_names(node, package):
            top = qualified[0]
            display = ".".join(qualified)
            if top in BLOCKED_IMPORT_ROOTS or qualified[:2] in {("backend", "ai"), ("qisha", "ai")}:
                report("ML_NLP_IMPORT", node, display)
                continue
            if top in DYNAMIC_IMPORT_ROOTS:
                report("DYNAMIC_IMPORT", node, display)
                continue
            if top not in project_names:
                continue
            if qualified[:2] != MODULE_PREFIX or len(qualified) < 3:
                report("IMPORT_BOUNDARY", node, display)
                continue
            target = qualified[2]
            if target not in ALLOWED_IMPORTS:
                report("UNKNOWN_MODULE", node, display)
                continue
            if module and target != module:
                graph[module].add(target)
                if target not in ALLOWED_IMPORTS[module]:
                    report("FORBIDDEN_IMPORT", node, f"{module} -> {target}")
            # Entry-point wrappers can delegate without adding a package binding.
            owner = parents.get(node)
            internal_delegate = (
                len(path.parts) == 4 and path.name in {"__init__.py", "ports.py"}
                and isinstance(node, ast.ImportFrom) and node.level == 1
                and node.module and len(qualified) == 5 and target == module
                and isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef))
                and isinstance(parents.get(owner), ast.Module)
                and local_delegate(owner, binding, parents)
            )
            if (
                (public and not internal_delegate)
                or (not module and not composition)
                or "*" in qualified
            ):
                report("IMPORT_BOUNDARY", node, display)
                continue

            # Cross-module imports can name the package, or an explicitly
            # published interface. Its internals and submodules stay private.
            from_interface = (
                isinstance(node, ast.ImportFrom)
                and len(qualified) == 5
                and not qualified[-1].startswith("_")
            )
            if (target != module and len(qualified) > 3
                    and (qualified[3] not in PUBLIC_CHILDREN
                         or (len(qualified) != 4 and not from_interface))):
                report("IMPORT_BOUNDARY", node, display)
                continue
            if isinstance(node, ast.Import) and binding == "qisha":
                namespace_bindings.add(binding)
                if len(qualified) > 3 or target == module:
                    permitted_qisha_access.add(qualified)
            elif len(qualified) == 3:
                namespace_bindings.add(binding)

    # A package binding is not a public interface. Dotted absolute imports
    # may use their explicitly imported path, never a sibling via that binding.
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name) or not isinstance(node.ctx, ast.Load):
            continue
        if node.id not in namespace_bindings:
            continue
        access = (node.id,)
        cursor = node
        while isinstance(parents.get(cursor), ast.Attribute) and parents[cursor].value is cursor:
            cursor = parents[cursor]
            access += (cursor.attr,)
        if node.id != "qisha" or not any(
            access[:len(allowed)] == allowed for allowed in permitted_qisha_access
        ):
            report("IMPORT_BOUNDARY", node, ".".join(access))

    return errors


def scan(modules_root, backend_root=None, project_root=None):
    """Scan all backend Python files in project mode; sparse fixtures are explicit."""
    graph = {module: set() for module in ALLOWED_IMPORTS}
    errors = []
    project_names = {"qisha", "backend", "modules", "infra", "tests", "frontend",
                     "<invalid-relative>", *ALLOWED_IMPORTS}
    if backend_root is not None:
        for root in (project_root, backend_root, backend_root / "qisha"):
            if root.is_dir():
                project_names.update(
                    path.stem if path.is_file() else path.name
                    for path in root.iterdir()
                    if path.is_dir() or path.suffix == ".py"
                )
        actual = (
            {path.name for path in modules_root.iterdir()
             if path.is_dir() and path.name != "__pycache__"}
            if modules_root.is_dir() else set()
        )
        expected = set(ALLOWED_IMPORTS)
        for module in sorted(expected - actual):
            errors.append(f"MODULE_STRUCTURE: missing module {module}")
        for module in sorted(actual - expected):
            errors.append(f"MODULE_STRUCTURE: unknown module {module}")
        for path in sorted(modules_root.glob("*.py")):
            if path.name != "__init__.py":
                errors.append(f"MODULE_STRUCTURE: unexpected module file: {path.name}")
        for package in (modules_root.parent, modules_root,
                        *(modules_root / module for module in sorted(actual & expected))):
            if not (package / "__init__.py").is_file():
                errors.append(f"MODULE_STRUCTURE: missing package initializer: {package}")
        for path in sorted(backend_root.rglob("*.py")):
            relative = path.relative_to(backend_root)
            errors.extend(scan_file(path, relative, project_names, graph))
    else:
        for module in sorted(ALLOWED_IMPORTS):
            for path in sorted((modules_root / module).rglob("*.py")):
                relative = Path(*MODULE_PREFIX) / path.relative_to(modules_root)
                errors.extend(scan_file(path, relative, project_names, graph))
    return graph, errors


def scan_file(path, relative, project_names, graph):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    except (OSError, SyntaxError, UnicodeError) as exc:
        return [f"PARSE_ERROR: {relative}: {exc}"]
    return check_source(tree, relative, project_names, graph)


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
    parser = argparse.ArgumentParser(description=__doc__)
    roots = parser.add_mutually_exclusive_group()
    roots.add_argument("--project-root", type=Path, help="Validate a complete project tree.")
    roots.add_argument("--modules-root", type=Path, help="Scan sparse test fixtures only.")
    args = parser.parse_args()

    if args.modules_root is not None:
        if not args.modules_root.is_dir():
            parser.error("Fixture modules directory does not exist.")
        graph, errors = scan(args.modules_root)
        scope = "sparse fixtures"
    else:
        project_root = args.project_root or Path(__file__).resolve().parents[1]
        backend_root = project_root / "backend"
        graph, errors = scan(backend_root / "qisha" / "modules", backend_root, project_root)
        scope = "project source tree"

    cycle = find_cycle(graph)
    if cycle:
        errors.append("CYCLE: " + " -> ".join(cycle))
    for error in errors:
        print(error)
    if errors:
        print(f"F05-01 DEPENDENCY CHECK: FAIL ({scope})")
        return 1
    print(f"F05-01 DEPENDENCY CHECK: PASS ({scope}; static policy only)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
