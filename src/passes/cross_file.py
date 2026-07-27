"""
Passes for cross-file analysis and include generation.

- CrossFileIncludePass: pre-compute #include directives per file
"""

from __future__ import annotations
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.passes.forward_decls import BUILTIN_RUNTIME_NAMES


class CrossFileIncludePass(Pass):
    """Pre-compute cross-file #include directives for all files.

    Scans all unit bodies for CALL statements to functions defined
    in other files, and produces the include directives that the
    transformer previously computed during ``transform_file`` Phase 1.

    Populates ``ctx.file_includes``:
        {file_id: {"includes": [str, ...], "forward_decls": [str, ...]}}
    """

    name = "cross-file-include"
    description = "Pre-compute cross-file #include directives"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"func_def_file", "file_id_to_header",
                          "interface_map", "stmt_func_names", "struct_defs",
                          "global_symbols", "entry_info"}
    produces: Set[str] = {"file_includes"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        func_def_file = ctx.func_def_file or {}
        file_id_to_header = ctx.file_id_to_header or {}
        interface_map = ctx.interface_map or {}
        stmt_func_names = ctx.stmt_func_names or set()
        struct_names: Set[str] = set()
        for file_defs in (ctx.struct_defs or {}).values():
            for sd in file_defs:
                struct_names.add(sd.name.lower())
        # Collect ENTRY point names — they are callable targets,
        # not local variables, even if registered in global_symbols.
        entry_names: Set[str] = set()
        for key, entries in (ctx.entry_info or {}).items():
            for e in entries:
                if e.get('name'):
                    entry_names.add(e['name'].lower())
        # Known variable names from global symbol table.
        # FunctionCall nodes whose name matches a known variable (not EXTERNAL)
        # are actually array references, not real function calls.
        # Exclude ENTRY point names — they are callable, not variables.
        local_var_names: Set[str] = {
            name for name, sym in (ctx.global_symbols or {}).items()
            if not getattr(sym, 'is_external', False)
        } - entry_names
        file_includes: Dict[str, dict] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            includes: List[str] = []
            forward_decls: List[str] = []

            for unit in finfo.get("units", []):
                self._scan_unit(unit, file_id, includes, forward_decls,
                                func_def_file, file_id_to_header,
                                interface_map, stmt_func_names, struct_names,
                                local_var_names)

            file_includes[file_id] = {
                "includes": list(set(includes)),
                "forward_decls": list(set(forward_decls)),
            }

        ctx.file_includes = file_includes
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, current_fid: str,
                    includes: List[str], forward_decls: List[str],
                    func_def_file: Dict[str, str],
                    file_id_to_header: Dict[str, str],
                    interface_map: Dict[str, list] = None,
                    stmt_func_names: Set[str] = None,
                    struct_names: Set[str] = None,
                    local_var_names: Set[str] = None):
        """Scan a unit body for cross-file CALL references."""
        if interface_map is None:
            interface_map = {}
        if stmt_func_names is None:
            stmt_func_names = set()
        if local_var_names is None:
            local_var_names = set()
        # Collect param names — call targets that are params are dummy
        # function pointers, not real external functions.
        unit_param_names = {
            p.get("name", "").lower()
            for p in unit.get("params", [])
            if p.get("name", "")
        }
        body = unit.get("body", [])
        self._scan_body(body, current_fid, includes, forward_decls,
                         func_def_file, file_id_to_header,
                         unit_param_names, interface_map, stmt_func_names,
                         struct_names, local_var_names)
        for child in unit.get("contains", []):
            self._scan_unit(child, current_fid, includes, forward_decls,
                            func_def_file, file_id_to_header,
                            interface_map, stmt_func_names, struct_names,
                            local_var_names)

    def _scan_body(self, body: list, current_fid: str,
                    includes: List[str], forward_decls: List[str],
                    func_def_file: Dict[str, str],
                    file_id_to_header: Dict[str, str],
                    unit_param_names: Set[str] = None,
                    interface_map: Dict[str, list] = None,
                    stmt_func_names: Set[str] = None,
                    struct_names: Set[str] = None,
                    local_var_names: Set[str] = None):
        """Recursively scan for CALL statements referencing cross-file functions."""
        if unit_param_names is None:
            unit_param_names = set()
        if interface_map is None:
            interface_map = {}
        if stmt_func_names is None:
            stmt_func_names = set()
        if struct_names is None:
            struct_names = set()
        if local_var_names is None:
            local_var_names = set()
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") in ("Call", "FunctionCall"):
                cname = stmt.get("name", "").lower()
                # Skip call targets that are dummy arguments (function pointers)
                if cname in unit_param_names:
                    continue
                # Skip generic interface names — they are not real callable functions
                if cname in interface_map:
                    continue
                # Skip statement function names — they are lambdas, not real functions
                if cname in stmt_func_names:
                    continue
                # Skip known variable names — FunctionCall nodes whose name matches
                # a declared variable are actually array references, not function calls.
                if cname in local_var_names:
                    continue
                def_fid = func_def_file.get(cname)
                if def_fid and def_fid != current_fid:
                    hdr = file_id_to_header.get(def_fid)
                    if hdr and hdr not in includes:
                        includes.append(f'"{hdr}"')
                elif not def_fid:
                    # Skip intrinsic subroutine/function names
                    from src.ast_nodes import INTRINSIC_NAMES
                    if cname.upper() in INTRINSIC_NAMES:
                        continue
                    # Skip builtin runtime names lowered directly (fflush, etc.)
                    if cname in BUILTIN_RUNTIME_NAMES:
                        continue
                    # Skip struct constructor names (handled inline by _lower_struct_constructor)
                    if cname in struct_names:
                        continue
                    # Forward declarations for external functions are handled by ForwardDeclPass.
                    # Do NOT generate them here to avoid conflicting with the properly-resolved
                    # F2C_ABI_PROC declarations (different return types, same symbol).
            # Recurse into all dict/list children to find nested calls
            for val in stmt.values():
                if isinstance(val, list):
                    self._scan_body(val, current_fid, includes, forward_decls,
                                    func_def_file, file_id_to_header,
                                    unit_param_names, interface_map, stmt_func_names,
                                    struct_names, local_var_names)
                elif isinstance(val, dict):
                    self._scan_body([val], current_fid, includes, forward_decls,
                                    func_def_file, file_id_to_header,
                                    unit_param_names, interface_map, stmt_func_names,
                                    struct_names, local_var_names)
