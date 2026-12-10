"""Totality guards and runtime behavior tests for callable intrinsic authority."""

from __future__ import annotations

import ast
from pathlib import Path
import re
import subprocess

import pytest

from alforce.intrinsics import (
    BUILTIN_ARG_STRATEGIES,
    BUILTIN_ARG_STRATEGY,
    BUILTIN_RUNTIME_NAME,
    FORTRAN_INTRINSIC_TO_C,
    INTRINSIC_FUNCTION_NAMES,
    INTRINSIC_SUBROUTINE_NAMES,
    runtime_name,
)
from alforce.lowering.bound_stmt import lower_bound_stmt  # noqa: F401
from alforce.pipeline_utils import PipelineError

REPO_ROOT = Path(__file__).resolve().parents[2]
IMPLICIT_ENTITY_PATH = REPO_ROOT / "src" / "alforce" / "passes" / "implicit_entity.py"
OPERATION_PLAN_PATH = REPO_ROOT / "src" / "alforce" / "passes" / "operation_plan.py"
BOUND_STMT_PATH = REPO_ROOT / "src" / "alforce" / "lowering" / "bound_stmt.py"

# Non-callable internal lowering helpers / I/O statement markers in FORTRAN_INTRINSIC_TO_C.
_INTERNAL_OR_IO_STMT_KEYS = frozenset({
    "AC_VALUES", "AC_VALUES_LEN", "ARITH_IF_NEG", "ARITH_IF_ZERO",
    "BACKSPACE", "CHAR_ASSOC", "CHAR_VALUE", "CLOSE",
    "ELEM_SUBSTR", "ELEM_SUBSTR_FROM", "ELEM_SUBSTR_FROM_RANKED",
    "ELEM_SUBSTR_RANKED", "ELEM_SUBSTR_VIEW", "ELEM_SUBSTR_WRITE",
    "ELEM_SUBSTR_WRITE_FLAT", "ENDFILE", "FORTRAN_FLUSH",
    "IDO", "IDO_REF", "INDEX_RANGE", "LBOUND_EXPR",
    "MAX_OPTIONAL", "MIN_OPTIONAL", "NML_MEMBER_OF", "NML_ROWS",
    "OPEN", "PART_REF", "PART_REF_ROWS", "POLY_BINDING_ADDR",
    "POLY_BIND_PTR", "POLY_BIND_PTR_SECTION", "POW",
    "PTR_ARRAY_ACTUAL_ELEMS", "PTR_ARRAY_BIND_PTR_SECTION",
    "PTR_ARRAY_BIND_SECTION", "PTR_ARRAY_BIND_SEC_DESIGNATOR",
    "PTR_ARRAY_BIND_WHOLE", "PTR_ARRAY_VIEW",
    "RAW_ARRAY_SLICE", "RAW_ARRAY_SLICE_WRITE",
    "READ", "REWIND", "SEC_ELIDED", "STOP", "ERROR_STOP",
    "STR_EQ", "STR_GE", "STR_GT", "STR_LE", "STR_LT", "STR_NE",
    "STR_REL_EQ", "STR_REL_GE", "STR_REL_GT", "STR_REL_LE", "STR_REL_LT", "STR_REL_NE",
    "SUBSTRING_FROM_VALUE", "SUBSTRING_VALUE",
    "TO_ARRAY", "VALUE_OF",
    "VECTOR_SUBSCRIPT", "VECTOR_SUBSCRIPT_AT", "VECTOR_SUBSCRIPT_REF",
    "WRITE",
    "_DEFINED_IO_BEGIN", "_DEFINED_IO_END", "_INIT_COMMAND_ARGS",
    "_INQUIRE", "_INQUIRE_FILE", "_INTERNAL_UNIT_NUMBER", "_IO_ITEM_LENGTH",
    "_LISTDIRECTED_CONTINUE", "_LISTDIRECTED_END",
    "_READ_NAMELIST", "_READ_NAMELIST_INTERNAL",
    "_SPRINTF", "_SPRINTF_ARRAY", "_SSCANF", "_SSCANF_ARRAY",
    "_TARGET_OBJECT", "_WRITE_NAMELIST", "_WRITE_NAMELIST_INTERNAL",
})


def _extract_consumed_strategies_in_bound_stmt() -> set[str]:
    """Derive handled ``BUILTIN_ARG_STRATEGY`` string literals from ``bound_stmt.py``."""
    tree = ast.parse(BOUND_STMT_PATH.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            left = node.left
            if isinstance(left, ast.Name) and left.id == "strat":
                for comp in node.comparators:
                    if isinstance(comp, ast.Constant) and isinstance(comp.value, str):
                        found.add(comp.value)
                    elif isinstance(comp, ast.Tuple):
                        for elt in comp.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                found.add(elt.value)
    return found


def test_callable_intrinsic_authority_no_duplicate_sets() -> None:
    """Passes must consume ``intrinsics.py`` instead of private duplicate sets."""
    ie_tree = ast.parse(IMPLICIT_ENTITY_PATH.read_text(encoding="utf-8"))
    op_tree = ast.parse(OPERATION_PLAN_PATH.read_text(encoding="utf-8"))

    ie_assigned = {
        t.id
        for n in ast.walk(ie_tree)
        if isinstance(n, ast.Assign)
        for t in n.targets
        if isinstance(t, ast.Name)
    }
    op_assigned = {
        t.id
        for n in ast.walk(op_tree)
        if isinstance(n, ast.Assign)
        for t in n.targets
        if isinstance(t, ast.Name)
    }
    assert "_SUPPORTED_INTRINSIC_FUNCTIONS" not in ie_assigned
    assert "_SUPPORTED_INTRINSIC_SUBROUTINES" not in ie_assigned
    assert "_INTRINSIC_SUBROUTINES" not in op_assigned


def test_builtin_arg_strategy_totality_four_part_guard() -> None:
    """Four-part totality guard on ``BUILTIN_ARG_STRATEGIES`` and consumers."""
    # 1. Derived from AST of bound_stmt.py
    consumed = _extract_consumed_strategies_in_bound_stmt()
    # 2. Bidirectional: producers == authority == consumers
    assert set(BUILTIN_ARG_STRATEGY.values()) == BUILTIN_ARG_STRATEGIES
    assert consumed == BUILTIN_ARG_STRATEGIES
    # 3. Non-trivial lower bound (5 active strategies)
    assert len(BUILTIN_ARG_STRATEGIES) == 5
    # 4. No stale strategy tags ("deref_string", "flush_special" removed)
    assert "deref_string" not in BUILTIN_ARG_STRATEGIES
    assert "flush_special" not in BUILTIN_ARG_STRATEGIES


def test_callable_intrinsic_sets_totality_and_no_stale_names() -> None:
    """Four-part totality guard on ``INTRINSIC_FUNCTION_NAMES`` and ``INTRINSIC_SUBROUTINE_NAMES``."""
    # Non-trivial lower bounds
    assert len(INTRINSIC_FUNCTION_NAMES) >= 240
    assert len(INTRINSIC_SUBROUTINE_NAMES) >= 34

    # Dual-form & clock intrinsics pinned
    assert "SYSTEM" in INTRINSIC_FUNCTION_NAMES
    assert "SYSTEM" in INTRINSIC_SUBROUTINE_NAMES
    assert {"DATE", "TIME"} <= INTRINSIC_SUBROUTINE_NAMES

    # Bidirectional partition against FORTRAN_INTRINSIC_TO_C
    callable_union = (
        INTRINSIC_FUNCTION_NAMES
        | INTRINSIC_SUBROUTINE_NAMES
        | {"C_F_POINTER", "C_F_PROCPOINTER"}
    )
    uncovered = set(FORTRAN_INTRINSIC_TO_C) - callable_union - _INTERNAL_OR_IO_STMT_KEYS
    assert uncovered == set(), f"FORTRAN_INTRINSIC_TO_C keys missing from callable sets: {uncovered}"

    # No stale names: every lowerable subroutine resolves to a real f2c::/std:: name
    b_subs = {k.upper() for k in BUILTIN_ARG_STRATEGY} | {k.upper() for k in BUILTIN_RUNTIME_NAME}
    for sub in sorted(INTRINSIC_SUBROUTINE_NAMES & (set(FORTRAN_INTRINSIC_TO_C) | b_subs)):
        rt = BUILTIN_RUNTIME_NAME.get(sub.lower()) or runtime_name(sub)
        assert rt.startswith(("f2c::", "std::")), f"stale subroutine {sub!r} -> {rt!r}"


def test_intrinsics_extra_emits_runtime_calls_not_abi_proc() -> None:
    """``intrinsics_extra.f`` must lower DATE/TIME/GETENV/CPU_TIME/SYSTEM to ``f2c::``."""
    from alforce.passes.infrastructure import PassContext
    from alforce.passes.pipeline_def import create_full_pipeline
    from tests.unit._helpers import parse_file_entry

    fsrc = REPO_ROOT / "tests" / "e2e_single" / "intrinsics_extra.f"
    parsed = parse_file_entry({"id": "intrinsics_extra", "path": str(fsrc), "flags": {}}, [str(fsrc.parent)], "ifort")
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "ifort",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [f"{d.code}:{d.message}" for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(fsrc)]["cpp"]
    assert "F2C_ABI_PROC(system)" not in cpp
    assert "F2C_ABI_PROC(date)" not in cpp
    assert "F2C_ABI_PROC(time)" not in cpp
    assert "f2c::date(d)" in cpp
    assert "f2c::time(t)" in cpp
    assert "f2c::system(c)" in cpp


def test_runtime_date_and_time_all_char_shapes_under_fortify(tmp_path: Path) -> None:
    """``f2c::date`` and ``f2c::time`` format dd-Mmm-yy / HH:MM:SS without buffer overflow."""
    src = tmp_path / "rt_dt.cpp"
    src.write_text(
        r'''
#include "runtime/common.h"
#include <iostream>
int main() {
    f2c::fstring<9> d9;
    f2c::fstring<8> t8;
    f2c::fstring<12> d12;
    f2c::date(d9);
    f2c::time(t8);
    f2c::date(f2c::fstring_view(d12.data(), d12.capacity()));
    f2c::fstring<12> sub_buf;
    f2c::time(sub_buf({2, 9}));
    std::cout << d9.to_string() << "\n"
              << t8.to_string() << "\n"
              << std::string(d12.data(), 12) << "\n"
              << std::string(sub_buf({2, 9}).data(), 8) << "\n";
    return 0;
}
''',
        encoding="utf-8",
    )
    exe = tmp_path / "rt_dt"
    subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-O2",
            "-D_FORTIFY_SOURCE=2",
            "-I",
            str(REPO_ROOT / "src" / "alforce"),
            "-I",
            str(REPO_ROOT / "src" / "alforce" / "runtime"),
            str(src),
            "-o",
            str(exe),
        ],
        check=True,
    )
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    lines = res.stdout.splitlines()
    assert len(lines) == 4
    assert re.match(r"^\d{2}-[A-Z][a-z]{2}-\d{2}$", lines[0]), lines[0]
    assert re.match(r"^\d{2}:\d{2}:\d{2}$", lines[1]), lines[1]
    assert re.match(r"^\d{2}-[A-Z][a-z]{2}-\d{2}   $", lines[2]), repr(lines[2])
    assert re.match(r"^\d{2}:\d{2}:\d{2}$", lines[3]), lines[3]


def test_unknown_builtin_arg_strategy_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Unknown ``BUILTIN_ARG_STRATEGY`` must raise ``PipelineError`` (no silent fallback)."""
    from alforce import intrinsics as intr_mod
    from alforce.passes.infrastructure import PassContext
    from alforce.passes.pipeline_def import create_full_pipeline
    from tests.unit._helpers import parse_file_entry

    assert "unknown_strategy" not in BUILTIN_ARG_STRATEGIES
    monkeypatch.setitem(intr_mod.BUILTIN_ARG_STRATEGY, "date", "bogus_strategy")
    fsrc = tmp_path / "call_date.f90"
    fsrc.write_text("program p\n  character(len=9) :: d\n  call date(d)\nend program p\n", encoding="utf-8")
    parsed = parse_file_entry({"id": "call_date", "path": str(fsrc), "flags": {}}, [str(tmp_path)], "gfortran")
    assert parsed["status"] == "ok"
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    with pytest.raises(PipelineError, match="unknown BUILTIN_ARG_STRATEGY"):
        create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=True)
