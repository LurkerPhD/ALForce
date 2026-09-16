"""
Passes for cross-file analysis and include generation.

- CrossFileIncludePass: pre-compute #include directives per file

Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import collect_named_type_names
from src.hir.nodes import (HirCall, HirFunctionCall, HirStmt,
                            HirAssignment, HirIf, HirDoLoop, HirSelectCase,
                            HirWhere, HirForall, HirArithmeticIf,
                            HirIoStmt, HirVariable, HirUnit, HirExpr,
                            HirCase, HirElseIf, HirElsewhere,
                            HIR_IO_CHAR_EXPR_ATTRS, CONSTRUCT_BODY_ATTRS,
                            hir_expr_positions)

from dataclasses import dataclass, field


@dataclass
class _ScanContext:
    """Shared state threaded through cross-file call scanning.

    Bundles the per-file/per-unit context that every scan helper needs, so
    recursion passes one object instead of ten positional arguments.
    """
    current_fid: str
    includes: List[str]
    forward_decls: List[str]
    func_def_file: Dict[str, str]
    file_id_to_header: Dict[str, str]
    unit_param_names: Set[str]
    interface_map: Dict[str, list]
    sf_names: Set[str]
    struct_names: Set[str]
    local_var_names: Set[str]
    # Procedures THIS file defines, by lowercase name.
    #
    # ``func_def_file`` answers "which file defines this name" with ONE file
    # (first wins), so it cannot express "two files define it".  LAPACK's
    # BLAS test drivers are each self-contained — ``zblat3.f`` carries its own
    # ``SUBROUTINE CHKXER`` AND ``SUBROUTINE XERBLA`` beside the driver — while
    # ``TESTING/LIN/`` ships a different ``CHKXER`` with a coincidentally
    # identical signature.  Comparing only against the single recorded file
    # let the caller include the OTHER one's header, putting two declarations
    # of the same symbol in one translation unit.
    #
    # Defaulted (empty) so a direct ``_ScanContext(...)`` construction that
    # predates this field keeps working: an empty set is the behaviour before
    # it existed, so such a caller sees no change rather than a TypeError.
    local_proc_names: Set[str] = field(default_factory=set)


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
                          "global_symbols", "entry_info", "hir_units",
                          "type_decls"}
    produces: Set[str] = {"file_includes"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._gs = ctx.global_symbols
        func_def_file = ctx.func_def_file or {}
        file_id_to_header = ctx.file_id_to_header or {}
        interface_map = ctx.interface_map or {}
        sf_names_by_unit = self._stmt_func_names_by_unit(ctx)
        entry_names = self._collect_entry_names(ctx)
        struct_names, local_var_names = self._cross_file_names(
            ctx, entry_names)
        file_includes: Dict[str, dict] = {}

        # Group hir_units by file_id
        file_units: Dict[str, list] = {}
        for hu in ctx.hir_units:
            file_units.setdefault(hu.file_id, []).append(hu)

        for fid, units in file_units.items():
            includes: List[str] = []
            forward_decls: List[str] = []

            for hu in units:
                sc = _ScanContext(
                    current_fid=fid,
                    includes=includes,
                    forward_decls=forward_decls,
                    func_def_file=func_def_file,
                    file_id_to_header=file_id_to_header,
                    unit_param_names=set(),
                    interface_map=interface_map,
                    sf_names=sf_names_by_unit.get(hu.name.lower(), set()),
                    struct_names=struct_names,
                    local_var_names=local_var_names,
                    local_proc_names={u.name.lower() for u in units if u.name},
                )
                self._scan_hir_unit(hu, sc)

            self._scan_derived_type_refs(ctx, fid, units, includes)

            file_includes[fid] = {
                "includes": list(set(includes)),
                "forward_decls": list(set(forward_decls)),
            }

        ctx.file_includes = file_includes
        return PassResult.success(input_data)

    def _stmt_func_names_by_unit(self, ctx: PassContext) -> Dict[str, Set[str]]:
        """Statement-function names per unit (from unit-scope symbols).

        Statement functions are local to their defining unit; the role is
        never stamped on global-scope symbols (see StatementFunctionPass).
        """
        sf_names_by_unit: Dict[str, Set[str]] = {}
        for hu in ctx.hir_units:
            ctx.global_symbols.set_current_unit(
                hu.name.lower() if hu.name else None)
            for n in ctx.global_symbols.current_scope_keys():
                _s = ctx.global_symbols.lookup_current(n)
                if _s is not None and getattr(_s, 'is_stmt_func', False):
                    sf_names_by_unit.setdefault(
                        hu.name.lower(), set()).add(n)
        ctx.global_symbols.set_current_unit(None)
        return sf_names_by_unit

    def _collect_entry_names(self, ctx: PassContext) -> Set[str]:
        """ENTRY point names — callable targets, not local variables."""
        entry_names: Set[str] = set()
        for _key, entries in (ctx.entry_info or {}).items():
            for e in entries:
                if e.get('name'):
                    entry_names.add(e['name'].lower())
        return entry_names

    def _cross_file_names(self, ctx: PassContext, entry_names: Set[str]
                         ) -> Tuple[Set[str], Set[str]]:
        """Collect struct names and known local variable names."""
        struct_names: Set[str] = set()
        for file_defs in (ctx.struct_defs or {}).values():
            for sd in file_defs:
                struct_names.add(sd.name.lower())
        local_var_names: Set[str] = {
            name for name, sym in ctx.global_symbols.items()
            if not getattr(sym, 'is_external', False)
        } - entry_names
        return struct_names, local_var_names

    def _scan_derived_type_refs(self, ctx: PassContext, file_id: str,
                               units: List[HirUnit],
                               includes: List[str]) -> None:
        """Include the defining header for derived types this file's units
        declare but whose struct body lives in ANOTHER converted file.

        ``ctx.type_decls`` (TypeDeclPass) is the authority for every
        explicitly-declared variable's C++ type (dummy arguments and locals
        included); a derived type can only reach the generated .cpp through
        such a declaration, so the declared-type set is the complete
        reference set.  The struct's defining file comes from
        ``ctx.struct_defs`` — when it differs from this file, the defining
        module's header must be included so the C++ type name resolves
        (gap_cross_module_dtype_no_include: a USE-imported derived type as a
        dummy argument compiled as ``output_targets&`` with no header
        included → "'output_targets' was not declared in this scope").

        Native-Fortran (unconverted) defining modules never reach this path:
        they have no header, and ``external_struct_defs`` re-emits the struct
        body into the using unit instead — the two paths are complementary,
        exactly like ``_header_struct_includes`` in LowerToCppIRPass (same
        authority, different emission site).
        """
        type_decls = ctx.type_decls or {}
        struct_defs = ctx.struct_defs or {}
        if not type_decls or not struct_defs:
            return
        # struct name → defining file_id (first definition wins).
        defining_file: Dict[str, str] = {}
        for fid, defs in struct_defs.items():
            for sd in defs:
                name = (sd.name or "").lower()
                if name and name not in defining_file:
                    defining_file[name] = fid
        if not defining_file:
            return
        referenced: Set[str] = set()
        for hu in units:
            for cpp_type in (type_decls.get((file_id, hu.name), {}) or {}).values():
                collect_named_type_names(cpp_type, referenced)
        if not referenced:
            return
        file_id_to_header = ctx.file_id_to_header or {}
        for name in sorted(referenced):
            def_fid = defining_file.get(name)
            if not def_fid or def_fid == file_id:
                continue
            hdr = file_id_to_header.get(def_fid)
            if hdr:
                inc = f'"{hdr}"'
                if inc not in includes:
                    includes.append(inc)

    def _scan_hir_unit(self, hu: HirUnit, sc: _ScanContext) -> None:
        """Scan a HIR unit body for cross-file CALL references."""
        # Collect param names — call targets that are params are dummy
        # function pointers, not real external functions.
        sc.unit_param_names = {p.name.lower() for p in hu.params if p.name}

        self._scan_hir_body(hu.body, sc)
        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(child, sc)

    def _scan_hir_body(self, body: list, sc: _ScanContext) -> None:
        """Recursively scan HIR body for CALL/FunctionCall nodes."""
        for stmt in body:
            if not isinstance(stmt, HirStmt):
                continue
            if isinstance(stmt, HirCall):
                self._scan_call_stmt(stmt, sc)
            elif isinstance(stmt, HirFunctionCall):
                self._scan_function_call_stmt(stmt, sc)
            elif isinstance(stmt, HirIoStmt):
                self._scan_io_stmt(stmt, sc)
            elif isinstance(stmt, HirAssignment):
                self._scan_assign_stmt(stmt, sc)
            elif isinstance(stmt, HirIf):
                self._scan_if_stmt(stmt, sc)
            elif isinstance(stmt, HirArithmeticIf):
                self._scan_expr_for_calls(stmt.condition, sc)
            elif isinstance(stmt, HirDoLoop):
                self._scan_do_loop_stmt(stmt, sc)
            elif isinstance(stmt, HirSelectCase):
                self._scan_select_stmt(stmt, sc)
            elif isinstance(stmt, (HirWhere, HirForall)):
                # Every expression position of the construct, through the
                # authority: a WHERE mask, AND a FORALL's index bounds — the
                # latter are held in ``HirForallIndex`` wrappers, so the arm
                # reading only ``mask`` lost a cross-file call written as
                # ``FORALL (I = 1:ICHK(S))`` and the generated .cpp did not
                # compile ('ichk_' was not declared in this scope; round-24
                # audit F-4, and the same miss in this pass, which the audit
                # had reported clean).
                for _e in hir_expr_positions(stmt):
                    self._scan_expr_for_calls(_e, sc)
                self._scan_construct_branches(stmt, sc)

    def _scan_construct_branches(self, node: HirStmt, sc: _ScanContext) -> None:
        """Scan EVERY branch body of *node*, recursively.

        Which fields hold a branch is the shared authority.  This walk used to
        read ``stmt.body`` only, so a cross-file call inside a WHERE's
        ELSEWHERE branch got no ``#include`` and the generated ``.cpp`` failed
        to compile with ``'<callee>_' was not declared in this scope`` while
        the identical call one construct away compiled (round-23 audit, F-2).

        The wrapper nodes (``HirCase``/``HirElseIf``/``HirElsewhere``) are not
        subclasses of the construct that owns them, so they cannot be routed
        back through ``_scan_hir_body`` — each is unwrapped here, and its own
        selector/condition/mask expression is scanned beside its body, which is
        the same hole one level down.
        """
        for attr in CONSTRUCT_BODY_ATTRS:
            block = getattr(node, attr, None)
            if block is None:
                continue
            if not isinstance(block, list):
                block = [block]
            for child in block:
                if isinstance(child, HirCase):
                    for sel in getattr(child, 'selectors', []) or []:
                        self._scan_expr_for_calls(sel.low, sc)
                        self._scan_expr_for_calls(sel.high, sc)
                    self._scan_hir_body(child.body, sc)
                elif isinstance(child, HirElseIf):
                    self._scan_expr_for_calls(child.condition, sc)
                    self._scan_hir_body(child.body, sc)
                elif isinstance(child, HirElsewhere):
                    self._scan_expr_for_calls(child.mask, sc)
                    self._scan_hir_body(child.body, sc)
                elif isinstance(child, HirStmt):
                    self._scan_hir_body([child], sc)
                else:
                    self._scan_expr_for_calls(child, sc)


    def _scan_call_stmt(self, stmt: HirCall, sc: _ScanContext) -> None:
        """Scan a CALL statement: check its target and nested call args."""
        self._check_call_target(stmt.name, sc)
        # Recurse into HirCall args for nested HirFunctionCall
        for arg in stmt.args:
            _ae = getattr(arg, 'expr', None)
            # EXTERNAL procedure passed as an argument (e.g.
            # CALL INVP3(NORM11, SUB1)) — the argument is a function
            # reference, so its defining header must be included
            # (mirrors forward_decls' arg-target collection).
            if isinstance(_ae, HirVariable) and _ae.name:
                _an = _ae.name.lower()
                _asym = self._gs.lookup(_an) if self._gs else None
                if _asym is not None and _asym.is_external:
                    self._check_call_target(_an, sc)
            self._scan_expr_for_calls(_ae, sc)

    def _scan_function_call_stmt(self, stmt: HirFunctionCall, sc: _ScanContext) -> None:
        """Scan a function-reference statement for cross-file calls."""
        if not stmt.is_intrinsic:
            self._check_call_target(stmt.name, sc)
        # Recurse into args even for intrinsics — an intrinsic's
        # arguments may contain non-intrinsic function calls that
        # need cross-file includes.
        for arg in stmt.args:
            self._scan_expr_for_calls(getattr(arg, 'expr', None), sc)

    def _scan_io_stmt(self, stmt: HirIoStmt, sc: _ScanContext) -> None:
        """Scan I/O list and specifier expressions for cross-file calls."""
        for item in getattr(stmt, 'io_list', []):
            self._scan_expr_for_calls(item, sc)
        for expr in (getattr(stmt, 'unit', None),
                     getattr(stmt, 'fmt_expr', None),
                     getattr(stmt, 'rec', None),
                     getattr(stmt, 'internal_file', None),
                     getattr(stmt, 'file_expr', None)):
            self._scan_expr_for_calls(expr, sc)
        for attr in HIR_IO_CHAR_EXPR_ATTRS:
            self._scan_expr_for_calls(getattr(stmt, attr, None), sc)

    def _scan_assign_stmt(self, stmt: HirAssignment, sc: _ScanContext) -> None:
        """Scan assignment target/value expressions for cross-file calls."""
        self._scan_expr_for_calls(stmt.target, sc)
        self._scan_expr_for_calls(stmt.value, sc)

    def _scan_if_stmt(self, stmt: HirIf, sc: _ScanContext) -> None:
        """Scan an IF block: condition plus THEN/ELSEIF/ELSE bodies."""
        self._scan_expr_for_calls(stmt.condition, sc)
        self._scan_hir_body(stmt.then_body, sc)
        for elif_block in getattr(stmt, 'else_if_blocks', []):
            self._scan_expr_for_calls(elif_block.condition, sc)
            self._scan_hir_body(elif_block.body, sc)
        self._scan_hir_body(stmt.else_body, sc)

    def _scan_do_loop_stmt(self, stmt: HirDoLoop, sc: _ScanContext) -> None:
        """Scan a DO loop's bounds, step, condition and body."""
        self._scan_expr_for_calls(stmt.start, sc)
        self._scan_expr_for_calls(stmt.end, sc)
        self._scan_expr_for_calls(stmt.step, sc)
        self._scan_hir_body(stmt.body, sc)

    def _scan_select_stmt(self, stmt: HirSelectCase, sc: _ScanContext) -> None:
        """Scan a SELECT CASE selector expression and every branch body."""
        # Every branch body through the authority (CASE bodies live in
        # ``cases`` and CASE DEFAULT in ``default_body`` — see
        # ast_to_hir._convert_select_case; both are body containers, so a
        # cross-file CALL inside either needs its #include).
        self._scan_expr_for_calls(getattr(stmt, 'expression', None), sc)
        self._scan_construct_branches(stmt, sc)

    def _scan_expr_for_calls(self, expr: Optional[HirExpr], sc: _ScanContext) -> None:
        """Recursively scan a HIR expression tree for HirFunctionCall nodes."""
        from src.hir.nodes import HirFunctionCall as HirFC
        if expr is None:
            return
        if isinstance(expr, HirFC) and not expr.is_intrinsic:
            self._check_call_target(expr.name, sc)
        # Every sub-expression, through the class-keyed authority.  The
        # isinstance chain that used to be here read only the array/substring
        # ``indices``, the two operator operands, ``MemberAccess.target``,
        # ``ImpliedDo.body`` and ``ArrayConstructor.elements`` — so a
        # cross-file call whose only mention was a WHERE mask, a DO WHILE
        # condition, a substring bound or a FORALL index bound produced no
        # #include and the generated .cpp did not compile
        # ('xfun_' was not declared in this scope; round-24 audit).
        for _child in hir_expr_positions(expr):
            self._scan_expr_for_calls(_child, sc)

    def _check_call_target(self, cname: str, sc: _ScanContext) -> None:
        """Check if a call target requires a cross-file include."""
        cname_lower = cname.lower()
        # Skip call targets that are plain dummy arguments (function pointers).
        # EXTERNAL dummy parameters are still called as real procedures in
        # this unit (e.g. SUBROUTINE INVP3(NORM1,SUB,MTIMSU,XTRNSY) with
        # EXTERNAL + CALL MTIMSU(...)) — their defining header must be
        # included so the call site sees the declaration.
        if cname_lower in sc.unit_param_names:
            _csym = self._gs.lookup(cname_lower) if self._gs else None
            if not (getattr(_csym, 'is_external', False)
                    or getattr(_csym, 'used_as_function', False)):
                return
        # If the target is a defined function (in func_def_file), always process
        # it regardless of local_var_names — module procedure names, ENTRY names,
        # and other callable symbols may appear in global_symbols but are real
        # function calls, not array references.
        def_fid = sc.func_def_file.get(cname_lower)
        if def_fid:
            # A name THIS file also defines is not cross-file, whatever
            # ``func_def_file`` recorded for it.  That map holds one file per
            # name (first wins), so when two files define the same procedure —
            # LAPACK's self-contained BLAS drivers carry their own CHKXER and
            # XERBLA beside TESTING/LIN's — ``def_fid`` may name the OTHER one
            # and this branch pulled its header in.  The TU then held two
            # declarations of the symbol, and both carried the same trailing
            # hidden-length default argument:
            #
            #   zblat3.h:21: error: default argument given for parameter 6 of
            #     'chkxer_(void*, ..., f2c_i4)' [-fpermissive]
            #   TESTING/LIN/chkxer.h:9: note: previous declaration
            #
            # The call site resolves to this file's own definition, which the
            # same TU emits, so no include is needed.
            if def_fid != sc.current_fid \
                    and cname_lower not in sc.local_proc_names:
                hdr = sc.file_id_to_header.get(def_fid)
                if hdr and hdr not in sc.includes:
                    sc.includes.append(f'"{hdr}"')
            return
        # Skip generic interface names
        if cname_lower in sc.interface_map:
            return
        # Skip statement function names
        if cname_lower in sc.sf_names:
            return
        # Skip known variable names — FunctionCall whose name matches
        # a declared variable is actually an array reference.
        if cname_lower in sc.local_var_names:
            return
        # Skip intrinsic subroutine/function names
        from src.intrinsics import INTRINSIC_NAMES
        if cname_lower.upper() in INTRINSIC_NAMES:
            return
        if cname_lower in sc.struct_names:
            return
