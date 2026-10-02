"""A tool that only works when something else set the path is broken.

``generic_builder`` is not only the edd flow's builder — it is also the
standalone build CLI, and ``rebuild_from_archive.py`` (the tool reached for
when a build is already wrong) invokes it as a subprocess.  Run that way its
``sys.path[0]`` is ``scripts_v2/edd``, not the repo root, so
``from scripts_v2.flat_cmake import ...`` raised ModuleNotFoundError before a
single argument was parsed: the builder could not run outside the front end,
and the failure named an import rather than the missing path.

The module now puts the repo root on the path itself, so its CLI works the
same however it is launched.  The test pins exactly that — that the process
starts and parses arguments at all — because every failure of it looked like
a build problem in the tool used to diagnose build problems.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GENERIC_BUILDER = PROJECT_ROOT / 'scripts_v2' / 'edd' / 'generic_builder.py'


def test_the_build_cli_runs_without_the_front_end_on_the_path():
    """`--help` needs no corpus, no build and no path set-up by a caller: if
    the module's imports resolve, argparse prints usage and exits 0."""
    env = {'PATH': '/usr/bin:/bin',
           # Deliberately NO PYTHONPATH: the module must bootstrap itself,
           # exactly as `rebuild_from_archive.py`'s subprocess gets it.
           }
    p = subprocess.run([sys.executable, str(GENERIC_BUILDER), '--help'],
                       capture_output=True, text=True, cwd=str(PROJECT_ROOT),
                       env=env)
    assert p.returncode == 0, (
        f'generic_builder.py could not start (rc={p.returncode}):\n'
        f'{p.stdout}\n{p.stderr}')
    assert 'usage' in (p.stdout + p.stderr).lower()
