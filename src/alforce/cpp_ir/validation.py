"""
IR validation passes for CppTranslationUnit.

Each validation function returns a list of :class:`Diagnostic` records
instead of raising.  The caller (``LowerToCppIRPass``) feeds them into a
``DiagnosticCollector`` and decides whether to mark the pipeline step as
failed.
"""

from __future__ import annotations
from typing import Any, List, Optional, Set

from alforce.cpp_ir.nodes import (
    CppTranslationUnit, CppCompound, CppParam, CppPreprocessorChoice, CppVarDecl,
    CppFor, CppForallStmt, CppIf, CppGoto, CppLabel, CppLambda, CppSwitch,
    CppWhereStmt, CppWhile, cpp_function_leaves,
)
from alforce.diagnostics import Diagnostic, SourceLocation




def validate_translation_unit(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Validate all invariants of a CppTranslationUnit.

    Returns a list of :class:`Diagnostic` records.  Empty list means
    the unit passed all checks.
    """
    diags: List[Diagnostic] = []
    diags.extend(_validate_labels(tu))
    diags.extend(_validate_types(tu))
    diags.extend(_validate_function_names(tu))
    diags.extend(_validate_recursive_lambda_binding(tu))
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
    if isinstance(s, CppPreprocessorChoice):
        return [arm.body for arm in s.arms]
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
    """Check that all goto targets have matching labels within each callable scope."""
    diags: List[Diagnostic] = []
    _fallback = _tu_loc(tu)

    def _check_scope(stmts: List[Any]) -> None:
        # Uses the single body-field authority below, so this walker and
        # _validate_stmt_types can never disagree about which constructs nest a
        # body (round-20 audit, group D finding 2). Every function leaf and every
        # nested CppLambda owns an independent C++ label namespace, and mutually
        # exclusive CppPreprocessorChoice arms are tracked by arm path.
        goto_sites: list[tuple[tuple[str, int | str], tuple[tuple[int, int], ...], CppGoto]] = []
        label_paths: dict[tuple[str, int | str], list[tuple[tuple[int, int], ...]]] = {}
        nested_lambdas: list[CppLambda] = []

        def _collect(body_stmts: List[Any], path: tuple[tuple[int, int], ...]) -> None:
            for s in body_stmts:
                if isinstance(s, CppLambda):
                    nested_lambdas.append(s)
                    continue
                if isinstance(s, CppPreprocessorChoice):
                    cid = id(s)
                    for idx, arm in enumerate(s.arms):
                        _collect(arm.body, (*path, (cid, idx)))
                    continue
                if isinstance(s, CppGoto):
                    key: tuple[str, int | str] = (
                        ("name", s.name) if s.name else ("num", s.label)
                    )
                    goto_sites.append((key, path, s))
                elif isinstance(s, CppLabel):
                    lkey: tuple[str, int | str] = (
                        ("name", s.name) if s.name else ("num", s.label)
                    )
                    label_paths.setdefault(lkey, []).append(path)
                for child in _stmt_child_bodies(s):
                    _collect(child, path)

        _collect(stmts, ())
        seen_errors: set[tuple[str, int | str]] = set()
        for key, gpath, site in goto_sites:
            lpaths = label_paths.get(key, ())
            covered = any(gpath[:len(lp)] == lp for lp in lpaths)
            if not covered and key not in seen_errors:
                seen_errors.add(key)
                kind, target = key
                label_desc = str(target) if kind == "name" else f"label_{target}"
                diags.append(_diag(
                    "V001", f"goto {label_desc} has no matching label",
                    _loc_of(site, _fallback)))
        for lam in nested_lambdas:
            _check_scope(lam.body)

    for block in tu.extern_c_blocks:
        for root in block.functions:
            for func in cpp_function_leaves(root):
                _check_scope(func.body)

    return diags


def _validate_param_type(
    param: CppParam,
    func_name: str,
    loc: Optional[SourceLocation],
    diags: List[Diagnostic],
) -> None:
    if param.guard_arms:
        for arm in param.guard_arms:
            if arm.param is not None:
                _validate_param_type(arm.param, func_name, loc, diags)
    elif param.type is None:
        diags.append(_diag("V003", f"Function {func_name} param {param.name} has None type", loc))


def _validate_types(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that all CppTypes are valid (no None type fields)."""
    diags: List[Diagnostic] = []
    _fallback = _tu_loc(tu)

    for block in tu.extern_c_blocks:
        for func in (leaf for root in block.functions for leaf in cpp_function_leaves(root)):
            if func.return_type is None:
                # CppFunction carries no source_loc of its own; the file is
                # still the useful part ("which .f produced this").
                diags.append(_diag("V002",
                                   f"Function {func.name} has None return type",
                                   _fallback))
            for p in func.params:
                _validate_param_type(p, func.name, _fallback, diags)
            if func.guarded_return_type is not None:
                _validate_param_type(func.guarded_return_type, func.name, _fallback, diags)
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
        elif isinstance(s, CppLambda):
            lam_name = s.name or func_name
            lam_loc = _loc_of(s, fallback)
            for p in s.params:
                _validate_param_type(p, lam_name, lam_loc, diags)
            if s.guarded_return_type is not None:
                _validate_param_type(s.guarded_return_type, lam_name, lam_loc, diags)
        for child in _stmt_child_bodies(s):
            diags.extend(_validate_stmt_types(child, func_name, fallback))
    return diags


def _validate_function_names(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that function names are unique within a translation unit.

    The identity compared is the emitted C symbol — ``(module, name)`` — not
    the bare Fortran name: two modules may each define ``my_get``, and both
    definitions are legal because each is module-mangled.  Reading
    ``func.name`` alone rejected such a file for a collision no C++ compiler
    would see (gcc's use_24: MOD1%MY_GET vs MOD2%MY_GET).  Everything outside
    a module keeps its raw name as the identity, exactly as before — a
    PROGRAM's ``MAIN__`` entry is a whole-file fact, not a name two distinct
    program units may share.
    """
    from alforce.abi.target import DEFAULT_TARGET
    diags: List[Diagnostic] = []
    seen: Set[Any] = set()
    _fallback = _tu_loc(tu)
    for block in tu.extern_c_blocks:
        for func in block.functions:
            # A BLOCK DATA initializer is emitted under its raw name with
            # internal linkage (see ``_emit_constructor_body``) — mangling
            # does not apply to it.
            key: Any
            if func.is_constructor:
                key = func.name
            elif func.module_name:
                key = (func.module_name.lower(), func.name)
            elif func.is_program:
                # ``MAIN__`` is the entry symbol; two program units in one
                # file are still two definitions of it.
                key = DEFAULT_TARGET.program_entry_symbol()
            elif func.is_bind_c:
                key = func.name
            else:
                key = func.name
            if key in seen:
                diags.append(_diag("V005", f"Duplicate function name: {key}",
                                   _fallback))
            seen.add(key)
    return diags


def _validate_recursive_lambda_binding(tu: CppTranslationUnit
                                       ) -> List[Diagnostic]:
    """Check that a recursive procedure's declaration and body are paired.

    A CONTAINS child that reaches itself is emitted in TWO CppIR statements
    in ONE statement list — a declaration-only ``CppLambda`` that binds the
    name and its type, then the lambda assigned to it.  ``auto`` could not
    express it (the self-reference needs the type ``auto`` is deducing), so
    the type is stated by the declaration and the body inherits it; the
    assignment therefore has NO type of its own and compiles only when its
    declaration is in scope ahead of it.  Neither statement is
    self-describing — the assignment looks like a bare ``name = [&]{...}``
    — so a dropped or reordered declaration would surface as a C++ error in
    generated code, far from the defect.  This is where the pairing is
    checked instead, in the same statement list (scope) the two must share.

    Also flags a declaration whose body never follows: a recursive
    procedure that is declared and never lowered would call through an
    empty ``std::function`` — a runtime abort, not a compile error, so
    nothing else would catch it.
    """
    diags: List[Diagnostic] = []
    fallback = _tu_loc(tu)

    def _check(stmts: List[Any]) -> None:
        # ``declared`` maps name → the declaring statement, so the "never
        # assigned" report can point at the statement whose body went
        # missing instead of at the translation unit.
        declared: dict = {}
        assigned: set = set()
        for s in stmts:
            if isinstance(s, CppLambda):
                # ``is_recursive and declare_only`` is the ONE condition the
                # emitter reads for the declaration form (``_emit_lambda``
                # branches on ``is_recursive`` first), so this walker keys on
                # the same pair — a node with the flag set alone is emitted
                # as an ordinary lambda and must not be counted here.
                if s.is_recursive and s.declare_only:
                    declared[s.name] = s
                elif s.is_recursive:
                    if s.name not in declared:
                        diags.append(_diag(
                            "V006",
                            f"recursive procedure {s.name} is assigned "
                            f"without its declaration",
                            _loc_of(s, fallback)))
                    assigned.add(s.name)
            for child in _stmt_child_bodies(s):
                _check(child)
        for name, site in sorted(declared.items()):
            if name not in assigned:
                diags.append(_diag(
                    "V006",
                    f"recursive procedure {name} is declared but never assigned",
                    _loc_of(site, fallback)))

    for block in tu.extern_c_blocks:
        for root in block.functions:
            for func in cpp_function_leaves(root):
                _check(func.body)
    return diags
