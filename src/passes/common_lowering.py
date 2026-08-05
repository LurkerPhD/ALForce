"""
COMMON block lowering pass.

Consumes layout information from ``CommonLayoutPass`` (ctx.common_layouts)
and type information from ``ImplicitResolverPass`` (ctx.implicit_types)
to produce ``CppCommonBlock`` IR nodes ready for code emission.

After this pass, ``ctx.common_blocks_ir`` contains the full CppIR
representation of all COMMON blocks.  The transformer no longer
needs to scan bodies or compute layouts — it just emits.
"""

from __future__ import annotations
from typing import Dict, List, Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.nodes import CppCommonBlock, CppCommonMember
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
)
from src.type_mapping import TypeMappingFlags, double_precision_size


class CommonLoweringPass(Pass):
    """Build CppCommonBlock IR from pre-computed layouts and types.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same dict (side effect: ctx.common_blocks_ir populated)
    """

    name = "common-lowering"
    description = "Build CppCommonBlock IR from computed layouts"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"common_layouts", "implicit_types", "global_symbols", "equiv_groups"}
    produces: Set[str] = {"common_blocks_ir", "file_common_blocks"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)
        layouts = ctx.common_layouts or {}
        implicit_types = ctx.implicit_types or {}
        global_symbols = ctx.global_symbols
        equiv_groups_all = ctx.equiv_groups or {}

        common_blocks: List[CppCommonBlock] = []

        for block_key, layout in layouts.items():
            from src.cpp_ir.emitter import emit_abi_func_name
            cpp_name = layout.get("cpp_name", emit_abi_func_name(block_key))
            members = []
            for m in layout.get("members", []):
                mname = m["name"]
                # Prefer type from global_symbols for Cray pointer variables
                # (they have cpp_type=f2c_i8 instead of fortran_type=INTEGER → f2c_integer)
                gs_sym = global_symbols.get(mname.lower())
                if gs_sym and getattr(gs_sym, 'cpp_type', None) and \
                   hasattr(gs_sym.cpp_type, 'name') and gs_sym.cpp_type.name == 'f2c_i8':
                    cpp_type = gs_sym.cpp_type
                else:
                    cpp_type = self._resolve_type(mname, m.get("fortran_type", "REAL"),
                                                   implicit_types, flags)
                dims = m.get("dimensions", [])
                members.append(CppCommonMember(
                    name=mname,
                    type=cpp_type,
                    offset=m.get("offset", 0),
                    is_array=bool(dims),
                    array_extents=[str(self._dim_size(d)) for d in dims],
                    lower_bounds=[str(self._dim_lower(d)) for d in dims],
                ))

            # Adjust COMMON block size for EQUIVALENCE: if any equivalence
            # group references a member of this COMMON block, compute the
            # max byte extent needed across all aliases.
            #
            # Both the block association and the alias sizing are resolved
            # against the group's own unit scope: a COMMON member is only
            # associated with the block declared by its unit (a same-named
            # member in an unrelated unit's block must not hijack it), and an
            # alias's byte extent comes from the local declaration (e.g.
            # ``INTEGER IZ(1)``) rather than the merged global symbol, which
            # may carry a much larger cross-unit dimension.
            base_size = layout.get("size", 0)
            max_extent = base_size
            for unit_key, _groups in equiv_groups_all.items():
                unit_name = unit_key[1] if isinstance(unit_key, tuple) and len(unit_key) > 1 else ""
                if unit_name:
                    global_symbols.set_current_unit(unit_name)
                try:
                    for group in _groups:
                        if not group:
                            continue
                        _common_idx = -1
                        for mi, member in enumerate(group):
                            mname = member.get("name", "").lower() if isinstance(member, dict) else ""
                            if not mname:
                                continue
                            local_sym = global_symbols.lookup_current(mname)
                            if local_sym is None:
                                local_sym = global_symbols.lookup_global(mname)
                            if local_sym is not None and local_sym.is_common and \
                               local_sym.common_name and local_sym.common_name.lower() == block_key:
                                _common_idx = mi
                                break
                        if _common_idx < 0:
                            continue
                        comm_member = group[_common_idx] if isinstance(group[_common_idx], dict) else {}
                        comm_name = comm_member.get("name", "").lower()
                        comm_indices = comm_member.get("indices", [])
                        comm_gs = global_symbols.get(comm_name)
                        comm_elem_size = self._get_elem_size(comm_gs, flags)
                        comm_first_idx = self._parse_int_index(comm_indices, 0, 1)
                        for mi, member in enumerate(group):
                            if mi == _common_idx:
                                continue
                            if not isinstance(member, dict):
                                continue
                            mname = member.get("name", "").lower()
                            mindices = member.get("indices", [])
                            mgs = global_symbols.get(mname)
                            m_elem_size = self._get_elem_size(mgs, flags)
                            m_first_idx = self._parse_int_index(mindices, 0, 1)
                            # Compute byte offset from equivalence point to this alias's first element
                            byte_off = (1 - m_first_idx) * m_elem_size
                            # Compute COMMON member's own base offset within the block
                            comm_base_off = (comm_first_idx - 1) * comm_elem_size
                            total_off = comm_base_off + byte_off
                            if total_off < 0:
                                total_off = 0
                            # Compute total byte size of this alias
                            alias_byte_size = self._alias_byte_extent(mgs, flags)
                            if alias_byte_size > 0:
                                extent = total_off + alias_byte_size
                                if extent > max_extent:
                                    max_extent = extent
                finally:
                    global_symbols.set_current_unit(None)
            cb_size = max_extent

            cb = CppCommonBlock(
                name=block_key,
                cpp_name=cpp_name,
                size=cb_size,
                members=members,
                declaring_files=list(layout.get("declaring_files", [])),
            )
            common_blocks.append(cb)

        ctx.common_blocks_ir = common_blocks

        # Per-file COMMON view (LLVM-style analysis output): one reverse
        # index over the blocks' declaring_files, so lowering can look up
        # "this file's blocks" in O(1) instead of re-filtering the global
        # list per file.  Declaration order of common_blocks_ir is kept.
        file_common_blocks: Dict[str, List[CppCommonBlock]] = {}
        for cb in common_blocks:
            for fid in cb.declaring_files:
                file_common_blocks.setdefault(fid, []).append(cb)
        ctx.file_common_blocks = file_common_blocks
        return PassResult.success(input_data)

    @staticmethod
    def _get_elem_size(gs_sym, flags: TypeMappingFlags) -> int:
        """Get element byte size from a global symbol or default."""
        if gs_sym and hasattr(gs_sym, 'cpp_type') and gs_sym.cpp_type:
            ct = gs_sym.cpp_type
            if hasattr(ct, 'element_type'):
                ct = ct.element_type
            if hasattr(ct, 'size'):
                return ct.size
            if hasattr(ct, 'name'):
                if ct.name in ('f2c_integer', 'f2c_logical'):
                    return flags.int_width
                if ct.name in ('f2c_real',):
                    return flags.real_width
                if ct.name in ('f2c_double',):
                    return double_precision_size(flags)
                if ct.name in ('f2c_i8',):
                    return 8
        return flags.int_width

    @staticmethod
    def _parse_int_index(indices, default, default2) -> int:
        """Extract first integer index from indices list, with fallback."""
        if indices and len(indices) > 0:
            v = indices[0]
            if isinstance(v, (int, float)):
                return int(v)
            if isinstance(v, dict):
                return int(v.get("value", default2))
        return default2

    @staticmethod
    def _alias_byte_extent(gs_sym, flags: TypeMappingFlags) -> int:
        """Compute total byte extent of an alias variable."""
        if not gs_sym:
            return 0
        elem_size = CommonLoweringPass._get_elem_size(gs_sym, flags)
        if getattr(gs_sym, 'is_array', False) and getattr(gs_sym, 'dimensions', None):
            total_elems = 1
            for d in gs_sym.dimensions:
                if d.upper is not None and d.lower is not None:
                    sz = d.upper - d.lower + 1
                elif d.upper is not None:
                    sz = d.upper
                else:
                    sz = 1
                if sz < 1:
                    sz = 1
                total_elems *= sz
            if total_elems > 0:
                return total_elems * elem_size
        return elem_size

    # ── Type resolution ───────────────────────────────────────

    @staticmethod
    def _resolve_type(vname: str, fort_type: str,
                       implicit_types: Dict[tuple, Dict[str, CppType]],
                       flags: TypeMappingFlags) -> CppType:
        """Resolve a COMMON member's CppType from its Fortran type string.

        Priority:
        1. Explicit fort_type (if known, not default "REAL")
        2. Implicit types from the same file/unit (future: pass unit key)
        3. Fortran type mapping fallback
        """
        # Map explicit Fortran types FIRST — they come from the actual
        # declaration (e.g. ``INTEGER a``) and are authoritative over
        # implicit types from other units (which may have different
        # implicit rules for the same variable name).
        # Handle kind-suffixed types (INTEGER*2, REAL*4, etc.)
        import re
        m = re.match(r'(INTEGER)\*(\d+)', fort_type)
        if m:
            sz = int(m.group(2))
            name_map = {2: 'f2c_i2', 4: 'f2c_i4', 8: 'f2c_i8'}
            return CppFundamentalType(name_map.get(sz, 'f2c_integer'), sz)
        m = re.match(r'(REAL)\*(\d+)', fort_type)
        if m:
            sz = int(m.group(2))
            return CppFundamentalType('f2c_r8' if sz == 8 else 'f2c_r4', sz)
        m = re.match(r'(LOGICAL)\*(\d+)', fort_type)
        if m:
            sz = int(m.group(2))
            name_map = {1: 'f2c_l1', 2: 'f2c_l2', 4: 'f2c_logical'}
            return CppFundamentalType(name_map.get(sz, 'f2c_logical'), sz)
        m = re.match(r'(COMPLEX)\*(\d+)', fort_type)
        if m:
            sz = int(m.group(2))
            name_map = {8: 'f2c_complex', 16: 'f2c_dcomplex'}
            return CppFundamentalType(name_map.get(sz, 'f2c_complex'), sz)
        if fort_type in ("INTEGER",):
            return CppFundamentalType("f2c_integer", flags.int_width)
        if fort_type in ("REAL",):
            return CppFundamentalType("f2c_real", flags.real_width)
        if fort_type in ("DOUBLE PRECISION", "DOUBLE"):
            return CppFundamentalType("f2c_double", double_precision_size(flags))
        if fort_type in ("COMPLEX",):
            # Bare COMPLEX follows the real width: promoted to COMPLEX*16
            # (f2c_dcomplex) under -r8, COMPLEX*8 (f2c_complex) otherwise.
            if flags.real_width >= 8:
                return CppFundamentalType("f2c_dcomplex", 16)
            return CppFundamentalType("f2c_complex", 8)
        if fort_type in ("LOGICAL",):
            return CppFundamentalType("f2c_logical", flags.int_width)
        if fort_type.startswith("CHARACTER"):
            m = re.search(r'\*(\d+)', fort_type)
            if m:
                return CppStringType(length=int(m.group(1)))
            return CppFundamentalType("char", 1)

        # Fallback: try implicit types (for default-typed variables)
        for unit_types in implicit_types.values():
            if vname in unit_types:
                return unit_types[vname]

        return CppFundamentalType("f2c_real", flags.real_width)

    @staticmethod
    def _dim_size(d):
        """Compute array size from a dimension descriptor. Returns int for
        resolved sizes or str for symbolic dimension expressions."""
        if isinstance(d, list):
            if len(d) >= 2:
                lo, hi = d[0], d[-1]
                if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                    return int(hi) - int(lo) + 1
            if len(d) >= 1:
                if isinstance(d[-1], (int, float)):
                    return int(d[-1])
                if isinstance(d[-1], str):
                    return d[-1]  # symbolic dim_expr
        if isinstance(d, (int, float)):
            return int(d)
        if isinstance(d, str):
            return d
        return 1

    @staticmethod
    def _dim_lower(d) -> int:
        """Extract lower bound from a dimension descriptor (default 1)."""
        if isinstance(d, list) and len(d) >= 2:
            lo = d[0]
            if isinstance(lo, (int, float)):
                return int(lo)
        return 1