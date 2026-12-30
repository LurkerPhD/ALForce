"""Minimal reproducer for NASTRAN T01-23-1A: unformatted WRITE with implied-DO
over a COMMON/EQUIVALENCE array (farrs_view / alias_view yielding common_ref<T>).

On d5c00210b, write_builder::operator,(implied_do) called
_unf_append_bytes(&val, sizeof(common_ref<f2c_r4>)), copying 8 bytes per 4-byte
float and corrupting the unformatted record payload and marker lengths.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

FORTRAN_SRC = """\
      PROGRAM GAP_UNF_IDO_CR
      IMPLICIT NONE
      COMMON /ZZZZZZ/ Z(8)
      REAL Z, RZ(8), OUT(8)
      EQUIVALENCE (Z(1), RZ(1))
      INTEGER I, JB, JE, K
      DO K = 1, 8
        Z(K) = REAL(K) * 1.5
        OUT(K) = 0.0
      END DO
      I = 1
      JB = 2
      JE = 5
      OPEN(UNIT=41, FILE='gap_unf_ido.bin', FORM='UNFORMATTED',
     &     STATUS='REPLACE')
      WRITE(41) I, JB, JE, (Z(K), K=JB, JE)
      WRITE(41) (RZ(K), K=5, 7)
      REWIND(41)
      I = 0
      JB = 0
      JE = 0
      READ(41) I, JB, JE, (OUT(K), K=2, 5)
      IF (I .NE. 1 .OR. JB .NE. 2 .OR. JE .NE. 5) STOP 1
      DO K = 2, 5
        IF (ABS(OUT(K) - REAL(K) * 1.5) .GT. 1.0E-5) STOP 2
      END DO
      READ(41) (OUT(K), K=5, 7)
      DO K = 5, 7
        IF (ABS(OUT(K) - REAL(K) * 1.5) .GT. 1.0E-5) STOP 3
      END DO
      CLOSE(41, STATUS='DELETE')
      PRINT *, 'OK'
      END
"""


def test_unformatted_implied_do_common_and_equiv_roundtrip(tmp_path: Path) -> None:
    src = tmp_path / "gap_unf_ido_cr.f"
    src.write_text(FORTRAN_SRC, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": "gap_unf_ido_cr", "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
        }
    )
    res = create_full_pipeline().run(ctx, {"files": [parsed]})
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp_path = tmp_path / "gap_unf_ido_cr.cpp"
    h_path = tmp_path / "gap_unf_ido_cr.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")

    root = Path(__file__).resolve().parents[2]
    exe = tmp_path / "gap_unf_ido_cr"
    build = subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-O2",
            "-fno-strict-aliasing",
            f"-I{root / 'src' / 'alforce'}",
            f"-I{tmp_path}",
            str(cpp_path),
            "-o",
            str(exe),
            "-lm",
        ],
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(exe)], cwd=tmp_path, capture_output=True, text=True, timeout=15)
    assert run.returncode == 0 and "OK" in run.stdout, f"rc={run.returncode} out={run.stdout!r} err={run.stderr!r}"
