"""ALForce's flow engines (EDD/TDD).

The PDD layer lives in the `ALCorpora` submodule — it turns any project into
the two protocols.  Its Python package is `alcorpora`, importable from the
submodule directory, so that directory is put on `sys.path` once, here, rather
than by every entry point.
"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / 'src'
_ALC = _ROOT / 'ALCorpora'
for _p in (_SRC, _ALC):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
