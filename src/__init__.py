# alforce: Fortran to C++ transpiler with ABI compatibility
# See docs/需求文档.md for full specification
"""ALForce's layer 1 — the transpiler.

The `${TREE}` concept, and the protocol reader that resolves it, live in PDD
(the `ALCorpora` submodule) because they are language-agnostic facts about a
project's build.  Layer 1 imports them, so the submodule directory is put on
`sys.path` here, once, for every consumer that imports `src.*` — the pipeline
steps run as subprocesses and must find it too, not only this package's own
entry points.
"""
import sys
from pathlib import Path

__version__ = "0.1.0"

_ALC = Path(__file__).resolve().parent.parent / 'ALCorpora'
if _ALC.is_dir() and str(_ALC) not in sys.path:
    sys.path.insert(0, str(_ALC))
