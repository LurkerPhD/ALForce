"""
HIR validation checks.

Validates structural invariants of the typed HIR (``src/hir/nodes.py``)
that must hold before lowering.  Mirror of ``src/cpp_ir/validation.py``:
each check returns a list of :class:`Diagnostic` records; the caller
decides whether to fail the pipeline.

Checks are intentionally conservative — they flag only clear structural
violations, never stylistic or semantic preferences, so valid Fortran
input never trips them.
"""

from __future__ import annotations
from typing import Any, Dict, FrozenSet, Iterator, List, Optional, Tuple

from src.diagnostics import Diagnostic, SourceLocation
from src.symbol_table import ScopedSymbolTable, unit_scope_key
from src.hir import branch_scope
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirAssignment, HirArrayRef, HirCrayPointerStmt,
    HirIoStmt, HirVariable, HirSubstringRef, HirMemberAccess,
    HirExpr, HirFunctionCall, HirArrayConstructor, HirBinaryOp, HirUnaryOp,
    HirImpliedDo, HirStmt,
)


def validate_hir_units(units: List[HirUnit],
                       symbols: Optional[ScopedSymbolTable] = None,
                       external_module_use: Optional[Dict[Tuple[str, str],
                                                            Dict[str, Any]]] = None,
                       check_expr_types: bool = False,
                       unit_params: Optional[Dict[str, Dict[str, Any]]] = None,
                       module_rename_map: Optional[Dict[Tuple[str, str],
                                                          Dict[str, str]]] = None,
                       struct_names: Optional[set] = None,
                       hosts: Optional[List[Tuple[str, str]]] = None
                       ) -> List[Diagnostic]:
    """Validate all invariants of a list of HIR units.

    Returns a list of :class:`Diagnostic` records.  Empty list means the
    IR passed all checks.

    When ``symbols`` (a ``ScopedSymbolTable``) is provided, the pre-lowering
    name-resolution check (H007) also runs: every variable reference in the
    HIR must resolve — either in the owning unit's scope / the global scope,
    or via ``external_module_use`` for USE-imported names of native modules.
    This is the structural gate that lets lowering read symbol fields without
    defensive "symbol missing → default" fallbacks (audit 3.5).

    When ``check_expr_types`` is set, H008 also runs: every HIR expression
    must carry a non-None ``cpp_type`` (filled by ExprTypeResolutionPass) —
    the semantic-type completeness gate (audit 3.5 H008).

    ``unit_params`` ({unit_name_lower: {param_name_lower: ...}}) lets H007
    accept a unit's own PARAMETER names (registered after the gate).

    ``module_rename_map`` (``ctx.module_rename_map`` —
    {(file_id, unit_name_lower): {local_name: original_name}}) lets H007
    accept USE-rename aliases (``use m, only: n => long_name`` — the alias is
    never a symbol; it resolves to the original module name).  This is the
    same authority lowering reads (``hir.proc_owner.resolve_rename``), never a
    re-derived sidecar.

    ``hosts`` is the chain of enclosing units as scope KEYS, appended to by
    the CONTAINS recursion below.  A key, not a name: ``external_module_use``
    and the symbol table both key by ``(file_id, unit_name)``, and one file
    may host two same-named children, so a name cannot say WHICH enclosing
    unit a reference resolves through
    (gap_same_named_contains_host_member_type).
    """
    diags: List[Diagnostic] = []
    hosts = list(hosts or [])
    for hu in units:
        diags.extend(_validate_unit(hu))
        if symbols is not None:
            diags.extend(_validate_names(
                hu, symbols, external_module_use or {}, hosts=hosts,
                unit_params=unit_params or {},
                module_rename_map=module_rename_map or {},
                struct_names=struct_names))
        if check_expr_types:
            diags.extend(_validate_expr_types(hu))
        for child in getattr(hu, 'contains', []):
            diags.extend(validate_hir_units(
                [child], symbols=symbols,
                external_module_use=external_module_use,
                check_expr_types=check_expr_types,
                unit_params=unit_params,
                module_rename_map=module_rename_map,
                struct_names=struct_names,
                hosts=hosts + [unit_scope_key(hu)]))
    return diags


def _validate_expr_types(hu: HirUnit) -> List[Diagnostic]:
    """H008: every HIR expression in *hu* has a non-None semantic cpp_type.

    ExprTypeResolutionPass fills ``HirExpr.cpp_type`` from the pass-layer
    authorities right before this gate; an expression left None is a gap the
    pass could not resolve — never a silently-defaulted type during lowering.
    """
    diags: List[Diagnostic] = []
    for stmt in hu.body:
        for node in _iter_hir_exprs(stmt):
            if node.cpp_type is None:
                if _is_h008_exempt(node):
                    continue
                diags.append(_diag(
                    "H008",
                    f"unit '{hu.name}' contains an untyped expression "
                    f"({type(node).__name__}): ExprTypeResolutionPass left "
                    f"cpp_type=None", hu.source_file))
    return diags


def _is_h008_exempt(node: Any) -> bool:
    """Documented H008 exemptions.

    - Intrinsic calls: their result type lives in the runtime/intrinsic
      domain and is resolved during lowering, not by the semantic pass.
    - Empty array constructors: an expanded placeholder with no elements
      from which to derive an element type.
    - Binary/unary operations over an exempt operand: their result kind
      depends on the exempt operand's runtime-domain type (e.g. ``size(a)-1``).
    """
    if isinstance(node, HirFunctionCall) and node.is_intrinsic:
        return True
    if isinstance(node, HirArrayConstructor) and not node.elements:
        return True
    if isinstance(node, HirBinaryOp):
        return _is_h008_exempt(node.left) or _is_h008_exempt(node.right)
    if isinstance(node, HirUnaryOp):
        return _is_h008_exempt(node.operand)
    if isinstance(node, (HirArrayConstructor, HirImpliedDo)):
        exprs = (node.elements if isinstance(node, HirArrayConstructor)
                 else node.body)
        # Element type derives from the elements; if every element is exempt
        # (e.g. a constructor of only intrinsic calls), the node is exempt.
        return bool(exprs) and all(_is_h008_exempt(e) for e in exprs)
    return False


def _outside_this_build(node: Any) -> bool:
    """Is *node* a statement this file's build does not compile?

    The authority is ``src/hir/branch_scope.py`` over ``HirStmt.compiled``
    (stamped once, where the statement still sits next to its source line).
    ``False`` for everything that is not a statement — expressions carry no
    branch and are judged by the statement that contains them.

    The HIR keeps every conditional branch (``branch_scope``'s contract: the
    emitted C++ hands the cut to the C++ compiler), so a dead branch's
    statements ARE in the body — but they are not code of the program being
    built, and a name declared only in that branch therefore has no symbol
    (SymbolCollectorPass declines to register it, for the same reason).  The
    pre-lowering gate must not then report the branch's own references as
    unresolved (H007) or its expressions as untyped (H008): that is a fact
    about a program the build is not building, and it failed the whole unit —
    hence the whole FILE — for code the reference compiler never compiles
    (`gap_preproc_inactive_branch_local_var`: a ``type(json_file) :: clone``
    and a module PARAMETER declared inside ``#ifdef USE_UCS4``, used only
    inside the same block).  A dead unit is dropped outright
    (`ast_to_hir._convert_unit`); a dead statement stays, and is skipped by
    every per-name and per-type question asked here.
    """
    return isinstance(node, HirStmt) and not branch_scope.is_compiled(node)


def _iter_hir_exprs(node: Any) -> Iterator[HirExpr]:
    """Yield every HirExpr node (and nested) in *node* (pre-order).

    A subtree this file's build does not compile is not walked: the HIR keeps
    every branch (the emitted C++ hands the cut to the C++ compiler), but the
    checks below ask questions only of the program being built — see
    :func:`_outside_this_build`.
    """
    from dataclasses import fields, is_dataclass

    if _outside_this_build(node):
        return
    if isinstance(node, HirExpr):
        yield node
    if is_dataclass(node):
        for f in fields(node):
            val = getattr(node, f.name)
            if isinstance(val, list):
                for v in val:
                    if is_dataclass(v):
                        yield from _iter_hir_exprs(v)
            elif is_dataclass(val):
                yield from _iter_hir_exprs(val)


def _validate_names(hu: HirUnit, symbols: ScopedSymbolTable,
                    external_module_use: Dict[Tuple[str, str], Dict[str, Any]],
                    hosts: List[Tuple[str, str]],
                    unit_params: Dict[str, Dict[str, Any]],
                    module_rename_map: Optional[Dict[Tuple[str, str],
                                                       Dict[str, str]]] = None,
                    struct_names: Optional[set] = None
                    ) -> List[Diagnostic]:
    """H007: every variable reference in *hu* resolves in the symbol table.

    The scoped symbol table (unit scope first, then the host chain, then the
    global scope excluding COMMON members) is the semantic authority for
    "what does this name denote"; a name that resolves nowhere would be
    silently defaulted during lowering.  USE-imported names of native
    (unconverted) modules live in ``external_module_use`` instead —
    consult both.

    *hosts* are the enclosing units as scope KEYS — the same identity the
    symbol table and ``external_module_use`` key by — because a name is not
    an identity: two hosts of one file may each contain a same-named child
    (gap_same_named_contains_host_member_type).
    """
    diags: List[Diagnostic] = []
    key = unit_scope_key(hu)
    # ``external_module_use`` is keyed by ``(file_id, unit name)``.  A CONTAINS
    # subprogram sees its host's USE imports via host association, and its OWN
    # USE-association shadows the host's (F2018 19.3.1) — so merge the hosts
    # OUTERMOST first and the unit itself LAST, letting each level override
    # the one that encloses it.
    ext_imports: Dict[str, Any] = {}
    for host in hosts or []:
        ext_imports = {**ext_imports, **external_module_use.get(host, {})}
    ext_imports = {**ext_imports, **external_module_use.get(key, {})}
    unit_params_local = unit_params.get(hu.name.lower(), {})
    # USE-rename aliases live in ctx.module_rename_map (the authority,
    # produced by ModuleUsePass) keyed by (file_id, unit) — the same key
    # lowering reads in hir.proc_owner.resolve_rename.  The alias itself is never
    # a symbol; it resolves to the original module name.
    rename_local = (module_rename_map or {}).get(key, {})
    saved = symbols.current_unit_context()
    symbols.set_current_unit(hu.name.lower(),
        host_key=hosts[-1] if hosts else None,
        file_id=hu.file_id or "")
    try:
        for stmt in hu.body:
            for node in _iter_var_refs(stmt):
                n = getattr(node, 'name', '') or ''
                if not n or n.startswith('_'):
                    continue
                if isinstance(node, HirSubstringRef) \
                        and node.target is not None:
                    continue  # member-chain slice (o%items(...)) — member name
                if not (n[0].isalpha() or n[0] == '_'):
                    continue  # numeric token modeled as a name (DATA counts)
                if n.lower() in ext_imports:
                    continue
                low = n.lower()
                if low in unit_params_local:
                    continue  # unit PARAMETER (registered after the gate)
                if low in rename_local:
                    continue  # USE-rename alias (resolves to the module name)
                if _is_intrinsic_module_constant(n):
                    continue
                if _is_intrinsic_procedure(n):
                    continue
                if struct_names and low in struct_names:
                    # A DERIVED-TYPE name used as a STRUCTURE CONSTRUCTOR
                    # (``bar(...)`` in ``data x / bar(...)/``, F2018
                    # 7.5.2): the name denotes the type, not a variable of
                    # the unit.  ``ctx.struct_defs`` is the definition
                    # authority, so the question is answered from it rather
                    # than from the reference's shape.
                    continue
                if symbols.lookup(low) is None \
                        and not _lookup_in_hosts(symbols, low, hosts):
                    diags.append(_diag(
                        "H007",
                        f"unit '{hu.name}' references variable '{n}' which "
                        f"resolves to no symbol in the scoped symbol table",
                        hu.source_file))
    finally:
        symbols.set_current_unit_context(saved)
    return diags


def _lookup_in_hosts(symbols: ScopedSymbolTable, low: str,
                     hosts: List[Tuple[str, str]]) -> bool:
    """Whether *low* resolves in any host-association unit scope.

    Each host is probed BY ITS KEY (``lookup_in_key``), which reads a unit's
    own scope directly and neither needs nor touches the current-unit context
    — so this leaves the caller's context exactly as it found it.  Going
    through the NAME instead would resolve to the first unit carrying it,
    which need not be the one enclosing *hu*
    (gap_same_named_contains_host_member_type).
    """
    return any(symbols.lookup_in_key(host, low) is not None
               for host in hosts or [])


def _is_intrinsic_module_constant(name: str) -> bool:
    from src.intrinsics import intrinsic_module_entity
    # The named constants (C_NULL_PTR, ERROR_UNIT, IOSTAT_END, C_NULL_CHAR)
    # and the kind selectors (C_INT, INT64) are intrinsic-module entities,
    # not variables.  The question "is this name an intrinsic-module entity?"
    # has ONE answer, and it lives in the intrinsic tables — re-deriving it
    # here from whichever subsets this gate happens to know would drift from
    # the lowering the first time a table gained an entry.
    return intrinsic_module_entity(name)


def _is_intrinsic_procedure(name: str) -> bool:
    """True when *name* denotes an INTRINSIC procedure.

    A bare intrinsic name is a PROCEDURE DESIGNATOR, not a variable: F2018
    15.5.2.4 lets ``call sub(sin)`` pass the intrinsic itself, and no
    declaration of it exists in the unit (an intrinsic is not declared in
    source).  The question has ONE answer and it lives in the intrinsic
    table (``src.intrinsics.INTRINSIC_NAMES``), the same authority lowering
    reads for ``is_intrinsic``; re-deriving a subset here would drift from
    it the first time the table gained an entry.

    Only reached once the symbol table has already failed to resolve the
    name, so a unit that DECLARES a variable of that name — legal Fortran,
    where the declaration shadows the intrinsic — is unaffected: its symbol
    exists and the gate never asks this.
    """
    from src.intrinsics import INTRINSIC_NAMES
    return name.upper() in INTRINSIC_NAMES


def _iter_var_refs(node: Any, bound: FrozenSet[str] = frozenset()
                   ) -> Iterator[HirExpr]:
    """Yield variable-reference nodes (and their nested references) in *node*.

    A subtree this file's build does not compile is not walked — see
    :func:`_outside_this_build`.

    *bound* is the set of names bound by an ENCLOSING construct.  An
    ac-implied-do's do-variable has the scope of the construct (F2018
    19.4(6)), so references to it in the body name that construct-bound
    entity — not a program-unit symbol — and must not be reported unresolved.
    Its BOUNDS are walked outside the new binding (they are expressions of
    the enclosing scope, and an inner construct may name an outer
    do-variable).
    """
    from dataclasses import fields, is_dataclass

    if _outside_this_build(node):
        return
    if isinstance(node, HirImpliedDo):
        for _slot in (node.start, node.end, node.step):
            yield from _iter_var_refs(_slot, bound)
        _inner = bound | ({(node.var or "").lower()} if node.var else set())
        for _item in node.body or []:
            yield from _iter_var_refs(_item, _inner)
        return
    if isinstance(node, HirBinaryOp) and node.op == "=":
        # ``keyword = value`` (struct constructor / intrinsic keyword) and
        # assignment targets: the left is a name/target, not a variable
        # reference — only the right side's references are checked.
        yield from _iter_var_refs(node.right, bound)
        return
    if isinstance(node, (HirVariable, HirArrayRef)) \
            and (getattr(node, 'name', '') or "").lower() in bound:
        # A construct-bound reference.  Its own subscript expressions are
        # still references of the enclosing scope, so they are walked.
        for _slot in getattr(node, 'indices', None) or []:
            yield from _iter_var_refs(_slot, bound)
        return
    if isinstance(node, (HirVariable, HirArrayRef, HirSubstringRef,
                         HirMemberAccess)):
        yield node
    if is_dataclass(node):
        for f in fields(node):
            val = getattr(node, f.name)
            if isinstance(val, list):
                for v in val:
                    if is_dataclass(v):
                        yield from _iter_var_refs(v, bound)
            elif is_dataclass(val):
                yield from _iter_var_refs(val, bound)


def _diag(code: str, message: str, source_file: str = "") -> Diagnostic:
    return Diagnostic.error(
        code, message,
        SourceLocation(file=source_file) if source_file else None)


def _validate_unit(hu: HirUnit) -> List[Diagnostic]:
    diags: List[Diagnostic] = []

    # ── Unit name uniqueness is the caller's job; here we check that a
    #    non-empty name is registered in the global symbol table by the
    #    symbol collector (a named unit with no symbol would break call
    #    lowering).  We cannot consult ctx from here, so this is checked
    #    by SymbolCollectorPass instead.  Structural checks only:
    if hu.kind == HirUnitKind.FUNCTION and not hu.name:
        diags.append(_diag("H001", "FUNCTION unit has no name"))

    # ── Statement functions: an assignment marked is_stmt_func must have
    #    an array-ref target (F(X) = ...) whose indices are the dummy args.
    for stmt in hu.body:
        if isinstance(stmt, HirAssignment) and stmt.is_stmt_func:
            if not isinstance(stmt.target, HirArrayRef):
                diags.append(_diag(
                    "H002",
                    f"is_stmt_func assignment target must be an ArrayRef, "
                    f"got {type(stmt.target).__name__}"))
            elif not stmt.target.indices:
                diags.append(_diag(
                    "H003", "statement function F(X) must have at least one "
                            "dummy-argument index"))

    # ── Cray pointer statements must reference a pointer and a pointee. ──
    for stmt in hu.body:
        if isinstance(stmt, HirCrayPointerStmt):
            for pair in stmt.pairs:
                if not pair.pointer_name:
                    diags.append(_diag("H004", "Cray POINTER statement with "
                                              "missing pointer name"))
                if not pair.pointee_name:
                    diags.append(_diag("H005", "Cray POINTER statement with "
                                              "missing pointee name"))

    # ── PURE procedures must not contain I/O statements ──
    #
    # F2018 15.7.1 forbids, in a PURE procedure, a READ/WRITE whose io-unit is
    # an external-file-unit or ``*`` — an INTERNAL file is the one form it
    # leaves allowed.  Both reference compilers read the rule exactly that
    # way: they accept ``write(s,'(I0)') n`` (CHARACTER ``s``) and reject
    # ``write(6,*) n`` with "IO UNIT ... must be an internal file in a PURE
    # procedure" / "A PURE procedure must not contain a read-stmt or
    # write-stmt whose io-unit is an external-file-unit or *".  016's
    # json_string_utilities.F90 writes its entire integer/real-to-string
    # layer that way (``pure subroutine integer_to_string``).
    #
    # ``internal_file`` is the authority for which form this is: the parser
    # records the CHARACTER variable there and leaves it None for a unit
    # number, ``*``, and PRINT (which is ``WRITE(*,*)`` spelled without a
    # unit) — so this asks the same question the compilers ask, instead of
    # treating every I/O statement alike.
    if hu.is_pure:
        for stmt in hu.body:
            if isinstance(stmt, HirIoStmt) and not stmt.internal_file:
                diags.append(_diag(
                    "H006", f"PURE procedure '{hu.name}' contains I/O "
                            f"statement ({stmt.io_type})"))

    return diags
