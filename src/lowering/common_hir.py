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
                          unit_common_block_names: Optional[Set[str]] = None,
                          unit_var_extents: Optional[Dict[str, List[str]]] = None,
                          unit_var_types: Optional[Dict[str, CppType]] = None,
                          exclude_vars: Optional[Set[str]] = None,
                          unit_common_members: Optional[Dict[str, Set[str]]] = None,
                          default_int_width: int = 4) -> tuple:
    """Emit COMMON block member declarations and F2C_COMMON bindings.

    When ``unit_common_block_names`` is provided, only COMMON blocks whose
    name appears in that set are included.  Otherwise, blocks are matched by
    member name overlap with ``declared_names`` (heuristic fallback).

    ``unit_common_members`` maps a lowercase block name to the set of member
    names THIS unit declares for that block (from its COMMON statements).
    When provided, only those members are bound.  Without it, membership is
    decided by ``declared_names`` (a flat set of all names the unit declares),
    which wrongly binds a LOCAL variable that merely shares a name with a
    member of another file's merged COMMON block.

    When ``unit_var_types`` is provided, per-unit type overrides for COMMON
    member variables.  Each key is a lowercase variable name; the value is
    the CppType that THIS unit should use (overriding the merged layout type).
    This handles cross-file COMMON type mismatches where different files have
    different implicit typing rules for the same COMMON variable.

    When ``exclude_vars`` is provided, COMMON member names in this set are
    NOT given common_ref bindings.  They remain as local variable declarations
    in the subroutine.  This is used in multi-file BLOCK DATA scenarios where
    the "C++ side" should only see a subset of COMMON block members.

    Returns:
        (var_decls, unit_commons, safe_names)
        - var_decls: List[CppStatement] — CppVarDecl + CppExprStmt for F2C_COMMON
        - unit_commons: list of CppCommonBlock referenced by this unit
        - safe_names: set of safe_ident'd member names (for body dedup)
    """
    var_decls: List[CppStatement] = []
    unit_commons = []

    for cb in common_blocks:
        if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
            continue

        # When the unit explicitly declares COMMON block names, use exact
        # block-name matching to avoid false positives from name overlap
        # (e.g. ``num2`` appearing in both ``/cmn1/`` and ``/cmn2/``).
        if unit_common_block_names is not None:
            cb_key = cb.name.lower() if cb.name else "_BLANK_"
            if cb_key not in unit_common_block_names:
                continue
        elif unit_common_members is not None:
            cb_key = cb.name.lower() if cb.name else "_BLANK_"
            if not unit_common_members.get(cb_key):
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
        if unit_common_members is not None:
            cb_key = cb.name.lower() if cb.name else "_BLANK_"
            cb_member_names = unit_common_members.get(cb_key, set())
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
            # Use per-unit extents when available (each subroutine may declare
            # the same COMMON variable with different dimensions). An entry in
            # unit_var_extents with empty list = explicitly scalar in this unit.
            # Fall back to the merged layout only when no per-unit info exists.
            # Use per-unit extents when available (each subroutine may declare
            # the same COMMON variable with different dimensions). An entry with
            # empty list = explicitly scalar in this unit.  Fall back to merged
            # layout only when no per-unit info exists.
            _per_unit = (unit_var_extents or {}).get(mname)
            if _per_unit is not None:
                extents = _per_unit
            else:
                extents = m.array_extents
            if extents:
                from src.cpp_ir.cpp_types import CppStringType
                if isinstance(m.type, CppStringType):
                    elem = m.type
                else:
                    elem = m.type if (hasattr(m.type, 'name') and m.type.name) else CppFundamentalType("f2c_integer", default_int_width)
                per_unit = (unit_var_types or {}).get(mname)
                if per_unit is not None:
                    elem = per_unit
                var_decls.append(CppVarDecl(
                    name=safe_mname, type=CppArrayType(
                        element_type=elem, extents=list(extents),
                        lower_bounds=list(getattr(m, 'lower_bounds', [])))))
            else:
                from src.cpp_ir.cpp_types import CppStringType as _CppStringType
                from src.type_mapping import fstring_type_name, common_ref_type_name
                if isinstance(m.type, _CppStringType):
                    mt_name = fstring_type_name(m.type.length)
                else:
                    mt_name = m.type.name if (hasattr(m.type, 'name') and m.type.name) else "f2c_integer"
                per_unit = (unit_var_types or {}).get(mname)
                if per_unit is not None:
                    mt_name = per_unit.name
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
