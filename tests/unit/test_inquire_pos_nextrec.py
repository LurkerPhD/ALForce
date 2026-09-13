"""INQUIRE(UNIT=) POS= / NEXTREC= must be well-defined, not a stale guess.

Round-26 audit, O3 (🟡, promoted from a round-25 open question).  Two of the
answers were plainly wrong against gfortran:

* ``NEXTREC=`` was computed as ``ftell / recl + 1`` for EVERY connection, so a
  SEQUENTIAL unit answered 1, 6, 11 … where gfortran answers 0 (the standard
  defines NEXTREC only for DIRECT access; gfortran returns 0 otherwise, at
  every state — just opened, after a read, after REWIND).
* ``POS=`` on a STREAM connection is the 1-based position of the next
  character (F2018 12.11.1), so gfortran answers 1 on a fresh stream and
  ``n + 1`` after writing n characters; the runtime answered the raw 0-based
  offset.
* ``POS=`` after REWIND on a sequential connection: gfortran answers 1 (the
  connection sits at the first character of record 1), the runtime answered 0.

Scope note — what this test does NOT assert, and why.  Two POS values are
libgfortran implementation artifacts, not rule-following answers, and chasing
them would mean reproducing an outright bug.  Both are recorded here so the
omission is visible rather than silent.

(A) Sequential FORMATTED POS is not self-consistent in gfortran.  Measured on
a file of records of 4, 10 and 3 characters (5, 11 and 4 bytes with their
separators)::

    READ(10,'(A)')  ->  5, 16, 20      (the next record's byte offset)
    READ(10,'(A3)') ->  4              (consumed 3 chars, +1)
    READ(10,'(A5)') ->  6              (consumed 5 chars, +1)
    READ(10,'(A20)')->  6              (record is 4 chars)
    READ(10,*)      ->  0              (list-directed: left unset)

and reopening the same file and reading record 1 gives 6 where the first run
gave 5 for the identical operation.  No single rule produces that column.  The
runtime keeps one coherent answer (characters consumed, or 1 at a rewind), so
it matches gfortran at OPEN (0), after each read (5, 10) and after REWIND (1),
and differs only where gfortran disagrees with itself.

(B) DIRECT POS is not the record offset either.  Measured, RECL=8, records
written at REC=1 then REC=5::

    after writing REC=1   POS=8    NEXTREC=2
    after writing REC=5   POS=16   NEXTREC=6    <- not 40
    after reading REC=2   POS=8    NEXTREC=3
    after reading REC=3   POS=16   NEXTREC=4

i.e. POS advances by exactly RECL per data transfer regardless of which record
was addressed — it counts transfers, it is not a file position, and the
standard gives it no such meaning.  NEXTREC (which IS well-defined for DIRECT)
is asserted above and is correct.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
PROGRAM GAPO3
  INTEGER :: P, N
  CHARACTER(LEN=12) :: C
  OPEN(UNIT=10, FILE='gapo3.dat', STATUS='REPLACE', FORM='FORMATTED')
  WRITE(10,'(A)') 'ABCD'
  WRITE(10,'(A)') 'EFGH'
  CLOSE(10)
  OPEN(UNIT=10, FILE='gapo3.dat', STATUS='OLD', FORM='FORMATTED', ACTION='READ')
  INQUIRE(UNIT=10, NEXTREC=N); PRINT '(A,I4)', 'seq open   ', N
  READ(10,'(A)') C
  INQUIRE(UNIT=10, NEXTREC=N); PRINT '(A,I4)', 'seq read1  ', N
  REWIND(10)
  INQUIRE(UNIT=10, NEXTREC=N); PRINT '(A,I4)', 'seq rewind ', N
  INQUIRE(UNIT=10, POS=P);     PRINT '(A,I4)', 'seq rewindP', P
  ! STREAM: POS is 1-based (F2018 12.11.1); NEXTREC is not defined -> 0.
  OPEN(UNIT=13, FILE='gapo3s.dat', STATUS='REPLACE', ACCESS='STREAM')
  INQUIRE(UNIT=13, POS=P, NEXTREC=N); PRINT '(A,2I4)', 'st open    ', P, N
  WRITE(13) 'abcdefgh'
  INQUIRE(UNIT=13, POS=P, NEXTREC=N); PRINT '(A,2I4)', 'st write8  ', P, N
  CLOSE(13, STATUS='DELETE')
  CLOSE(10, STATUS='DELETE')
END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _both(src_text: str, tmp: Path, tag: str):
    f = tmp / f"{tag}.f90"
    f.write_text(src_text)
    ref_exe = tmp / f"ref_{tag}"
    r = _run(["gfortran", "-o", str(ref_exe), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1500]}"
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
    return (_run([str(ref_exe)], cwd=str(tmp)).stdout,
            _run([str(exe)], cwd=str(tmp)).stdout)


def test_pos_and_nextrec_are_well_defined(tmp_path):
    ref, got = _both(PROG, tmp_path, "o3")
    assert ref.strip() == got.strip(), (
        "INQUIRE POS=/NEXTREC= differ from gfortran\n"
        f"  gfortran  :\n{ref}"
        f"  generated :\n{got}")
