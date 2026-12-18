"""Unit tests verifying transpiler static audit fixes (R1, R2, R3, R4, R6, R8)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from alforce.cpp_ir.cpp_types import CppFundamentalType
from alforce.cpp_ir.nodes import (
    CppExternBlock,
    CppFunction,
    CppGoto,
    CppLabel,
    CppLambda,
    CppPreprocessorArm,
    CppPreprocessorChoice,
    CppTranslationUnit,
)
from alforce.cpp_ir.validation import validate_translation_unit
from alforce.diagnostics import Diagnostic
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _transpile_files(tmp_path: Path, sources: dict[str, str], *, int_width: int = 4) -> tuple[PassContext, object]:
    parsed = []
    for name, code in sources.items():
        p = tmp_path / name
        p.write_text(code, encoding="utf-8")
        parsed.append(parse_source_file(p, file_id=name))
    ctx = PassContext.from_config({
        "int_width": int_width,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed}, fail_fast=False)
    return ctx, res


def _compile_and_run(tmp_path: Path, emitted: dict[str, dict[str, str]], extra_prefix: str = "") -> str:
    tmp_path.mkdir(parents=True, exist_ok=True)
    cpp_paths: list[str] = []
    for sp, bundle in emitted.items():
        stem = Path(sp).stem
        hdr_path = tmp_path / f"{stem}.h"
        cpp_path = tmp_path / f"{stem}.cpp"
        hdr_path.write_text(bundle["h"], encoding="utf-8")
        cpp_path.write_text(extra_prefix + bundle["cpp"], encoding="utf-8")
        cpp_paths.append(str(cpp_path))
    exe_path = tmp_path / "main.out"
    runtime_inc = Path(__file__).resolve().parents[2] / "src" / "alforce"
    res = subprocess.run(
        [
            "g++",
            "-std=c++17",
            f"-I{tmp_path}",
            f"-I{runtime_inc}",
            "-DF2C_ABI_GFORTRAN",
            "-DF2C_COMPILER_GFORTRAN",
            "-DF2C_FC_GFORTRAN",
            "-DF2C_NO_BLAS",
            *cpp_paths,
            "-o",
            str(exe_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    out = subprocess.run([str(exe_path)], check=True, capture_output=True, text=True)
    return out.stdout


def test_r1_unnamed_exit_inside_select_case_exits_enclosing_do(tmp_path: Path) -> None:
    src = """\
program main
  implicit none
  integer :: i, n, j, inner_sum
  n = 0
  do i = 1, 5
    select case (i)
    case (2)
      exit
    case (1)
      n = n + 10
    end select
    n = n + 1
  end do

  inner_sum = 0
  do i = 1, 3
    select case (i)
    case (2)
      do j = 1, 5
        if (j == 3) exit
        inner_sum = inner_sum + 1
      end do
    end select
    inner_sum = inner_sum + 10
  end do
  print *, n, inner_sum
end program main
"""
    ctx, res = _transpile_files(tmp_path, {"r1.f90": src})
    assert res.ok
    cpp = next(iter(ctx._emitted.values()))["cpp"]
    assert "goto f2c_exit_do_" in cpp
    out = _compile_and_run(tmp_path, ctx._emitted)
    assert out.strip().split() == ["11", "32"]


def test_r2_open_interval_select_case_preserves_i8_selector_width(tmp_path: Path) -> None:
    src = """\
program main
  implicit none
  integer(8) :: x
  integer :: hit
  x = 4294967296_8
  hit = -1
  select case (x)
  case (1_8:)
    hit = 1
  case (:-1_8)
    hit = 2
  case default
    hit = 0
  end select
  print *, hit
end program main
"""
    ctx, res = _transpile_files(tmp_path, {"r2.f90": src}, int_width=4)
    assert res.ok
    cpp = next(iter(ctx._emitted.values()))["cpp"]
    assert "f2c_i8 _f2c_sw_val_" in cpp
    out = _compile_and_run(tmp_path, ctx._emitted)
    assert out.strip() == "1"


def test_r3_data_conditional_repeat_counts_pair_per_branch(tmp_path: Path) -> None:
    src = """\
program main
  implicit none
#ifdef ALT
  integer, parameter :: p = 2, q = 1
#else
  integer, parameter :: p = 1, q = 2
#endif
  integer :: a(3)
  data a / p*7, q*9 /
  print *, a
end program main
"""
    p = tmp_path / "r3.F90"
    p.write_text(src, encoding="utf-8")
    parsed = parse_source_file(p, file_id="r3.F90")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok
    # Both macro branches must emit distinct 3-element initializations, not truncated p*7 across branches.
    out_default = _compile_and_run(tmp_path / "def", ctx._emitted)
    assert out_default.strip().split() == ["7", "9", "9"]
    # Recompile with -DALT=1 to verify alternate branch initialization
    out_alt = _compile_and_run(tmp_path / "alt", ctx._emitted, extra_prefix="#define ALT 1\n")
    assert out_alt.strip().split() == ["7", "7", "9"]


def test_r6_data_large_i8_division_uses_exact_integer_division(tmp_path: Path) -> None:
    src = """\
program main
  implicit none
  integer :: a(3)
  data (a(i), i = 9007199254740993_8/1_8 - 9007199254740991_8, 3) / 11, 22 /
  data a(1) / 10 /
  print *, a
end program main
"""
    ctx, res = _transpile_files(tmp_path, {"r6.f90": src})
    assert res.ok
    out = _compile_and_run(tmp_path, ctx._emitted)
    assert out.strip().split() == ["10", "11", "22"]


def test_r4_tu_validation_error_does_not_abort_valid_sibling_tu(tmp_path: Path, monkeypatch) -> None:
    good = "subroutine ok_sub()\n  print *, 1\nend subroutine ok_sub\n"
    bad = "subroutine bad_sub()\n  print *, 2\nend subroutine bad_sub\n"
    import alforce.lowering.bound_unit as bu

    orig_validate = bu.validate_translation_unit

    def _fake_validate(tu):
        if "bad.f90" in tu.source_path:
            return [Diagnostic.error("V001", "goto label_99 has no matching label")]
        return orig_validate(tu)

    monkeypatch.setattr(bu, "validate_translation_unit", _fake_validate)
    ctx, res = _transpile_files(tmp_path, {"good.f90": good, "bad.f90": bad})
    assert not res.ok
    assert any(d.code == "V001" for d in res.diagnostics.errors())
    assert any("good.f90" in path for path in ctx._emitted)
    assert not any("bad.f90" in path for path in ctx._emitted)


def test_r8_v001_isolates_functions_named_labels_lambdas_and_preproc() -> None:
    void_t = CppFundamentalType("void", 0)

    # Cross-function numeric label 10 must NOT satisfy function A's goto 10
    fn_a = CppFunction(name="a_", return_type=void_t, body=[CppGoto(label=10)])
    fn_b = CppFunction(name="b_", return_type=void_t, body=[CppLabel(label=10)])
    diags_cross = validate_translation_unit(
        CppTranslationUnit(source_path="t.f", header_name="t.h", extern_c_blocks=[CppExternBlock(functions=[fn_a, fn_b])])
    )
    assert [d.code for d in diags_cross] == ["V001"]

    # Distinct named labels must NOT both hash to numeric 0
    fn_named = CppFunction(
        name="n_",
        return_type=void_t,
        body=[CppGoto(name="exit_a"), CppLabel(name="exit_b")],
    )
    diags_named = validate_translation_unit(
        CppTranslationUnit(source_path="t.f", header_name="t.h", extern_c_blocks=[CppExternBlock(functions=[fn_named])])
    )
    assert [d.code for d in diags_named] == ["V001"]
    assert "exit_a" in diags_named[0].message

    # Lambda label namespace must stay isolated from outer function
    fn_lam = CppFunction(
        name="l_",
        return_type=void_t,
        body=[CppLabel(label=7), CppLambda(body=[CppGoto(label=7)])],
    )
    diags_lam = validate_translation_unit(
        CppTranslationUnit(source_path="t.f", header_name="t.h", extern_c_blocks=[CppExternBlock(functions=[fn_lam])])
    )
    assert [d.code for d in diags_lam] == ["V001"]

    # Mutually exclusive preprocessor arms cannot satisfy each other's gotos
    fn_pp = CppFunction(
        name="p_",
        return_type=void_t,
        body=[
            CppPreprocessorChoice(arms=[
                CppPreprocessorArm(directive="#if FOO", body=[CppGoto(label=5)]),
                CppPreprocessorArm(directive="#else", body=[CppLabel(label=5)]),
            ])
        ],
    )
    diags_pp = validate_translation_unit(
        CppTranslationUnit(source_path="t.f", header_name="t.h", extern_c_blocks=[CppExternBlock(functions=[fn_pp])])
    )
    assert [d.code for d in diags_pp] == ["V001"]


def test_n1_unnamed_do_exit_avoids_named_do1_collision(tmp_path: Path) -> None:
    src = """\
program main
  implicit none
  integer :: i, x
  x = 0
  do i = 1, 3
    select case (i)
    case (2)
      exit
    end select
  end do
  do_1: do i = 1, 2
    x = x + 1
    if (i == 1) exit do_1
  end do do_1
  print *, x
end program main
"""
    ctx, res = _transpile_files(tmp_path, {"n1.f90": src})
    assert res.ok
    cpp = next(iter(ctx._emitted.values()))["cpp"]
    assert "f2c_exit_do_1:" in cpp
    assert "goto f2c_exit_do_2;" in cpp
    assert cpp.count("f2c_exit_do_1:") == 1
    out = _compile_and_run(tmp_path / "run_n1", ctx._emitted)
    assert out.strip() == "1"


def test_n2_v001_preprocessor_guard_coverage_and_duplicates() -> None:
    void_t = CppFundamentalType("void", 0)

    # Unconditional goto 10 + exhaustive #ifdef/#else label 10 is valid
    fn_exhaustive = CppFunction(
        name="ex_",
        return_type=void_t,
        body=[
            CppGoto(label=10),
            CppPreprocessorChoice(arms=[
                CppPreprocessorArm(directive="#ifdef FLAG", body=[CppLabel(label=10)]),
                CppPreprocessorArm(directive="#else", body=[CppLabel(label=10)]),
            ]),
        ],
    )
    assert validate_translation_unit(
        CppTranslationUnit(source_path="t.f", header_name="t.h", extern_c_blocks=[CppExternBlock(functions=[fn_exhaustive])])
    ) == []

    # Same macro condition repeated on two separate CppPreprocessorChoice blocks is covered
    fn_repeated = CppFunction(
        name="rep_",
        return_type=void_t,
        body=[
            CppPreprocessorChoice(arms=[CppPreprocessorArm(directive="#ifdef FLAG", body=[CppGoto(label=10)])]),
            CppPreprocessorChoice(arms=[CppPreprocessorArm(directive="#ifdef FLAG", body=[CppLabel(label=10)])]),
        ],
    )
    assert validate_translation_unit(
        CppTranslationUnit(source_path="t.f", header_name="t.h", extern_c_blocks=[CppExternBlock(functions=[fn_repeated])])
    ) == []

    # Overlapping label definitions in same active guard emit duplicate-label V001
    fn_dup = CppFunction(
        name="dup_",
        return_type=void_t,
        body=[
            CppLabel(label=10),
            CppPreprocessorChoice(arms=[CppPreprocessorArm(directive="#ifdef FLAG", body=[CppLabel(label=10)])]),
        ],
    )
    diags_dup = validate_translation_unit(
        CppTranslationUnit(source_path="t.f", header_name="t.h", extern_c_blocks=[CppExternBlock(functions=[fn_dup])])
    )
    assert [d.code for d in diags_dup] == ["V001"]
    assert "duplicate label" in diags_dup[0].message


def test_n3_data_target_subscript_follows_guarded_parameter(tmp_path: Path) -> None:
    src = """\
program p
  implicit none
  integer :: a(2)
#ifdef FLAG
  integer, parameter :: k = 1
#else
  integer, parameter :: k = 2
#endif
  data a / 2*0 /
  data a(k) / 7 /
  print '(2I3)', a(1), a(2)
end program p
"""
    ctx, res = _transpile_files(tmp_path, {"n3.F90": src})
    assert res.ok
    cpp = next(iter(ctx._emitted.values()))["cpp"]
    assert "a(1) = 7" in cpp
    assert "a(2) = 7" in cpp
    out_off = _compile_and_run(tmp_path / "run_off", ctx._emitted)
    assert out_off.strip().split() == ["0", "7"]
    out_on = _compile_and_run(tmp_path / "run_on", ctx._emitted, extra_prefix="#define FLAG 1\n")
    assert out_on.strip().split() == ["7", "0"]
