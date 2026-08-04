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
from typing import Dict, List, Tuple, Any, Optional, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import CppFundamentalType
from src.diagnostics import DiagnosticCollector
from src.hir.nodes import HirUnitKind, HirDeclaration, HirUseStmt


class ModuleUsePass(Pass):
    """Analyze module-level variables and USE statement imports."""

    name = "module-use"
    description = "Collect module variables and USE statement imports"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"module_vars", "module_use_map", "module_proc_map",
                          "module_rename_map", "module_visibility", "global_symbols"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        # ── Phase 1: Collect module-level variables from HIR ──
        h_units = ctx.hir_units
        module_vars: Dict[str, List[Dict]] = {}
        # Per-module visibility: name_lower → "public" | "private"
        module_visibility: Dict[str, Dict[str, str]] = {}
        ctx.module_visibility = module_visibility

        for hu in h_units:
            if hu.kind != HirUnitKind.MODULE:
                continue
            mname = hu.name.lower()
            info_list: List[Dict] = []
            visibility: Dict[str, str] = {}

            # Resolve the module's effective default visibility: a bare
            # `private` makes everything private unless explicitly `public :: x`.
            default_private = bool(getattr(hu, 'private_default', False))
            explicit_public = {n.lower() for n in getattr(hu, 'public_names', [])}
            explicit_private = {n.lower() for n in getattr(hu, 'private_names', [])}

            for stmt in hu.body:
                if not isinstance(stmt, HirDeclaration):
                    continue
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if not vname:
                        continue
                    # PRIVATE attribute on a declaration (either captured onto
                    # the symbol by SymbolCollectorPass, or still in the raw
                    # HirDeclaration.attributes list at unit-test level).
                    if getattr(sym, 'is_private', False) or \
                       "PRIVATE" in [a.upper() for a in stmt.attributes]:
                        visibility[vname] = "private"
                    elif getattr(sym, 'is_public', False):
                        # A PUBLIC attribute on the declaration wins over the
                        # module's default visibility (F90 `public` attribute).
                        visibility[vname] = "public"
                    elif vname in explicit_private:
                        visibility[vname] = "private"
                    elif vname in explicit_public:
                        visibility[vname] = "public"
                    else:
                        visibility[vname] = "private" if default_private else "public"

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
            if visibility:
                module_visibility[mname] = visibility
            if info_list:
                module_vars[mname] = info_list
                # Register module name itself so unit names don't collide
                if mname not in ctx.global_symbols:
                    from src.hir.nodes import HirSymbol
                    ctx.global_symbols[mname] = HirSymbol(name=mname, cpp_name=mname)

        # ── Phase 2: Scan HIR bodies for USE statements ──
        module_use_map: Dict[Tuple[str, str], List[str]] = {}
        module_rename_map: Dict[Tuple[str, str], Dict[str, str]] = {}

        for hu in h_units:
            self._scan_hir_use(hu, module_use_map, module_rename_map,
                               module_vars, module_visibility)

        ctx.module_vars = module_vars
        ctx.module_use_map = module_use_map
        ctx.module_rename_map = module_rename_map

        # ── Phase 3 (part 1): USE dependency cycle detection ──
        # A module that USEs itself (directly or transitively) is ill-formed
        # Fortran.  Emit a WARNING so the author can break the cycle instead of
        # silently generating broken globals.
        cycles = self._detect_use_cycles(h_units)
        for cyc in cycles:
            self._dc.warning(
                "W040", f"USE dependency cycle detected: {' -> '.join(cyc)}"
            )

        # ── Phase 3 (part 2): Build module_proc_map: procedure → parent module ──
        module_proc_map: Dict[str, str] = {}
        for hu in h_units:
            if hu.kind != HirUnitKind.MODULE:
                continue
            mname = hu.name.lower()
            for child in hu.contains:
                if child.name:
                    module_proc_map[child.name.lower()] = mname
        ctx.module_proc_map = module_proc_map

        return PassResult.success(input_data, diagnostics=self._dc)

    def _scan_hir_use(self, hu,
                       module_use_map: Dict[Tuple[str, str], List[str]],
                       module_rename_map: Dict[Tuple[str, str], Dict[str, str]],
                       module_vars: Dict[str, List[Dict]],
                       module_visibility: Dict[str, Dict[str, str]] = None):
        """Recursively scan a HIR unit (and its CONTAINS) for USE statements.

        PRIVATE module variables are never imported (Fortran visibility rules).
        """
        from src.hir.nodes import HirUseStmt
        fid = hu.file_id
        uname = hu.name.lower()
        key = (fid, uname)

        if module_visibility is None:
            module_visibility = {}

        for stmt in hu.body:
            if not isinstance(stmt, HirUseStmt):
                continue
            module_name = stmt.module_name
            only_flag = stmt.only_flag
            rename_pairs = stmt.rename_pairs
            mod_vars = module_vars.get(module_name, [])
            visibility = module_visibility.get(module_name, {})

            def _is_public(mv_name: str) -> bool:
                return visibility.get(mv_name, "public") != "private"

            imported = []
            if only_flag and rename_pairs:
                local_to_orig = {}
                for lname, oname in rename_pairs:
                    local_to_orig[lname] = oname
                only_names = set(local_to_orig.values())
                for mv in mod_vars:
                    if not _is_public(mv["name"]):
                        continue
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
                imported = [mv["name"] for mv in mod_vars if _is_public(mv["name"])]
                for lname, oname in rename_pairs:
                    if lname not in imported:
                        imported.append(lname)
                    if key not in module_rename_map:
                        module_rename_map[key] = {}
                    module_rename_map[key][lname] = oname
            else:
                imported = [mv["name"] for mv in mod_vars if _is_public(mv["name"])]

            if imported:
                if key not in module_use_map:
                    module_use_map[key] = []
                for vn in imported:
                    if vn not in module_use_map[key]:
                        module_use_map[key].append(vn)

        # Recurse into CONTAINS
        for child in getattr(hu, 'contains', []):
            self._scan_hir_use(child, module_use_map, module_rename_map,
                               module_vars, module_visibility)

    def _detect_use_cycles(self, h_units) -> List[List[str]]:
        """Detect USE dependency cycles between MODULE units.

        Builds a directed graph module → {modules it USEs}, then runs DFS
        with an active-stack to find back edges.  Returns each cycle as a
        name path starting from the first module in the cycle.
        """
        use_graph: Dict[str, List[str]] = {}
        for hu in h_units:
            if hu.kind != HirUnitKind.MODULE:
                continue
            mname = hu.name.lower()
            deps: List[str] = []
            for stmt in hu.body:
                if isinstance(stmt, HirUseStmt) and stmt.module_name:
                    deps.append(stmt.module_name.lower())
            use_graph[mname] = deps

        if not use_graph:
            return []

        state: Dict[str, int] = {}  # 0=unvisited, 1=in-progress, 2=done
        cycles: List[List[str]] = []
        path: List[str] = []

        def _dfs(node: str):
            state[node] = 1
            path.append(node)
            for dep in use_graph.get(node, []):
                if dep not in use_graph:
                    continue  # USE of a non-module (e.g. missing) — ignore
                s = state.get(dep, 0)
                if s == 0:
                    _dfs(dep)
                elif s == 1:
                    # Back edge: dep is already on the active path → cycle.
                    try:
                        idx = path.index(dep)
                    except ValueError:
                        idx = len(path) - 1
                    cyc = list(path[idx:]) + [dep]
                    cycles.append(cyc)
            path.pop()
            state[node] = 2

        for m in sorted(use_graph):
            if state.get(m, 0) == 0:
                _dfs(m)
        return cycles
