"""An L edit descriptor must write ``T``/``F``, in both WRITE paths.

Round-27 follow-up, matrix root cause (c).  A LOGICAL in an ``Lw`` field
emitted the raw storage byte through the internal-WRITE path::

    WRITE(UNIT=S, FMT='(L1)') L      gfortran "T"     generated "\\x01"
    WRITE(UNIT=S, FMT='(L1)') .FALSE. gfortran "F"    generated "\\x00"

The external-WRITE path (``write_builder``) converted the value correctly;
``sprintf_builder`` — the internal WRITE to a CHARACTER variable — had no
LOGICAL arm, so a ``bool``/``f2c_l4`` fell through to ``snprintf(part, spec,
val)`` with ``spec`` = ``%1c``, which prints the value as a character code
(1 for true, 0 for false).  A NUL byte in the result also truncates the
Fortran string at that point, so the rest of the record is lost.

Both paths must agree with gfortran, so both are covered here: the same
program writes through an internal WRITE and through a formatted WRITE to
an external unit, and both outputs are compared.

``Lw`` right-justifies: the letter occupies the last column, spaces before
it.  A value written with more I/O items than the format has descriptors
cycles the format, which is not exercised here (each WRITE has one item).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# (logical expression, format) — one WRITE each so a mismatch names the case.
CASES = [
    (".TRUE.", "(L1)"),
    (".FALSE.", "(L1)"),
    (".TRUE.", "(L2)"),
    (".FALSE.", "(L2)"),
    (".TRUE.", "(L4)"),
    (".FALSE.", "(L4)"),
    (".TRUE.", "(L10)"),
    (".FALSE.", "(L10)"),
    # A LOGICAL expression result, not only a literal.
    ("(1 .EQ. 1)", "(L1)"),
    ("(1 .EQ. 2)", "(L1)"),
    # Mixed with a literal prefix: the prefix must survive the fix.
    # Double-quoted: the literal contains a quote, so it cannot be spelled
    # inside the single-quoted Fortran format the other cases use.
    (".TRUE.", '("X=",L2)'),
    (".FALSE.", '("X=",L2)'),
]

PROG = """\
PROGRAM GAPLDESC
  LOGICAL LV, LF
  CHARACTER(LEN=40) S
  LV = .TRUE.
  LF = .FALSE.
""" + "".join(
    f"  WRITE(S,'{f}') {v}\n  PRINT '(A)', '<{i}|'//S//'|>'\n"
    for i, (v, f) in enumerate(CASES)
) + """\
! the same values through the variable path
""" + "".join(
    f"  WRITE(S,'{f}') {'LV' if v == '.TRUE.' else 'LF'}\n"
    f"  PRINT '(A)', '<v{i}|'//S//'|>'\n"
    for i, (v, f) in enumerate(CASES)
) + "END\n"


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


def test_l_descriptor_writes_t_or_f(tmp_path):
    """Every Lw case must be exactly gfortran's field."""
    ref, got = _both(PROG, tmp_path, "ldesc")
    assert got, "generated program produced no output"
    ref_lines, got_lines = ref.splitlines(), got.splitlines()
    assert len(ref_lines) == len(got_lines), (
        f"line count differs: gfortran {len(ref_lines)}, generated {len(got_lines)}")
    bad = [f"  line {i}: gfortran {ref_lines[i]!r} generated {got_lines[i]!r}"
           for i in range(len(ref_lines)) if ref_lines[i] != got_lines[i]]
    assert not bad, ("L edit descriptor differs from gfortran:\n" + "\n".join(bad))
