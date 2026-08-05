"""
HIR COMMON block lowering: COMMON → CppVarDecl + F2C_COMMON bindings.

Extracted from ``LowerToCppIRPass._build_common_bindings``.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Set

from src.cpp_ir.nodes import (
    CppStatement, CppVarDecl, CppExprStmt, CppCommonBlock,
)
from src.cpp_ir.cpp_types import CppArrayType, CppFundamentalType, CppType, CppTemplateType, KIND_COMMON_REF
from src.cpp_ir.expressions import CppF2CCommonBind
from src.abi.mangle import safe_ident as _safe_ident


def _block_lead_comment(first_decl: bool, cb) -> str:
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


def collect_unit_common_order(hu_body) -> Dict[str, List[str]]:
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


def build_common_bindings(common_blocks: List[CppCommonBlock],
                          declared_names: Set[str],
                          param_names: Set[str],
                          gs=None,
                          exclude_vars: Optional[Set[str]] = None,
                          default_int_width: int = 4,
                          unit_common_order: Optional[Dict[str, List[str]]] = None) -> tuple:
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
    unit_commons = []

    # Per-unit COMMON view.
    # ``unit_common_order`` (the unit's HIR COMMON statements in source order)
    # is the semantic authority for block/member ordering — the runtime
    # binder chains byte offsets sequentially, so a merged-layout or
    # scope-insertion order would bind members at wrong offsets when units
    # declare overlapping blocks differently.  Block-name filtering falls
    # back to the scoped symbol table only when the HIR order is absent.
    unit_block_names: Set[str] = set()
    if unit_common_order is not None:
        unit_block_names = set(unit_common_order.keys())
    elif gs is not None:
        for n in gs.current_scope_keys():
            sym = gs.lookup_current(n)
            if sym is not None and sym.is_common and sym.common_name:
                unit_block_names.add(sym.common_name.lower() if sym.common_name else "_blank_")

    if unit_common_order is not None:
        # Iterate the unit's COMMON statements in source order, resolving
        # each block to its merged-layout CppCommonBlock object.
        cb_by_key: Dict[str, CppCommonBlock] = {}
        for cb in common_blocks:
            if hasattr(cb, 'cpp_name'):
                cb_by_key[cb.name.lower() if cb.name else "_blank_"] = cb
        for key in unit_common_order:
            cb = cb_by_key.get(key)
            if cb is not None:
                unit_commons.append(cb)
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

    exclude = exclude_vars or set()
    safe_names: Set[str] = set()
    for cb in unit_commons:
        if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
            continue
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
            if m is None and gs is not None:
                continue
            if mname in exclude:
                continue
            if mname in param_names:
                cb_bindings.append(mname)
                continue
            # Per-unit dims/types: the current unit's scope symbol is
            # authoritative (this unit may declare the COMMON member with
            # different dimensions/types than the merged layout).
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
                            lb = d.lower if d.lower is not None else 1
                            if d.upper is not None:
                                extents.append(str(d.upper - lb + 1))
                            elif getattr(d, 'dim_expr', ''):
                                extents.append(d.dim_expr if d.dim_expr not in ("*", ":") else "0")
                            else:
                                extents.append("0")
                        per_unit = extents
                    else:
                        per_unit = []  # explicitly scalar in this unit
            # Emit identifier = the symbol's resolved cpp_name when available:
            # DeclResolutionPass appends ``_`` on intrinsic name collisions
            # (GAMMA → gamma_), which _safe_ident() alone would not.  References
            # (expr_hir / stmt_hir) already use cpp_name, so a mismatch here
            # would be a build error (decl vs ref).
            safe_mname = (_usym.cpp_name if (_usym is not None and _usym.cpp_name)
                          else _safe_ident(mname))
            if per_unit is not None:
                extents = per_unit
            else:
                extents = m.array_extents
            if extents:
                from src.cpp_ir.cpp_types import CppStringType
                if isinstance(m.type, CppStringType):
                    elem = m.type
                else:
                    elem = m.type if (hasattr(m.type, 'name') and m.type.name) else CppFundamentalType("f2c_integer", default_int_width)
                if per_unit_type is not None:
                    from src.cpp_ir.cpp_types import CppArrayType as _CAT
                    if isinstance(per_unit_type, _CAT):
                        elem = per_unit_type.element_type
                    else:
                        elem = per_unit_type
                var_decls.append(CppVarDecl(
                    name=safe_mname,
                    type=CppArrayType(
                        element_type=elem, extents=list(extents),
                        lower_bounds=list(getattr(m, 'lower_bounds', []))),
                    lead_comment=_block_lead_comment(first_decl, cb)))
            else:
                from src.cpp_ir.cpp_types import CppStringType as _CppStringType
                from src.type_mapping import fstring_type_name, common_ref_type_name
                if per_unit_type is not None:
                    if isinstance(per_unit_type, _CppStringType):
                        mt_name = fstring_type_name(per_unit_type.length)
                    else:
                        mt_name = per_unit_type.name if (hasattr(per_unit_type, 'name') and per_unit_type.name) else "f2c_integer"
                elif isinstance(m.type, _CppStringType):
                    mt_name = fstring_type_name(m.type.length)
                else:
                    mt_name = m.type.name if (hasattr(m.type, 'name') and m.type.name) else "f2c_integer"
                var_decls.append(CppVarDecl(
                    name=safe_mname,
                    type=CppTemplateType(kind=KIND_COMMON_REF,
                                         name=common_ref_type_name(mt_name)),
                    init="{}", lead_comment=_block_lead_comment(first_decl, cb)))
            first_decl = False
            cb_bindings.append(safe_mname)
            safe_names.add(safe_mname)
        if cb_bindings:
            filtered = [n for n in cb_bindings if n not in param_names]
            if filtered:
                var_decls.append(CppExprStmt(
                    expr_obj=CppF2CCommonBind(
                        block_name=cb.cpp_name,
                        block_size=cb.size,
                        comment_name=cb.name,
                        members=list(filtered))))
    return var_decls, unit_commons, safe_names
