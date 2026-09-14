"""
BlockDataGenPass — generate BLOCK DATA constructor CppIR functions.

The CppIR statement construction lives in ``src/cpp_ir/blockdata.py``
``build_blockdata_init_stmts`` / ``build_once_guard_body`` — this pass only
groups the BLOCK DATA entries and wraps the per-unit constructor functions
(audit B2).
"""

from __future__ import annotations
import os
import re
from typing import Dict, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.blockdata import (
    build_blockdata_init_stmts as _build_blockdata_init_stmts,
    build_blockdata_constructor as _build_blockdata_constructor,
)
from src.type_mapping import TypeMappingFlags


class BlockDataGenPass(Pass):
    """Generate BlockData constructor CppIR functions."""

    name = "blockdata-gen"
    description = "Generate BlockData constructor functions"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"blockdata_inits", "common_layouts", "param_globals",
                          "param_values_by_unit"}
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
    def _group_units(inits: List[dict]) -> Tuple[Dict[Tuple[str, str],
                                                      List[dict]],
                                                List[Tuple[str, str]]]:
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

    @staticmethod
    def _param_value_map(ctx: PassContext, source_file: str,
                         file_id: Optional[str] = None,
                         unit_name: str = "") -> Dict[str, str]:
        """``name → rendered constant`` for the DECLARING unit's PARAMETERs.

        A BLOCK DATA may initialize a COMMON member from a named constant
        (``DATA I /K/``) or from a constant expression over named constants.
        The initializer must carry the constant's VALUE: the BLOCK DATA
        constructor is a file-scope ``__attribute__((constructor))`` that
        runs before this translation unit's dynamic initialization, so a
        reference to a constant whose definition is not a compile-time
        constant would read it as zero (``static f2c_c8 z =
        f2c_c8{...}`` — a non-constexpr constructor).

        ``ctx.param_values_by_unit`` (ParamCollectPass) is the authority for
        what each of THIS unit's constants renders to — the same text its
        declaration would be emitted with — so folding against it can never
        disagree with the constant's own value.

        Resolution is PROGRAM-UNIT scoped, not file scoped: Fortran scopes a
        PARAMETER to its program unit, so a same-named PARAMETER in a sibling
        unit of the same file is a different constant with a different value
        (``SUBROUTINE S`` with ``PARAMETER (K=99)`` + ``BLOCK DATA BD`` with
        ``PARAMETER (K=5)`` must fold BD's ``DATA I /K/`` to 5 — audit
        round-18 F-3; the flat per-file ``ctx.param_globals`` is first-wins
        and folded 99).  ``ctx.param_globals`` remains the safety net for a
        unit the per-unit table did not record (a ctx built before this table
        existed), where it reproduces the previous file-scoped behavior.
        """
        values: Dict[str, str] = dict(
            (ctx.param_values_by_unit or {}).get(
                (file_id, (unit_name or "").lower()), {}) or {})
        src_norm = os.path.normpath(source_file or "")
        for _entry in (ctx.param_globals or []):
            pname, _ptype, pinit, psrc = _entry[:4]
            if pinit and os.path.normpath(psrc or "") == src_norm:
                values.setdefault(pname, pinit)
        return values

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

        # Cache keyed by DECLARING UNIT, not file: two units of one file have
        # independent PARAMETER tables (audit round-18 F-3).
        param_maps: Dict[tuple, Dict[str, str]] = {}
        for key in entry_order:
            bd_list = unit_entries[key]
            init_stmts = []
            for bd in bd_list:
                src_file = bd.get("source_file", "")
                unit_key = (src_file, bd.get("file_id"),
                            bd.get("unit_name", ""))
                if unit_key not in param_maps:
                    param_maps[unit_key] = self._param_value_map(
                        ctx, src_file, bd.get("file_id"),
                        bd.get("unit_name", ""))
                param_values = param_maps[unit_key]
                init_stmts.extend(_build_blockdata_init_stmts(
                    bd, layouts, flags, param_values))

            if init_stmts:
                bd = bd_list[0]
                file_key = bd.get("source_file", "") or "_unknown_"
                bd_constructors = constructors_by_file.setdefault(file_key, [])
                bd_constructors.append(_build_blockdata_constructor(
                    self._constructor_name(bd, len(bd_constructors)),
                    init_stmts))

        ctx.blockdata_constructors = constructors_by_file
        return PassResult.success(input_data)
