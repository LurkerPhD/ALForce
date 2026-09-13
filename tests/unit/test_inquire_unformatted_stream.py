"""INQUIRE(UNFORMATTED=/STREAM=) must reach the generated code.

Round-26 audit, R26-7 (🔴).  ``UNFORMATTED``, ``STREAM`` and ``FORMATTED``
are all CHARACTER-valued INQUIRE queries, but only ``FORMATTED`` was wired
through: the parser has a ``formatted_var`` entry for FORMATTED and none for
the other two, so they were parsed and then discarded — the query came out as
nothing at all::

    INQUIRE(UNIT=17, UNFORMATTED=uf, STREAM=st, FORMATTED=fm)
    generated: f2c::inquire(17).formatted(fm.data(), fm.capacity());

``uf`` and ``st`` were left untouched (the test starts them at a sentinel so
an unassigned variable cannot pass by accident).

The values come from the connection itself, so the unit's STREAM/FORMATTED
state is what decides them.  gfortran's answers::

    unformatted unit : UNFORMATTED=YES  STREAM=NO   FORMATTED=NO
    formatted unit   : UNFORMATTED=NO   STREAM=NO   FORMATTED=YES
    not connected    : all three UNKNOWN

This is the same class as round-24 F-8 (INQUIRE POS=/SIZE= parsed then
dropped): a specifier missing from every layer of the chain.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
PROGRAM GAPUFINQ
  CHARACTER(LEN=20) :: UF, ST, FM, U2, S2, F2
  OPEN(UNIT=17, FILE='gapufinq_tmp.dat', FORM='UNFORMATTED', STATUS='REPLACE')
  UF = 'ZZZ'
  ST = 'ZZZ'
  FM = 'ZZZ'
  INQUIRE(UNIT=17, UNFORMATTED=UF, STREAM=ST, FORMATTED=FM)
  PRINT '(5A)', 'uf=', UF, ' st=', ST, ' fm=', FM
  CLOSE(17, STATUS='DELETE')
  ! Not connected: gfortran answers UNKNOWN for all three.
  U2 = 'ZZZ'
  S2 = 'ZZZ'
  F2 = 'ZZZ'
  INQUIRE(UNIT=19, UNFORMATTED=U2, STREAM=S2, FORMATTED=F2)
  PRINT '(5A)', 'u2=', U2, ' s2=', S2, ' f2=', F2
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


def test_inquire_unformatted_and_stream_reach_the_code(tmp_path):
    """UNFORMATTED= and STREAM= must be answered, not left at their sentinel."""
    ref = _reference(PROG, tmp_path, "ufinq")
    assert ref, "gfortran unavailable or rejects the fixture"
    got = _generated(PROG, tmp_path, "ufinq")
    assert got == ref, (
        "INQUIRE UNFORMATTED=/STREAM= were not emitted\n"
        f"  gfortran  : {ref!r}\n  generated : {got!r}")
