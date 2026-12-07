"""Contract tests for the unified iterative UnitKernel (M3.c.1)."""

from __future__ import annotations
import pytest

from alforce.ast_nodes import (
    BlockData,
    Declaration,
    Function,
    IfBlock,
    Module,
    Program,
    Subroutine,
    UseStmt,
)
from alforce.hir.guards import GuardArena
from alforce.hir.source_event_builder import build_source_event_bundle, token_dag_from_source_bundle
from alforce.lexer.lexer import FortranLexer
from alforce.parser.production_cursor import AstOnlyTokenInput, BranchCursor, ProductionCursor
from alforce.parser.production_machine import (
    ActivationAnchor,
    FrameTable,
    MachineScopeRef,
    MachineStackTable,
    ParserScopeKind,
    ParserScopeTable,
    ProductionMachine,
)
from alforce.parser.production_values import (
    StatementProductionResult,
    StatementResultKind,
    SyntaxChoice,
    syntax_field,
)
from alforce.parser.source_cursor_adapter import build_canonical_source_input
from alforce.parser.unit_kernel import UnitKernel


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
    assert any(isinstance(s, UseStmt) and s.module_name == "M_DEFS" and s.only_flag for s in prog.body)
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
    from alforce.ast_nodes import DataStmt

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
    from alforce.ast_nodes import Allocate, Format, IoStatement, OmpDirective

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
    from alforce.ast_nodes import (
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
    from alforce.ast_nodes import Call, DoLoop, Goto, Program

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


def _parse_declaration(text):
    machine, cursor, scope = _ast_machine(text + "\n")
    (item,) = UnitKernel().parse_declaration(machine, cursor, scope, machine.guards.true())
    return machine.project_completed_result(item)


@pytest.mark.parametrize(("statement", "attribute"), [
    ("intent (in) :: argument", "INTENT(IN)"),
    ("intent (out) :: argument", "INTENT(OUT)"),
    ("intent (inout) :: argument", "INTENT(INOUT)"),
    ("intent (in out) argument", "INTENT(INOUT)"),
    ("optional :: argument", "OPTIONAL"),
    ("contiguous :: argument", "CONTIGUOUS"),
    ("volatile :: argument", "VOLATILE"),
    ("asynchronous :: argument", "ASYNCHRONOUS"),
])
def test_standalone_specification_preserves_attribute_and_entity(statement, attribute):
    decl = _parse_declaration(statement)

    assert isinstance(decl, Declaration)
    assert decl.attributes == [attribute]
    variable, = decl.variables
    assert variable.name == "argument"
    assert variable.initial_value is None


def test_declaration_keeps_each_bound_and_the_deferred_character_selector():
    decl = _parse_declaration("integer :: a(2:), b(:, :), c(1:*)")
    assert [v.name for v in decl.variables] == ["a", "b", "c"]
    assert [
        [[getattr(bound, "value", bound) for bound in dim] for dim in v.dimension]
        for v in decl.variables
    ] == [[[2, ":"]], [[":"], [":"]], [[1, "*"]]]
    assert all(var.fortran_type.is_array for var in decl.variables)

    char = _parse_declaration("character(len=:), allocatable :: text")
    assert char.var_type == "CHARACTER" and char.length_deferred
    assert char.attributes == ["ALLOCATABLE"]
    assert char.variables[0].fortran_type.deferred


def test_declaration_retains_inquiry_and_procedure_interface_and_null_target():
    inquiry = _parse_declaration("integer(kind=kind(seed)) :: copy")
    assert inquiry.var_type == "INTEGER"
    assert inquiry.kind_inquiry == "KIND" and inquiry.kind_name == "seed"
    assert inquiry.variables[0].name == "copy"

    procedure = _parse_declaration("procedure(iface), pointer, optional :: fn")
    assert procedure.var_type == "PROCEDURE"
    assert procedure.attributes == ["PROCEDURE(iface)", "POINTER", "OPTIONAL"]
    assert procedure.variables[0].name == "fn"

    pointer = _parse_declaration("integer, pointer :: ptr => null()")
    assert pointer.attributes == ["POINTER"]
    initialization = pointer.variables[0].initial_value
    assert initialization.name == "null" and initialization.args == []


def test_equivalence_distinguishes_subscript_lists_from_open_substrings():
    decl = _parse_declaration(
        "equivalence (arr(-1,1+2), peer(4)), (text(2+1:), other(:5))",
    )
    assert decl["__type__"] == "Equivalence"
    array_group, string_group = decl["groups"]
    arr, peer = array_group
    neg, plus = arr["indices"]
    assert arr["name"] == "arr" and peer["name"] == "peer"
    assert neg.op == "-" and neg.operand.value == 1
    assert plus.op == "+" and (plus.left.value, plus.right.value) == (1, 2)
    assert [i.value for i in peer["indices"]] == [4]
    text, other = string_group
    assert text["name"] == "text" and other["name"] == "other"
    assert text["indices"] == other["indices"] == []
    lower = text["substr_start"]
    assert lower.op == "+" and (lower.left.value, lower.right.value) == (2, 1)
    assert text["substr_end"] is None and other["substr_start"] is None
    assert other["substr_end"].value == 5


@pytest.mark.parametrize(("statement", "message"), [
    ("equivalence (a(1 [), b)", "unexpected token in EQUIVALENCE subscript list"),
    ("equivalence (+, b)", "unexpected token in EQUIVALENCE group"),
    ("real, intent(something) :: r", "expected INTENT specification"),
])
def test_malformed_declaration_reports_its_syntax_context(statement, message):
    with pytest.raises(ValueError, match=message):
        _parse_declaration(statement)


def test_data_keeps_named_repeat_for_semantic_resolution_and_expands_numeric_repeat():
    from alforce.ast_nodes import DataStmt

    data = _parse_declaration("data a /repeats*9/, b /2*5/")
    assert isinstance(data, DataStmt)
    assert [target.name for target in data.targets] == ["a", "b"]
    assert data.target_groups == [1, 1] and data.value_groups == [1, 2]
    repeated, *numeric = data.values
    assert repeated["__type__"] == "DataRepeatCount" and repeated["count_name"] == "repeats"
    assert repeated["value"].value == 9
    assert [value.value for value in numeric] == [5, 5]


def test_enum_auto_values_follow_the_preceding_explicit_value():
    machine, cursor, scope = _ast_machine(
        "module enum_mod\n"
        "  enum, bind(c)\n"
        "    enumerator :: first=-4, second\n"
        "    enumerator :: third=7, fourth\n"
        "  end enum\n"
        "end module\n",
    )
    (item,) = UnitKernel().parse_program_file(machine, cursor, scope, machine.guards.true())
    (module,) = machine.project_completed_result(item)
    (decl,) = module.body
    assert decl.var_type == "INTEGER" and decl.attributes == ["PARAMETER"]
    assert [v.name for v in decl.variables] == ["first", "second", "third", "fourth"]
    first, *rest = [v.initial_value for v in decl.variables]
    assert first.op == "-" and first.operand.value == 4
    assert [int(value.value) for value in rest] == [-3, 7, 8]


@pytest.mark.parametrize(("statement", "module", "nature", "only", "renames"), [
    ("use, intrinsic :: iso_c_binding, only: external_int=>c_int",
     "ISO_C_BINDING", "INTRINSIC", True, [("external_int", "c_int")]),
    ("use, non_intrinsic :: tools, local=>remote",
     "TOOLS", "NON_INTRINSIC", False, [("local", "remote")]),
    ("use tools, only:", "TOOLS", "", True, []),
])
def test_use_preserves_module_nature_empty_only_and_rename_direction(statement, module, nature, only, renames):
    use = _parse_declaration(statement)
    assert isinstance(use, UseStmt)
    assert (use.module_name, use.module_nature, use.only_flag, use.rename_pairs) == (
        module, nature, only, renames,
    )


def test_implicit_letter_ranges_keep_their_kind_and_include_both_endpoints():
    none = _parse_declaration("implicit none")
    assert none.var_type == "IMPLICIT" and none.implicit_rules == {}

    rules = _parse_declaration("implicit real*8 (a-h,o-z), complex (i-n)")
    assert rules.var_type == "IMPLICIT"
    assert rules.implicit_rules == {
        char: ["COMPLEX", 0] if "i" <= char <= "n" else ["REAL", 8]
        for char in "abcdefghijklmnopqrstuvwxyz"
    }


@pytest.mark.parametrize(("statement", "category", "variable"), [
    ("double precision :: v(2)", "DOUBLE PRECISION", "v"),
    ("double precision v", "DOUBLE PRECISION", "v"),
    ("double complex :: w", "DOUBLE COMPLEX", "w"),
    ("type(cell) :: data", "TYPE(cell)", "data"),
])
def test_legacy_and_explicit_declarations_preserve_complete_type_and_variable_names(statement, category, variable):
    decl = _parse_declaration(statement)
    assert decl.var_type == category
    only, = decl.variables
    assert only.name == variable and only.fortran_type.base == category
    if "(2)" in statement:
        assert only.dimension[0][0].value == 2


@pytest.mark.parametrize("double_colon", [":: ", ""])
def test_character_entity_length_overrides_header_length_for_only_that_entity(double_colon):
    decl = _parse_declaration(f"character*3 {double_colon}s*7, t")
    assert decl.var_type == "CHARACTER" and decl.length_specified and decl.length == 3
    assert [(var.name, var.char_len, var.fortran_type.length) for var in decl.variables] == [
        ("s", 7, 7), ("t", 3, 3),
    ]


def test_len_inquiry_spaced_intent_and_language_binding_survive_declaration_projection():
    length = _parse_declaration("character(len=len(seed)) :: copy")
    assert length.length_inquiry and length.length_name == "seed"
    assert length.variables[0].name == "copy"

    intent = _parse_declaration("real, intent (in out) :: r")
    assert intent.var_type == "REAL" and intent.attributes == ["INTENT(INOUT)"]
    assert intent.variables[0].name == "r"

    bound = _parse_declaration("integer, bind(c) :: global")
    assert bound.var_type == "INTEGER" and bound.attributes == ["BIND(C)"]
    assert bound.variables[0].name == "global"


@pytest.mark.parametrize(("statement", "message"), [
    ("type(+) :: data", "unexpected token in derived type spec"),
    ("real, intent :: r", "expected '\\(' after INTENT"),
    ("real, intent(in ] :: r", "expected '\\)' after INTENT specification"),
])
def test_declaration_reports_malformed_type_and_attribute_delimiters(statement, message):
    with pytest.raises(ValueError, match=message):
        _parse_declaration(statement)


def test_parse_unit_leaves_the_next_unit_header_for_its_caller():
    machine, cursor, scope = _ast_machine(
        "subroutine first(n)\n"
        "  return\n"
        "end subroutine first\n"
        "subroutine second()\n"
        "end subroutine second\n",
    )
    kernel = UnitKernel()
    (first_item,) = kernel.parse_unit(machine, cursor, scope, machine.guards.true())
    first = machine.project_completed_result(first_item)
    assert isinstance(first, Subroutine) and first.name == "first"
    assert first.params == [{"type": "variable", "name": "N"}]
    assert first.body[0].node_type.name == "RETURN"

    (second_item,) = kernel.parse_unit(machine, first_item.cursor, scope, machine.guards.true())
    second = machine.project_completed_result(second_item)
    assert isinstance(second, Subroutine) and second.name == "second"
    assert second.params == []


def _parse_unit_file(text):
    machine, cursor, scope = _ast_machine(text)
    (item,) = UnitKernel().parse_program_file(machine, cursor, scope, machine.guards.true())
    return machine.project_completed_result(item)


def test_derived_type_components_and_procedure_bindings_keep_distinct_ownership():
    (module,) = _parse_unit_file(
        """module records
type, abstract :: base
  private
  integer, dimension(0:2) :: groups = 3
  character*3 :: tag
  double complex :: phasor
contains
  procedure(worker), deferred :: work
  procedure, non_overridable :: clear => reset
  procedure :: add
  generic, public :: operator(+) => add
  final :: finish, finish_array
end type base
type, abstract, extends(base) :: derived
  class(base), allocatable :: child(:)
  procedure(worker), pointer, nopass :: callback => null()
end type derived
end module records
"""
    )
    base, derived = module.body
    assert (base.name, derived.name, derived.extends) == ("base", "derived", "base")
    groups, tag, phasor = base.members
    assert (groups.name, groups.var_type) == ("groups", "INTEGER")
    assert [[bound.value for bound in dimension] for dimension in groups.dimension] == [[0, 2]]
    assert groups.initial_value.value == 3
    assert (tag.name, tag.var_type, tag.char_len) == ("tag", "CHARACTER", 3)
    assert (phasor.name, phasor.var_type) == ("phasor", "DOUBLE COMPLEX")

    work, clear, add, operation = base.bindings
    assert (work.name, work.iface, work.deferred) == ("work", "worker", True)
    assert (clear.name, clear.target, clear.non_overridable) == ("clear", "reset", True)
    assert (add.name, add.target) == ("add", "add")
    assert (operation.name, operation.generics) == ("operator(+)", ["add"])
    assert base.finals == ["finish", "finish_array"]

    child, callback = derived.members
    assert child.name == "child" and child.var_type == "TYPE(base)"
    assert child.is_polymorphic and child.is_allocatable and not child.is_pointer
    assert child.dimension == [[":"]]
    assert callback.name == "callback" and callback.var_type == "PROCEDURE(worker)"
    assert callback.is_pointer and callback.nopass and not callback.is_allocatable
    assert callback.initial_value.name == "null" and callback.initial_value.args == []


def test_legacy_structure_member_kind_and_record_reference_share_the_declared_tag():
    from alforce.ast_nodes import StructureDeclaration

    (unit,) = _parse_unit_file(
        """subroutine legacy()
  structure /header/
    integer*2 count
  end structure
  record /header/ row
end subroutine
"""
    )
    structure, record = unit.body
    assert isinstance(structure, StructureDeclaration) and structure.name == "header"
    (count,) = structure.members
    assert (count.name, count.var_type, count.kind) == ("count", "INTEGER", 2)
    assert record.var_type == "TYPE(header)"
    assert [v.name for v in record.variables] == ["row"]


@pytest.mark.parametrize(("body", "message"), [
    ("type :: bad\n integer :: +\nend type\nend module\n", "unexpected token in TYPE member list"),
    ("type :: short\ncontains\n procedure :: tick\n", "unclosed TYPE CONTAINS short at EOF"),
])
def test_derived_type_errors_identify_the_incomplete_production(body, message):
    with pytest.raises(ValueError, match=message):
        _parse_unit_file("module records\n" + body)


def _dimension_cursor(text):
    from alforce.lexer.lexer import TokenKind

    tokens = tuple(token for token in FortranLexer(text, free_format=True).tokenize()
                   if token.kind not in (TokenKind.EOL, TokenKind.EOF))
    return ProductionCursor(AstOnlyTokenInput(tokens, "dimension-fragment.f90"))


@pytest.mark.parametrize(
    "dimensions,expected",
    [
        ("2,3)", [2, 3]),
        ("0:3,1:2)", [[0, 3], [1, 2]]),
        (":,:)", [":", ":"]),
        ("0:,2:)", [[0, ":"], [2, ":"]]),
        ("2,*)", [2, "*"]),
        ("2,0:*)", [2, [0, "*"]]),
    ],
)
def test_simple_dimension_scan_keeps_bound_forms_and_following_token(dimensions, expected):
    from alforce.parser.syntax_projection import project_syntax
    from alforce.parser.unit_kernel import _try_read_simple_dims

    cursor = BranchCursor(_dimension_cursor(dimensions + " next"))

    results, following = _try_read_simple_dims(cursor)
    projected = [project_syntax(dimension) for dimension in results]

    def plain(value):
        if isinstance(value, list):
            return [plain(bound) for bound in value]
        return getattr(value, "value", value)

    assert [plain(value) for value in projected] == expected
    assert following.peek().value == "next"
    assert cursor.current.position == 0


@pytest.mark.parametrize(
    "branch,suffix,expected",
    [(":", ",:) next", [":", ":"]), ("*", ") next", ["*"]), (":", "*) next", [[1, "*"]])],
)
def test_dimension_scan_preserves_suffix_across_a_return_edge(branch, suffix, expected):
    from alforce.parser.production_cursor import CursorReturn
    from alforce.parser.syntax_projection import project_syntax
    from alforce.parser.unit_kernel import _try_read_simple_dims

    cursor = BranchCursor(_dimension_cursor(branch), CursorReturn(_dimension_cursor(suffix)))
    dimensions, following = _try_read_simple_dims(cursor)

    assert [project_syntax(value) for value in dimensions] == expected
    assert following.returns is None
    assert following.peek().value == "next"
    assert cursor.peek().value == branch


@pytest.mark.parametrize("fragment", ["", "* invalid", ":(", "2:(", "3 x", "3,"])
def test_dimension_lookahead_leaves_unrecognized_fragment_for_full_parser(fragment):
    from alforce.parser.production_cursor import CursorReturn
    from alforce.parser.unit_kernel import _try_read_simple_dims

    source = _dimension_cursor(fragment)
    for cursor in (BranchCursor(source), BranchCursor(source, CursorReturn(_dimension_cursor("")))):
        initial = cursor.peek()
        assert _try_read_simple_dims(cursor) is None
        assert cursor.peek() == initial
        assert cursor.current.position == 0


@pytest.mark.parametrize("blank_delimiter", ["//", "/ /"])
def test_common_declaration_keeps_named_and_blank_blocks_distinct(blank_delimiter):
    named, blank = _parse_declaration(f"common /part/ left(0:3,-1:2), right {blank_delimiter} centre")

    assert named.var_type == blank.var_type == "COMMON"
    assert (named.common_name, blank.common_name) == ("part", "")
    left, right = named.variables
    centre, = blank.variables
    assert (left.name, right.name, centre.name) == ("left", "right", "centre")
    first, second = left.dimension
    assert [limit.value for limit in first] == [0, 3]
    assert (second[0].op, second[0].operand.value, second[1].value) == ("-", 1, 2)
    assert right.dimension == centre.dimension == []
