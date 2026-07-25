"""
EQUIVALENCE code generation: Fortran EQUIVALENCE groups → CppIR aliases.

Extracted from ``FortranToCppTransformer._emit_equiv_aliases``.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any
import re

from src.cpp_ir.nodes import (CppStatement, CppVarDecl, CppExprStmt,
                               CppCommonBlock, CppIf, CppCompound, CppFor,
                               CppGoto, CppSwitch, CppLabel)
from src.cpp_ir.cpp_types import CppFundamentalType, CppStringType, CppArrayType, CppType, CppNamedType
from src.cpp_ir.expressions import CppRawExpr
from src.lowering.expr import expr_str as _expr_str, dim_to_str as _dim_to_str
from src.abi.mangle import safe_ident


def _cpp_type_name(t: CppType) -> str:
    """Get C++ type name from a CppType."""
    if t is None:
        return "f2c_integer"
    if hasattr(t, 'name') and t.name:
        return t.name
    if isinstance(t, CppStringType):
        return f"f2c::fstring<{t.length}>"
    if isinstance(t, CppArrayType) and isinstance(t.element_type, CppStringType):
        return f"f2c::fstring<{t.element_type.length}>"
    if isinstance(t, CppArrayType) and hasattr(t.element_type, 'name'):
        return t.element_type.name
    if isinstance(t, CppArrayType):
        return "auto"
    return "f2c_integer"


def emit_equiv_aliases(body_stmts: List[CppStatement],
                       equiv_groups: List[list],
                       declared: Dict[str, CppType],
                       symtab=None,
                       int_width: int = 4,
                       common_member_dims: dict = None,
                       diagnostics=None):
    """Emit EQUIVALENCE reference aliases as CppExprStmts.

    For each equivalence group, the first variable is the "primary"
    and subsequent variables get reference aliases.  When the same
    alias name appears in multiple groups (transitive equivalence),
    only the first alias is emitted.

    Args:
        body_stmts: Mutable list — alias stmts are inserted in-place.
        equiv_groups: List of EQUIVALENCE groups, each a list of member dicts.
        declared: Map of variable name → CppType.
        symtab: SymbolTable for lookups.
        int_width: Integer width in bytes.
        common_member_dims: Dict of COMMON member dimension info.
        diagnostics: DiagnosticCollector for error reporting.
    """
    if common_member_dims is None:
        common_member_dims = {}

    # Reorder equivalence groups: prefer COMMON-backed members as primary.
    for gi, group in enumerate(equiv_groups):
        if len(group) < 2:
            continue
        common_primary_idx = -1
        for mi, member in enumerate(group):
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if mname:
                msym = symtab.lookup(mname.lower()) if symtab else None
                if msym and msym.is_common:
                    common_primary_idx = mi
                    break
        if common_primary_idx > 0:
            equiv_groups[gi] = [group[common_primary_idx]] + [
                m for i, m in enumerate(group) if i != common_primary_idx
            ]

    # Recalculate aliased names from potentially reordered groups
    aliased_names = set()
    for group in equiv_groups:
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if mname:
                aliased_names.add(mname.lower())

    # Topological sort: groups where a member's primary is also an alias
    # in another group must be emitted after that group.
    all_primaries = {g[0].get("name", "").lower() if isinstance(g[0], dict) else "" for g in equiv_groups}
    equiv_groups.sort(key=lambda g: (
        1 if (g[0].get("name", "").lower() if isinstance(g[0], dict) else "") in aliased_names else 0,
    ))

    # Recalculate aliased names after sorting
    aliased_names = set()
    for group in equiv_groups:
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if mname:
                aliased_names.add(mname.lower())

    # Detect EQUIVALENCE groups where CHARACTER variables of different
    # sizes share storage.
    char_equiv_groups: set = set()
    for group in equiv_groups:
        if len(group) < 2:
            continue
        primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
        primary_low = primary.lower()
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if not mname:
                continue
            mlow = mname.lower()
            prim_type = declared.get(primary_low)
            alias_type = declared.get(mlow)
            if (isinstance(prim_type, CppStringType) and isinstance(alias_type, CppStringType)
                    and prim_type.length != alias_type.length):
                char_equiv_groups.add((primary_low, mlow))
                aliased_names.add(primary_low)

    # Check for complex EQUIVALENCE with array-element + substring offsets
    for group in equiv_groups:
        if len(group) < 2:
            continue
        prim_idx = group[0].get("indices", []) if isinstance(group[0], dict) else []
        prim_ss = group[0].get("substr_start") if isinstance(group[0], dict) else None
        if prim_idx and (prim_ss is not None):
            for member in group[1:]:
                memb_idx = member.get("indices", []) if isinstance(member, dict) else []
                memb_ss = member.get("substr_start") if isinstance(member, dict) else None
                if memb_idx and (memb_ss is not None):
                    pass

    # Remove CppVarDecl for aliased names (they become reference aliases)
    body_stmts[:] = [s for s in body_stmts
                     if not (isinstance(s, CppVarDecl) and s.name.lower() in aliased_names)]

    # Find position after the last CppVarDecl
    insert_pos = 0
    for i, s in enumerate(body_stmts):
        if isinstance(s, CppVarDecl):
            insert_pos = i + 1

    alias_stmts: List[CppStatement] = []
    emitted_aliases: set = set()

    for group in equiv_groups:
        if len(group) < 2:
            continue
        primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
        primary_idx = group[0].get("indices", []) if isinstance(group[0], dict) else []
        primary_low = primary.lower()
        if not primary:
            continue
        primary_name = primary_low
        safe_primary_name = safe_ident(primary_name)

        # Ensure primary variable is declared (may be implicitly typed via EQUIVALENCE)
        if primary_low not in declared:
            from src.cpp_ir.cpp_types import CppFundamentalType
            first = primary_low[0] if primary_low else 'x'
            _prim_cpp_type = (CppFundamentalType("f2c_integer", int_width)
                              if first in 'ijklmn'
                              else CppFundamentalType("f2c_real", 4 if int_width == 4 else 8))
            _msym = symtab.lookup(primary_low) if symtab else None
            if _msym and _msym.is_array and _msym.dimensions:
                extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in _msym.dimensions]
                _prim_type = CppArrayType(element_type=_prim_cpp_type, extents=extents)
                _alias_decl = CppVarDecl(name=primary_low, type=_prim_type)
            else:
                _prim_type = _prim_cpp_type
                _alias_decl = CppVarDecl(name=primary_low, type=_prim_type, init="{0}")
            body_stmts.insert(insert_pos, _alias_decl)
            insert_pos += 1
            declared[primary_low] = _prim_type

        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            member_idx = member.get("indices", []) if isinstance(member, dict) else []
            if not mname:
                continue
            mlow = mname.lower()
            safe_mlow = safe_ident(mlow)
            if mlow in emitted_aliases:
                continue
            emitted_aliases.add(mlow)

            mtype = declared.get(mlow)
            if mtype is None:
                mtype = CppFundamentalType("f2c_integer", int_width)

            cpp_name = _cpp_type_name(mtype)

            alias_sym = symtab.lookup(mlow) if symtab else None
            alias_is_arr = alias_sym and alias_sym.is_array
            alias_dims = (alias_sym.dimensions if alias_sym else None)

            prim_sym2 = symtab.lookup(primary_low) if symtab else None
            prim_is_arr = prim_sym2 and (prim_sym2.is_array or primary_low in common_member_dims)

            if primary_idx and member_idx and alias_is_arr and alias_dims:
                alias_dim_strs = []
                for d in alias_dims:
                    if type(d).__name__ == 'HirDim':
                        alias_dim_strs.append(str(d.upper if d.upper is not None else (d.lower if d.lower is not None else 1)))
                    else:
                        ds = str(d[-1]).lower() if isinstance(d, list) else str(d).lower()
                        alias_dim_strs.append(ds)
                p0 = str(primary_idx[0]) if not isinstance(primary_idx[0], dict) else _expr_str(primary_idx[0]) or "1"
                m0 = str(member_idx[0]) if not isinstance(member_idx[0], dict) else _expr_str(member_idx[0]) or "1"
                # Check if primary is a common_ref scalar — use ._ptr instead of &
                prim_is_common_ref = isinstance(prim_type, CppNamedType) and 'common_ref<' in prim_type.name
                if prim_is_arr:
                    addr_prim = f"{primary_name}.data()"
                elif prim_is_common_ref:
                    addr_prim = f"{primary_name}._ptr"
                else:
                    addr_prim = f"&{primary_name}"
                # Compute alias total element count to check if primary is large enough
                alias_total = 1
                for ds in alias_dim_strs:
                    try:
                        alias_total *= int(ds)
                    except (ValueError, TypeError):
                        alias_total = 0
                        break
                # If alias needs more space than primary provides, allocate a shared buffer
                if prim_is_arr and not prim_is_common_ref and alias_total > 0:
                    prim_extent = 1
                    if prim_sym2 and hasattr(prim_sym2, 'cpp_type'):
                        pt = prim_sym2.cpp_type
                        if isinstance(pt, CppArrayType) and pt.extents:
                            for e in pt.extents:
                                try:
                                    prim_extent *= int(e)
                                except (ValueError, TypeError):
                                    prim_extent = 0
                                    break
                        elif isinstance(pt, CppArrayType):
                            prim_extent = 0
                    if alias_total > prim_extent and alias_total > 0:
                        # Allocate shared buffer in terms of the element type
                        buf_name = f"_f2c_equiv_{primary_low}_{mlow}"
                        buf_size = f"{alias_total} * sizeof({cpp_name})"
                        if not any(buf_name in str(s) for s in alias_stmts):
                            alias_stmts.insert(0, CppExprStmt(
                                expr_obj=CppRawExpr(text=f"char {buf_name}[{buf_size}] = {{}}"),
                            ))
                        addr_prim = buf_name
                alias_text = (f"f2c::arr_view<{cpp_name}, {len(alias_dim_strs)}> {safe_mlow}"
                              f"(reinterpret_cast<{cpp_name}*>(reinterpret_cast<char*>({addr_prim}) + ({p0} - {m0}) * static_cast<int>(sizeof({cpp_name}))), "
                              f"std::array<int, {len(alias_dim_strs)}>{{{', '.join(alias_dim_strs)}}});")
            elif primary_idx and member_idx and alias_is_arr:
                p0 = str(primary_idx[0]) if not isinstance(primary_idx[0], dict) else _expr_str(primary_idx[0]) or "1"
                m0 = str(member_idx[0]) if not isinstance(member_idx[0], dict) else _expr_str(member_idx[0]) or "1"
                alias_text = f"{cpp_name}* {safe_mlow} = reinterpret_cast<{cpp_name}*>(&{safe_primary_name}(({p0} - {m0}) + 1));"
            elif primary_idx and member_idx:
                p0 = str(primary_idx[0]) if not isinstance(primary_idx[0], dict) else _expr_str(primary_idx[0]) or "1"
                m0 = str(member_idx[0]) if not isinstance(member_idx[0], dict) else _expr_str(member_idx[0]) or "1"
                alias_text = f"{cpp_name}* {safe_mlow} = reinterpret_cast<{cpp_name}*>(&{safe_primary_name}(({p0} - {m0}) + 1));"
            elif primary_idx and not member_idx:
                # Primary has index (e.g. a(2)), member has none: offset to primary index
                p0 = str(primary_idx[0]) if not isinstance(primary_idx[0], dict) else _expr_str(primary_idx[0]) or "1"
                prim_is_common_ref = isinstance(prim_type, CppNamedType) and 'common_ref<' in prim_type.name
                if prim_is_arr:
                    addr_prim = f"{safe_primary_name}.data()"
                elif prim_is_common_ref:
                    addr_prim = f"{safe_primary_name}._ptr"
                else:
                    addr_prim = f"&{safe_primary_name}"
                alias_text = f"{cpp_name}& {safe_mlow} = *reinterpret_cast<{cpp_name}*>(reinterpret_cast<char*>({addr_prim}) + ({p0} - 1) * static_cast<int>(sizeof({cpp_name})));"
            else:
                if alias_is_arr and alias_dims:
                    dim_strs = []
                    for d in alias_dims:
                        # Handle HirDim objects from new codegen path
                        if type(d).__name__ == 'HirDim':
                            if d.upper is not None:
                                dim_strs.append(str(d.upper))
                            elif d.lower is not None:
                                dim_strs.append(str(d.lower))
                            else:
                                dim_strs.append("0")
                        elif isinstance(d, list):
                            lo, hi = d[0], d[-1] if len(d) >= 2 else (1, d[0])
                            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                                dim_strs.append(str(int(hi) - int(lo) + 1))
                            elif isinstance(hi, (int, float)):
                                dim_strs.append(str(int(hi)))
                            else:
                                dim_strs.append(str(hi).lower())
                        elif isinstance(d, (int, float)):
                            dim_strs.append(str(int(d)))
                        else:
                            dim_strs.append(_dim_to_str(d).lower())
                    dim_args = ", ".join(dim_strs)
                    rank = len(dim_strs)
                    if prim_is_arr:
                        alias_text = (f"f2c::arr_view<{cpp_name}, {rank}> {safe_mlow}"
                                      f"(reinterpret_cast<{cpp_name}*>(reinterpret_cast<char*>({safe_primary_name}.data())), "
                                      f"std::array<int, {rank}>{{{dim_args}}});")
                    else:
                        alias_text = (f"f2c::arr_view<{cpp_name}, {rank}> {safe_mlow}"
                                      f"(reinterpret_cast<{cpp_name}*>(reinterpret_cast<char*>(&{safe_primary_name})), "
                                      f"std::array<int, {rank}>{{{dim_args}}});")
                elif (primary_low, mlow) in char_equiv_groups:
                    prim_type = declared.get(primary_low)
                    alias_type = declared.get(mlow)
                    all_starts = []
                    p_ss = None
                    if isinstance(group[0], dict):
                        ss = group[0].get("substr_start")
                        if ss and isinstance(ss, dict):
                            p_ss = int(ss.get("value", 1))
                            all_starts.append(p_ss)
                    for gmember in group[1:]:
                        if isinstance(gmember, dict):
                            ss = gmember.get("substr_start")
                            if ss and isinstance(ss, dict):
                                all_starts.append(int(ss.get("value", 1)))
                    if all_starts:
                        max_ss = max(all_starts)
                        p_off = max_ss - (p_ss or 1)
                        m_ss_raw = member.get("substr_start")
                        m_ss = int(m_ss_raw.get("value", 1)) if isinstance(m_ss_raw, dict) else 1
                        m_off = max_ss - m_ss
                        p_len = prim_type.length if hasattr(prim_type, 'length') else 0
                        m_len = mtype.length if hasattr(mtype, 'length') else 0
                        buf_size = max(p_off + p_len, m_off + m_len) + 1
                        buf_name = f"_f2c_equiv_{primary_low}_{mlow}"
                        if not any(buf_name in str(s) for s in alias_stmts):
                            alias_stmts.insert(0, CppExprStmt(
                                expr_obj=CppRawExpr(text=f"char {buf_name}[{buf_size}] = {{}}"),
                            ))
                        p_type_name = _cpp_type_name(prim_type)
                        if p_off:
                            at = f"{p_type_name}& {safe_primary_name} = *reinterpret_cast<{p_type_name}*>({buf_name} + {p_off});"
                        else:
                            at = f"{p_type_name}& {safe_primary_name} = *reinterpret_cast<{p_type_name}*>({buf_name});"
                        alias_stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=at)))
                        if m_off:
                            alias_text = f"{cpp_name}& {safe_mlow} = *reinterpret_cast<{cpp_name}*>({buf_name} + {m_off});"
                        else:
                            alias_text = f"{cpp_name}& {safe_mlow} = *reinterpret_cast<{cpp_name}*>({buf_name});"
                    else:
                        max_len = max(prim_type.length if hasattr(prim_type, 'length') else 0,
                                      mtype.length if hasattr(mtype, 'length') else 0)
                        buf_name = f"_f2c_equiv_{primary_low}_{mlow}"
                        if not any(buf_name in str(s) for s in alias_stmts):
                            alias_stmts.insert(0, CppExprStmt(
                                expr_obj=CppRawExpr(text=f"char {buf_name}[{max_len}] = {{}}"),
                            ))
                        at = f"{_cpp_type_name(prim_type)}& {safe_primary_name} = *reinterpret_cast<{_cpp_type_name(prim_type)}*>({buf_name});"
                        alias_stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=at)))
                        alias_text = f"{cpp_name}& {safe_mlow} = *reinterpret_cast<{cpp_name}*>({buf_name});"
                else:
                    if prim_is_arr:
                        alias_text = f"{cpp_name}& {safe_mlow} = *reinterpret_cast<{cpp_name}*>({safe_primary_name}.data());"
                    elif isinstance(prim_type, CppNamedType) and 'common_ref<' in prim_type.name:
                        addr_prim = f"reinterpret_cast<char*>({safe_primary_name}._ptr)"
                        alias_text = f"{cpp_name}& {safe_mlow} = *reinterpret_cast<{cpp_name}*>({addr_prim});"
                    else:
                        alias_text = f"{cpp_name}& {safe_mlow} = *reinterpret_cast<{cpp_name}*>(&{safe_primary_name});"
            alias_stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=alias_text)))

    # Insert after declarations
    for i, s in enumerate(alias_stmts):
        body_stmts.insert(insert_pos + i, s)
