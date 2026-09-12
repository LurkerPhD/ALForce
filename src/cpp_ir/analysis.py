"""
CppIR-level analysis utilities — pure functions operating on CppIR trees.

These are NOT passes — they are general-purpose helper functions
for traversing and analyzing CppIR node structures.  Placed here
rather than in lowering/ or passes/ to avoid circular dependencies
and maintain clear layer separation.
"""

from __future__ import annotations
import re
from dataclasses import fields, is_dataclass
from typing import Any, List, Set

from src.cpp_ir.expressions import (
    CppExpression, CppVariableRef, CppFortranArrayRef, CppArrayRef,
    CppSubstringRef, CppSubstringWrite, CppSliceRef, CppRowRef,
    CppColRef, CppVoidPtrRef,
)
from src.cpp_ir.nodes import (
    CppStatement, CppCompound, CppFor, CppWhile, CppIf,
    CppGoto, CppSwitch, CppWriteStmt, CppReadStmt, CppOpenStmt,
    CppCloseStmt, CppInquireStmt, CppRewindStmt, CppBackspaceStmt,
    CppEndfileStmt,
)


def body_has_goto_to(stmts: List[CppStatement], target_label: int) -> bool:
    """Check if any CppGoto (recursive) targets the given label.

    Traverses CppCompound, CppFor, CppWhile, CppIf, and CppSwitch bodies.
    """
    for s in stmts:
        if isinstance(s, CppGoto) and s.label == target_label:
            return True
        if isinstance(s, CppCompound) and body_has_goto_to(s.stmts, target_label):
            return True
        if isinstance(s, CppFor) and body_has_goto_to(s.body, target_label):
            return True
        if isinstance(s, CppWhile) and body_has_goto_to(s.body, target_label):
            return True
        if isinstance(s, CppIf):
            if body_has_goto_to(s.then_body, target_label):
                return True
            if body_has_goto_to(s.else_body, target_label):
                return True
        if isinstance(s, CppSwitch):
            for c in s.cases:
                if body_has_goto_to(c.body, target_label):
                    return True
    return False


def collect_cpp_var_names(stmts: List[CppStatement]) -> Set[str]:
    """Collect all variable reference names from a CppIR statement list.

    Recursively traverses the CppIR tree (statements and expressions) and
    returns the ``name`` of every referenced variable — covering scalar
    references (``CppVariableRef``), array references (``CppFortranArrayRef``
    / ``CppArrayRef``), character substrings (``CppSubstringRef`` /
    ``CppSubstringWrite``), slice/row/column references, and I/O statement
    variables (unit, internal file, IOSTAT).  Used by ENTRY lowering to
    determine which COMMON members an entry function body actually references,
    so that only those members receive F2C_COMMON bindings (a COMMON member
    used only in an array expression or I/O context never appears as a local
    ``CppVarDecl``).
    """
    names: Set[str] = set()
    for s in stmts:
        _visit_cpp_stmt(s, names)
    return names


def _visit_cpp_value(val: Any, names: Set[str]) -> None:
    """Recursively collect names from a dataclass field value."""
    if val is None:
        return
    if isinstance(val, CppExpression):
        _visit_cpp_expr(val, names)
    elif isinstance(val, CppStatement):
        _visit_cpp_stmt(val, names)
    elif isinstance(val, list):
        for item in val:
            _visit_cpp_value(item, names)


def _visit_cpp_expr(expr: Any, names: Set[str]) -> None:
    """Collect the name of one CppExpression (and its children)."""
    if isinstance(expr, _NAMED_EXPRS):
        if expr.name:
            names.add(expr.name)
    if is_dataclass(expr):
        for f in fields(expr):
            _visit_cpp_value(getattr(expr, f.name), names)


def _visit_cpp_stmt(stmt: Any, names: Set[str]) -> None:
    """Collect variable names from one CppStatement (and its children)."""
    if isinstance(stmt, _IO_STMTS):
        # unit may be a numeric literal ("6") or a variable; internal_file
        # may carry array-subscript syntax ("buf(1)").  Extract only the
        # leading identifier so variable names are collected either way.
        for field_name in ('unit', 'internal_file', 'iostat_var'):
            v = getattr(stmt, field_name, None)
            if isinstance(v, str) and v:
                m = _IDENT_RE.match(v)
                if m:
                    names.add(m.group(0))
    if is_dataclass(stmt):
        for f in fields(stmt):
            _visit_cpp_value(getattr(stmt, f.name), names)



_NAMED_EXPRS = (CppVariableRef, CppFortranArrayRef, CppArrayRef,
                CppSubstringRef, CppSubstringWrite, CppSliceRef,
                CppRowRef, CppColRef, CppVoidPtrRef)

_IO_STMTS = (CppWriteStmt, CppReadStmt, CppOpenStmt, CppCloseStmt,
             CppInquireStmt, CppRewindStmt, CppBackspaceStmt,
             CppEndfileStmt)

_IDENT_RE = re.compile(r'^[A-Za-z_]\w*')
