"""Cross-platform comparison of regenerated evidence with committed evidence (QA-20-04). Standard library only.

Rule: EXACT for everything that is not a measured real number - keys, strings (including every sha256 digest and identifier), integers (counts), booleans, None,
list lengths and order, and the TYPE of every value (an int is never accepted for a float). Only floating-point VALUES are compared with an explicit tolerance:

    |a - b| <= max(REL_TOL * max(|a|, |b|), ABS_TOL)        REL_TOL = 2e-8, ABS_TOL = 1e-12

Why these numbers: the prototype stores and hashes floats rounded to 9 significant digits (qale.FLOAT_DIGITS). Two platforms whose libm results differ in the last
bits can then differ by at most one unit in the 9th significant digit after rounding, i.e. a relative difference below 1e-8 (mantissa near 1.0); REL_TOL = 2e-8 is
twice that. ABS_TOL = 1e-12 covers values that are zero up to rounding (differences, intervals around 0). This is NOT a general-purpose loosening: it is used only
for float leaves, never for hashes, counts, ids, categorical states or key sets. A hash that is derived from float content and changes because a value crossed a
9-digit rounding boundary is still reported as a mismatch (the comparison does not forgive digests)."""
import math

REL_TOL = 2e-8
ABS_TOL = 1e-12


def differences(actual, expected, path="$", limit=20):
    out = []

    def walk(a, e, p):
        if len(out) >= limit:
            return
        if type(a) is not type(e):
            out.append("%s: type %s != %s" % (p, type(a).__name__, type(e).__name__))
        elif isinstance(a, dict):
            if set(a) != set(e):
                out.append("%s: keys differ (%s)" % (p, sorted(set(a) ^ set(e))[:5]))
                return
            for k in sorted(a):
                walk(a[k], e[k], p + "." + str(k))
        elif isinstance(a, (list, tuple)):
            if len(a) != len(e):
                out.append("%s: length %d != %d" % (p, len(a), len(e)))
                return
            for i, (x, y) in enumerate(zip(a, e)):
                walk(x, y, "%s[%d]" % (p, i))
        elif isinstance(a, float):
            if math.isnan(a) or math.isnan(e):
                if not (math.isnan(a) and math.isnan(e)):
                    out.append("%s: nan mismatch" % p)
            elif math.isinf(a) or math.isinf(e):
                if a != e:
                    out.append("%s: %r != %r" % (p, a, e))
            elif abs(a - e) > max(REL_TOL * max(abs(a), abs(e)), ABS_TOL):
                out.append("%s: %r != %r (outside tolerance)" % (p, a, e))
        elif a != e:
            out.append("%s: %r != %r" % (p, a, e))
    walk(actual, expected, path)
    return out


def assert_evidence_equal(testcase, actual, expected):
    diffs = differences(actual, expected)
    if diffs:
        testcase.fail("evidence differs from the committed evidence:\n" + "\n".join(diffs))
