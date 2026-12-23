"""Research environment tooling (v1.9). Standard library only. NOTHING here installs or downloads unless `create` is called AFTER the gate verifies
DEPENDENCY_AMENDMENT_APPROVED and RESEARCH_ENV_AUTHORIZED decision records (re-checked at call time).

  check_lock(path)         structural check of the hash lock: pinned, hashed, no duplicates, dependency closure complete
  authorization(evidence, ctx)  verifies the two approvals through gate.verify_item; returns blockers (no approval -> no environment)
  create_commands(...)     the exact commands (dry run); `create` executes them only when authorized
  compat_report(lock)      what is importable and at which version in the CURRENT interpreter (never installs)
  compare(lib, ...)        reference (stdlib) vs library implementation: AUC/AP differences and rank agreement against caller-supplied tolerances
Status words: NOT_RUN (library absent), PASS, FAIL. The synthetic test environment is never modified."""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evaluate as ev  # noqa: E402
import gate  # noqa: E402

TARGET_PYTHON = (3, 13)
REQUIRES = {"scikit-learn": ("numpy", "scipy", "joblib", "threadpoolctl", "narwhals"), "scipy": ("numpy",), "joblib": ("cloudpickle",),
            "pandas": ("numpy", "python-dateutil", "tzdata"), "python-dateutil": ("tzdata",)}  # runtime requirements read at level V (Dependency_Verification_v1.8)
ENTRY = re.compile(r"^([A-Za-z0-9_.\-]+)==([0-9][0-9A-Za-z.\-]*)\s*\\?$")
HASH = re.compile(r"^\s+--hash=sha256:([0-9a-f]{64})\s*\\?$")


class Refused(ValueError):
    pass


def parse_lock(text):
    out, cur = {}, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = ENTRY.match(line)
        if m:
            name = m.group(1).lower()
            if name in out:
                raise Refused("duplicate_package:" + name)
            cur = out[name] = {"version": m.group(2), "hashes": []}
            continue
        h = HASH.match(line)
        if h and cur is not None:
            cur["hashes"].append(h.group(1))
            continue
        raise Refused("unparseable_line:" + line.strip()[:40])
    return out


def check_lock(text, required=("scikit-learn", "pandas")):
    """Raises Refused on any structural problem; returns the parsed lock."""
    lock = parse_lock(text)
    for name, e in lock.items():
        if not e["hashes"]:
            raise Refused("unhashed:" + name)
    for name in required:
        if name not in lock:
            raise Refused("missing_package:" + name)
    for name in list(lock):
        for dep in REQUIRES.get(name, ()):
            if dep not in lock:
                raise Refused("closure_incomplete:%s_needs_%s" % (name, dep))
    return lock


def authorization(evidence, ctx, lock_path=None):
    """Both approvals must verify now. Returns {"authorized": bool, "blockers": [...]}.
    v1.13 R12-06: when `lock_path` is given, the dependency approval must be bound to THAT file's current SHA-256 (not to some other lock)."""
    blockers = []
    if lock_path is not None:
        ctx = dict(ctx, require_lock_binding=True, artifact_root=os.path.dirname(os.path.abspath(lock_path)), artifacts=dict(ctx.get("artifacts") or {}, DEPENDENCY_AMENDMENT_APPROVED=os.path.basename(lock_path)))
    for item in ("DEPENDENCY_AMENDMENT_APPROVED", "RESEARCH_ENV_AUTHORIZED"):
        why, _rec = gate.verify_item(item, (evidence or {}).get(item), ctx, "S3_RESEARCH_AUTHORIZATION")
        if why is not None:
            blockers.append({"item": item, "why": why})
    return {"authorized": not blockers, "blockers": blockers, "authentication": "NOT_PERFORMED"}


def _verified_copy(data, env_dir):
    d = os.path.dirname(os.path.abspath(env_dir))
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, os.path.basename(os.path.abspath(env_dir)) + ".verified-lock.txt")
    with open(path, "wb") as f:
        f.write(data)
    return path


def create_commands(env_dir, lock_path, python_exe):
    return [[python_exe, "-I", "-m", "venv", str(env_dir)],
            [os.path.join(str(env_dir), "Scripts" if os.name == "nt" else "bin", "python"), "-I", "-m", "pip", "install", "--require-hashes", "--no-deps", "--only-binary=:all:",
             "-r", str(lock_path)]]


def create(env_dir, lock_path, python_exe, evidence, ctx):
    """Creates the SEPARATE research environment. Refuses unless both approvals verify now, the target interpreter is CPython 3.13 and the lock is complete."""
    with open(lock_path, "rb") as f:
        lock_bytes = f.read()
    a = authorization(evidence, ctx, lock_path)  # R12-06: the approval must be bound to the very file that is about to be installed
    if not a["authorized"]:
        raise Refused("environment_not_authorized:" + ",".join(b["item"] + "=" + b["why"] for b in a["blockers"]))
    check_lock(lock_bytes.decode("utf-8"))
    ver = subprocess.run([python_exe, "-I", "-c", "import sys;print('%d.%d' % sys.version_info[:2])"], capture_output=True, text=True, check=True).stdout.strip()
    if tuple(int(x) for x in ver.split(".")) != TARGET_PYTHON:
        raise Refused("interpreter_not_cpython_%d_%d" % TARGET_PYTHON)
    if os.path.exists(env_dir) and os.listdir(env_dir):
        raise Refused("environment_directory_not_empty")
    lock_path = _verified_copy(lock_bytes, env_dir)  # install exactly the bytes that were verified (no re-read of a path that may have changed)
    for c in create_commands(env_dir, lock_path, python_exe):
        subprocess.run(c, check=True)
    return {"environment": str(env_dir), "python": ver}


PROBE = ("import sys, json, importlib.metadata as m;"
         "print(json.dumps({'implementation': sys.implementation.name, 'version': list(sys.version_info[:3]),"
         " 'distributions': {d.metadata['Name'].lower(): d.version for d in m.distributions()}}, sort_keys=True))")


def validate_environment(env_dir, lock_text, runner=None):
    """v1.12 R-07: VALIDATE (never create, install or modify) an existing research environment against the exact lock text: interpreter implementation
    must be CPython 3.13, every locked package present at the pinned version, no package outside the lock (pip itself excepted). Returns evidence with the
    lock SHA-256; paths are not recorded. `runner(cmd) -> stdout` is injectable for tests."""
    import hashlib
    import json
    lock = check_lock(lock_text)
    exe = os.path.join(str(env_dir), "Scripts" if os.name == "nt" else "bin", "python")
    if runner is None:
        if not os.path.exists(exe) and not os.path.exists(exe + ".exe"):
            return {"status": "FAIL", "problems": ["interpreter_missing"], "lock_sha256": hashlib.sha256(lock_text.encode("utf-8")).hexdigest()}

        def runner(cmd):
            return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    info = json.loads(runner([exe, "-I", "-c", PROBE]))
    problems = []
    if info["implementation"] != "cpython":
        problems.append("interpreter_not_cpython")
    if tuple(info["version"][:2]) != TARGET_PYTHON:
        problems.append("interpreter_version_not_%d_%d" % TARGET_PYTHON)
    dist = {k: v for k, v in info["distributions"].items() if k != "pip"}
    for name, e in sorted(lock.items()):
        if name not in dist:
            problems.append("missing:" + name)
        elif dist[name] != e["version"]:
            problems.append("version_mismatch:" + name)
    problems += ["unapproved_package:" + n for n in sorted(set(dist) - set(lock))]
    return {"status": "PASS" if not problems else "FAIL", "problems": problems, "implementation": info["implementation"],
            "python": "%d.%d.%d" % tuple(info["version"][:3]), "lock_sha256": hashlib.sha256(lock_text.encode("utf-8")).hexdigest(),
            "installed": dict(sorted(dist.items())), "limits": "validates installed distribution NAMES and VERSIONS against the lock; per-file hashes were checked by pip at install time and are not re-verified here",
            "created_by_this_call": False}


def compat_report(lock, importer=None):
    """Which locked packages import in THIS interpreter and whether versions equal the pins. Pure observation."""
    import importlib
    importer = importer or importlib.import_module
    names = {"scikit-learn": "sklearn", "python-dateutil": "dateutil"}
    rep = {}
    for name, e in sorted(lock.items()):
        mod = names.get(name, name.replace("-", "_"))
        try:
            m = importer(mod)
            v = getattr(m, "__version__", None)
            rep[name] = {"status": "PASS" if v == e["version"] else "FAIL", "pinned": e["version"], "found": v}
        except ImportError:
            rep[name] = {"status": "NOT_RUN", "pinned": e["version"], "found": None}
    return rep


def _rank_corr(a, b):
    def ranks(x):
        order = sorted(range(len(x)), key=lambda i: x[i])
        r, i = [0.0] * len(x), 0
        while i < len(order):
            j = i
            while j < len(order) and x[order[j]] == x[order[i]]:
                j += 1
            for k in range(i, j):
                r[order[k]] = (i + j - 1) / 2.0
            i = j
        return r
    ra, rb = ranks(a), ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return 1.0 if den == 0 else num / den


def compare(ref_scores, lib_scores, y, max_metric_diff, min_rank_corr):
    """Reference (stdlib) vs library predictions on the SAME rows. Tolerances are REQUIRED arguments (owner/protocol decide; no default invented)."""
    if lib_scores is None:
        return {"status": "NOT_RUN", "reason": "library_not_available"}
    if len(ref_scores) != len(lib_scores) or len(y) != len(ref_scores):
        raise Refused("length_mismatch")
    d_auc = abs(ev.roc_auc(y, ref_scores) - ev.roc_auc(y, lib_scores))
    d_ap = abs(ev.average_precision(y, ref_scores) - ev.average_precision(y, lib_scores))
    rc = _rank_corr(ref_scores, lib_scores)
    ok = d_auc <= max_metric_diff and d_ap <= max_metric_diff and rc >= min_rank_corr
    return {"status": "PASS" if ok else "FAIL", "abs_auc_diff": d_auc, "abs_ap_diff": d_ap, "rank_correlation": rc,
            "tolerances": {"max_metric_diff": max_metric_diff, "min_rank_corr": min_rank_corr}}


def sklearn_logistic_scores(X_train, y_train, X_test, C, class_weight):
    """Library side of the M2 comparison; returns None when scikit-learn is not importable in this interpreter."""
    try:
        from sklearn.linear_model import LogisticRegression
    except ImportError:
        return None
    m = LogisticRegression(C=C, class_weight=class_weight, max_iter=1000).fit(X_train, y_train)
    return [float(p[1]) for p in m.predict_proba(X_test)]
