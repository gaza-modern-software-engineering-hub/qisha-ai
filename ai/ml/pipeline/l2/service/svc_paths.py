"""Makes the existing flat-import ML modules importable by the service (same convention as the v1.21 code)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
L2 = os.path.dirname(HERE)
for _d in ("qale21", "canonical", "xai", "skill", "training", "service"):
    _p = os.path.join(L2, _d)
    if _p not in sys.path:
        sys.path.append(_p)
