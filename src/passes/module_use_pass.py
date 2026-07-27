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


class ModuleUsePass(Pass):
    """Analyze module-level variables and USE statement imports."""

    name = "module-use"
    description = "Collect module variables and USE statement imports"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"module_vars", "module_use_map", "module_proc_map", "module_rename_map"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        # ── Phase 1: Collect module-level variables from HIR ──
        h_units = ctx.hir_units
        module_vars: Dict[str, List[Dict]] = {}

        for hu in h_units:
            from src.hir.nodes import HirUnitKind, HirDeclaration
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
                    gs_sym = gs.get(vname)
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
                    # Also add to global_symbols if not present
                    if gs_sym is None:
                        gs[vname] = sym
                    elif is_param and not gs_sym.is_parameter:
                        gs_sym.is_parameter = True
            if info_list:
                module_vars[mname] = info_list
                # Register module name itself so unit names don't collide
                if mname not in gs:
                    from src.hir.nodes import HirSymbol
                    gs[mname] = HirSymbol(name=mname, cpp_name=mname)

        # ── Phase 2: Scan AST bodies for USE statements ──
        module_use_map: Dict[Tuple[str, str], List[str]] = {}
        module_rename_map: Dict[Tuple[str, str], Dict[str, str]] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            for unit in finfo.get("units", []):
                uname = unit.get("name", "").lower()
                if not uname:
                    continue
                utype = unit.get("__type__", "")
                if utype not in ("Program", "Subroutine", "Function", "Module"):
                    continue
                body = unit.get("body", [])
                for stmt in body:
                    if not isinstance(stmt, dict):
                        continue
                    if stmt.get("__type__") != "UseStmt":
                        continue
                    module_name = stmt.get("module_name", "").lower()
                    # Rename pairs: only_flag + [(local_name, original_name), ...]
                    only_flag = stmt.get("only_flag", False)
                    rename_pairs = stmt.get("rename_pairs", [])
                    # Get module variables
                    mod_vars = module_vars.get(module_name, [])
                    if only_flag and rename_pairs:
                        # ONLY clause with specific names
                        imported = []
                        local_to_orig = {}
                        for pair in rename_pairs:
                            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                                local_to_orig[pair[0].lower()] = pair[1].lower()
                        # Determine which original names to import
                        only_names = set(local_to_orig.values())
                        for mv in mod_vars:
                            if mv["name"] in only_names:
                                imported.append(mv["name"])
                            # Also check if any local name maps to this var
                            for local_n, orig_n in local_to_orig.items():
                                if orig_n == mv["name"] and local_n not in imported:
                                    imported.append(local_n)
                        # Store rename mapping for later resolution in lowering
                        rkey = (file_id, uname)
                        if rkey not in module_rename_map:
                            module_rename_map[rkey] = {}
                        module_rename_map[rkey].update(local_to_orig)
                    elif rename_pairs:
                        # USE with rename but no ONLY
                        imported = [mv["name"] for mv in mod_vars]
                        # Add local names from renames
                        for pair in rename_pairs:
                            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                                imported.append(pair[0].lower())
                        # Store rename mapping
                        rkey = (file_id, uname)
                        if rkey not in module_rename_map:
                            module_rename_map[rkey] = {}
                        for pair in rename_pairs:
                            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                                module_rename_map[rkey][pair[0].lower()] = pair[1].lower()
                    else:
                        # Plain USE — import all module variables
                        imported = [mv["name"] for mv in mod_vars]
                    if imported:
                        key = (file_id, uname)
                        if key not in module_use_map:
                            module_use_map[key] = []
                        for vn in imported:
                            if vn not in module_use_map[key]:
                                module_use_map[key].append(vn)

        ctx.module_vars = module_vars
        ctx.module_use_map = module_use_map
        ctx.module_rename_map = module_rename_map

        # ── Phase 3: Build module_proc_map: procedure → parent module ──
        module_proc_map: Dict[str, str] = {}
        for hu in h_units:
            from src.hir.nodes import HirUnitKind
            if hu.kind != HirUnitKind.MODULE:
                continue
            mname = hu.name.lower()
            for child in hu.contains:
                if child.name:
                    module_proc_map[child.name.lower()] = mname
        ctx.module_proc_map = module_proc_map

        return PassResult.success(input_data)
