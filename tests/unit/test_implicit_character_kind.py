"""An IMPLICIT rule's kind must survive for every base type, not just some.

R27-3 (🔴), pre-existing — the all_pass archive's `type_mapping.py` has the
same function byte for byte.

`fortran_rule_to_cpp_type` is the forward authority for ``(type, kind) ->
CppType``.  It honours the kind for INTEGER / REAL / LOGICAL / COMPLEX::

    IMPLICIT INTEGER*8 (J)   ->  f2c_i8 jj        (correct)

but returns early for CHARACTER, before the spelling is ever built, so the
width in ``IMPLICIT CHARACTER*n`` is discarded::

    IMPLICIT CHARACTER*10 (Z)  ->  char zzz       (should be f2c::fstring<10>)
    ZZZ = 'HI'                 ->  zzz = "HI";    error: invalid conversion
                                                   from 'const char*' to 'char'

The generated C++ does not compile at all.  The contrast is the point: both
rules take the same path through the parser and the same authority, and only
CHARACTER loses its kind — so this is a gap in one branch of the authority,
not a missing runtime capability.  The fixture pins BOTH halves so a fix
cannot quietly change the INTEGER side.

Reachability: `LEN()` is wrong too (`f2c::len<f2c_i4>(zzz)` has no matching
overload for `char`), but the assignment is the first hard error.  The three
benchmark corpora contain no `IMPLICIT CHARACTER` at all, which is why every
gate stays green.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# Both rules are non-default kinds.  The INTEGER one works today and is here
# so a fix cannot move it; the CHARACTER one is the defect.
PROG = """\
      PROGRAM GAPIMPCKIND
      IMPLICIT CHARACTER*10 (Z)
      IMPLICIT INTEGER*8 (J)
      ZZZ = 'HI'
      JJ = 7
      PRINT *, LEN(ZZZ), KIND(JJ)
      PRINT *, '['//ZZZ//']'
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _build_both(tmp: Path):
    """Return (gfortran_result, generated_result, compile_stdout)."""
    f = tmp / "impckind.f90"
    f.write_text(PROG)

    # Validate the fixture itself before judging the product: if gfortran
    # rejects it, the fixture is wrong, not the transpiler.
    ref_exe = tmp / "ref"
    r = _run(["gfortran", "-o", str(ref_exe), str(f)])
    assert r.returncode == 0, (
        f"the fixture is not legal Fortran — fix the fixture:\n{r.stderr[:1200]}")

    out = tmp / "out"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])

    cpp = sorted(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted"
    exe = tmp / "gen"
    comp = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
                 "-I", str(out / "runtime")] + [str(p) for p in cpp] +
                ["-o", str(exe), "-lpthread"])
    if comp.returncode != 0:
        return _run([str(ref_exe)], cwd=str(tmp)), None, comp.stderr
    return (_run([str(ref_exe)], cwd=str(tmp)),
            _run([str(exe)], cwd=str(tmp)), comp.stdout)


def test_implicit_character_kind_survives(tmp_path):
    """`IMPLICIT CHARACTER*10` must keep its width, like INTEGER*8 does."""
    ref, got, compile_out = _build_both(tmp_path)

    assert got is not None, (
        "the generated C++ for an IMPLICIT CHARACTER*n rule does not compile "
        "— the rule's kind was discarded before the type was built\n"
        f"{compile_out[:1200]}")

    assert got.stdout == ref.stdout, (
        "IMPLICIT CHARACTER*n output differs from gfortran\n"
        f"  gfortran  : {ref.stdout!r}\n"
        f"  generated : {got.stdout!r}")
