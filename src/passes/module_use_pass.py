"""
ModuleUsePass — analyze MODULE-level variables and USE statement imports.

Three responsibilities (pure analysis — no transformations):
1. Collect top-level variable declarations from each MODULE unit's body
2. Find all USE statements and map each using unit to the module's variables
3. Populate ctx.module_vars and ctx.module_use_map for the lowering pass

Populates:
  - ctx.module_vars: ``Dict[str, List[Dict]]``
      module_name_lower → [{name, cpp_type, is_parameter, init_value}, ...]
   - ctx.module_use_map: ``Dict[Tuple[str, str], List[str]]``
       (file_id, unit_name_lower) → [var_name_lower, ...]
   - ctx.module_rename_map: ``Dict[Tuple[str, str], Dict[str, str]]``
       (file_id, unit_name_lower) → {local_name: original_name, ...}
"""

from __future__ import annotations
from typing import Dict, List, Tuple, Any, Optional

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import CppFundamentalType
from src.hir.nodes import HirUnitKind, HirDeclaration, HirUseStmt


class ModuleUsePass(Pass):
    """Analyze module-level variables and USE statement imports."""

    name = "module-use"
    description = "Collect module variables and USE statement imports"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"module_vars", "module_use_map", "module_proc_map", "module_rename_map", "global_symbols"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        # ── Phase 1: Collect module-level variables from HIR ──
        h_units = ctx.hir_units
        module_vars: Dict[str, List[Dict]] = {}

        for hu in h_units:
            if hu.kind != HirUnitKind.MODULE:
                continue
            mname = hu.name.lower()
            info_list: List[Dict] = []
            for stmt in hu.body:
                if not isinstance(stmt, HirDeclaration):
                    continue
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if not vname:
                        continue
                    gs = ctx.global_symbols
                    gs_sym = gs.lookup_global(vname)
                    cpp_type = None
                    if gs_sym and gs_sym.cpp_type:
                        cpp_type = gs_sym.cpp_type
                    elif sym.cpp_type:
                        cpp_type = sym.cpp_type
                    if cpp_type is None:
                        continue
                    is_param = sym.is_parameter or "PARAMETER" in stmt.attributes
                    init_val = sym.init_value
                    info_list.append({
                        "name": vname,
                        "cpp_type": cpp_type,
                        "is_parameter": is_param,
                        "init_value": init_val,
                    })
                    # Also add to global symbols (module variables are cross-unit)
                    if gs_sym is None:
                        gs.declare_global(vname, sym)
                    elif is_param and not gs_sym.is_parameter:
                        gs_sym.is_parameter = True
            if info_list:
                module_vars[mname] = info_list
                # Register module name itself so unit names don't collide
                if mname not in gs:
                    from src.hir.nodes import HirSymbol
                    gs[mname] = HirSymbol(name=mname, cpp_name=mname)

        # ── Phase 2: Scan HIR bodies for USE statements ──
        module_use_map: Dict[Tuple[str, str], List[str]] = {}
        module_rename_map: Dict[Tuple[str, str], Dict[str, str]] = {}

        for hu in h_units:
            self._scan_hir_use(hu, module_use_map, module_rename_map, module_vars)

        ctx.module_vars = module_vars
        ctx.module_use_map = module_use_map
        ctx.module_rename_map = module_rename_map

        # ── Phase 3: Build module_proc_map: procedure → parent module ──
        module_proc_map: Dict[str, str] = {}
        for hu in h_units:
            if hu.kind != HirUnitKind.MODULE:
                continue
            mname = hu.name.lower()
            for child in hu.contains:
                if child.name:
                    module_proc_map[child.name.lower()] = mname
        ctx.module_proc_map = module_proc_map

        return PassResult.success(input_data)

    def _scan_hir_use(self, hu,
                       module_use_map: Dict[Tuple[str, str], List[str]],
                       module_rename_map: Dict[Tuple[str, str], Dict[str, str]],
                       module_vars: Dict[str, List[Dict]]):
        """Recursively scan a HIR unit (and its CONTAINS) for USE statements."""
        from src.hir.nodes import HirUseStmt
        fid = hu.file_id
        uname = hu.name.lower()
        key = (fid, uname)

        for stmt in hu.body:
            if not isinstance(stmt, HirUseStmt):
                continue
            module_name = stmt.module_name
            only_flag = stmt.only_flag
            rename_pairs = stmt.rename_pairs
            mod_vars = module_vars.get(module_name, [])
            imported = []
            rename_dict: Dict[str, str] = {}

            if only_flag and rename_pairs:
                local_to_orig = {}
                for lname, oname in rename_pairs:
                    local_to_orig[lname] = oname
                only_names = set(local_to_orig.values())
                for mv in mod_vars:
                    if mv["name"] in only_names:
                        imported.append(mv["name"])
                    for local_n, orig_n in local_to_orig.items():
                        if orig_n == mv["name"] and local_n not in imported:
                            imported.append(local_n)
                if local_to_orig:
                    if key not in module_rename_map:
                        module_rename_map[key] = {}
                    module_rename_map[key].update(local_to_orig)
            elif rename_pairs:
                imported = [mv["name"] for mv in mod_vars]
                for lname, oname in rename_pairs:
                    if lname not in imported:
                        imported.append(lname)
                    if key not in module_rename_map:
                        module_rename_map[key] = {}
                    module_rename_map[key][lname] = oname
            else:
                imported = [mv["name"] for mv in mod_vars]

            if imported:
                if key not in module_use_map:
                    module_use_map[key] = []
                for vn in imported:
                    if vn not in module_use_map[key]:
                        module_use_map[key].append(vn)

        # Recurse into CONTAINS
        for child in getattr(hu, 'contains', []):
            self._scan_hir_use(child, module_use_map, module_rename_map, module_vars)
