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

from alforce.cpp_ir.expressions import (
    CppExpression, CppNamedBase, CppVariableRef, CppFortranArrayRef, CppArrayRef,
    CppSubstringRef, CppSubstringWrite, CppSliceRef, CppRowRef,
    CppColRef, CppVoidPtrRef, CppFunctionCall,
)
from alforce.cpp_ir.nodes import (
    CppStatement, CppPreprocessorChoice, CppGoto, CppLabel, CppWriteStmt, CppReadStmt, CppOpenStmt,
    CppCloseStmt, CppInquireStmt, CppRewindStmt, CppBackspaceStmt,
    CppEndfileStmt, cpp_stmt_body_attrs,
)


def body_has_goto_to(stmts: List[CppStatement], target_label: int) -> bool:
    """Check if any CppGoto (recursive) targets the given label.

    Every container is reached through ``cpp_stmt_body_attrs`` — the CppIR
    authority — rather than a hand-written list.  The list that used to be
    here covered CppCompound/CppFor/CppWhile/CppIf/CppSwitch and omitted
    CppWhereStmt, CppForallStmt and CppLambda, so a GOTO inside a WHERE arm
    was invisible; the caller (``_lower_hir_do``) then stripped the DO's
    terminal label while the emitted C++ still jumped to it:

        error: label 'label_30' used but not defined

    and the unit was reported as converted without error (round-24 audit,
    F-6 — reproduced end to end through the ENTRY loader).

    ``cpp_ir`` may not import ``src.hir`` (layer contract, pyproject.toml), so
    this reads the CppIR authority; that is same-layer and free.
    """
    for s in stmts:
        if isinstance(s, CppGoto) and s.label == target_label:
            return True
        if isinstance(s, CppPreprocessorChoice) and any(
                body_has_goto_to(arm.body, target_label) for arm in s.arms):
            return True
        for _attr in cpp_stmt_body_attrs(s):
            _block = getattr(s, _attr, None)
            if _block and body_has_goto_to(_block, target_label):
                return True
    return False


def body_defines_label(stmts: List[CppStatement], target_label: int) -> bool:
    """Whether the tree already EMITS *target_label* (recursive).

    A Fortran DO's terminal statement may be SHARED by several loops
    (F2018 11.1.7.4.3): ``DO 60 J ... / DO 60 I ... / 60 CONTINUE``.  The
    terminal statement exists ONCE, in the innermost body, so only that loop
    may emit its label — each enclosing loop that also names it would emit a
    second ``label_60:`` in the same function, which no C++ compiler accepts
    (gap_dmfgr_2: "duplicate label 'label_60'").

    The scan recurses through ``cpp_stmt_body_attrs``, the same container
    authority :func:`body_has_goto_to` reads, so "does a GOTO target this
    label" and "is this label already emitted" cannot disagree about which
    blocks they looked in.
    """
    for s in stmts:
        if isinstance(s, CppLabel) and s.label == target_label:
            return True
        if isinstance(s, CppPreprocessorChoice) and any(
                body_defines_label(arm.body, target_label) for arm in s.arms):
            return True
        for _attr in cpp_stmt_body_attrs(s):
            _block = getattr(s, _attr, None)
            if _block and body_defines_label(_block, target_label):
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


def collect_cpp_reference_bases(stmts: List[CppStatement]) -> Set[str]:
    """Collect every named object base a CppIR statement list references.

    The value is the identifier the reference actually renders under (via
    ``CppNamedBase.reference_base()``), so callers that reason about the
    generated C++ names OpenMP sees — e.g. the data-sharing environment of a
    ``default(none)`` region — do not have to inspect rendered text.
    """
    bases: Set[str] = set()

    def _walk(val: Any) -> None:
        if val is None:
            return
        if isinstance(val, CppNamedBase):
            base = val.reference_base()
            if base:
                bases.add(base)
        elif isinstance(val, CppVoidPtrRef):
            if val.name:
                bases.add(val.name)
        elif isinstance(val, CppFunctionCall) and not val.is_intrinsic:
            if val.name:
                bases.add(val.name)
        if isinstance(val, (list, tuple)):
            for item in val:
                _walk(item)
        elif is_dataclass(val) and not isinstance(val, type):
            for f in fields(val):
                _walk(getattr(val, f.name))

    for s in stmts:
        _walk(s)
    return bases
