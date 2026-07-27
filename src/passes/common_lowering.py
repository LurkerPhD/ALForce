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
from src.diagnostics import DiagnosticCollector
from src.cpp_ir.nodes import CppCommonBlock, CppCommonMember
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
)
from src.type_mapping import TypeMappingFlags


class CommonLoweringPass(Pass):
    """Build CppCommonBlock IR from pre-computed layouts and types.

    Input:  parse_result dict (reads ctx.common_layouts, ctx.implicit_types)
    Output: same dict (side effect: ctx.common_blocks_ir populated)
    """

    name = "common-lowering"
    description = "Build CppCommonBlock IR from computed layouts"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"common_layouts", "implicit_types", "global_symbols"}
    produces: Set[str] = {"common_blocks_ir"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width)
        layouts = ctx.common_layouts or {}
        implicit_types = ctx.implicit_types or {}
        global_symbols = ctx.global_symbols or {}

        common_blocks: List[CppCommonBlock] = []

        for block_key, layout in layouts.items():
            cpp_name = layout.get("cpp_name", f"{block_key}_")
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

            cb = CppCommonBlock(
                name=block_key,
                cpp_name=cpp_name,
                size=layout.get("size", 0),
                members=members,
            )
            common_blocks.append(cb)

        ctx.common_blocks_ir = common_blocks
        return PassResult.success(input_data)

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
            return CppFundamentalType("f2c_double", 8)
        if fort_type in ("COMPLEX",):
            return CppFundamentalType("f2c_complex", flags.real_width * 2)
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
    def _dim_size(d) -> int:
        """Compute array size from a dimension descriptor."""
        if isinstance(d, list):
            if len(d) >= 2:
                lo, hi = d[0], d[-1]
                if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                    return int(hi) - int(lo) + 1
            if len(d) >= 1 and isinstance(d[-1], (int, float)):
                return int(d[-1])
        if isinstance(d, (int, float)):
            return int(d)
        return 1

    @staticmethod
    def _dim_lower(d) -> int:
        """Extract lower bound from a dimension descriptor (default 1)."""
        if isinstance(d, list) and len(d) >= 2:
            lo = d[0]
            if isinstance(lo, (int, float)):
                return int(lo)
        return 1