"""
BlockDataGenPass — generate BLOCK DATA constructor CppIR functions.

The CppIR statement construction lives in ``src/lowering/blockdata_hir.py``
``build_blockdata_init_stmts`` / ``build_once_guard_body`` — this pass only
groups the BLOCK DATA entries and wraps the per-unit constructor functions
(audit B2).
"""

from __future__ import annotations
import re
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.nodes import CppFunction
from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.blockdata import (
    build_blockdata_init_stmts as _build_blockdata_init_stmts,
    build_once_guard_body as _build_once_guard_body,
)
from src.type_mapping import TypeMappingFlags


class BlockDataGenPass(Pass):
    """Generate BlockData constructor CppIR functions."""

    name = "blockdata-gen"
    description = "Generate BlockData constructor functions"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"blockdata_inits", "common_layouts"}
    produces: Set[str] = {"blockdata_constructors"}

    @staticmethod
    def _constructor_name(bd: dict, index: int) -> str:
        """Unique per-unit constructor name.

        BLOCK DATA units are distinct Fortran program units, so each converted
        constructor must carry a distinct C++ symbol.  The unit's own name is
        the semantic authority (``HirUnit.name``); unnamed units fall back to
        their COMMON block name, then to a per-file ordinal.
        """
        for candidate in (bd.get("unit_name", ""), bd.get("common_name", "")):
            if re.match(r'^[a-zA-Z_]\w*$', candidate):
                return f"_f2c_blockdata_init_{candidate}"
        return f"_f2c_blockdata_init_{index}"

    @staticmethod
    def _group_units(inits) -> tuple:
        """Group init entries by (unit, common) key preserving source order."""
        unit_entries: Dict[tuple, list] = {}
        entry_order: List[tuple] = []
        for bd in inits:
            uname = bd.get("unit_name", "")
            key = ("unit", uname) if uname else ("common", bd.get("common_name", ""))
            if key not in unit_entries:
                unit_entries[key] = []
                entry_order.append(key)
            unit_entries[key].append(bd)
        return unit_entries, entry_order

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        inits = ctx.blockdata_inits or []
        layouts = ctx.common_layouts or {}
        constructors_by_file: Dict[str, list] = {}
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)

        # BlockDataPass emits one entry per COMMON block.  A single Fortran
        # BLOCK DATA unit initializing several COMMON blocks maps to ONE
        # constructor (the unit is a single program unit); unnamed units have
        # no shared name, so each COMMON entry stands alone.
        unit_entries, entry_order = self._group_units(inits)

        for key in entry_order:
            bd_list = unit_entries[key]
            init_stmts = []
            for bd in bd_list:
                init_stmts.extend(_build_blockdata_init_stmts(bd, layouts, flags))

            if init_stmts:
                bd = bd_list[0]
                file_key = bd.get("source_file", "") or "_unknown_"
                bd_constructors = constructors_by_file.setdefault(file_key, [])
                bd_constructors.append(CppFunction(
                    name=self._constructor_name(bd, len(bd_constructors)),
                    return_type=CppFundamentalType("void", 0),
                    params=[],
                    body=_build_once_guard_body(init_stmts),
                    comment="BLOCK DATA initialization",
                    is_constructor=True,
                ))

        ctx.blockdata_constructors = constructors_by_file
        return PassResult.success(input_data)
