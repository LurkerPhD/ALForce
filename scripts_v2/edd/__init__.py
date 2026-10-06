"""scripts_v2.edd — EDD/TDD 流程 v2 共享实现包。

Importing this package sets up sys.path for the project's shared libraries
(scripts_v2/util, skills/convert scripts) so any submodule can import them.
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _d in (_ROOT,
           _ROOT / 'scripts_v2',
           _ROOT / 'scripts_v2' / 'util',
           _ROOT / '.github' / 'skills' / 'convert' / 'scripts'):
    if str(_d) not in sys.path:
        sys.path.insert(0, str(_d))

# Importing the parent package runs its one bootstrap, which puts the PDD
# submodule's ``alcorpora`` package on the path.  Done here so a standalone
# script that imports ``edd`` as a top-level package (the bisect skills do)
# gets the same path setup as one that imports ``scripts_v2.edd`` — the
# bootstrap itself stays defined in exactly one place.
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
import scripts_v2  # noqa: E402,F401
