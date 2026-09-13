"""SP / SS / S sign-control descriptors must reach the output.

Round-25 audit, finding F3 (🔴).  SP, SS and S are Fortran *sign-control*
descriptors — modifiers that set how subsequent numeric fields print an
explicit '+', not output descriptors that consume a data item.  None of them
had a case in the runtime's format parser, so they fell into the `default:`
arm which emits an unknown letter VERBATIM::

    WRITE(*,'(SP,I5,SS,I5)') I, I     ! I = 42
    gfortran  :   +42   42
    generated : S   42SS   42

The stray letters also shift every following column of the record, so a
formatted table is misaligned from that point on.

The fix has three parts, each verified separately because the descriptor
crosses three layers and a fix in only one of them still prints the letters:

  1. `fortran_format_to_printf` gains a sticky `sign_plus` state (mirroring
     the existing `current_scale`) and handles SP/SS/S, resolving them into
     the printf spec (``%+5d`` / ``%8.2f`` → ``%+8.2f``);
  2. `_write_fortran_int` re-emits the '+' flag — it REBUILDS the format to
     swap in ``%lld``, so it silently dropped the flag;
  3. `_write_fortran_real` does the same for ``%+*.*f``.

Measured: each layer confirmed on its own (the parser produced the correct
``%+5d`` while the value still printed `` 42``), which is why the fix is
three edits and not one.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
      PROGRAM GAPSPSS
      INTEGER I
      REAL X
      I = 42
      X = 3.5
      WRITE(*,'(SP,I5,SS,I5)') I, I
      WRITE(*,'(SP,F8.2)') X
      WRITE(*,'(SS,F8.2)') X
      WRITE(*,'(S,I5)') I
      END
"""


def _reference() -> str:
    """gfortran's output for PROG, or '' when gfortran is unavailable."""
    import shutil
    import subprocess
    import tempfile
    if not shutil.which("gfortran"):
        return ""
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "p.f90"
        src.write_text(PROG)
        exe = Path(d) / "p"
        r = subprocess.run(["gfortran", str(src), "-o", str(exe)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            return ""
        return subprocess.run([str(exe)], capture_output=True,
                              text=True).stdout


def _generated(tmp_path: Path) -> str:
    import subprocess
    f = tmp_path / "p.f90"
    f.write_text(PROG)
    out = tmp_path / "out"
    subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(f), "-o", str(out)], capture_output=True, text=True, timeout=300)
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted"
    exe = tmp_path / "gen"
    r = subprocess.run(["g++", "-std=c++17", "-O1", "-I", str(out),
                        "-I", str(out / "runtime"), str(cpp[0]),
                        "-o", str(exe), "-lpthread"],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1500]}"
    return subprocess.run([str(exe)], capture_output=True, text=True).stdout


def test_sp_ss_s_match_gfortran(tmp_path):
    """The whole point: byte-identical output, including column alignment."""
    ref = _reference()
    assert ref, "gfortran unavailable — cannot verify (test would be vacuous)"
    got = _generated(tmp_path)
    assert got == ref, (
        "SP/SS/S output differs from gfortran\n"
        f"  gfortran  : {ref!r}\n  generated : {got!r}")


def test_no_stray_descriptor_letters(tmp_path):
    """Specifically the symptom: the letters were printed verbatim."""
    out = _generated(tmp_path)
    assert "SS" not in out and "S " not in out.replace("  +42", ""), (
        f"sign-control letters leaked into the output: {out!r}")
