"""Array intrinsics must accept a POINTER array, not only f2c::arr.

Round-26 audit, O2 (🔴).  A POINTER array lowers to ``f2c::ptr_array<T>``
(``src/runtime/f2c_ptr_array.h``), which is a runtime array class like
``f2c::arr`` — and ``common.h`` already lists it among the "views exposing
``data()``" that ``f2c_has_data_ptr`` recognizes.  The array intrinsics in
``array_intrinsics_v2.h`` only ever grew overloads for ``arr<T, N>``, so::

    integer, pointer :: a(:)
    integer, target  :: t(3) = [10, 20, 30]
    a => t
    s = sum(a)

emits the correct-looking ``f2c::sum(a)`` and then fails to compile::

    error: no matching function for call to 'sum(f2c::ptr_array<int>&)'
    candidate: template<class T, int N> T f2c::sum(const arr<T, N>&)

So the converter is right and the runtime is incomplete — the same
"authority grew a case, a consumer did not follow" shape as round-25 F2.

Zero corpus coverage (neither MYSTRAN nor NASTRAN-95 declares a single
POINTER), so the test builds the program and diffs stdout against gfortran.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
      PROGRAM GAPPTRINTR
      INTEGER, POINTER :: A(:)
      INTEGER, TARGET :: T(3)
      INTEGER S, M, N
      T(1) = 10
      T(2) = 20
      T(3) = 30
      A => T
      S = SUM(A)
      M = MAXVAL(A)
      N = SIZE(A)
      PRINT '(A,I0,1X,A,I0,1X,A,I0)', 'sum=', S, 'max=', M, 'size=', N
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _reference(src_text: str, tmp: Path, tag: str) -> str:
    f = tmp / f"{tag}.f90"
    f.write_text(src_text)
    exe = tmp / f"ref_{tag}"
    r = _run(["gfortran", "-o", str(exe), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1500]}"
    return _run([str(exe)], cwd=str(tmp)).stdout


def _generated(src_text: str, tmp: Path, tag: str) -> str:
    f = tmp / f"{tag}.f90"
    f.write_text(src_text)
    out = tmp / f"out_{tag}"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, f"no .cpp emitted for {tag}"
    exe = tmp / f"gen_{tag}"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1500]}"
    return _run([str(exe)], cwd=str(tmp)).stdout


def test_array_intrinsics_accept_a_pointer_array(tmp_path):
    """SUM/MAXVAL/SIZE on a POINTER array must compile and match gfortran."""
    ref = _reference(PROG, tmp_path, "ptrintr")
    assert ref, "gfortran unavailable or rejects the fixture"
    got = _generated(PROG, tmp_path, "ptrintr")
    assert got == ref, (
        "array intrinsics rejected a pointer array\n"
        f"  gfortran  : {ref!r}\n  generated : {got!r}")
