"""
IR validation passes for CppTranslationUnit.

Each validation function returns a list of :class:`Diagnostic` records
instead of raising.  The caller (``LowerToCppIRPass``) feeds them into a
``DiagnosticCollector`` and decides whether to mark the pipeline step as
failed.
"""

from __future__ import annotations
from typing import Any, List, Optional

from src.cpp_ir.nodes import (
    CppTranslationUnit, CppCompound, CppVarDecl,
    CppFor, CppForallStmt, CppIf, CppGoto, CppLabel, CppLambda, CppSwitch,
    CppStatement, CppWhereStmt, CppWhile,
)
from src.diagnostics import Diagnostic, SourceLocation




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


def _diag(code: str, message: str,
          location: Optional[SourceLocation] = None) -> Diagnostic:
    return Diagnostic.error(code, message, location)


def _loc_of(node: Any, fallback: Optional[SourceLocation] = None
            ) -> Optional[SourceLocation]:
    """The Fortran source position a CppIR node came from.

    ``CppStatement.source_loc`` is stamped during lowering from the HIR
    statement (src/lowering/stmt_hir.py), and ``CppTranslationUnit.source_path``
    names the file — together they say "this CppIR construct came from line N
    of file F".  Without it a diagnostic reads ``<unknown>: error[V004]``,
    which is a code with no address: the reader cannot tell which of a
    project's thousands of source files to open.

    Falls back to *fallback* (normally the translation unit) so a diagnostic
    that has no statement position still names its FILE; ``None`` only when
    there is nothing at all to say, in which case the diagnostic renders with
    the shared unknown-location singleton exactly as before.
    """
    loc = getattr(node, 'source_loc', None)
    if loc is not None:
        return loc
    return fallback


def _tu_loc(tu: CppTranslationUnit) -> Optional[SourceLocation]:
    """File-only location for a translation unit (line/col unknown)."""
    if tu.source_path:
        return SourceLocation(file=tu.source_path)
    return None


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
    # Label → the node that declared it, and goto target → the statement that
    # jumped there, so the diagnostic can name the position of the construct
    # instead of only the unit it is in (round-20 audit, group D finding 1).
    goto_sites: dict = {}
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
                goto_sites.setdefault(s.label, s)
            elif isinstance(s, CppLabel):
                label_targets.add(s.label)
            for child in _stmt_child_bodies(s):
                _collect(child)

    for block in tu.extern_c_blocks:
        for func in block.functions:
            _collect(func.body)

    _fallback = _tu_loc(tu)
    for target, site in goto_sites.items():
        if target not in label_targets:
            diags.append(_diag(
                "V001", f"goto label_{target} has no matching label",
                _loc_of(site, _fallback)))

    return diags


def _validate_types(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that all CppTypes are valid (no None type fields)."""
    diags: List[Diagnostic] = []
    _fallback = _tu_loc(tu)
    for block in tu.extern_c_blocks:
        for func in block.functions:
            if func.return_type is None:
                # CppFunction carries no source_loc of its own; the file is
                # still the useful part ("which .f produced this").
                diags.append(_diag("V002",
                                   f"Function {func.name} has None return type",
                                   _fallback))
            for p in func.params:
                if p.type is None:
                    diags.append(_diag(
                        "V003",
                        f"Function {func.name} param {p.name} has None type",
                        _fallback))
            diags.extend(_validate_stmt_types(func.body, func.name, _fallback))
    return diags


def _validate_stmt_types(stmts: List[Any], func_name: str = "",
                         fallback: Optional[SourceLocation] = None
                         ) -> List[Diagnostic]:
    diags: List[Diagnostic] = []
    for s in stmts:
        if isinstance(s, CppVarDecl) and s.type is None:
            # A VarDecl DOES carry the position of the Fortran construct it
            # came from (CppStatement.source_loc), so V004 — the check most
            # likely to fire on a real project — points at the line.
            diags.append(_diag("V004", f"VarDecl {s.name} has None type",
                               _loc_of(s, fallback)))
        for child in _stmt_child_bodies(s):
            diags.extend(_validate_stmt_types(child, func_name, fallback))
    return diags


def _validate_function_names(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that function names are unique within a translation unit."""
    diags: List[Diagnostic] = []
    seen = set()
    _fallback = _tu_loc(tu)
    for block in tu.extern_c_blocks:
        for func in block.functions:
            if func.name in seen:
                diags.append(_diag("V005", f"Duplicate function name: {func.name}",
                                   _fallback))
            seen.add(func.name)
    return diags
