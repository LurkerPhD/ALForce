"""Contract tests for the unified iterative UnitKernel (M3.c.1)."""

from __future__ import annotations

from src.ast_nodes import (
    BlockData,
    Declaration,
    Function,
    IfBlock,
    Module,
    Program,
    Subroutine,
    UseStmt,
)
from src.hir.guards import GuardArena
from src.hir.source_event_builder import build_source_event_bundle, token_dag_from_source_bundle
from src.lexer.lexer import FortranLexer
from src.parser.production_cursor import AstOnlyTokenInput, BranchCursor, ProductionCursor
from src.parser.production_machine import (
    ActivationAnchor,
    FrameTable,
    MachineScopeRef,
    MachineStackTable,
    ParserScopeKind,
    ParserScopeTable,
    ProductionMachine,
)
from src.parser.production_values import (
    StatementProductionResult,
    StatementResultKind,
    SyntaxChoice,
    syntax_field,
)
from src.parser.source_cursor_adapter import build_canonical_source_input
from src.parser.unit_kernel import UnitKernel


def _ast_machine(text: str):
    source_path = "unit-kernel.f90"
    tokens = FortranLexer(text, source_path, free_format=True).tokenize()
    cursor = BranchCursor(ProductionCursor(AstOnlyTokenInput(tokens, source_path)))
    scope = MachineScopeRef(None, source_path, 0)
    scopes = ParserScopeTable(scope)
    lexical_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(None, ("file", source_path)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    machine = ProductionMachine(frames, stacks, GuardArena())
    return machine, cursor, lexical_scope


def _canonical_machine(tmp_path, source_text: str):
    src_file = tmp_path / "unit_matrix.F90"
    src_file.write_text(source_text, encoding="utf-8")
    arena = GuardArena()
    bundle = build_source_event_bundle(
        source_text,
        str(src_file),
        lambda *_a: None,
        lambda _p: source_text,
        guard_arena=arena,
    )
    dag = token_dag_from_source_bundle(
        bundle, fixed_form=False, fc="gfortran", fpp=False)
    canonical_input = build_canonical_source_input(dag, str(src_file), dag.normalization)
    cursor = BranchCursor(ProductionCursor(canonical_input))
    scope = MachineScopeRef(dag.source_id, str(src_file), 0)
    scopes = ParserScopeTable(scope)
    lexical_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(dag.source_id, ("file", str(src_file))))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    machine = ProductionMachine(frames, stacks, arena)
    return machine, cursor, lexical_scope


def test_unit_kernel_multi_unit_program_file() -> None:
    """Parse MODULE, PROGRAM, CONTAINS PURE FUNCTION / SUBROUTINE(*), BLOCK DATA via UnitKernel."""
    src = """\
module m_defs
  implicit none
  public :: add_one, helper
  integer, parameter :: wp = 8
contains
  pure function add_one(x) result(r)
    integer, intent(in) :: x
    integer :: r
    r = x + 1
  end function add_one
  subroutine helper(a, *)
    integer :: a
    return 1
  end subroutine helper
end module m_defs

program main
  use m_defs, only: add_one
  implicit none
  integer :: v
  v = add_one(2)
  if (v > 0) then
    call helper(v)
  end if
contains
  subroutine local_sub()
    v = v + 1
  end subroutine local_sub
end program main

block data bd_init
  integer :: g
end block data bd_init
"""
    machine, cursor, lexical_scope = _ast_machine(src)
    completed = UnitKernel().parse_program_file(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    units = machine.project_completed_result(completed[0])
    assert len(units) == 3
    mod, prog, bd = units
    assert isinstance(mod, Module) and mod.name == "m_defs"
    assert len(mod.contains) == 2
    fn, sub = mod.contains
    assert isinstance(fn, Function) and fn.is_pure and fn.result_name == "r"
    assert isinstance(sub, Subroutine) and sub.alternate_returns == 1
    assert isinstance(prog, Program) and prog.name == "main"
    assert any(isinstance(s, UseStmt) and s.module_name == "m_defs" and s.only_flag for s in prog.body)
    assert any(isinstance(s, Declaration) and s.var_type == "INTEGER" for s in prog.body)
    assert any(isinstance(s, IfBlock) for s in prog.body)
    assert len(prog.contains) == 1 and isinstance(prog.contains[0], Subroutine)
    assert isinstance(bd, BlockData) and bd.name == "bd_init"


def test_unit_kernel_guarded_choices_in_decls_body_and_contains(tmp_path) -> None:
    """Guarded #ifdef choices inside declarations, unit body, and CONTAINS join linearly."""
    src = """\
module m_cfg
  implicit none
#ifdef USE_DOUBLE
  real(8) :: x
#else
  real(4) :: x
#endif
contains
  subroutine step()
#ifdef USE_FAST
    x = 1
#else
    x = 2
#endif
  end subroutine step
end module m_cfg
"""
    machine, cursor, lexical_scope = _canonical_machine(tmp_path, src)
    completed = UnitKernel().parse_program_file(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    res = completed[0].last_return.value
    assert isinstance(res, StatementProductionResult)
    assert res.kind is StatementResultKind.STATEMENT_SEGMENT
    units = res.value.items
    assert len(units) == 1
    mod_node = units[0]
    body_seq = syntax_field(mod_node, "body")
    assert len(body_seq.items) == 2
    assert isinstance(body_seq.items[1], SyntaxChoice)
    contains_seq = syntax_field(mod_node, "contains")
    assert len(contains_seq.items) == 1
    sub_body = syntax_field(contains_seq.items[0], "body")
    assert len(sub_body.items) == 1 and isinstance(sub_body.items[0], SyntaxChoice)


def test_unit_kernel_m3c2_star_specs_dimensions_and_standalone_specs(tmp_path) -> None:
    """Star-kind/len, variable dimensions, and standalone PARAMETER/COMMON/NAMELIST/EQUIVALENCE/DATA."""
    from src.ast_nodes import DataStmt

    src = """\
subroutine specs(n)
  integer*4 :: n
  real*8 :: a(10), b(1:n, *)
  character*10 :: s1
  character*(*) :: s2
  real, dimension(5) :: c
  parameter (p = 4)
  common /blk/ x, y(2)
  namelist /nl/ x, s1
  save x
  external ext_f
  intrinsic sin
  equivalence (x, y(1))
  data x /1/
end subroutine specs
"""
    machine, cursor, lexical_scope = _ast_machine(src)
    completed = UnitKernel().parse_program_file(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    units = machine.project_completed_result(completed[0])
    assert len(units) == 1
    sub = units[0]
    assert isinstance(sub, Subroutine) and sub.name == "specs"
    decls = [s for s in sub.body if isinstance(s, Declaration)]
    assert decls[0].var_type == "INTEGER" and decls[0].kind == 4
    assert decls[1].var_type == "REAL" and decls[1].kind == 8
    assert len(decls[1].variables[0].dimension) == 1
    assert len(decls[1].variables[1].dimension) == 2
    assert decls[2].var_type == "CHARACTER" and decls[2].length == 10 and decls[2].length_specified
    assert decls[3].var_type == "CHARACTER" and decls[3].length_specified
    assert len(decls[4].dimension) == 1 and len(decls[4].variables[0].dimension) == 1
    assert any(d.var_type == "PARAMETER" and d.variables[0].name == "p" for d in decls)
    assert any(d.var_type == "COMMON" and d.common_name == "blk" for d in decls)
    assert any(d.var_type == "NAMELIST" and d.common_name == "nl" for d in decls)
    assert any(d.var_type == "SAVE" for d in decls)
    assert any(d.var_type == "EXTERNAL" for d in decls)
    assert any(d.var_type == "INTRINSIC" for d in decls)
    assert any(isinstance(s, dict) and s.get("__type__") == "Equivalence" for s in sub.body)
    assert any(isinstance(s, DataStmt) for s in sub.body)

    # Guarded #ifdef inside dimensioned declaration
    gsrc = """\
subroutine g()
#ifdef BIG
  real*8 :: arr(100)
#else
  real*4 :: arr(10)
#endif
end subroutine g
"""
    gm, gc, gsc = _canonical_machine(tmp_path, gsrc)
    gcomp = UnitKernel().parse_program_file(gm, gc, gsc, gm.guards.true())
    assert len(gcomp) == 1


def test_unit_kernel_m3c3_io_format_allocate_omp_and_implicit_program(tmp_path) -> None:
    """I/O statements, FORMAT, ALLOCATE, OMP directives, and implicit main PROGRAM."""
    from src.ast_nodes import Allocate, Format, IoStatement, OmpDirective

    src = """\
integer :: x, ios
integer, allocatable :: a(:)
allocate (a(10), stat=ios)
!$omp parallel do
do x = 1, 10
  a(x) = x
end do
print *, x, ios
open (10, file='a.txt', status='old')
write (10, 100) x
100 format (I5)
read (*, *, iostat=ios) x
close (10)
"""
    machine, cursor, lexical_scope = _ast_machine(src)
    completed = UnitKernel().parse_program_file(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    units = machine.project_completed_result(completed[0])
    assert len(units) == 1
    prog = units[0]
    assert isinstance(prog, Program) and prog.name == "main"
    assert any(isinstance(s, Allocate) and s.stat_var == "ios" for s in prog.body)
    assert any(isinstance(s, OmpDirective) and "parallel do" in s.payload.lower() for s in prog.body)
    assert any(isinstance(s, IoStatement) and s.io_type == "PRINT" and s.fmt == "*" for s in prog.body)
    assert any(isinstance(s, IoStatement) and s.io_type == "OPEN" for s in prog.body)
    assert any(isinstance(s, Format) and s.label == 100 for s in prog.body)
    assert any(isinstance(s, IoStatement) and s.io_type == "READ" and s.iostat_var == "ios" for s in prog.body)
    assert any(isinstance(s, IoStatement) and s.io_type == "CLOSE" for s in prog.body)

    # Guarded #ifdef around PRINT statement
    gsrc = """\
program g_io
  integer :: x
#ifdef DBG
  print *, x
#else
  write (*, *) x
#endif
end program g_io
"""
    gm, gc, gsc = _canonical_machine(tmp_path, gsrc)
    gcomp = UnitKernel().parse_program_file(gm, gc, gsc, gm.guards.true())
    assert len(gcomp) == 1


def test_unit_kernel_m3c4_type_interface_forall_select_type_submodule_entry(tmp_path) -> None:
    """TYPE, INTERFACE, FORALL, DO CONCURRENT, SELECT TYPE, SUBMODULE, ENTRY, ENUM, per-var *len."""
    from src.ast_nodes import (
        Declaration,
        DoLoop,
        ForallConstruct,
        InterfaceBlock,
        Module,
        SelectType,
        Submodule,
        Subroutine,
        TypeDeclaration,
    )

    src = """\
module m_m3c4
  type, public :: base_t
    integer :: id = 0
    real, allocatable :: arr(:)
  contains
    procedure :: work => base_work
  end type base_t

  type, extends(base_t) :: child_t
    character :: tag*8
  end type child_t

  enum, bind(c)
    enumerator :: E_A = 1, E_B
  end enum

  interface gen
    module procedure base_work
  end interface gen

contains
  subroutine base_work(self)
    class(base_t) :: self
    integer :: i, a(5)
    select type (p => self)
    type is (child_t)
      i = 1
    class default
      i = 2
    end select
    forall (i = 1:5, a(i) > 0)
      a(i) = i
    end forall
    do concurrent (i = 1:5)
      a(i) = a(i) + 1
    end do
  end subroutine base_work

  subroutine sub_e(x)
    integer :: x
    entry ent_e(x)
    x = x + 1
  end subroutine sub_e
end module m_m3c4

submodule (m_m3c4) sub_m3c4
contains
  module subroutine mod_sub(y)
    integer :: y
    y = 0
  end subroutine mod_sub
end submodule sub_m3c4
"""
    machine, cursor, lexical_scope = _ast_machine(src)
    completed = UnitKernel().parse_program_file(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    units = machine.project_completed_result(completed[0])
    assert len(units) == 2
    mod, submod = units
    assert isinstance(mod, Module) and mod.name == "m_m3c4"
    assert isinstance(submod, Submodule) and submod.name == "sub_m3c4"
    assert submod.ancestor_module == "m_m3c4"
    assert len(submod.contains) == 1
    assert any(isinstance(s, TypeDeclaration) and s.name == "base_t" and len(s.bindings) == 1 for s in mod.body)
    child_td = next(s for s in mod.body if isinstance(s, TypeDeclaration) and s.name == "child_t")
    assert child_td.extends == "base_t"
    assert any(isinstance(s, InterfaceBlock) and s.name == "gen" and "base_work" in s.module_procedures for s in mod.body)
    assert any(isinstance(s, Declaration) and "PARAMETER" in s.attributes and len(s.variables) == 2 for s in mod.body)

    bw = mod.contains[0]
    assert isinstance(bw, Subroutine) and bw.name == "base_work"
    assert any(isinstance(s, SelectType) and s.name == "p" and len(s.branches) == 1 and len(s.default_body) == 1 for s in bw.body)
    assert any(isinstance(s, ForallConstruct) and len(s.indices) == 1 for s in bw.body)
    assert any(isinstance(s, DoLoop) for s in bw.body)

    se = mod.contains[1]
    assert isinstance(se, Subroutine)
    assert any(isinstance(s, Subroutine) and s.is_entry and s.name == "ent_e" for s in se.body)

    # Guarded #ifdef around TYPE / FORALL
    gsrc = """\
program g_m3c4
  integer :: i, a(4)
#ifdef ALT
  forall (i = 1:4)
    a(i) = 1
  end forall
#else
  forall (i = 1:4)
    a(i) = 2
  end forall
#endif
end program g_m3c4
"""
    gm, gc, gsc = _canonical_machine(tmp_path, gsrc)
    gcomp = UnitKernel().parse_program_file(gm, gc, gsc, gm.guards.true())
    assert len(gcomp) == 1


def test_unit_kernel_m4a_alt_return_spaced_goto_cray_pointer_do_concurrent() -> None:
    """CALL *label alternate returns, spaced GO TO, Cray POINTER, and DO CONCURRENT loop control."""
    from src.ast_nodes import Call, DoLoop, Goto, Program

    src = """\
program m4a_test
  integer :: i, a(5), tar(4)
  pointer (p, tar(4))
  call sub(i, *10, *20)
  if (i > 0) go to 10
  go to 20
10 do concurrent (i = 1:5:2)
    a(i) = i
  end do
20 continue
end program m4a_test
"""
    machine, cursor, lexical_scope = _ast_machine(src)
    completed = UnitKernel().parse_program_file(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    units = machine.project_completed_result(completed[0])
    assert len(units) == 1
    prog = units[0]
    assert isinstance(prog, Program)
    c_stmt = next(s for s in prog.body if isinstance(s, Call))
    assert c_stmt.name == "sub"
    assert c_stmt.alternate_return_labels == [10, 20]
    assert len(c_stmt.args) == 1
    assert any(isinstance(s, Goto) and s.target_label == 20 for s in prog.body)
    d_stmt = next(s for s in prog.body if isinstance(s, DoLoop))
    assert d_stmt.var_name == "i"
    assert d_stmt.start is not None and d_stmt.end is not None and d_stmt.step is not None
    cray = next(s for s in prog.body if isinstance(s, dict) and s.get("__type__") == "PointerStmt")
    assert cray["pairs"][0]["pointer"] == "p"
    assert cray["pairs"][0]["pointee"] == "tar"
    assert len(cray["pairs"][0]["dims"]) == 1
