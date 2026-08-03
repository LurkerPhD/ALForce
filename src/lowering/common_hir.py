"""
HIR COMMON block lowering: COMMON → CppVarDecl + F2C_COMMON bindings.

Extracted from ``LowerToCppIRPass._build_common_bindings``.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Set

from src.cpp_ir.nodes import (
    CppStatement, CppVarDecl, CppExprStmt, CppCommonBlock,
)
from src.cpp_ir.cpp_types import CppArrayType, CppNamedType, CppFundamentalType, CppType
from src.cpp_ir.expressions import CppF2CCommonBind
from src.abi.mangle import safe_ident as _safe_ident


def build_common_bindings(common_blocks: List[CppCommonBlock],
                          declared_names: Set[str],
                          param_names: Set[str],
                          gs=None,
                          exclude_vars: Optional[Set[str]] = None,
                          default_int_width: int = 4) -> tuple:
    """Emit COMMON block member declarations and F2C_COMMON bindings.

    The per-unit COMMON view (which blocks/members THIS unit declares, and
    with what dims/types) comes from the program-unit scoped symbol table
    (``gs``): the current unit's scope holds its COMMON members with
    ``is_common`` set and the dimensions/types THIS unit declared.  No
    sidecar per-unit collections are needed — the scoped table is the single
    authority (LLVM-style).

    When ``gs`` is None (no scoped table), falls back to matching by member
    name overlap with ``declared_names``.

    ``exclude_vars``: COMMON member names in this set are NOT given
    common_ref bindings (multi-file BLOCK DATA scenarios).

    Returns:
        (var_decls, unit_commons, safe_names)
    """
    var_decls: List[CppStatement] = []
    unit_commons = []

    # Per-unit COMMON view from the scoped symbol table
    unit_block_names: Set[str] = set()
    unit_member_by_block: Dict[str, Set[str]] = {}
    if gs is not None:
        for n in gs.current_scope_keys():
            sym = gs.lookup_current(n)
            if sym is not None and sym.is_common and sym.common_name:
                bk = sym.common_name.lower() if sym.common_name else "_blank_"
                unit_block_names.add(bk)
                unit_member_by_block.setdefault(bk, set()).add(n)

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
        if gs is not None:
            cb_key = cb.name.lower() if cb.name else "_blank_"
            cb_member_names = unit_member_by_block.get(cb_key, set())
        else:
            cb_member_names = None
        cb_bindings = []
        for m in cb.members:
            if not (hasattr(m, 'name') and m.name):
                continue
            mname = m.name.lower()
            if cb_member_names is not None:
                if mname not in cb_member_names:
                    continue
            elif mname not in declared_names:
                continue
            if mname in exclude:
                continue
            if mname in param_names:
                cb_bindings.append(mname)
                continue
            safe_mname = _safe_ident(mname)
            # Per-unit dims/types: the current unit's scope symbol is
            # authoritative (this unit may declare the COMMON member with
            # different dimensions/types than the merged layout).
            per_unit = None
            per_unit_type = None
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
                    name=safe_mname, type=CppArrayType(
                        element_type=elem, extents=list(extents),
                        lower_bounds=list(getattr(m, 'lower_bounds', [])))))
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
                    name=safe_mname, type=CppNamedType(name=common_ref_type_name(mt_name)),
                    init="{}"))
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
