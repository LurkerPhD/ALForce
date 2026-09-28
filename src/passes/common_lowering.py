"""
COMMON block lowering pass.

Consumes layout information from ``CommonLayoutPass`` (ctx.common_layouts)
and type information from ``ImplicitResolverPass`` (ctx.implicit_types)
to produce ``CppCommonBlock`` IR nodes ready for code emission.

After this pass, ``ctx.common_blocks_ir`` contains the full CppIR
representation of all COMMON blocks.  The transformer no longer
needs to scan bodies or compute layouts — it just emits.

NOTE (audit B2): this is an ANALYSIS pass whose output happens to be
expressed as CppIR ``CppCommonBlock`` nodes (a per-file COMMON view).  It
performs no statement/expression construction — the guard test
``test_cppir_node_construction_in_transform_py`` exempts it for exactly
this reason.
"""

from __future__ import annotations
from typing import Dict, List, Any, Set, Optional

from src.symbol_table import ScopedSymbolTable, HirSymbol
from src.hir.dim_expr import fold_const_extent
from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.nodes import CppCommonBlock, CppCommonMember
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppStringType,
    is_i8_cpp_type,
)
from src.type_mapping import (
    TypeMappingFlags, double_precision_size,
    fortran_scalar_cpp_name, fortran_scalar_size,
)
from src.abi.names import F2C_INTEGER_CTOR, F2C_REAL_CTOR, F2C_DOUBLE_CTOR, F2C_LOGICAL_CTOR, complex_ctor_name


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
            members = self._build_common_members(
                layout, global_symbols, implicit_types, flags)
            cb_size = self._equiv_adjusted_size(
                layout, equiv_groups_all, global_symbols, flags, block_key)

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

    def _build_common_members(self, layout: Dict[str, Any], global_symbols: ScopedSymbolTable, implicit_types: Dict[tuple, Dict[str, CppType]],
                              flags: TypeMappingFlags) -> List[CppCommonMember]:
        """Build the CppCommonMember list for one COMMON block layout."""
        members = []
        for m in layout.get("members", []):
            mname = m["name"]
            # Prefer type from global_symbols for Cray pointer variables
            # (cpp_type=f2c_i8 instead of fortran_type=INTEGER → f2c_integer).
            gs_sym = global_symbols.get(mname.lower())
            # The i8 shortcut stands in for an absent symbol only when its own
            # cpp_type is set: ``is_i8_cpp_type(None)`` is False, so this
            # states the same condition in a form the checker can narrow.
            if gs_sym is not None and gs_sym.cpp_type is not None \
                    and is_i8_cpp_type(gs_sym.cpp_type):
                cpp_type = gs_sym.cpp_type
            else:
                cpp_type = self._resolve_type(
                    mname, m.get("fortran_type", "REAL"),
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
        return members

    def _equiv_adjusted_size(self, layout: Dict[str, Any], equiv_groups_all: Dict[tuple, list], global_symbols: ScopedSymbolTable,
                             flags: TypeMappingFlags, block_key: str) -> int:
        """COMMON block size adjusted for EQUIVALENCE aliases past the block.

        If any equivalence group references a member of this COMMON block,
        compute the max byte extent needed across all aliases.  Both the
        block association and the alias sizing are resolved against the
        group's own unit scope: a COMMON member is only associated with the
        block declared by its unit, and an alias's byte extent comes from
        the local declaration rather than the merged global symbol.
        """
        base_size = layout.get("size", 0)
        max_extent = base_size
        for unit_key, _groups in equiv_groups_all.items():
            unit_name = unit_key[1] \
                if isinstance(unit_key, tuple) and len(unit_key) > 1 else ""
            if unit_name:
                global_symbols.set_current_unit(unit_name)
            try:
                for group in _groups:
                    if not group:
                        continue
                    _common_idx = self._group_common_member(
                        group, global_symbols, block_key)
                    if _common_idx < 0:
                        continue
                    comm_member = group[_common_idx] \
                        if isinstance(group[_common_idx], dict) else {}
                    comm_name = comm_member.get("name", "").lower()
                    comm_indices = comm_member.get("indices", [])
                    comm_gs = global_symbols.get(comm_name)
                    comm_elem_size = self._get_elem_size(comm_gs, flags)
                    comm_first_idx = self._parse_int_index(comm_indices, 0, 1)
                    for mi, member in enumerate(group):
                        if mi == _common_idx or not isinstance(member, dict):
                            continue
                        mname = member.get("name", "").lower()
                        mgs = global_symbols.get(mname)
                        m_elem_size = self._get_elem_size(mgs, flags)
                        m_first_idx = self._parse_int_index(
                            member.get("indices", []), 0, 1)
                        byte_off = (1 - m_first_idx) * m_elem_size
                        comm_base_off = (comm_first_idx - 1) * comm_elem_size
                        total_off = max(0, comm_base_off + byte_off)
                        alias_byte_size = self._alias_byte_extent(mgs, flags)
                        if alias_byte_size > 0:
                            max_extent = max(
                                max_extent, total_off + alias_byte_size)
            finally:
                global_symbols.set_current_unit(None)
        return max_extent

    def _group_common_member(self, group: list, global_symbols: ScopedSymbolTable, block_key: str) -> int:
        """Index of the group member declared in this unit's COMMON *block_key*."""
        for mi, member in enumerate(group):
            mname = member.get("name", "").lower() \
                if isinstance(member, dict) else ""
            if not mname:
                continue
            local_sym = global_symbols.lookup_current(mname)
            if local_sym is None:
                local_sym = global_symbols.lookup_global(mname)
            if local_sym is not None and local_sym.is_common \
                    and local_sym.common_name \
                    and local_sym.common_name.lower() == block_key:
                return mi
        return -1

    @staticmethod
    def _get_elem_size(gs_sym: Optional[HirSymbol], flags: TypeMappingFlags) -> int:
        """Get element byte size from a global symbol or default.

        The lowered C++ type's ``.size`` is the authority (``type_mapping``
        produced it).  The name→bytes chain this method used to carry after
        the ``.size`` branch was unreachable — every CppType that has a
        ``.size`` (CppFundamentalType, CppNamedType) returned before it,
        and the types without one (CppStringType) carry none of those names
        (audit round 17 F-5: dead duplicate of the size authority).
        """
        if gs_sym and hasattr(gs_sym, 'cpp_type') and gs_sym.cpp_type:
            ct = gs_sym.cpp_type
            if hasattr(ct, 'element_type'):
                ct = ct.element_type
            if hasattr(ct, 'size'):
                return ct.size
        return flags.int_width

    @staticmethod
    def _parse_int_index(indices: Any, default: int, default2: int) -> int:
        """Extract first integer index from indices list, with fallback."""
        if indices and len(indices) > 0:
            v = indices[0]
            if isinstance(v, (int, float)):
                return int(v)
            if isinstance(v, dict):
                return int(v.get("value", default2))
        return default2

    @staticmethod
    def _alias_byte_extent(gs_sym: Optional[HirSymbol], flags: TypeMappingFlags) -> int:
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
        # implicit types from other units.
        kind_type = CommonLoweringPass._kind_suffixed_type(fort_type)
        if kind_type is not None:
            return kind_type
        if fort_type in ("INTEGER",):
            return CppFundamentalType(F2C_INTEGER_CTOR, flags.int_width)
        if fort_type in ("REAL",):
            return CppFundamentalType(F2C_REAL_CTOR, flags.real_width)
        if fort_type in ("DOUBLE PRECISION", "DOUBLE"):
            return CppFundamentalType(F2C_DOUBLE_CTOR, double_precision_size(flags))
        if fort_type in ("COMPLEX",):
            # Bare COMPLEX follows the real width: promoted to COMPLEX*16
            # (f2c_c16) under -r8, COMPLEX*8 (f2c_c8) otherwise.
            if flags.real_width >= 8:
                return CppFundamentalType(complex_ctor_name(True), 16)
            return CppFundamentalType(complex_ctor_name(False), 8)
        if fort_type in ("LOGICAL",):
            return CppFundamentalType(F2C_LOGICAL_CTOR, flags.int_width)
        if fort_type.startswith("CHARACTER"):
            import re
            m = re.search(r'\*(\d+)', fort_type)
            if m:
                return CppStringType(length=int(m.group(1)))
            return CppFundamentalType("char", 1)

        # Fallback: try implicit types (for default-typed variables)
        for unit_types in implicit_types.values():
            if vname in unit_types:
                return unit_types[vname]

        return CppFundamentalType(F2C_REAL_CTOR, flags.real_width)

    @staticmethod
    def _kind_suffixed_type(fort_type: str) -> Optional[CppType]:
        """Map ``TYPE*N`` (INTEGER*4, REAL*8, ...) to a CppType, else None.

        Both the C++ name AND the byte size come from the type-mapping
        authorities (``fortran_scalar_cpp_name`` / ``fortran_scalar_size``),
        so a COMMON member can never be labelled with a width its C++ type
        does not have.  The hand-written table this replaced had drifted:
        ``INTEGER*1``/``INTEGER*16`` came out as ``f2c_integer`` (declared
        size 1/16 — no such type), ``REAL*16`` as ``f2c_r4``, ``LOGICAL*8``
        as ``f2c_logical``, ``COMPLEX*32`` as ``f2c_c8`` (audit round-18
        F-2; the same drift class round 17 F-5 removed from the other four
        consumers).
        """
        import re
        if not re.match(r'(INTEGER|REAL|LOGICAL|COMPLEX)\*\d+$', fort_type):
            return None
        return CppFundamentalType(
            fortran_scalar_cpp_name(fort_type),
            fortran_scalar_size(fort_type))

    @staticmethod
    def _dim_size(d: Any) -> Any:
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
                    return fold_const_extent(d[-1])
        if isinstance(d, (int, float)):
            return int(d)
        if isinstance(d, str):
            return fold_const_extent(d)
        return 1

    @staticmethod
    def _dim_lower(d: Any) -> int:
        """Extract lower bound from a dimension descriptor (default 1)."""
        if isinstance(d, list) and len(d) >= 2:
            lo = d[0]
            if isinstance(lo, (int, float)):
                return int(lo)
        return 1
