"""DFTB+ external/xmlf90/charset.f90 — duplicate _f2c_arg_N_value for parenthesized scalar CHARACTER actual.

Provenance:
  - build_dftbplus/f2c_log/baseline.log (2026-12-22 11:13:10):
    external/xmlf90/charset.cpp:132:14: error: conflicting declaration 'auto _f2c_arg_1_value'
    external/xmlf90/charset.cpp:137:10: error: conflicting declaration 'auto _f2c_arg_1_value'
  - benchmark/035-dftbplus/dftbplus/external/xmlf90/charset.f90:184-185
    (subroutine ``setup_xml_charsets``):
      ``initial_name_chars = (lowercase // uppercase // "_:")``
      ``name_chars = initial_name_chars + (digits // ".-")``

Observed failure:
  In ``src/alforce/lowering/_call_slot.py:_slot_parts``, lines 942-948 materialize
  a parenthesized scalar ``CHARACTER`` actual into
  ``f2c::fstring_dyn _f2c_arg_<N>_value = f2c::fstring_dyn(f2c::char_value(<expr>));``
  and rebind ``expr`` to ``CppVariableRef(name="_f2c_arg_<N>_value")``.
  Execution then falls through to a separate ``if binding.parenthesized:`` at
  lines 1181-1185, which redeclares the exact same ``_f2c_arg_<N>_value`` in the
  same block or lambda scope as
  ``auto _f2c_arg_<N>_value = f2c::value_of(_f2c_arg_<N>_value);``.

  Not a recent regression: both ``if`` blocks originated in ``bound_call.py``
  (24e53de69) and were split verbatim into ``_call_slot.py`` (1655d7c62,
  moved to ``src/alforce/lowering/_call_slot.py`` in be0bc9702).

A parenthesized scalar CHARACTER actual must not emit conflicting
``_f2c_arg_<N>_value`` declarations or self-initialize it via ``f2c::value_of``.
"""

from __future__ import annotations

import re
from pathlib import Path

from alforce.cpp_ir.emitter import CppEmitter
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

_DECL_RE = re.compile(
    r"^\s*(?:const\s+)?(?:auto|f2c::[\w:<>]+)\s+(_f2c_arg_\d+_value)\s*="
)
_SELF_INIT_RE = re.compile(
    r"\b(_f2c_arg_\d+_value)\s*=\s*f2c::value_of\(\s*\1\s*\)"
)

_DEFINED_ASSIGN_SOURCE = """\
module gap_paren_char_assign_mod
  implicit none
  type :: box_t
    integer :: n
  end type box_t
  interface assignment(=)
    module procedure set_str
  end interface
  character(len=*), parameter :: a = "ab", b = "cd"
contains
  subroutine set_str(dst, str)
    type(box_t), intent(out) :: dst
    character(len=*), intent(in) :: str
    dst%n = len_trim(str)
  end subroutine set_str

  subroutine run_assign(x)
    type(box_t), intent(out) :: x
    x = (a // b // "e")
  end subroutine run_assign
end module gap_paren_char_assign_mod
"""

_DEFINED_OP_SOURCE = """\
module gap_paren_char_op_mod
  implicit none
  type :: box_t
    integer :: n
  end type box_t
  interface operator(+)
    module procedure add_str
  end interface
  character(len=*), parameter :: a = "ab"
contains
  function add_str(src, str) result(res)
    type(box_t), intent(in) :: src
    character(len=*), intent(in) :: str
    type(box_t) :: res
    res%n = src%n + len_trim(str)
  end function add_str

  subroutine run_op(x, y)
    type(box_t), intent(in) :: x
    type(box_t), intent(out) :: y
    y = x + (a // "f")
  end subroutine run_op
end module gap_paren_char_op_mod
"""

_PLAIN_CALL_SOURCE = """\
module gap_paren_char_call_mod
  implicit none
contains
  subroutine take_str(str, n)
    character(len=*), intent(in) :: str
    integer, intent(out) :: n
    n = len_trim(str)
  end subroutine take_str

  subroutine run_call(s, n)
    character(len=*), intent(in) :: s
    integer, intent(out) :: n
    call take_str((s), n)
  end subroutine run_call
end module gap_paren_char_call_mod
"""


def _emit_cpp(tmp_path: Path, filename: str, source: str) -> str:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, list(res.diagnostics.errors())
    emitter = CppEmitter()
    return "\n".join(str(emitter.emit_translation_unit(tu)) for tu in ctx.cpp_program)


def _assert_no_arg_value_redecl(cpp: str) -> None:
    self_init = _SELF_INIT_RE.findall(cpp)
    assert not self_init, f"self-initialized _f2c_arg_*_value: {self_init}\n{cpp}"

    scopes: list[set[str]] = [set()]
    duplicates: list[str] = []
    for line in cpp.splitlines():
        match = _DECL_RE.match(line)
        if match:
            name = match.group(1)
            if name in scopes[-1]:
                duplicates.append(name)
            scopes[-1].add(name)
        for ch in line:
            if ch == "{":
                scopes.append(set())
            elif ch == "}" and len(scopes) > 1:
                scopes.pop()
    assert not duplicates, f"conflicting declarations in same scope: {duplicates}\n{cpp}"


def test_defined_assign_paren_char_arg_no_redecl(tmp_path: Path) -> None:
    cpp = _emit_cpp(tmp_path, "gap_paren_char_assign.f90", _DEFINED_ASSIGN_SOURCE)
    assert "set_str" in cpp
    _assert_no_arg_value_redecl(cpp)


def test_defined_operator_paren_char_arg_no_redecl(tmp_path: Path) -> None:
    cpp = _emit_cpp(tmp_path, "gap_paren_char_op.f90", _DEFINED_OP_SOURCE)
    assert "add_str" in cpp
    _assert_no_arg_value_redecl(cpp)


def test_subroutine_call_paren_char_dummy_no_redecl(tmp_path: Path) -> None:
    cpp = _emit_cpp(tmp_path, "gap_paren_char_call.f90", _PLAIN_CALL_SOURCE)
    assert "take_str" in cpp
    assert "f2c::char_value(" in cpp
    _assert_no_arg_value_redecl(cpp)
