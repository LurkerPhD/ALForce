"""A generic interface may name SEVERAL specifics on one MODULE PROCEDURE line.

Round-26 audit, O1 (🔴).  F2018 C.10.3 lets a generic interface list any
number of module procedures, comma-separated::

    interface add
       module procedure add_i, add_r
    end interface add

``parse_interface`` read the FIRST identifier after ``MODULE PROCEDURE`` and
then ``skip_to_eol()``, so every later name was dropped from
``iface.procedures`` — the candidate set generic resolution matches against.
A call that matched a LATER specific was therefore never rewritten and the
generic name reached the emitter verbatim::

    f2c::write(6, "(A,F4.1)"), "real: ", add(1.5f, 2.5f);
    error: 'add' was not declared in this scope

The single-name form hides it: ``add_i`` happens to be the captured first
name, so the integer call resolved and only the real one broke.

Zero corpus coverage (neither MYSTRAN nor NASTRAN-95 writes a comma-form
MODULE PROCEDURE), so the test builds the program and diffs stdout against
gfortran rather than asserting on the emitted text alone.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
      MODULE MGEN
      INTERFACE ADD
         MODULE PROCEDURE ADD_I, ADD_R
      END INTERFACE ADD
      CONTAINS
      INTEGER FUNCTION ADD_I(A, B)
      INTEGER A, B
      ADD_I = A + B
      END FUNCTION ADD_I
      REAL FUNCTION ADD_R(A, B)
      REAL A, B
      ADD_R = A + B
      END FUNCTION ADD_R
      END MODULE MGEN

      PROGRAM GAPGENLIST
      USE MGEN
      PRINT '(A,I0)', 'int: ', ADD(1, 2)
      PRINT '(A,F4.1)', 'real: ', ADD(1.5, 2.5)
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


def test_comma_form_module_procedure_keeps_every_specific(tmp_path):
    """``MODULE PROCEDURE ADD_I, ADD_R`` must resolve a call to either one."""
    ref = _reference(PROG, tmp_path, "genlist")
    assert ref, "gfortran unavailable or rejects the fixture"
    got = _generated(PROG, tmp_path, "genlist")
    assert got == ref, (
        "a generic interface named several specifics but only the first was\n"
        "kept, so the call matching a later one emitted an undeclared name\n"
        f"  gfortran  : {ref!r}\n  generated : {got!r}")
