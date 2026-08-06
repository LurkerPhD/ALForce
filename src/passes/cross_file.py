"""
Passes for cross-file analysis and include generation.

- CrossFileIncludePass: pre-compute #include directives per file

Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import (HirUnitKind, HirCall, HirFunctionCall, HirStmt,
                            HirAssignment, HirIf, HirDoLoop, HirSelectCase,
                            HirWhere, HirForall, HirArithmeticIf, HirCase,
                            HirIoStmt, HirVariable)


class CrossFileIncludePass(Pass):
    """Pre-compute cross-file #include directives for all files.

    Scans all HIR unit bodies for CALL/FunctionCall statements to functions
    defined in other files, and produces the include directives.

    Populates ``ctx.file_includes``:
        {file_id: {"includes": [str, ...], "forward_decls": [str, ...]}}
    """

    name = "cross-file-include"
    description = "Pre-compute cross-file #include directives"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"func_def_file", "file_id_to_header",
                          "interface_map", "struct_defs",
                          "global_symbols", "entry_info"}
    produces: Set[str] = {"file_includes"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._gs = ctx.global_symbols
        func_def_file = ctx.func_def_file or {}
        file_id_to_header = ctx.file_id_to_header or {}
        interface_map = ctx.interface_map or {}
        # Statement function names per program unit — read from the unit-scope
        # symbols (statement functions are local to their defining unit; the
        # role is never stamped on global-scope symbols, see
        # StatementFunctionPass).
        sf_names_by_unit: Dict[str, Set[str]] = {}
        for hu in ctx.hir_units:
            ctx.global_symbols.set_current_unit(hu.name.lower() if hu.name else None)
            for n in ctx.global_symbols.current_scope_keys():
                _s = ctx.global_symbols.lookup_current(n)
                if _s is not None and getattr(_s, 'is_stmt_func', False):
                    sf_names_by_unit.setdefault(hu.name.lower(), set()).add(n)
        ctx.global_symbols.set_current_unit(None)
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
        local_var_names: Set[str] = {
            name for name, sym in ctx.global_symbols.items()
            if not getattr(sym, 'is_external', False)
        } - entry_names
        file_includes: Dict[str, dict] = {}

        # Group hir_units by file_id
        file_units: Dict[str, list] = {}
        for hu in ctx.hir_units:
            fid = hu.file_id
            if fid not in file_units:
                file_units[fid] = []
            file_units[fid].append(hu)

        for fid, units in file_units.items():
            includes: List[str] = []
            forward_decls: List[str] = []

            for hu in units:
                self._scan_hir_unit(hu, fid, includes, forward_decls,
                                    func_def_file, file_id_to_header,
                                    interface_map,
                                    sf_names_by_unit.get(hu.name.lower(), set()),
                                    struct_names, local_var_names)

            file_includes[fid] = {
                "includes": list(set(includes)),
                "forward_decls": list(set(forward_decls)),
            }

        ctx.file_includes = file_includes
        return PassResult.success(input_data)

    def _scan_hir_unit(self, hu, current_fid: str,
                        includes: List[str], forward_decls: List[str],
                        func_def_file: Dict[str, str],
                        file_id_to_header: Dict[str, str],
                        interface_map: Dict[str, list],
                        sf_names: Set[str],
                        struct_names: Set[str],
                        local_var_names: Set[str]):
        """Scan a HIR unit body for cross-file CALL references."""
        # Collect param names — call targets that are params are dummy
        # function pointers, not real external functions.
        unit_param_names = {p.name.lower() for p in hu.params if p.name}

        self._scan_hir_body(hu.body, current_fid, includes, forward_decls,
                            func_def_file, file_id_to_header,
                            unit_param_names, interface_map, sf_names,
                            struct_names, local_var_names)
        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(child, current_fid, includes, forward_decls,
                                func_def_file, file_id_to_header,
                                interface_map, sf_names, struct_names,
                                local_var_names)

    def _scan_hir_body(self, body: list, current_fid: str,
                        includes: List[str], forward_decls: List[str],
                        func_def_file: Dict[str, str],
                        file_id_to_header: Dict[str, str],
                        unit_param_names: Set[str],
                        interface_map: Dict[str, list],
                        sf_names: Set[str],
                        struct_names: Set[str],
                        local_var_names: Set[str]):
        """Recursively scan HIR body for CALL/FunctionCall nodes."""
        for stmt in body:
            if not isinstance(stmt, HirStmt):
                continue

            # HirCall — subroutine CALL
            if isinstance(stmt, HirCall):
                self._check_call_target(stmt.name, current_fid, includes,
                                        func_def_file, file_id_to_header,
                                        unit_param_names, interface_map,
                                        sf_names, struct_names,
                                        local_var_names)
                # Recurse into HirCall args for nested HirFunctionCall
                for arg in stmt.args:
                    _ae = getattr(arg, 'expr', None)
                    # EXTERNAL procedure passed as an argument (e.g.
                    # CALL INVP3(NORM11, SUB1)) — the argument is a function
                    # reference, so its defining header must be included
                    # (mirrors forward_decls' arg-target collection).
                    if isinstance(_ae, HirVariable) \
                            and getattr(_ae, 'name', ''):
                        _an = _ae.name.lower()
                        _asym = self._gs.lookup(_an) if self._gs else None
                        if _asym and getattr(_asym, 'is_external', False):
                            self._check_call_target(
                                _an, current_fid, includes,
                                func_def_file, file_id_to_header,
                                unit_param_names, interface_map,
                                sf_names, struct_names, local_var_names)
                    self._scan_expr_for_calls(_ae, current_fid, includes,
                                              forward_decls,
                                              func_def_file, file_id_to_header,
                                              unit_param_names, interface_map,
                                              sf_names, struct_names,
                                              local_var_names)

            # HirFunctionCall — function reference in expression
            elif isinstance(stmt, HirFunctionCall):
                if not stmt.is_intrinsic:
                    self._check_call_target(stmt.name, current_fid, includes,
                                            func_def_file, file_id_to_header,
                                            unit_param_names, interface_map,
                                            sf_names, struct_names,
                                            local_var_names)
                # Recurse into args even for intrinsics — an intrinsic's
                # arguments may contain non-intrinsic function calls that
                # need cross-file includes.
                for arg in stmt.args:
                    self._scan_expr_for_calls(getattr(arg, 'expr', None),
                                              current_fid, includes, forward_decls,
                                              func_def_file, file_id_to_header,
                                              unit_param_names, interface_map,
                                              sf_names, struct_names,
                                              local_var_names)

            # HirIoStmt — io_list / unit / format expressions may contain
            # function calls (e.g. PRINT *, RSHIFT(...)) that need
            # cross-file includes just like any other call site.
            elif isinstance(stmt, HirIoStmt):
                for item in getattr(stmt, 'io_list', []):
                    self._scan_expr_for_calls(item, current_fid, includes,
                                              forward_decls, func_def_file,
                                              file_id_to_header, unit_param_names,
                                              interface_map, sf_names,
                                              struct_names, local_var_names)
                for expr in (getattr(stmt, 'unit', None),
                             getattr(stmt, 'fmt_expr', None),
                             getattr(stmt, 'rec', None),
                             getattr(stmt, 'internal_file', None),
                             getattr(stmt, 'file_expr', None)):
                    self._scan_expr_for_calls(expr, current_fid, includes,
                                              forward_decls, func_def_file,
                                              file_id_to_header, unit_param_names,
                                              interface_map, sf_names,
                                              struct_names, local_var_names)

            # Recursive walk for nested HirFunctionCall in expressions
            if isinstance(stmt, HirAssignment):
                self._scan_expr_for_calls(stmt.target, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)
                self._scan_expr_for_calls(stmt.value, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)

            elif isinstance(stmt, HirIf):
                self._scan_expr_for_calls(stmt.condition, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)
                self._scan_hir_body(stmt.then_body, current_fid, includes,
                                    forward_decls, func_def_file,
                                    file_id_to_header, unit_param_names,
                                    interface_map, sf_names,
                                    struct_names, local_var_names)
                for elif_block in getattr(stmt, 'else_if_blocks', []):
                    self._scan_expr_for_calls(elif_block.condition, current_fid,
                                              includes, forward_decls,
                                              func_def_file, file_id_to_header,
                                              unit_param_names, interface_map,
                                              sf_names, struct_names,
                                              local_var_names)
                    self._scan_hir_body(elif_block.body, current_fid, includes,
                                        forward_decls, func_def_file,
                                        file_id_to_header, unit_param_names,
                                        interface_map, sf_names,
                                        struct_names, local_var_names)
                self._scan_hir_body(stmt.else_body, current_fid, includes,
                                    forward_decls, func_def_file,
                                    file_id_to_header, unit_param_names,
                                    interface_map, sf_names,
                                    struct_names, local_var_names)

            elif isinstance(stmt, HirArithmeticIf):
                self._scan_expr_for_calls(stmt.condition, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)

            elif isinstance(stmt, HirDoLoop):
                self._scan_expr_for_calls(stmt.start, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)
                self._scan_expr_for_calls(stmt.end, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)
                self._scan_expr_for_calls(stmt.step, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)
                self._scan_hir_body(stmt.body, current_fid, includes,
                                    forward_decls, func_def_file,
                                    file_id_to_header, unit_param_names,
                                    interface_map, sf_names,
                                    struct_names, local_var_names)

            elif isinstance(stmt, HirSelectCase):
                self._scan_expr_for_calls(getattr(stmt, 'expression', None),
                                          current_fid, includes, forward_decls,
                                          func_def_file, file_id_to_header,
                                          unit_param_names, interface_map,
                                          sf_names, struct_names,
                                          local_var_names)
                for case in stmt.cases:
                    self._scan_hir_body(case.body, current_fid, includes,
                                        forward_decls, func_def_file,
                                        file_id_to_header, unit_param_names,
                                        interface_map, sf_names,
                                        struct_names, local_var_names)

            elif isinstance(stmt, (HirWhere, HirForall)):
                self._scan_hir_body(stmt.body, current_fid, includes,
                                    forward_decls, func_def_file,
                                    file_id_to_header, unit_param_names,
                                    interface_map, sf_names,
                                    struct_names, local_var_names)

    def _scan_expr_for_calls(self, expr, current_fid: str,
                              includes: List[str], forward_decls: List[str],
                              func_def_file: Dict[str, str],
                              file_id_to_header: Dict[str, str],
                              unit_param_names: Set[str],
                              interface_map: Dict[str, list],
                              sf_names: Set[str],
                              struct_names: Set[str],
                              local_var_names: Set[str]):
        """Recursively scan a HIR expression tree for HirFunctionCall nodes."""
        from src.hir.nodes import (HirBinaryOp, HirUnaryOp, HirFunctionCall as HirFC,
                                    HirArrayRef, HirSubstringRef, HirMemberAccess,
                                    HirImpliedDo, HirArrayConstructor)
        if expr is None:
            return
        if isinstance(expr, HirFC):
            if not expr.is_intrinsic:
                self._check_call_target(expr.name, current_fid, includes,
                                        func_def_file, file_id_to_header,
                                        unit_param_names, interface_map,
                                        sf_names, struct_names, local_var_names)
            for arg in expr.args:
                self._scan_expr_for_calls(getattr(arg, 'expr', None), current_fid,
                                          includes, forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)
        elif isinstance(expr, HirBinaryOp):
            self._scan_expr_for_calls(expr.left, current_fid, includes,
                                      forward_decls, func_def_file,
                                      file_id_to_header, unit_param_names,
                                      interface_map, sf_names,
                                      struct_names, local_var_names)
            self._scan_expr_for_calls(expr.right, current_fid, includes,
                                      forward_decls, func_def_file,
                                      file_id_to_header, unit_param_names,
                                      interface_map, sf_names,
                                      struct_names, local_var_names)
        elif isinstance(expr, HirUnaryOp):
            self._scan_expr_for_calls(expr.operand, current_fid, includes,
                                      forward_decls, func_def_file,
                                      file_id_to_header, unit_param_names,
                                      interface_map, sf_names,
                                      struct_names, local_var_names)
        elif isinstance(expr, (HirArrayRef, HirSubstringRef)):
            for idx in getattr(expr, 'indices', []):
                self._scan_expr_for_calls(idx, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)
        elif isinstance(expr, HirMemberAccess):
            self._scan_expr_for_calls(expr.target, current_fid, includes,
                                      forward_decls, func_def_file,
                                      file_id_to_header, unit_param_names,
                                      interface_map, sf_names,
                                      struct_names, local_var_names)
        elif isinstance(expr, HirImpliedDo):
            for item in expr.body:
                self._scan_expr_for_calls(item, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)
        elif isinstance(expr, HirArrayConstructor):
            for item in expr.elements:
                self._scan_expr_for_calls(item, current_fid, includes,
                                          forward_decls, func_def_file,
                                          file_id_to_header, unit_param_names,
                                          interface_map, sf_names,
                                          struct_names, local_var_names)

    def _check_call_target(self, cname: str, current_fid: str,
                            includes: List[str],
                            func_def_file: Dict[str, str],
                            file_id_to_header: Dict[str, str],
                            unit_param_names: Set[str],
                            interface_map: Dict[str, list],
                            sf_names: Set[str],
                            struct_names: Set[str],
                            local_var_names: Set[str]):
        """Check if a call target requires a cross-file include."""
        cname_lower = cname.lower()
        # Skip call targets that are plain dummy arguments (function pointers).
        # EXTERNAL dummy parameters are still called as real procedures in
        # this unit (e.g. SUBROUTINE INVP3(NORM1,SUB,MTIMSU,XTRNSY) with
        # EXTERNAL + CALL MTIMSU(...)) — their defining header must be
        # included so the call site sees the declaration.
        if cname_lower in unit_param_names:
            _csym = self._gs.lookup(cname_lower) if self._gs else None
            if not (getattr(_csym, 'is_external', False)
                    or getattr(_csym, 'used_as_function', False)):
                return
        # If the target is a defined function (in func_def_file), always process
        # it regardless of local_var_names — module procedure names, ENTRY names,
        # and other callable symbols may appear in global_symbols but are real
        # function calls, not array references.
        def_fid = func_def_file.get(cname_lower)
        if def_fid:
            if def_fid != current_fid:
                hdr = file_id_to_header.get(def_fid)
                if hdr and hdr not in includes:
                    includes.append(f'"{hdr}"')
            return
        # Skip generic interface names
        if cname_lower in interface_map:
            return
        # Skip statement function names
        if cname_lower in sf_names:
            return
        # Skip known variable names — FunctionCall whose name matches
        # a declared variable is actually an array reference.
        if cname_lower in local_var_names:
            return
        # Skip intrinsic subroutine/function names
        from src.ast_nodes import INTRINSIC_NAMES
        if cname_lower.upper() in INTRINSIC_NAMES:
            return
        if cname_lower in struct_names:
            return
