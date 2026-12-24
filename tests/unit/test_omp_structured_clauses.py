"""Tests for structured OpenMP clauses and scope-aware data-sharing analysis."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from alforce.cpp_ir._emit_stmts import render_omp_clauses
from alforce.cpp_ir.emitter import emit_translation_unit
from alforce.cpp_ir.expressions import CppBinaryOp, CppLiteral, CppVariableRef
from alforce.cpp_ir.nodes import (
    CppCompound,
    CppExprStmt,
    CppExternBlock,
    CppFunction,
    CppOmpClauseSet,
    CppOmpDirective,
    CppOmpReductionClause,
    CppTranslationUnit,
    CppVarDecl,
)
from alforce.cpp_ir.cpp_types import CppFundamentalType
from alforce.lowering.bound_omp import (
    _add_clause_items,
    lower_omp_directive,
    parse_omp_clauses,
    reattach_pending_omp_directives,
)
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]


def _compile_and_compare_gfortran(
    tmp_path: Path,
    stem: str,
    fortran_src: str,
    *,
    num_threads: int = 4,
) -> tuple[str, str]:
    source = tmp_path / f"{stem}.f90"
    source.write_text(fortran_src, encoding="utf-8")
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = str(num_threads)

    ref_exe = tmp_path / f"{stem}_ref.exe"
    ref_build = subprocess.run(
        ["gfortran", "-O2", "-fopenmp", str(source), "-o", str(ref_exe)],
        capture_output=True, text=True,
    )
    assert ref_build.returncode == 0, ref_build.stderr
    ref_run = subprocess.run([str(ref_exe)], capture_output=True, text=True, env=env)
    assert ref_run.returncode == 0, ref_run.stdout + ref_run.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / f"{stem}.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / f"{stem}.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")

    cpp_exe = tmp_path / f"{stem}_cpp.exe"
    cpp_build = subprocess.run(
        [
            "g++", "-std=c++17", "-O2", "-fno-strict-aliasing", "-fopenmp",
            "-DF2C_NO_BLAS",
            "-DF2C_COMPILER_GFORTRAN", "-DF2C_ABI_GFORTRAN", "-DF2C_FC_GFORTRAN",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(cpp_exe),
        ],
        capture_output=True, text=True,
    )
    assert cpp_build.returncode == 0, f"{cpp_build.stderr}\n--- GENERATED ---\n{emitted['cpp']}"
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, env=env)
    assert cpp_run.returncode == 0, f"{cpp_run.stdout}{cpp_run.stderr}\n--- GENERATED ---\n{emitted['cpp']}"
    assert cpp_run.stdout.split() == ref_run.stdout.split(), (
        f"ref={ref_run.stdout!r} cpp={cpp_run.stdout!r}\n--- GENERATED ---\n{emitted['cpp']}"
    )
    return emitted["cpp"], cpp_run.stdout


def test_parse_render_dedupe_and_preserve_unmigrated_clauses() -> None:
    payload = (
        "parallel for collapse(2) schedule(runtime) default(none) "
        "shared(a, b, a) private(i, a) firstprivate(k) lastprivate(m) "
        "if (n > 0) depend(in:x) linear(p:1) copyin(g) nowait "
        "reduction(inscan, +:s) reduction(||:flag)"
    )
    clauses = parse_omp_clauses(payload)
    assert clauses.construct == "parallel for"
    assert clauses.default == "none"
    assert clauses.shared == ("a", "b")
    assert clauses.private == ("i", "a")
    assert clauses.firstprivate == ("k",)
    assert clauses.lastprivate == ("m",)
    assert clauses.reductions == (
        CppOmpReductionClause(kind="reduction", modifier="inscan", operator="+", items=("s",)),
        CppOmpReductionClause(kind="reduction", modifier="", operator="||", items=("flag",)),
    )
    assert clauses.extra_clauses == (
        "collapse(2)",
        "schedule(runtime)",
        "if (n > 0)",
        "depend(in:x)",
        "linear(p:1)",
        "copyin(g)",
        "nowait",
    )

    # Adding conflicting or duplicate names across clauses is ignored.
    updated = _add_clause_items(clauses, "shared", ["b", "i", "k", "m", "s", "p", "g", "z"])
    assert updated.shared == ("a", "b", "z")
    rendered = render_omp_clauses(updated)
    assert rendered.count("shared(") == 1
    assert rendered.startswith("parallel for collapse(2) schedule(runtime) default(none) shared(a, b, z)")
    assert "if (n > 0)" in rendered
    assert "depend(in:x)" in rendered
    assert "linear(p:1)" in rendered
    assert "copyin(g)" in rendered
    assert "nowait" in rendered
    assert "reduction(inscan, +:s)" in rendered
    assert "reduction(||:flag)" in rendered

    # Emitter renders structured clauses rather than stale payload text.
    node = CppOmpDirective(payload="STALE TEXT", clauses=updated)
    tu = CppTranslationUnit(
        extern_c_blocks=[
            CppExternBlock(functions=[CppFunction(name="f", body=[node])])
        ]
    )
    cpp = emit_translation_unit(tu)
    assert f"#pragma omp {rendered}" in cpp
    assert "STALE TEXT" not in cpp


def test_default_none_records_unclassified_refs_without_auto_sharing(tmp_path: Path) -> None:
    # Direct IR check: free user variable 'missing_var' stays in unclassified_refs.
    directive, = lower_omp_directive("parallel default(none) shared(a)")
    body = CppCompound(stmts=[
        CppVarDecl(name="local_tmp", type=CppFundamentalType("int", 4), init_expr=CppLiteral("0")),
        CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name="a"),
            op=" = ",
            right=CppBinaryOp(
                left=CppVariableRef(name="missing_var"),
                op=" + ",
                right=CppVariableRef(name="local_tmp"),
            ),
        )),
    ])
    resolved, = reattach_pending_omp_directives([directive, body])[:-1]
    assert isinstance(resolved, CppOmpDirective)
    assert resolved.clauses is not None
    assert resolved.clauses.unclassified_refs == ("missing_var",)
    assert resolved.clauses.shared == ("a",)
    assert "missing_var" not in resolved.payload

    # End-to-end check: g++ -fopenmp -c must still reject the omitted variable.
    source = tmp_path / "omp_unclassified.f90"
    source.write_text(
        """\
subroutine omp_missing_shared(a, b, n)
  implicit none
  integer, intent(in) :: n
  real, intent(inout) :: a(n), b(n)
  integer :: i
  !$omp parallel do default(none) shared(a, n) private(i)
  do i = 1, n
    a(i) = a(i) + b(i)
  end do
  !$omp end parallel do
end subroutine omp_missing_shared
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(source)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "omp_unclassified.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / "omp_unclassified.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")
    assert "shared(a, n)" in emitted["cpp"]
    assert "b" not in [
        item.strip() for item in next(
            ln for ln in emitted["cpp"].splitlines() if ln.startswith("#pragma omp parallel for")
        ).split("shared(", 1)[1].split(")", 1)[0].split(",")
    ]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "omp_unclassified.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode != 0
    assert (
        "'b' not specified in enclosing 'parallel'" in check.stderr
        or "‘b’ not specified in enclosing ‘parallel’" in check.stderr
    ), check.stderr


def test_nested_parallel_single_task_default_none_matches_gfortran(tmp_path: Path) -> None:
    src = """\
program omp_nested_task_prog
  implicit none
  integer, parameter :: n = 16
  integer, parameter :: bias = 3
  integer :: out(n), i, k

  out = 0
  !$omp parallel default(none) shared(out) private(i)
  !$omp single
  do i = 1, n
    !$omp task default(none) shared(out) firstprivate(i) private(k)
    do k = 1, 4
      out(i) = out(i) + i * k + bias
    end do
    !$omp end task
  end do
  !$omp end single
  !$omp end parallel

  print *, sum(out), out(1), out(n)
end program omp_nested_task_prog
"""
    cpp, out = _compile_and_compare_gfortran(tmp_path, "omp_nested_task", src, num_threads=4)
    assert out.strip()
    par_line = next(ln for ln in cpp.splitlines() if ln.startswith("#pragma omp parallel default(none)"))
    task_line = next(ln for ln in cpp.splitlines() if ln.startswith("#pragma omp task default(none)"))
    # Sequential inner loop index k belongs to task, not outer parallel.
    assert "private(k)" in task_line or "k" in task_line.split("private(", 1)[1].split(")", 1)[0]
    if "private(" in par_line:
        par_priv = [x.strip() for x in par_line.split("private(", 1)[1].split(")", 1)[0].split(",")]
        assert "k" not in par_priv


def test_block_shadowing_inside_default_none_matches_gfortran(tmp_path: Path) -> None:
    src = """\
program omp_block_shadow_prog
  implicit none
  integer, parameter :: n = 12
  integer :: a(n), i, x

  x = 100
  a = 0
  !$omp parallel do default(none) shared(a, x) private(i)
  do i = 1, n
    block
      integer :: x
      x = i * 2
      a(i) = x
    end block
    a(i) = a(i) + x
  end do
  !$omp end parallel do

  print *, sum(a), a(1), a(n), x
end program omp_block_shadow_prog
"""
    cpp, _ = _compile_and_compare_gfortran(tmp_path, "omp_block_shadow", src, num_threads=4)
    pragma = next(ln for ln in cpp.splitlines() if ln.startswith("#pragma omp parallel for default(none)"))
    assert pragma.count("shared(") == 1


def test_private_arrays_and_reductions_default_none_match_gfortran(tmp_path: Path) -> None:
    src = """\
program omp_priv_and_red_prog
  implicit none
  call run_all(8)
contains
  subroutine run_all(n)
    integer, intent(in) :: n
    real(8), allocatable :: buf(:)
    real(8) :: auto_buf(n)
    integer :: vec(3)
    integer :: i, j, scalar_sum
    logical :: any_big

    allocate(buf(3))
    buf = -99.0d0
    auto_buf = -1.0d0
    vec = 0
    scalar_sum = 0
    any_big = .false.

    !$omp parallel do default(none) shared(n) private(i, j, buf, auto_buf) &
    !$omp reduction(+:scalar_sum, vec) reduction(.or.:any_big)
    do i = 1, n
      buf = 0.0d0
      do j = 1, 3
        buf(j) = real(i + j, 8)
        vec(j) = vec(j) + int(buf(j))
      end do
      auto_buf(1) = real(i, 8)
      scalar_sum = scalar_sum + int(auto_buf(1))
      if (i == n) any_big = .true.
    end do
    !$omp end parallel do

    print *, scalar_sum, vec(1), vec(2), vec(3), any_big, int(buf(1))
    deallocate(buf)
  end subroutine run_all
end program omp_priv_and_red_prog
"""
    cpp, _ = _compile_and_compare_gfortran(tmp_path, "omp_priv_and_red", src, num_threads=4)
    pragma = next(ln for ln in cpp.splitlines() if ln.startswith("#pragma omp parallel for default(none)"))
    assert pragma.count("shared(") == 1
    assert "omp_array_reduction_pack" in cpp


def test_synthesized_clauses_have_single_shared_clause(tmp_path: Path) -> None:
    src = """\
module omp_synth_mod
  implicit none
  type :: box_t
    integer :: lim = 5
  end type box_t
  abstract interface
    pure real function f_iface(x)
      real, intent(in) :: x
    end function f_iface
  end interface
contains
  subroutine work(a, n, fn, box)
    integer, intent(in) :: n
    real, intent(inout) :: a(n)
    procedure(f_iface) :: fn
    type(box_t), intent(in), optional :: box
    integer :: i
    !$omp parallel do default(none) shared(a, n, box) private(i)
    do i = 1, n - 1
      if (present(box)) then
        if (i <= box%lim) a(i) = fn(real(i))
      else
        a(i) = fn(real(i)) + 1.0
      end if
    end do
    !$omp end parallel do
  end subroutine work
end module omp_synth_mod
"""
    source = tmp_path / "omp_synth.f90"
    source.write_text(src, encoding="utf-8")
    ctx, res, _ = _run_bound_pipeline(source)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "omp_synth.h").write_text(emitted["h"], encoding="utf-8")
    cpp_path = tmp_path / "omp_synth.cpp"
    cpp_path.write_text(emitted["cpp"], encoding="utf-8")
    pragma = next(
        ln for ln in emitted["cpp"].splitlines()
        if ln.startswith("#pragma omp parallel for default(none)")
    )
    assert pragma.count("shared(") == 1
    shared_body = pragma.split("shared(", 1)[1].split(")", 1)[0]
    items = [s.strip() for s in shared_body.split(",")]
    assert len(items) == len(set(items)), items
    assert "_p_box" in items
    assert "fn" in items
    assert any(it.startswith("_do_end_") for it in items), items
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp",
            "-DF2C_COMPILER_GFORTRAN", "-DF2C_ABI_GFORTRAN", "-DF2C_FC_GFORTRAN",
            "-c", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path), "-o", str(tmp_path / "omp_synth.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr


def test_block_shadow_preserves_outer_loop_constant_and_unclassified_refs(tmp_path: Path) -> None:
    from alforce.lowering.bound_omp import OmpScopeContext, _resolve_omp_region_clauses

    # Unit check: inner BLOCK declares local `x`, outer code after BLOCK uses
    # outer `x` as (a) an unclassified free ref and (b) a Fortran PARAMETER.
    directive = CppOmpDirective(
        payload="parallel do default(none) shared(a) private(i)",
        clauses=CppOmpClauseSet(
            construct="parallel for",
            default="none",
            shared=("a",),
            private=("i",),
        ),
    )
    block = CppCompound(stmts=[
        CppVarDecl(name="x", type=CppFundamentalType("int", 4)),
        CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name="x"), op=" = ", right=CppLiteral(value="1"),
        )),
    ])
    outer_use = CppExprStmt(expr_obj=CppBinaryOp(
        left=CppVariableRef(name="a"), op=" = ", right=CppVariableRef(name="x"),
    ))
    body = CppCompound(stmts=[block, outer_use])

    resolved_unclass = _resolve_omp_region_clauses(
        directive, body, scope_ctx=OmpScopeContext(),
    )
    assert resolved_unclass.clauses is not None
    assert "x" in resolved_unclass.clauses.unclassified_refs

    resolved_const = _resolve_omp_region_clauses(
        directive, body, scope_ctx=OmpScopeContext(constant_names=frozenset({"x"})),
    )
    assert resolved_const.clauses is not None
    assert "x" in resolved_const.clauses.shared
    assert "x" not in resolved_const.clauses.unclassified_refs

    # Fortran end-to-end compile check: BLOCK-local j before/after outer loop j,
    # strictly block-local loop k (must NOT appear in outer private), shadowed
    # outer PARAMETER, nested task with block-local variable, and g++ -fopenmp -c.
    src = """\
program omp_shadow_all
  implicit none
  integer, parameter :: bias = 5
  integer :: a(4), b(4), c(4), i, j, m

  a = 0
  !$omp parallel do default(none) shared(a) private(i)
  do i = 1, 4
    block
      integer :: j
      j = i + 1
      a(i) = j
    end block
    do j = 1, 3
      a(i) = a(i) + j
    end do
  end do
  !$omp end parallel do

  b = 0
  !$omp parallel do default(none) shared(b) private(i)
  do i = 1, 4
    do j = 1, 3
      b(i) = b(i) + j
    end do
    block
      integer :: j, k, bias
      bias = i
      do k = 1, 2
        b(i) = b(i) + k + bias
      end do
      j = i + 1
      b(i) = b(i) + j
    end block
    b(i) = b(i) + bias
  end do
  !$omp end parallel do

  c = 0
  !$omp parallel default(none) shared(c) private(i)
  !$omp single
  do i = 1, 4
    !$omp task default(none) shared(c) firstprivate(i)
    do m = 1, 1
      block
        integer :: j
        j = i
        c(i) = j
      end block
      do j = 1, 2
        c(i) = c(i) + j
      end do
    end do
    !$omp end task
  end do
  !$omp end single
  !$omp end parallel

  print *, a, b, c
end program omp_shadow_all
"""
    cpp, _ = _compile_and_compare_gfortran(tmp_path, "omp_shadow_all", src, num_threads=4)
    pragmas = [ln for ln in cpp.splitlines() if ln.startswith("#pragma omp ")]
    p_a = next(ln for ln in pragmas if "shared(a)" in ln)
    p_b = next(ln for ln in pragmas if "shared(b" in ln)
    p_task = next(ln for ln in pragmas if "omp task default(none)" in ln)
    assert "private(i, j)" in p_a, p_a
    assert "private(i, j)" in p_b, p_b
    assert "k" not in p_b.split("private(", 1)[1].split(")", 1)[0], p_b
    assert "private(j, m)" in p_task, p_task
