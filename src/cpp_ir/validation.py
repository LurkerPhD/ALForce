"""
IR validation passes for CppTranslationUnit.

Each validation function returns a list of :class:`Diagnostic` records
instead of raising.  The caller (``LowerToCppIRPass``) feeds them into a
``DiagnosticCollector`` and decides whether to mark the pipeline step as
failed.
"""

from __future__ import annotations
from typing import Any, List

from src.cpp_ir.nodes import (
    CppTranslationUnit, CppCompound, CppVarDecl,
    CppFor, CppForallStmt, CppIf, CppGoto, CppLabel, CppLambda, CppSwitch,
    CppStatement, CppWhereStmt, CppWhile,
)
from src.diagnostics import Diagnostic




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


def _stmt_child_bodies(s: Any) -> List[List[Any]]:
    """Every nested statement list a CppIR node owns.

    SINGLE authority for "which fields hold a body".  Two walkers previously
    spelled this out separately and both were incomplete (round-20 audit,
    group D finding 2): CppWhile, CppForallStmt, CppWhereStmt and CppLambda
    were missing from both.  A construct added to a HIR/CppIR node now needs
    one entry here, not two.

    ``Any`` for the element type: ``CppElsewhere`` (a WHERE branch) is not a
    ``CppStatement`` subclass but does nest a body.
    """
    if isinstance(s, CppCompound):
        return [s.stmts]
    if isinstance(s, (CppFor, CppWhile, CppForallStmt, CppLambda)):
        return [s.body]
    if isinstance(s, CppIf):
        return [s.then_body, s.else_body]
    if isinstance(s, CppWhereStmt):
        return [s.body, s.elsewhere]
    if isinstance(s, CppSwitch):
        return [c.body for c in s.cases]
    return []


def _validate_labels(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that all goto targets have matching labels."""
    diags: List[Diagnostic] = []
    goto_targets = set()
    label_targets = set()

    def _collect(stmts: List[Any]) -> None:
        # Uses the single body-field authority below, so this walker and
        # _validate_stmt_types can never disagree about which constructs nest a
        # body (round-20 audit, group D finding 2: they did, and both were
        # incomplete).  tests/unit/test_cpp_validation.py
        # ::TestLabelTraversalCoversEveryContainer exercises one container per
        # class so a future addition fails visibly.
        for s in stmts:
            if isinstance(s, CppGoto):
                goto_targets.add(s.label)
            elif isinstance(s, CppLabel):
                label_targets.add(s.label)
            for child in _stmt_child_bodies(s):
                _collect(child)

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


def _validate_stmt_types(stmts: List[Any], func_name: str = "") -> List[Diagnostic]:
    diags: List[Diagnostic] = []
    for s in stmts:
        if isinstance(s, CppVarDecl) and s.type is None:
            diags.append(_diag("V004", f"VarDecl {s.name} has None type"))
        for child in _stmt_child_bodies(s):
            diags.extend(_validate_stmt_types(child, func_name))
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
