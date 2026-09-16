"""A local ``PARAMETER``'s value must reach the global symbol table.

Source: benchmarks/lapack/TESTING/EIG/schkdmd.f90 (and its c/d/z siblings):

      use iso_fortran_env
      integer, parameter :: WP = real32
      ...
      tol = 10.0 * real(m, wp) * eps

The converted C++ came out as::

      tol = 10.0f * f2c::real(m, wp) * eps;

Two things are wrong at once, and they have one root.  ``wp`` is declared
nowhere in the emitted unit (``error: 'wp' was not declared in this scope``),
AND the kind selector was not folded, so ``real(m, wp)`` kept both arguments
instead of becoming the cast ``static_cast<f2c_r4>(m)``.

The value is not lost in the PARSER: ``integer, parameter :: wp = 4`` produces a
``VariableInfo`` carrying ``initial_value``, and ``ast_to_hir`` converts it onto
the declaration's ``HirSymbol``.  That is why the emitter — which reads the HIR
declaration — writes the initializer correctly.

It is lost in the SYMBOL TABLE.  ``symbol_collector._collect_regular_decl``
creates the unit's symbol and syncs the declaration's type, array-ness,
dimensions and attributes onto it, but never its ``init_value``.  A consumer
that reads the symbol table therefore sees a PARAMETER with a declaration and no
value.  For a kind selector that consumer is ``eval_kind_constant``: it resolves
through ``init_value`` and returns None, so the fold is skipped, the two-argument
call survives, and the name it still refers to was never emitted.

The USE-imported path in ``module_use_pass`` carries the value into the table, so
an imported constant resolves while a local one does not — the two paths
disagree, which is what makes this a defect rather than a design.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# The kind selector is reached through a named local PARAMETER.  `real32`
# rather than a literal so the selector's resolution goes through the symbol
# table, which is where the value was missing.
PARAM_KIND_PROGRAM = """\
program p
  use iso_fortran_env
  integer, parameter :: wp = real32
  real :: m
  m = 1.0
  print *, real(m, wp)
end program
"""

def _convert(src_text: str, tmp: Path, tag: str) -> str:
    """Convert with the real pipeline and return the emitted C++."""
    f = tmp / f"{tag}.f90"
    f.write_text(src_text)
    out = tmp / f"out_{tag}"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(f), "-o", str(out)],
        capture_output=True, text=True, timeout=300)
    cpp = list(out.glob("*.cpp"))
    assert cpp, (f"no .cpp emitted (rc={r.returncode})\n"
                 f"{r.stdout[-1500:]}\n{r.stderr[-1500:]}")
    return cpp[0].read_text()


def test_a_parameter_kind_selector_resolves_to_a_cast(tmp_path):
    """``real(m, wp)`` with a local PARAMETER must fold to the width cast.

    Red before the fix: the selector stays unresolved, so the call keeps two
    arguments and names ``wp`` — a variable the emitted unit never declares.
    """
    cpp = _convert(PARAM_KIND_PROGRAM, tmp_path, "kindparam")
    body = "\n".join(ln for ln in cpp.splitlines()
                     if not ln.lstrip().startswith("//"))
    assert "f2c::real(m, wp)" not in body, (
        "the kind selector did not resolve, so the emitted call kept both "
        "arguments and references `wp`:\n" + body)
    assert "static_cast<f2c_r4>(m)" in body, (
        "REAL(m, wp) with wp = real32 must become the f2c_r4 cast:\n" + body)


if __name__ == "__main__":
    raise SystemExit(__import__("pytest").main([__file__, "-q"]))
