"""Regression tests for NASTRAN-95 P0 fixes:
1. A DATA statement whose target array is named ``DATA`` must not re-consume
   the variable name ``DATA`` after a comma as a second ``DATA`` keyword.
2. Passing a CHARACTER*1 array element ``TMP(2)`` to a CHARACTER*8 dummy
   argument uses Fortran storage-sequence association (no 1-byte padded temp
   that truncates writes back to ``TMP(2)``).
"""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _transpile_f77(tmp_path: Path, name: str, source: str, *, saveall: bool = False) -> str:
    p = tmp_path / name
    p.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": p.stem, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "fno_automatic": saveall,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    return "\n".join(v["cpp"] for v in ctx._emitted.values() if isinstance(v, dict) and "cpp" in v)


def test_data_stmt_variable_named_data_keeps_all_items(tmp_path: Path) -> None:
    src = """\
      BLOCK DATA PLOTBD
      COMMON /PLTDAT/ DATA(20,2)
      DATA DATA(1,1) /1023.0/, DATA(2,1) /2048.0/, DATA(11,1) /4HPLT2/
      END
"""
    cpp = _transpile_f77(tmp_path, "plotbd.f", src)
    assert "data(1, 1)" in cpp
    assert "data(2, 1)" in cpp
    assert "data(11, 1)" in cpp
    assert "PLT2" in cpp


def test_char_array_element_passed_to_wider_dummy_uses_storage_sequence(tmp_path: Path) -> None:
    src = """\
      SUBROUTINE CALLER(TMP)
      CHARACTER*1 TMP(8)
      CALL WIDER(TMP(2))
      RETURN
      END

      SUBROUTINE WIDER(K8)
      CHARACTER*8 K8
      K8 = 'ABCDEFGH'
      RETURN
      END
"""
    cpp = _transpile_f77(tmp_path, "char_seq.f", src)
    assert "f2c_arg(tmp(2))" in cpp
    assert "_char(" not in cpp


def test_write_implied_do_captures_by_reference(tmp_path: Path) -> None:
    src = """\
      SUBROUTINE WR(LBUF, NOFF, NB)
      INTEGER LBUF(10), NOFF, NB, J
      WRITE(6, '(10I4)') (LBUF(NOFF+J), J=1, NB)
      RETURN
      END
"""
    cpp = _transpile_f77(tmp_path, "wr_ido.f", src)
    assert "[&](" in cpp
    assert "[=](" not in cpp


def test_entry_shares_assigned_goto_label_var(tmp_path: Path) -> None:
    src = """\
      SUBROUTINE SGINO_TEST()
      INTEGER TRA
      SAVE TRA
      RETURN
      ENTRY E1
      ASSIGN 100 TO TRA
      RETURN
      ENTRY E2
      GO TO TRA, (100)
  100 CONTINUE
      RETURN
      END
"""
    cpp = _transpile_f77(tmp_path, "entry_assign.f", src, saveall=True)
    assert "_f2c_save_sgino_test___assign_tra" in cpp
    assert "_f2c_impl_sgino_test" in cpp
    assert cpp.count("f2c_i4& _f2c_assign_tra = _f2c_save_sgino_test___assign_tra;") == 1
