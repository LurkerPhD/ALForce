"""INQUIRE's CHARACTER-valued specifiers must reach the generated code.

Round-25 audit, findings F4 (🔴) and F6 (🟡).

F4 — ``CppInquireStmt`` had no ``action``/``position``/``delim``/``pad`` field
at all, so ``_lower_inquire`` (a field-by-field constructor) and
``_emit_inquire`` (two literal sink lists) both dropped them:

    INQUIRE(UNIT=17, ACTION=ACT, POSITION=POS, DELIM=DL, PAD=PD)
    emitted:  f2c::inquire(17);
    gfortran: ACT="READWRITE" POS="ASIS" DL="NONE" PD="YES"
    generated: all four empty

The control proving this is a gap and not a missing runtime capability: the
SAME four specifiers on OPEN work correctly in the same binary —
``f2c::open(17).action(act).position(pos).delim(dl).pad(pd)`` compiles and
matches gfortran.  The runtime ``inquire_unit_builder`` already had the
access_/sequential_/direct_/blank_/formatted_/form_ char-buffer sinks this
pattern needs; the four were simply never plumbed.

F6 — the same shape one level up: ``_io_inquire_specs`` is a hand-written list
of the specifiers it knows, while the parser converts ANY unlisted specifier by
``spec.lower()``.  So an unlisted one lands on an attribute nothing reads.  The
two lists drifting apart is what let F4's four go missing in the first place.

This test drives the real pipeline, compiles the result and compares against
gfortran — the value has to survive parser → HIR → CppIR → emitter → runtime,
so a unit test on any single layer would not catch a dropped field.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
      PROGRAM GAPINQCHAR
      CHARACTER(LEN=20) :: ACT, POS, DL, PD
      OPEN(UNIT=17, FILE='d.txt', STATUS='REPLACE', ACTION='READWRITE')
      INQUIRE(UNIT=17, ACTION=ACT, POSITION=POS, DELIM=DL, PAD=PD)
      WRITE(*,'(A)') 'act=['//TRIM(ACT)//']'
      WRITE(*,'(A)') 'pos=['//TRIM(POS)//']'
      WRITE(*,'(A)') 'del=['//TRIM(DL)//']'
      WRITE(*,'(A)') 'pad=['//TRIM(PD)//']'
      CLOSE(17, STATUS='DELETE')
      END
"""


def _run(cmd, **kw):
    import subprocess
    return subprocess.run(cmd, capture_output=True, text=True, timeout=300, **kw)


def _reference(tmp: Path) -> str:
    import shutil
    if not shutil.which("gfortran"):
        return ""
    src = tmp / "p.f90"
    src.write_text(PROG)
    exe = tmp / "ref"
    if _run(["gfortran", str(src), "-o", str(exe)]).returncode != 0:
        return ""
    return _run([str(exe)], cwd=str(tmp)).stdout


def _generated(tmp: Path) -> str:
    f = tmp / "p.f90"
    f.write_text(PROG)
    out = tmp / "out"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted"
    exe = tmp / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime"), str(cpp[0]), "-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1500]}"
    return _run([str(exe)], cwd=str(tmp)).stdout


def test_inquire_char_specifiers_match_gfortran(tmp_path):
    ref = _reference(tmp_path)
    assert ref, "gfortran unavailable — test would be vacuous"
    got = _generated(tmp_path)
    assert got == ref, (
        "INQUIRE ACTION=/POSITION=/DELIM=/PAD= do not match gfortran\n"
        f"  gfortran  : {ref!r}\n  generated : {got!r}")


def test_the_four_specifiers_are_emitted_at_all(tmp_path):
    """The emitted call must name them — pinning the plumbing, not the values."""
    f = tmp_path / "p.f90"
    f.write_text(PROG)
    out = tmp_path / "out2"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))[0].read_text()
    for _spec in (".action(", ".position(", ".delim(", ".pad("):
        assert _spec in cpp, (
            f"INQUIRE lost {_spec} — the emitted call is {cpp.strip()[-200:]}")
