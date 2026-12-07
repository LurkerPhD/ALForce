"""Unit tests for parser per-unit state and unfurled selector syntax.

``_param_values`` / ``_namelist_groups`` / ``_pending_decls`` are
parser-internal, unit-scoped state. They must be reset at every top-level
unit boundary. CHARACTER length selectors remain syntax in the parser and
are resolved by the later semantic pass; a multi-block COMMON that is the
last statement of unit A must not leak into unit B's body.
"""

from alforce.lexer.lexer import tokenize
from alforce.parser.parser import FortranParser


def _parse(src, free_format=False):
    p = FortranParser(tokenize(src, source_file="t.f",
                               free_format=free_format))
    ast = p.parse()
    return p, ast


def _declarations_of(unit):
    """Return (var_type, char_len or common_name) pairs of declarations."""
    out = []
    for s in getattr(unit, "body", []):
        vt = getattr(s, "var_type", "")
        if vt == "CHARACTER":
            out.append(("CHARACTER", getattr(s, "length", 0)))
        elif vt == "COMMON":
            out.append(("COMMON", getattr(s, "common_name", "")))
    return out


def test_character_length_parameter_names_remain_unfolded_per_unit():
    # Each unit writes CHARACTER*(N) while its own PARAMETER declaration is
    # elsewhere in the unit. R1 preserves the selector syntax and leaves the
    # value unresolved here; the R3 length-resolution consumer must establish
    # the semantic value. The parser must not use its PARAMETER cache to fold
    # either occurrence while producing the AST.
    src = """      subroutine unit_a
      parameter (n = 3)
      character*(n) sa
      end
      subroutine unit_b
      character*(n) sb
      parameter (n = 8)
      end
"""
    _, ast = _parse(src)
    assert len(ast) == 2, f"expected 2 units, got {len(ast)}"
    a_decls = _declarations_of(ast[0])
    b_decls = _declarations_of(ast[1])
    a_chars = [ln for vt, ln in a_decls if vt == "CHARACTER"]
    assert a_chars == [0], f"unit_a CHARACTER length was folded: {a_chars}"
    b_chars = [ln for vt, ln in b_decls if vt == "CHARACTER"]
    assert b_chars == [0], f"unit_b CHARACTER length was folded: {b_chars}"
    for unit in ast:
        char_decls = [s for s in unit.body
                      if getattr(s, "var_type", "") == "CHARACTER"]
        assert char_decls, "expected CHARACTER declaration"
        assert getattr(char_decls[0], "length_name", "") == "n", \
            "CHARACTER length symbol must be preserved for R3 resolution"


def test_pending_common_drained_into_own_unit():
    # The second block of a multi-block COMMON is stored in _pending_decls
    # and drained by the next statement.  When the COMMON is the unit's
    # LAST statement, the pending decl must be flushed into THAT unit's
    # body (via the END handler), never into the next unit.
    src = """      subroutine unit_a
      integer j, m
      common /y/ j /w/ m
      end
      subroutine unit_b
      integer k
      k = 7
      end
"""
    _, ast = _parse(src)
    assert len(ast) == 2, f"expected 2 units, got {len(ast)}"
    a_commons = [cn for vt, cn in _declarations_of(ast[0]) if vt == "COMMON"]
    b_commons = [cn for vt, cn in _declarations_of(ast[1]) if vt == "COMMON"]
    assert a_commons == ["y", "w"], f"unit_a COMMON blocks wrong: {a_commons}"
    assert b_commons == [], f"unit_b leaked COMMON blocks: {b_commons}"


def test_a_top_level_cpp_directive_does_not_open_an_implied_program():
    """A cpp directive is not a statement, so it starts no unit.

    LAPACK's 64-bit build prepends ``#include "lapack_64.h"`` to a file whose
    next line is ``INTEGER FUNCTION ILADIAG(...)``.  Parsed as a statement,
    the directive opened an implied program and the FUNCTION header became a
    malformed DECLARATION named ``functionILADIAG`` — so every unit in the
    file degraded to ``implied_program`` and every declaration was lost
    (``error[H007]``).  The directive belongs to the unit that follows, and
    the unit keeps its own name and its header.
    """
    src = '#include "lapack_64.h"\n' \
          "      INTEGER FUNCTION ILADIAG( DIAG )\n" \
          "      CHARACTER DIAG\n" \
          "      ILADIAG = 1\n" \
          "      RETURN\n" \
          "      END\n"
    _p, ast = _parse(src)
    assert len(ast) == 1, f"expected 1 unit, got {len(ast)}"
    assert ast[0].name == "ILADIAG", (
        f"the FUNCTION header was lost; unit is {ast[0].name!r}")
    # The directive is carried, ahead of the body it belongs to.
    assert [type(s).__name__ for s in ast[0].body[:1]] == ["CppDirective"], (
        "the leading directive was dropped instead of attached to the unit")


def test_a_directive_before_a_type_block_does_not_crash_the_parser():
    """A top-level derived-type block is the one unit that keeps no ``body``.

    ``_flush_directives`` attaches the buffered directives to the unit that
    just parsed, assuming it has one.  A ``TYPE :: ... END TYPE`` is a unit
    whose members live under ``members`` instead, so a file that opens with a
    directive and whose first unit is a type block raised
    ``AttributeError: 'TypeDeclaration' object has no attribute 'body'`` — a
    crash on input the parser otherwise handles, found by ``mypy`` narrowing
    ``units`` to the node type rather than trusting the annotation.

    The directives must still be carried, not dropped: the ``#define``\\ s a
    following unit depends on are the reason the buffer exists.
    """
    src = '#include "types.h"\n' \
          "      TYPE :: point\n" \
          "        INTEGER :: x\n" \
          "      END TYPE\n" \
          "      PROGRAM p\n" \
          "      END\n"
    _p, ast = _parse(src)
    assert [type(u).__name__ for u in ast[:2]] == [
        "TypeDeclaration", "Program"], (
        f"units were not parsed as declared; got "
        f"{[type(u).__name__ for u in ast]}")
    # A type block cannot hold them (its `members` are struct FIELDS), so the
    # directive stays buffered and reaches the next unit that can.
    assert [type(s).__name__ for s in ast[1].body[:1]] == ["CppDirective"], (
        "the leading directive was dropped instead of carried to a unit")


def _parse_guarded_unit_source(source):
    from alforce.hir.source_event_builder import build_source_event_file, token_dag_from_source_file
    from alforce.parser.guarded import parse_token_dag

    path = "/src/unit-contracts.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))
    return parse_token_dag(dag, source_path=path, free_format=True).items


def test_conditional_declarations_keep_each_kind_of_dimension_and_share_execution_suffix():
    from alforce.parser.guarded import GuardedSyntaxChoice

    unit, = _parse_guarded_unit_source("""subroutine f(a,b,c,d,e,n)
integer :: n
#ifdef INTEGER_MODE
integer, dimension(2:, :) :: a
integer :: b(2:n,3:*)
integer :: c(:,4:)
character(len=*), dimension(:) :: d
integer :: e(n+1,2:n+2)
#else
real, dimension(2:, :) :: a
real :: b(2:n,3:*)
real :: c(:,4:)
character(len=*), dimension(:) :: d
real :: e(n+1,2:n+2)
#endif
n=3
end subroutine
""")
    control, choice, assignment = unit.body
    assert control.variables[0].name == "n"
    assert isinstance(choice, GuardedSyntaxChoice)
    for arm, category in zip(choice.alternatives, ("INTEGER", "REAL"), strict=True):
        a, b, c, d, e = arm.items
        assert [node.var_type for node in arm.items] == [category, category, category, "CHARACTER", category]
        assert [node.variables[0].name for node in arm.items] == ["a", "b", "c", "d", "e"]
        assert a.dimension == a.variables[0].dimension == [[2, ":"], [":"]]
        assert b.variables[0].dimension == [[2, "n"], [3, "*"]]
        assert c.variables[0].dimension == [[":"], [4, ":"]]
        assert d.variables[0].dimension == [[":"]]
        [first], [lower, second] = e.variables[0].dimension
        assert lower == 2
        for expr, offset in [(first, 1), (second, 2)]:
            assert (expr.left.name, expr.op, expr.right.value) == ("n", "+", offset)
    assert assignment.target.name == "n" and assignment.value.value == 3


def test_module_specification_keeps_generic_use_renames_and_type_binding_parts():
    module, = _parse_guarded_unit_source("""module table
use, intrinsic :: iso_c_binding, only: local_int => c_int, c_ptr
use, non_intrinsic :: ops, operator(.mix.) => operator(.fuse.)
use other, only: assignment(=)
implicit none
private
public :: record
type, extends(base), public :: record
  integer :: coord(2)
  character(len=4) :: label = 'cell'
contains
  procedure, nopass :: apply => proc
  generic :: operator(+) => apply
  final :: finish
end type record
end module table
""")
    intrinsic, ordinary, assignment, implicit, private, public, record = module.body
    assert intrinsic.module_name == "ISO_C_BINDING" and intrinsic.module_nature == "INTRINSIC"
    assert intrinsic.only_flag and intrinsic.rename_pairs == [("local_int", "c_int"), ("c_ptr", "c_ptr")]
    assert ordinary.module_name == "OPS" and ordinary.module_nature == "NON_INTRINSIC"
    assert not ordinary.only_flag and ordinary.rename_pairs == [("operator(.mix.)", "operator(.fuse.)")]
    assert assignment.only_flag and assignment.rename_pairs == [("assignment(=)", "assignment(=)")]
    assert implicit.var_type == "IMPLICIT" and implicit.implicit_rules == {}
    assert private.access == "PRIVATE" and private.names == []
    assert public.access == "PUBLIC" and public.names == ["RECORD"]
    assert record.name == "RECORD" and record.extends == "base" and record.access == "public"
    assert [(mem.name, mem.var_type) for mem in record.members] == [("coord", "INTEGER"), ("label", "CHARACTER")]
    specific, generic = record.bindings
    assert specific.name == "apply" and specific.target == "proc" and specific.nopass
    assert generic.name == "operator(+)" and generic.generics == ["apply"]
    assert record.finals == ["finish"]


def test_module_procedure_implementation_inherits_the_interface_and_keeps_its_own_body():
    module, parent, submodule = _parse_guarded_unit_source("""module ops
interface
  module function compute(x) result(r)
    integer, intent(in) :: x
    integer :: r
  end function
end interface
end module ops
submodule (ops) parent
end submodule parent
submodule (ops:parent) implementation
contains
  module procedure compute
    r = x + 1
  end procedure compute
end submodule implementation
""")
    assert module.name == submodule.ancestor_module == "ops"
    assert parent.name == submodule.parent_submodule == "parent"
    assert submodule.name == "implementation"
    compute, = submodule.contains
    assert compute.name == "compute" and compute.result_name == "r"
    assert compute.params == [{"type": "variable", "name": "X"}]
    arg, returned, assignment = compute.body
    assert arg.attributes == ["INTENT(IN)"] and arg.variables[0].name == "x"
    assert returned.var_type == "INTEGER" and returned.variables[0].name == "r"
    assert assignment.target.name == "r"
    assert (assignment.value.left.name, assignment.value.op, assignment.value.right.value) == ("x", "+", 1)


def test_block_data_preserves_storage_associations_and_keeps_namelist_in_the_next_unit():
    block, routine = _parse_guarded_unit_source("""block data defaults
integer :: x(3), alias, y
common /first/ x /second/ y
equivalence (x(2), alias)
data x /1,2,3/, y /4/
end block data defaults
subroutine inspect(x,y)
integer :: x,y
namelist /cfg/ x,y
end subroutine inspect
""")
    assert block.name == "defaults" and routine.name == "inspect"
    declaration, first, second, equivalence, data = block.body
    assert declaration.variables[0].name == "x" and declaration.variables[0].dimension == [[3]]
    assert [(stmt.common_name, stmt.variables[0].name) for stmt in (first, second)] == [
        ("first", "x"), ("second", "y"),
    ]
    assert equivalence["__type__"] == "Equivalence"
    [[array_element, scalar]] = equivalence["groups"]
    assert array_element["name"] == "x" and [idx.value for idx in array_element["indices"]] == [2]
    assert scalar == {"name": "alias", "indices": []}
    assert [var.name for var in data.targets] == ["x", "y"]
    assert [literal.value for literal in data.values] == [1, 2, 3, 4]
    _, namelist = routine.body
    assert namelist.var_type == "NAMELIST" and namelist.common_name == "cfg"
    assert [var.name for var in namelist.variables] == ["x", "y"]


def test_declarations_keep_attributes_kind_deferred_length_and_entity_initializer_separate():
    unit, = _parse_guarded_unit_source("""subroutine headers(a,b,c,n)
integer, intent(in), value :: n
real(kind=8), allocatable, dimension(:,:) :: a,b
character(len=:), allocatable :: c
integer, pointer, contiguous :: p(:) => null()
end subroutine headers
""")
    count, arrays, text, pointer = unit.body
    assert count.variables[0].name == "n" and count.attributes == ["INTENT(IN)", "VALUE"]
    assert arrays.var_type == "REAL" and arrays.kind == 8 and arrays.attributes == ["ALLOCATABLE"]
    assert arrays.dimension == [[":"], [":"]]
    assert [var.name for var in arrays.variables] == ["a", "b"]
    assert all(var.dimension == arrays.dimension for var in arrays.variables)
    assert text.var_type == "CHARACTER" and text.length_deferred
    assert text.variables[0].name == "c" and text.attributes == ["ALLOCATABLE"]
    assert pointer.attributes == ["POINTER", "CONTIGUOUS"] and pointer.dimension == []
    entity, = pointer.variables
    assert entity.name == "p" and entity.dimension == [[":"]]
    assert entity.initial_value.name == "null" and entity.initial_value.args == []
