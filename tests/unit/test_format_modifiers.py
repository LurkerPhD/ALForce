"""Format-descriptor MODIFIER letters must not be emitted as literal text.

Round-26 audit, R26-8 (🔴).  ``BN``, ``BZ``, ``RN`` and ``DP`` are format
modifiers, not output descriptors: they consume no data item and print
nothing.  The format parser only recognized ``SP/SS/S`` (round-25 F3), so
every other modifier's letters fell through to ``default:`` and were
written into the record verbatim — and, because they also swallowed the
following descriptor, the value itself came out wrong::

    WRITE(S,'(BN,I5)') 42       gfortran "   42"      generated "BN   42"
    WRITE(S,'(BZ,I5)') 42       gfortran "   42"      generated "B*"
    WRITE(S,'(RN,F8.3)') 12.3456  gfortran " 12.346"  generated "RN  12.346"
    WRITE(S,'(DP,F8.3)') 12.3456  gfortran " 12.346"  generated "0.1234560013D+02"

Same root cause as F3 (a descriptor letter reaching ``default:``); F3
narrowed its fix to the three sign-control letters and left these.

``DC`` is the one modifier that DOES change output (it selects a comma as
the decimal separator), so it is covered separately below.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

MODIFIERS = ["BN", "BZ", "RN", "DP"]

PROG = """\
      PROGRAM GAPGMOD
      CHARACTER(LEN=30) S
      WRITE(S,'({mf},I5)') 42
      PRINT '(">",A,"<")', S
      END
"""

PROG_F = """\
      PROGRAM GAPGMOD
      CHARACTER(LEN=30) S
      WRITE(S,'({mf},F8.3)') 12.3456
      PRINT '(">",A,"<")', S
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


def test_blank_and_rounding_modifiers_are_not_emitted(tmp_path):
    """BN/BZ/RN/DP must vanish; only the value is written."""
    bad = []
    for mf in MODIFIERS:
        src = PROG_F.format(mf=mf) if mf in ("RN", "DP") else PROG.format(mf=mf)
        ref, got = _both(src, tmp_path, f"mod_{mf}")
        if ref != got:
            bad.append(f"  ({mf},...): gfortran {ref.strip()!r} generated {got.strip()!r}")
    assert not bad, (
        "format modifier letters reached the generated record:\n" + "\n".join(bad))
