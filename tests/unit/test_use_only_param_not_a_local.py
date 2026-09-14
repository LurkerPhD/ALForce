"""A ``USE, ONLY:`` PARAMETER is not an undeclared variable.

Round-25 audit, finding F1 (🔴).  ``module_use_map`` carries bare names, so a
name imported by ``USE kg, ONLY : NW`` where ``NW`` is a PARAMETER is not in
the using unit's ``declared`` set.  ``ImplicitResolverPass`` then mints an
implicit local for it, and the body gets its own::

    void F2C_ABI_MODULE(kh, touch)() {
        f2c_i4 nw = {0};          // <-- shadows the module's PARAMETER
        f2c::write(6), 3;
    }

while the defining module emits the correct file-scope constant
(``constexpr f2c_i4 nw = 3;`` in ``kg.cpp``).  So one program has two ``nw``
and the inner one wins wherever it is live.

Measured scope, so the severity here is stated honestly rather than inflated:

  * The declaration is emitted (this test pins that).
  * In every shape I could build, the *reference* was constant-folded to the
    literal (``f2c::write(6), 3;``), which leaves the shadow as dead code and
    the program still printed the right answer — so I could NOT construct an
    end-to-end wrong answer from this alone, and the audit's "prints 0" is the
    declaration's effect on a *live* read that Fortran folding happens to
    remove first.
  * Neither corpus contains the shape: zero generated ``.cpp`` files declare a
    local that shadows a same-named file-scope ``constexpr``.

It is still a defect — a redundant, wrongly-typed local that shadows a
constant is a latent trap the moment folding does not apply (any use the
constant folder cannot reduce, e.g. through a call), and it is the same
"one consumer reads it, the other silently does not" family as the rest of
this audit series.  Pinned at the level where it is unambiguously wrong: the
emitted declaration.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

MODULE_DEF = """\
      MODULE KG
      INTEGER, PARAMETER :: NW = 3
      END MODULE KG
"""

MODULE_USER = """\
      MODULE KH
      USE KG, ONLY : NW
      IMPLICIT NONE
      CONTAINS
      SUBROUTINE TOUCH
      WRITE(*,*) NW
      END SUBROUTINE TOUCH
      END MODULE KH
"""


def _emit(srcs: dict, tmp_path: Path) -> dict:
    """Run the real pipeline over several sources; return {stem: cpp text}."""
    import subprocess
    d = tmp_path / "proj"
    d.mkdir(exist_ok=True)
    for name, text in srcs.items():
        (d / name).write_text(text)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable,
         str(Path(__file__).resolve().parents[2] / "scripts_v2" / "run_pipeline.py"),
         str(d), "-o", str(out)],
        capture_output=True, text=True, timeout=300)
    got = {p.stem: p.read_text() for p in out.glob("*.cpp")}
    assert got, f"no .cpp emitted (rc={r.returncode})\n{r.stdout[-1500:]}"
    return got


def test_a_use_only_parameter_is_not_minted_as_a_local(tmp_path):
    """The using module must not declare its own ``nw``.

    ``kg.cpp`` emits the parameter correctly (``constexpr f2c_i4 nw = 3;``);
    the using module's subroutine must not emit a second, shadowing one.
    """
    cpp = _emit({"kg.f90": MODULE_DEF, "kh.f90": MODULE_USER}, tmp_path)
    assert "kg" in cpp and "kh" in cpp, f"both modules must be emitted: {list(cpp)}"
    assert "constexpr" in cpp["kg"] and "nw" in cpp["kg"], (
        f"the defining module did not emit the PARAMETER:\n{cpp['kg']}")
    assert "f2c_i4 nw = {0};" not in cpp["kh"], (
        "the using module minted an implicit local for a USE, ONLY: "
        "PARAMETER, shadowing the defining module's constant:\n"
        + cpp["kh"])
