"""
IR validation passes for CppTranslationUnit.

Each validation function returns a list of :class:`Diagnostic` records
instead of raising.  The caller (``LowerToCppIRPass``) feeds them into a
``DiagnosticCollector`` and decides whether to mark the pipeline step as
failed.
"""

from __future__ import annotations
from typing import List

from src.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock, CppFunction,
    CppStatement, CppCompound, CppVarDecl, CppExprStmt, CppReturn,
    CppFor, CppIf, CppGoto, CppLabel, CppSwitch, CppCase,
    CppGlobalVar, CppCommonBlock,
    CppDataInit, CppLambda, CppStructDef,
)
from src.cpp_ir.cpp_types import CppType
from src.diagnostics import Diagnostic


class ValidationError(Exception):
    """Legacy exception kept for backward compatibility with callers that
    still expect raise-style validation.  The structured channel is the
    returned list of :class:`Diagnostic` records.
    """
    pass


def validate_translation_unit(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Validate all invariants of a CppTranslationUnit.

    Returns a list of :class:`Diagnostic` records.  Empty list means
    the unit passed all checks.
    """
    diags: List[Diagnostic] = []
    diags.extend(_validate_labels(tu))
    diags.extend(_validate_types(tu))
    diags.extend(_validate_function_names(tu))
    return diags


def _diag(code: str, message: str) -> Diagnostic:
    return Diagnostic.error(code, message)


def _validate_labels(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that all goto targets have matching labels."""
    diags: List[Diagnostic] = []
    goto_targets = set()
    label_targets = set()

    def _collect(stmts):
        for s in stmts:
            if isinstance(s, CppGoto):
                goto_targets.add(s.label)
            elif isinstance(s, CppLabel):
                label_targets.add(s.label)
            elif isinstance(s, CppCompound):
                _collect(s.stmts)
            elif isinstance(s, CppFor):
                _collect(s.body)
            elif isinstance(s, CppIf):
                _collect(s.then_body)
                _collect(s.else_body)
            elif isinstance(s, CppSwitch):
                for c in s.cases:
                    _collect(c.body)

    for block in tu.extern_c_blocks:
        for func in block.functions:
            _collect(func.body)

    for target in goto_targets:
        if target not in label_targets:
            diags.append(_diag("V001", f"goto label_{target} has no matching label"))

    return diags


def _validate_types(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that all CppTypes are valid (no None type fields)."""
    diags: List[Diagnostic] = []
    for block in tu.extern_c_blocks:
        for func in block.functions:
            if func.return_type is None:
                diags.append(_diag("V002", f"Function {func.name} has None return type"))
            for p in func.params:
                if p.type is None:
                    diags.append(_diag("V003",
                                       f"Function {func.name} param {p.name} has None type"))
            diags.extend(_validate_stmt_types(func.body, func.name))
    return diags


def _validate_stmt_types(stmts, func_name: str = "") -> List[Diagnostic]:
    diags: List[Diagnostic] = []
    for s in stmts:
        if isinstance(s, CppVarDecl) and s.type is None:
            diags.append(_diag("V004", f"VarDecl {s.name} has None type"))
        if isinstance(s, CppCompound):
            diags.extend(_validate_stmt_types(s.stmts, func_name))
        if isinstance(s, CppFor):
            diags.extend(_validate_stmt_types(s.body, func_name))
        if isinstance(s, CppIf):
            diags.extend(_validate_stmt_types(s.then_body, func_name))
            diags.extend(_validate_stmt_types(s.else_body, func_name))
    return diags


def _validate_function_names(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that function names are unique within a translation unit."""
    diags: List[Diagnostic] = []
    seen = set()
    for block in tu.extern_c_blocks:
        for func in block.functions:
            if func.name in seen:
                diags.append(_diag("V005", f"Duplicate function name: {func.name}"))
            seen.add(func.name)
    return diags