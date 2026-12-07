"""Repo-root pytest bootstrap.

The PDD layer lives in the `ALCorpora` submodule; its package is `alcorpora`.
Putting that directory on `sys.path` is defined in exactly ONE place —
`scripts_v2/__init__.py` — and done here for pytest by importing that package,
so a test session and a production entry point cannot disagree about where the
submodule is.
"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
for _p in (str(_ROOT / "src"), str(_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import scripts_v2  # noqa: E402,F401  (performs the ALCorpora path bootstrap)
