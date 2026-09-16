"""A module PARAMETER built from a MODEL inquiry must inline at use sites.

Source: `benchmarks/lapack/SRC/la_constants.f90`, the module every LAPACK
routine takes its scaling constants from, and its consumer `SRC/slartg.f90`:

    module LA_CONSTANTS
      real(sp), parameter :: ssafmin = real(radix(0._sp),sp)**max( &
         minexponent(0._sp)-1, 1-maxexponent(0._sp))

    subroutine SLARTG( f, g, c, s, r )
      use LA_CONSTANTS, only: wp=>sp, safmin=>ssafmin, safmax=>ssafmax
      rtmin = sqrt( safmin )

The converted `slartg.cpp` referenced the module's ORIGINAL name, undeclared:

    slartg.cpp:28: error: 'ssafmin' was not declared in this scope
      rtmin = std::sqrt(ssafmin);

A module PARAMETER is a named constant with no link symbol, so the consumer
must receive its VALUE — inlined at the use site, under the LOCAL name the
`only:` rename gave it.  `la_constants.cpp` declares it `constexpr`, i.e.
internal linkage, so a reference from another translation unit can never
resolve; the inline is the only correct rendering.

The initializer's shape is what decides it.  `_hir_param_init_to_cpp` folds
the module's initializer from the export index, and that index's expression
tree arrives with NO resolved types (`cpp_type=None` throughout) because it
is derived from a parse rather than from the typed HIR.  The MODEL inquiries
answer for their ARGUMENT's type, so with no type there is no answer, the
fold returns None, and the constant is dropped.  A sibling with a
literal initializer (`sone = 1.0_sp`) folds fine — the same split visible in
LAPACK, where `one`/`zero`/`half` inline and `safmin`/`safmax` do not.

The values are compared against gfortran, not merely compiled: a wrong
scaling constant silently rescales every routine that uses the module.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# Faithful to la_constants/slartg: a single-precision MODEL-derived constant
# AND a literal one, imported with the rename clause LAPACK uses, so the case
# distinguishes "the model inquiry" from "the module PARAMETER path" (which
# already works) and from "the rename clause" (which also already works).
MODULE = """\
module LA_CONSTANTS
  implicit none
  integer, parameter :: sp = kind(1.e0)
  real(sp), parameter :: sone = 1.0_sp
  real(sp), parameter :: ssafmin = real(radix(0._sp),sp)**max( &
     minexponent(0._sp)-1, &
     1-maxexponent(0._sp) &
  )
  real(sp), parameter :: ssafmax = sone / ssafmin
end module LA_CONSTANTS
"""

USER = """\
program p
  use LA_CONSTANTS, only: one=>sone, safmin=>ssafmin, safmax=>ssafmax
  implicit none
  print '(A,ES24.17)', 'one    ', one
  print '(A,ES24.17)', 'safmin ', safmin
  print '(A,ES24.17)', 'safmax ', safmax
end program p
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.xfail(
    strict=True,
    reason="unfixed: a USE-imported module PARAMETER whose initializer is a "
           "MODEL inquiry does not inline.  `_hir_param_init_to_cpp` folds it "
           "from the export index, and that index's expression tree carries "
           "NO resolved types (`cpp_type=None` throughout) because it is "
           "derived from a fresh parse rather than from the typed HIR — so "
           "the inquiry cannot answer for an argument width and the constant "
           "is dropped.  A sibling with a literal initializer folds fine.  "
           "LAPACK: `ssafmin`/`ssafmax` in la_constants.f90.")
@pytest.mark.skipif(
    shutil.which("gfortran") is None or shutil.which("g++") is None,
    reason="gfortran and g++ are both required to pin the reference side")
def test_a_module_model_inquiry_parameter_inlines_at_use_sites(tmp_path):
    """``USE``-imported MODEL constants must inline, under their local names."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "la_constants.f90").write_text(MODULE)
    (src / "user.f90").write_text(USER)

    ref_exe = tmp_path / "ref_use"
    r = _run(["gfortran", "-o", str(ref_exe),
              str(src / "la_constants.f90"), str(src / "user.f90")],
             cwd=str(tmp_path))
    assert r.returncode == 0, (
        f"gfortran rejected the fixture:\n{r.stderr[:1500]}")

    out = tmp_path / "out_use"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(src), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted for the module-PARAMETER fixture"

    exe = tmp_path / "gen_use"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, (
        "the generated C++ did not compile — a USE-imported module "
        "PARAMETER must be INLINED (it has no link symbol, and a converted "
        "module declares it constexpr, i.e. internal linkage):\n"
        + r.stderr[:2000])

    ref = _run([str(ref_exe)], cwd=str(tmp_path))
    got = _run([str(exe)], cwd=str(tmp_path))
    assert got.returncode == 0, (
        f"the generated program crashed:\n{got.stderr[:800]}")

    def _values(text):
        return [ln.split() for ln in text.splitlines() if ln.strip()]

    assert _values(got.stdout) == _values(ref.stdout), (
        "the imported constants differ from gfortran's — a wrong scaling "
        "constant silently rescales every routine that uses the module\n"
        f"  gfortran  : {ref.stdout.strip()!r}\n"
        f"  generated : {got.stdout.strip()!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
