"""
HIR COMMON block lowering: COMMON → CppVarDecl + F2C_COMMON bindings.

Extracted from ``LowerToCppIRPass._build_common_bindings``.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Tuple, Set

from src.cpp_ir.nodes import (
    CppStatement, CppVarDecl, CppExprStmt, CppCommonBlock, CppCommonMember,
)
from src.cpp_ir.cpp_types import (
    CppArrayType, CppFundamentalType, CppType, CppTemplateType,
    CppNamedType, KIND_COMMON_REF,
)
from src.cpp_ir.expressions import CppF2CCommonBind
from src.abi.mangle import safe_ident as _safe_ident
from src.abi.types import type_to_string
from src.abi.names import F2C_INTEGER_CTOR, F2C_INTEGER_NAME
from src.symbol_table import ScopedSymbolTable
from src.hir.nodes import HirStmt
from src.hir.dim_expr import constant_extent


def _block_lead_comment(first_decl: bool, cb: CppCommonBlock) -> str:
    """Comment line for the first member decl of a COMMON block group.

    ``// COMMON /<name>/ (<size> bytes)`` is emitted before the block's member
    declarations (readability: the comment describes the block whose members
    follow).  Only the first member decl carries it.
    """
    if not first_decl:
        return ""
    size = getattr(cb, 'size', 0) or 8
    name = getattr(cb, 'name', '')
    return f"COMMON /{name}/ ({size} bytes)"


def collect_unit_common_order(hu_body: List[HirStmt]) -> Dict[str, List[str]]:
    """Ordered per-unit COMMON view from the unit's HIR statements.

    Returns ``{block_key: [member names in COMMON statement source order]}``.
    This is the semantic authority for the layout a unit declares: the
    runtime binder chains byte offsets sequentially in binding order, so the
    member order must come from the COMMON statements themselves — NOT from
    the scoped symbol table's insertion order, which type declarations that
    precede the COMMON statement would perturb (a proxy, see AGENTS.md §5).

    Members declared across multiple COMMON statements for the same block are
    concatenated in source order (matching Fortran's cumulative layout).
    """
    from src.hir.nodes import HirDeclaration
    order: Dict[str, List[str]] = {}
    for stmt in hu_body:
        if isinstance(stmt, HirDeclaration) and stmt.var_type == "COMMON":
            key = (stmt.common_name or "_BLANK_").lower()
            members = order.setdefault(key, [])
            for v in getattr(stmt, 'variables', []):
                if v.name and v.name.lower() not in members:
                    members.append(v.name.lower())
    return order


def _common_member_elem_type(m: Optional[CppCommonMember],
                             per_unit_type: Optional[CppType],
                             default_int_width: int) -> CppType:
    """Resolve a COMMON member's array element CppType (per-unit view wins).

    ``m`` is read only when there is no per-unit type; the caller guarantees
    a record is present on that branch.
    """
    from src.cpp_ir.cpp_types import CppStringType, CppArrayType as _CAT
    if per_unit_type is not None:
        if isinstance(per_unit_type, _CAT):
            return per_unit_type.element_type
        return per_unit_type
    if m is None:
        return CppFundamentalType(F2C_INTEGER_CTOR, default_int_width)
    if isinstance(m.type, CppStringType):
        return m.type
    if isinstance(m.type, (CppFundamentalType, CppTemplateType, CppNamedType)):
        return m.type
    return CppFundamentalType(F2C_INTEGER_CTOR, default_int_width)


def _common_member_ref_type_name(m: Optional[CppCommonMember],
                                 per_unit_type: Optional[CppType]) -> str:
    """Resolve the ``common_ref<T>`` template name for a scalar member.

    ``m`` is read only when there is no per-unit type.
    """
    from src.cpp_ir.cpp_types import CppStringType as _CppStringType
    from src.type_mapping import fstring_type_name
    if per_unit_type is not None:
        if isinstance(per_unit_type, _CppStringType):
            return fstring_type_name(per_unit_type.length)
        if isinstance(per_unit_type,
                      (CppFundamentalType, CppTemplateType, CppNamedType)):
            return type_to_string(per_unit_type)
        return F2C_INTEGER_NAME
    if m is None:
        return F2C_INTEGER_NAME
    if isinstance(m.type, _CppStringType):
        return fstring_type_name(m.type.length)
    if isinstance(m.type, (CppFundamentalType, CppTemplateType, CppNamedType)):
        return type_to_string(m.type)
    return F2C_INTEGER_NAME


def _emit_common_member_decl(m: Optional[CppCommonMember], safe_mname: str,
                                extents: List[str],
                                per_unit_type: Optional[CppType],
                                first_decl: bool, cb: CppCommonBlock,
                                default_int_width: int) -> CppVarDecl:
    """Emit one COMMON member's declaration (array view or common_ref).

    ``m`` may be None only when ``per_unit_type`` is not: the two are the
    layout authorities, and the caller passes a record only when it has one.
    The element/ref-type helpers below fall back to ``m``'s own type when no
    per-unit type is supplied, so ``m`` is dereferenced exclusively on the
    branch where it is present.
    """
    lead_comment = _block_lead_comment(first_decl, cb)
    if extents:
        # COMMON members are ALIASES of the block's shared storage, never
        # owners: declare the array as a non-owning view over the block base
        # symbol (``cb.cpp_name`` — the same ABI symbol F2C_COMMON binds
        # to).  An owning ``arr`` would malloc+memset the whole block on
        # EVERY call, then _bind() throws the buffer away
        # (gap_big_common_per_call).  The F2C_COMMON binding statement below
        # re-points the view at the member's byte offset; the view only
        # carries the shape.
        base = cb.cpp_name
        return CppVarDecl(
            name=safe_mname,
            type=CppArrayType(
                element_type=_common_member_elem_type(
                    m, per_unit_type, default_int_width),
                extents=list(extents),
                lower_bounds=list(getattr(m, 'lower_bounds', [])),
                view_base=base),
            lead_comment=lead_comment)
    from src.type_mapping import common_ref_type_name
    return CppVarDecl(
        name=safe_mname,
        type=CppTemplateType(
            kind=KIND_COMMON_REF,
            name=common_ref_type_name(
                _common_member_ref_type_name(m, per_unit_type))),
        init="{}", lead_comment=lead_comment)


def _collect_unit_commons(common_blocks: List[CppCommonBlock],
                          gs: Optional[ScopedSymbolTable], declared_names: Set[str],
                          unit_common_order: Optional[Dict[str, List[str]]]
                          ) -> List[CppCommonBlock]:
    """Select this unit's COMMON blocks (per-unit view).

    ``unit_common_order`` (the unit's HIR COMMON statements in source order)
    is the semantic authority for block/member ordering — a merged-layout or
    scope-insertion order would bind members at wrong offsets when units
    declare overlapping blocks differently.  Block-name filtering falls back
    to the scoped symbol table only when the HIR order is absent.
    """
    unit_block_names: Set[str] = set()
    if unit_common_order is not None:
        unit_block_names = set(unit_common_order.keys())
    elif gs is not None:
        for n in gs.current_scope_keys():
            sym = gs.lookup_current(n)
            if sym is not None and sym.is_common and sym.common_name:
                unit_block_names.add(sym.common_name.lower() if sym.common_name else "_blank_")

    unit_commons = []
    if unit_common_order is not None:
        # Iterate the unit's COMMON statements in source order, resolving
        # each block to its merged-layout CppCommonBlock object.
        cb_by_key: Dict[str, CppCommonBlock] = {}
        for cb in common_blocks:
            if hasattr(cb, 'cpp_name'):
                cb_by_key[cb.name.lower() if cb.name else "_blank_"] = cb
        for key in unit_common_order:
            _cb = cb_by_key.get(key)
            if _cb is not None:
                unit_commons.append(_cb)
    else:
        for cb in common_blocks:
            if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
                continue

            if gs is not None:
                cb_key = cb.name.lower() if cb.name else "_blank_"
                if cb_key not in unit_block_names:
                    continue
            else:
                # Fallback: match by member name overlap (original behavior)
                cb_names = {m.name.lower() for m in cb.members if hasattr(m, 'name') and m.name}
                if not (cb_names & declared_names):
                    continue

            unit_commons.append(cb)
    return unit_commons

def _emit_common_block_bindings(cb: CppCommonBlock,
                                unit_common_order: Optional[Dict[str, List[str]]],
                                gs: Optional[ScopedSymbolTable], declared_names: Set[str],
                                param_names: Set[str], exclude: Set[str],
                                var_decls: List[CppStatement], safe_names: Set[str],
                                default_int_width: int) -> None:
    """Emit member declarations and F2C_COMMON bindings for one block."""
    if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
        return
    if unit_common_order is not None:
        cb_key = cb.name.lower() if cb.name else "_blank_"
        cb_member_map = {m.name.lower(): m for m in cb.members
                         if hasattr(m, 'name') and m.name}
        member_order = [n for n in unit_common_order.get(cb_key, [])
                        if n in cb_member_map]
    else:
        # Fallback: merged-layout member order, filtered to the members
        # this unit declared.
        member_order = [m.name.lower() for m in cb.members
                        if hasattr(m, 'name') and m.name]
        if any(mname not in declared_names for mname in member_order):
            member_order = [mname for mname in member_order
                            if mname in declared_names]
    cb_bindings = []
    first_decl = True
    for mname in member_order:
        if not mname:
            continue
        m = cb_member_map.get(mname) if gs is not None else \
            next((mm for mm in cb.members if getattr(mm, 'name', '') and
                  mm.name.lower() == mname), None)
        # Skip only when the SYMBOL TABLE is the authority and has no entry
        # for this name.  When ``gs is None`` the fallback search above is the
        # authority, and an unresolved name there must still be emitted
        # through ``_emit_common_member_binding`` (which re-resolves per
        # unit) — dropping it would silently omit a member of the COMMON
        # layout.  An earlier type-driven edit reduced this to ``m is None``,
        # which widened the skip to the fallback case and changed behaviour.
        if m is None and gs is not None:
            continue
        if mname in exclude:
            continue
        if mname in param_names:
            cb_bindings.append(mname)
            continue
        _emit_common_member_binding(
            m, mname, gs, cb, first_decl, default_int_width, var_decls,
            cb_bindings, safe_names)
        first_decl = False
    if cb_bindings:
        filtered = [n for n in cb_bindings if n not in param_names]
        if filtered:
            var_decls.append(CppExprStmt(
                expr_obj=CppF2CCommonBind(
                    block_name=cb.cpp_name,
                    block_size=cb.size,
                    comment_name=cb.name,
                    members=list(filtered))))

def _emit_common_member_binding(m: Optional[CppCommonMember], mname: str,
                                gs: Optional[ScopedSymbolTable], cb: CppCommonBlock,
                                first_decl: bool, default_int_width: int,
                                var_decls: List[CppStatement], cb_bindings: List[str],
                                safe_names: Set[str]) -> None:
    """Emit one COMMON member's declaration and binding."""
    # Per-unit dims/types: the current unit's scope symbol is authoritative
    # (this unit may declare the COMMON member with different dims/types
    # than the merged layout).
    per_unit = None
    per_unit_type = None
    _usym = None
    if gs is not None:
        _usym = gs.lookup_current(mname)
        if _usym is not None:
            per_unit_type = _usym.cpp_type
            if _usym.is_array and _usym.dimensions:
                dims = _usym.dimensions
                extents = []
                for d in dims:
                    _const = constant_extent(d)
                    if _const is not None:
                        extents.append(str(_const))
                    elif getattr(d, 'dim_expr', ''):
                        extents.append(d.dim_expr if d.dim_expr not in ("*", ":") else "0")
                    else:
                        extents.append("0")
                per_unit = extents
            else:
                per_unit = []  # explicitly scalar in this unit
    # Emit identifier = the symbol's resolved cpp_name when available:
    # DeclResolutionPass appends ``_`` on intrinsic name collisions
    # (GAMMA → gamma_), which _safe_ident() alone would not.
    safe_mname = (_usym.cpp_name if (_usym is not None and _usym.cpp_name)
                  else _safe_ident(mname))
    # Layout authority for this member: this unit's own view when it has one,
    # otherwise the merged-layout member record.  Both can be absent at once
    # (no symbol table AND the fallback member search found nothing, with no
    # per-unit symbol either) — that member is unresolvable from every
    # authority, so it is skipped rather than dereferenced.
    if per_unit is not None:
        member_extents: List[str] = per_unit
    elif m is not None:
        member_extents = m.array_extents
    else:
        return
    var_decls.append(_emit_common_member_decl(
        m, safe_mname, member_extents, per_unit_type, first_decl, cb,
        default_int_width))
    cb_bindings.append(safe_mname)
    safe_names.add(safe_mname)


def build_common_bindings(common_blocks: List[CppCommonBlock],
                          declared_names: Set[str],
                          param_names: Set[str],
                          gs: Optional[ScopedSymbolTable] = None,
                          exclude_vars: Optional[Set[str]] = None,
                          default_int_width: int = 4,
                          unit_common_order: Optional[Dict[str, List[str]]] = None
                          ) -> Tuple[List[CppStatement], List[CppCommonBlock], Set[str]]:
    """Emit COMMON block member declarations and F2C_COMMON bindings.

    The per-unit COMMON view (which blocks/members THIS unit declares, and
    with what dims/types) comes from the program-unit scoped symbol table
    (``gs``): the current unit's scope holds its COMMON members with
    ``is_common`` set and the dimensions/types THIS unit declared.  No
    sidecar per-unit collections are needed — the scoped table is the single
    authority (LLVM-style).

    ``unit_common_order`` (when supplied) overrides the ordering: it is the
    block/member order taken directly from the unit's HIR COMMON statements
    (see :func:`collect_unit_common_order`).  Scope insertion order is a
    proxy that reorders members when type declarations precede the COMMON
    statement, so the HIR order must be preferred whenever it is available.

    When ``gs`` is None (no scoped table), falls back to matching by member
    name overlap with ``declared_names``.

    ``exclude_vars``: COMMON member names in this set are NOT given
    common_ref bindings (multi-file BLOCK DATA scenarios).

    Returns:
        (var_decls, unit_commons, safe_names)
    """
    var_decls: List[CppStatement] = []
    unit_commons = _collect_unit_commons(
        common_blocks, gs, declared_names, unit_common_order)

    exclude = exclude_vars or set()
    safe_names: Set[str] = set()
    for cb in unit_commons:
        _emit_common_block_bindings(
            cb, unit_common_order, gs, declared_names, param_names, exclude,
            var_decls, safe_names, default_int_width)
    return var_decls, unit_commons, safe_names
