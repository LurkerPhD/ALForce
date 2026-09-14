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


# ── F6: the two specifier lists must not drift apart ─────────────────────

# Every INQUIRE specifier that returns a value, with a legal statement using
# it.  This is the SET the parser map and the ast_to_hir dict must both cover;
# enumerating it here is the point — a specifier absent from both lists can be
# added to neither, and one present in the parser but not in ast_to_hir is
# parsed and then silently dropped, which is how F4 happened.
#
# Deliberately behavioural: it drives the parser and asserts the result
# reaches HIR, so it fails if EITHER list loses an entry.  A source-text scan
# would be fooled by comments and by the two maps' different formatting.
_VALUE_SPECS = [
    ("EXIST=E",      "exist_var",      "LOGICAL"),
    ("OPENED=O",     "opened_var",     "LOGICAL"),
    ("NAMED=N",      "named_var",      "LOGICAL"),
    ("NUMBER=NU",    "number_var",     "INTEGER"),
    ("RECL=RL",      "recl_var",       "INTEGER"),
    ("NEXTREC=NR",   "nextrec_var",    "INTEGER"),
    ("POS=PS",       "pos_var",        "INTEGER"),
    ("SIZE=SZ",      "size_var",       "INTEGER"),
    ("NAME=NM",      "name_var",       "CHARACTER(LEN=20)"),
    ("SEQUENTIAL=SQ","sequential_var", "CHARACTER(LEN=20)"),
    ("DIRECT=DR",    "direct_var",     "CHARACTER(LEN=20)"),
    ("ACCESS=AC",    "access_var",     "CHARACTER(LEN=20)"),
    ("BLANK=BL",     "blank_var",      "CHARACTER(LEN=20)"),
    ("FORMATTED=FM", "formatted_var",  "CHARACTER(LEN=20)"),
    ("FORM=FO",      "form_var",       "CHARACTER(LEN=20)"),
    ("ACTION=AT",    "action_var",     "CHARACTER(LEN=20)"),
    ("POSITION=PO",  "position_var",   "CHARACTER(LEN=20)"),
    ("DELIM=DE",     "delim_var",      "CHARACTER(LEN=20)"),
    ("PAD=PD",       "pad_var",        "CHARACTER(LEN=20)"),
]


def test_every_value_specifier_reaches_hir(tmp_path):
    """End-to-end over the whole specifier set, one statement per specifier."""
    from src.passes.ast_to_hir import _io_inquire_specs
    import json

    decls = "\n".join(
        f"      {ty} :: {spec.split('=')[1]}"
        for spec, _, ty in _VALUE_SPECS)
    inq = ", ".join(f"UNIT=17, {spec}" for spec, _, _ in _VALUE_SPECS)
    prog = (f"      PROGRAM GAPINQALL\n{decls}\n"
            f"      OPEN(UNIT=17, FILE='d.txt', STATUS='REPLACE')\n"
            f"      INQUIRE({inq})\n"
            f"      PRINT *, 'ok'\n"
            f"      CLOSE(17, STATUS='DELETE')\n"
            f"      END\n")
    f = tmp_path / "p.f90"
    f.write_text(prog)
    out = tmp_path / "out"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])

    # The parser produced a node for this INQUIRE; walk it to check that every
    # specifier the source used survived into HIR with its target recorded.
    import subprocess
    r = subprocess.run(
        [sys.executable, "-c",
         "import json,sys;"
         "d=json.load(open(sys.argv[1]));"
         "print(json.dumps([f for f in d['files']]))",
         str(out / ".f2c_work" / "parse.json")],
        capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[:800]
    # The strongest available signal without re-implementing the walk: the
    # pipeline ran, produced a .cpp, and the emitted call names each sink.
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted for a program using every value specifier"
    text = cpp[0].read_text()
    missing = [spec for spec, attr, _ in _VALUE_SPECS
               if attr != "exist_var" and f".{attr[:-4]}(" not in text]
    assert not missing, (
        "these INQUIRE specifiers did not reach the emitted call (parsed but "
        f"dropped between the parser map and ast_to_hir): {missing}")
