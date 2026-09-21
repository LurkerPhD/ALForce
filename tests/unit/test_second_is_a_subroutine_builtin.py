"""gfortran's SECOND builtin is the SUBROUTINE form, and deepf2c must match it.

`SECOND` is gfortran's/g77's CPU-seconds extension, and gfortran accepts it
ONLY as a subroutine:

    CALL SECOND(t)     -> the builtin (`_gfortran_second_sub`)
    S = SECOND()       -> an ordinary EXTERNAL function

NASTRAN-95 uses the first form — `mds/nastran.f90` has
`CALL SECOND (SYSTM(18))` — and the reference build serves it from the
compiler builtin (measured: `nm bin/nastran` holds `U _gfortran_second_sub`,
and no `second_`).  deepf2c emitted a call to `second_`, which nothing
defines, and the link failed:

    nastran.cpp:(.text+0x4d34): undefined reference to `second_'

LAPACK uses the OTHER form (`TESTING/LIN/cchkaa.F` has `S1 = SECOND()`),
served by the build's own `INSTALL/second_INT_ETIME`.  So the name belongs in
the CALL-form builtin table and NOT in the expression table — putting it in
both would hijack LAPACK's external function.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNTIME = REPO / 'src'


def _convert(tmp_path: Path, source: str) -> str:
    src = tmp_path / 'src' / 'SRC'
    src.mkdir(parents=True, exist_ok=True)
    (src / 'p.f').write_text(source)
    out = tmp_path / 'out'
    r = subprocess.run(
        ['python3', str(REPO / 'scripts_v2' / 'run_pipeline.py'), str(src),
         '-o', str(out)],
        capture_output=True, text=True, timeout=900)
    cpps = list(out.rglob('p.cpp'))
    assert cpps, ('no p.cpp emitted:\n' + (r.stdout or '')[-1500:])
    return cpps[0].read_text(), out, cpps[0]


def test_call_second_lowers_to_the_runtime_subroutine(tmp_path):
    text, out, cpp = _convert(tmp_path, """      PROGRAM P
      REAL T
      CALL SECOND(T)
      END
""")
    assert 'f2c::second' in text, (
        'CALL SECOND did not lower to the runtime builtin:\n' + text[-800:])
    assert 'second_(' not in text, (
        'CALL SECOND still emits a call to an undefined `second_`:\n'
        + text[-800:])

    cxx = shutil.which('c++') or shutil.which('g++')
    if cxx is None:
        pytest.skip('a C++ compiler is required')
    r = subprocess.run(
        [cxx, '-std=c++17', '-fsyntax-only', '-w',
         f'-I{out}', f'-I{RUNTIME}', str(cpp)],
        capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, (
        'the generated call did not compile:\n' + r.stderr[-1200:])
