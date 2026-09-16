"""``EXTERNAL`` as an ATTRIBUTE declares the name just as the statement does.

Source: `benchmarks/lapack/SRC/slaqz1.f:141` —::

    REAL, EXTERNAL :: SLAMCH
    LOGICAL, EXTERNAL :: SISNAN
    ...
    IF( ABS( V( 1 ) ).GT.SAFMAX .OR. SISNAN( V( 1 ) ) ...

LAPACK writes this declaration both ways.  `sgebal.f` uses the statement form
(``EXTERNAL SISNAN``, fixed by the same rule at the symbol-collector level),
while slaqz1/slaqz3 use the attribute form after the comma in a type
declaration.  `_capture_declaration_attributes` whitelists ALLOCATABLE /
PARAMETER / INTENT / POINTER / TARGET / SAVE / PRIVATE / PUBLIC / VALUE and
dropped anything else, so ``EXTERNAL`` vanished from the declaration and the
symbol never got ``is_external``.

The consequence is the module-collision defect: ``la_xisnan`` has a module
procedure ``SISNAN``, so the name was mangled to ``__la_xisnan_MOD_sisnan`` —
a symbol that module does not define::

    slaqz1.cpp:56: error: '__la_xisnan_MOD_sisnan' was not declared in scope

The fixture is the two-spelling pair: the caller declares the name with the
ATTRIBUTE form, and the module procedure that shares the name must not be
reached.  The statement form is covered by
`test_external_beats_module_proc.test_an_external_declaration_beats_a_same_named_module_procedure`.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The caller uses the ATTRIBUTE spelling, and also uses the declared name in a
# typed context (a LOGICAL result), which is where LAPACK writes it.
ATTR_CALLER = """\
      PROGRAM PATTR
      LOGICAL, EXTERNAL :: SISNANY
      REAL V
      LOGICAL R
      V = 1.0
      R = SISNANY( V )
      WRITE(*,'(L2)') R
      END
"""

REAL_ATTR_CALLER = """\
      PROGRAM PRATTR
      REAL, EXTERNAL :: SFUNCY
      REAL V
      V = SFUNCY( 3.0 )
      WRITE(*,'(F12.4)') V
      END
"""

MODULE_SRC = """\
      MODULE LA_XISNANY
      INTERFACE LA_ISNANY
         MODULE PROCEDURE SISNANY
      END INTERFACE
      CONTAINS
      LOGICAL FUNCTION SISNANY( X )
      REAL X
      SISNANY = X .NE. X
      END FUNCTION SISNANY
      END MODULE LA_XISNANY
"""

TOPLEVEL_LOGICAL = """\
      LOGICAL FUNCTION SISNANY( X )
      REAL X
      SISNANY = X .NE. X
      END FUNCTION SISNANY
"""

TOPLEVEL_REAL = """\
      REAL FUNCTION SFUNCY( X )
      REAL X
      SFUNCY = X * 2.0
      END FUNCTION SFUNCY
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path, sources, sub):
    d = tmp_path / sub
    d.mkdir()
    for name, text in sources.items():
        (d / name).write_text(text)
    out = tmp_path / (sub + "_out")
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py")]
             + [str(d / n) for n in sources] + ["-o", str(out)])
    cpp = sorted(p for p in out.rglob("*.cpp") if "runtime" not in str(p))
    return cpp, r


@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_external_attribute_beats_a_same_named_module_procedure(tmp_path):
    """``LOGICAL, EXTERNAL :: X`` must reach the top-level X, not the module's."""
    cpp, r = _convert(tmp_path, {"attr.f": ATTR_CALLER,
                                 "laxisnany.f90": MODULE_SRC,
                                 "sisnany.f": TOPLEVEL_LOGICAL}, "attr")
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    caller = next((p for p in cpp if "attr" in p.name), None)
    assert caller is not None, [p.name for p in cpp]

    mangled = [ln for ln in caller.read_text().splitlines()
               if "LA_XISNANY" in ln.upper() and "SISNANY" in ln.upper()
               and "MOD" in ln.upper()]
    assert not mangled, (
        "the caller declares the dummy with the EXTERNAL ATTRIBUTE, so the "
        "call must reach the top-level procedure — the attribute spelling "
        "declares exactly what the statement spelling does:\n"
        + "\n".join(mangled))

    rr = _run(["g++", "-std=c++17", "-O1", "-I", str(caller.parent),
               "-I", str(caller.parent / "runtime"), "-fsyntax-only", str(caller)])
    assert rr.returncode == 0, (
        "the generated caller did not compile:\n" + rr.stderr[:2000])


@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_external_attribute_on_a_real_function(tmp_path):
    """The attribute must not cost the name its declared (REAL) return type."""
    cpp, r = _convert(tmp_path, {"ratt.f": REAL_ATTR_CALLER,
                                 "sfuncy.f": TOPLEVEL_REAL}, "ratt")
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    for c in cpp:
        rr = _run(["g++", "-std=c++17", "-O1", "-I", str(c.parent),
                   "-I", str(c.parent / "runtime"), "-fsyntax-only", str(c)])
        assert rr.returncode == 0, (
            f"the generated {c.name} did not compile:\n" + rr.stderr[:2000])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
