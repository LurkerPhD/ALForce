"""
Fortran AST (dict) → typed HIR conversion pass.

This is the bridge between the parser's dict-based AST and the
type-safe HIR.  After this pass, all downstream passes operate
on typed ``HirUnit`` / ``HirExpr`` / ``HirStmt`` nodes — no more
``dict.get("__type__")`` string matching.

Only structural conversion is done here — semantic analysis
(type resolution, implicit typing, COMMON layout) is left to
subsequent passes that consume the typed HIR.
"""

from __future__ import annotations
import os
from typing import Dict, List, Set, Any, Optional, Sequence, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.pipeline_utils import PipelineError
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirSymbol, HirParam, HirEntry, HirDim,
    HirStmt, HirAssignment, HirCall, HirCallArg, HirIf, HirElseIf,
    HirArithmeticIf, HirDoLoop, HirGoto, HirReturn, HirStop,
    HirContinue, HirCycle, HirExit, HirSelectCase, HirCase,
    HirCaseSelector, HirIoStmt, HirFormat, HirDataStmt, HirDataPair,
    HirAllocate, HirAllocation, HirDeallocate, HirWhere, HirElsewhere,
    HirForall, HirForallIndex,
    HirPointerAssignment, HirNullify,
    HirDeclaration,
    HirExpr, HirLiteral, HirVariable, HirArrayRef, HirSubstringRef,
    HirBinaryOp, HirUnaryOp, HirFunctionCall, HirMemberAccess,
    HirImpliedDo, HirArrayConstructor,
)
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppStringType, CppNamedType, CppPointerType,
)
from src.symbol_table import ScopedSymbolTable


# ═══════════════════════════════════════════════════════════════════
# Unit kind mapping
# ═══════════════════════════════════════════════════════════════════

_UNIT_KIND_MAP: Dict[str, HirUnitKind] = {
    "Program":    HirUnitKind.PROGRAM,
    "Subroutine": HirUnitKind.SUBROUTINE,
    "Function":   HirUnitKind.FUNCTION,
    "BlockData":  HirUnitKind.BLOCK_DATA,
    "Module":     HirUnitKind.MODULE,
}


class FortranASTToHIRPass(Pass):
    """Convert dict-based Fortran AST to typed HIR nodes.

    Input:  parse_result dict (from parse.json)
    Output: same parse_result dict (side effect: ctx.hir_units populated)

    After this pass, ``ctx.hir_units`` contains a flat list of all
    ``HirUnit`` objects across all files.  Subsequent passes should
    consume these instead of the raw dict AST.
    """

    name = "ast-to-hir"
    description = "Convert Fortran dict AST to typed HIR units"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {"hir_units"}

    def __init__(self) -> None:
        self._dc = DiagnosticCollector()
        self._param_values: Dict[str, Any] = {}
        # Active ASSOCIATE alias scopes, innermost last.  Each entry maps an
        # associate name (lowercased) to its selector's AST node; references
        # to the name inside the construct resolve through it (F2003 8.1.3).
        self._assoc_scopes: List[Dict[str, Any]] = []
        # The current file's compiled-line set (``None`` = no conditional
        # answer for it); bound per file in ``run``, read by ``_line_compiled``.
        self._compiled_lines: Optional[frozenset] = None

    @staticmethod
    def _compute_array_size(dims: list) -> Optional[int]:
        """Compute total element count from a Fortran dimension list.

        Returns None if any dimension is non-constant (symbolic or runtime).
        """
        if not dims:
            return None
        total = 1
        for d in dims:
            if isinstance(d, list):
                if len(d) == 1:
                    # Single extent [N]: array(N)
                    val = d[0]
                    if isinstance(val, (int, float)):
                        total *= int(val)
                    elif isinstance(val, dict) and val.get("__type__") == "Literal":
                        vv = val.get("value", 1)
                        total *= int(vv) if isinstance(vv, (int, float)) else 1
                    else:
                        return None
                elif len(d) == 2:
                    # Explicit bounds [lo, hi]: array(lo:hi)
                    lo = d[0].get("value") if isinstance(d[0], dict) else d[0]
                    hi = d[1].get("value") if isinstance(d[1], dict) else d[1]
                    if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                        total *= max(0, int(hi) - int(lo) + 1)
                    else:
                        return None
                else:
                    return None
            elif isinstance(d, (int, float)):
                total *= int(d)
            else:
                return None
        return total

    @staticmethod
    def _ast_int_value(expr: Any, param_values: Optional[Dict[str, Any]] = None) -> Optional[int]:
        """Fold a compile-time INTEGER expression from the raw parse tree.

        A DATA implied-DO bound is an arbitrary constant expression, not
        necessarily a literal: `DATA ( NUM(IND), IND = 1, ONE + ONE ) /12,34/`
        is the corpus shape (`tests/e2e_single/data_10.f`).  Reading only a
        `value` key made every non-literal bound fall back to the default 1,
        so the loop ran exactly once and the second value was never stored —
        the generated code held `num(1) = 12` and nothing else.

        Unknown identifiers return None (unknown is not 1): silently guessing
        a bound would turn "cannot fold" into "folded wrong".
        """
        if not isinstance(expr, dict):
            try:
                return int(expr)
            except (TypeError, ValueError):
                return None
        tt = expr.get("__type__", "")
        if tt == "Literal":
            v = expr.get("value")
            return int(v) if isinstance(v, (int, float)) else None
        if tt == "Identifier":
            pv = param_values or {}
            name = (expr.get("name") or "").lower()
            val = pv.get(name)
            if isinstance(val, int):
                return val
            if isinstance(val, float) and val.is_integer():
                return int(val)
            return None
        if tt == "UnaryOp":
            inner = FortranASTToHIRPass._ast_int_value(expr.get("operand"), param_values)
            if inner is None:
                return None
            op = (expr.get("op") or "").strip()
            if op == "-":
                return -inner
            if op in ("", "+"):
                return inner
            return None
        if tt == "BinaryOp":
            left = FortranASTToHIRPass._ast_int_value(expr.get("left"), param_values)
            right = FortranASTToHIRPass._ast_int_value(expr.get("right"), param_values)
            if left is None or right is None:
                return None
            op = (expr.get("op") or "").strip()
            if op == "+":
                return left + right
            if op == "-":
                return left - right
            if op == "*":
                return left * right
            if op == "/":
                return left // right if right else None
            return None
        return None

    @staticmethod
    def _expand_implied_do_target(t: dict, bound_vars: Optional[Dict[str, int]] = None,
                                  param_values: Optional[Dict[str, Any]] = None) -> List[str]:
        """
        Recursively expand a (possibly nested) ImpliedDo into flat target strings.

        For ((nums(i,j),j=1,3),i=1,2) with bound_vars={}:
        Returns ["nums(1,1)", "nums(1,2)", "nums(1,3)", "nums(2,1)", "nums(2,2)", "nums(2,3)"]
        """
        if bound_vars is None:
            bound_vars = {}
        if isinstance(t, list):
            results = []
            for item in t:
                results.extend(FortranASTToHIRPass._expand_implied_do_target(
                    item, bound_vars, param_values))
            return results
        tt = t.get("__type__", "") if isinstance(t, dict) else ""

        if tt == "ImpliedDo":
            # Lower-case the key: `_implied_do_call_arg_str` looks names up
            # lower-cased (Fortran is case-insensitive), so storing the raw
            # `"J"` here made every lookup miss and the bound variable fell
            # through to the generated code as a bare identifier.
            var = (t.get("var", "") or "").lower()
            start_raw = t.get("start", {})
            end_raw = t.get("end", {})
            step_raw = t.get("step")

            start = FortranASTToHIRPass._ast_int_value(start_raw, param_values)
            end = FortranASTToHIRPass._ast_int_value(end_raw, param_values)
            step = (FortranASTToHIRPass._ast_int_value(step_raw, param_values)
                    if step_raw is not None else 1)
            if start is None or end is None or step is None:
                # Not foldable — is_constant_expr already rejected it upstream,
                # so this is unreachable for real corpus; return the single
                # target rather than silently running a wrong-length loop.
                return []

            body = t.get("body", {})

            results = []
            val = start
            while val <= end:
                new_vars = dict(bound_vars)
                new_vars[var] = val
                results.extend(FortranASTToHIRPass._expand_implied_do_target(
                    body, new_vars, param_values))
                val += step
            return results

        if tt == "FunctionCall":
            name = t.get("name", "").lower()
            args = t.get("args", [])
            idx_strs = [FortranASTToHIRPass._implied_do_call_arg_str(arg, bound_vars)
                        for arg in args]
            if idx_strs:
                return [f"{name}({', '.join(idx_strs)})"]
            return [name]

        # An ARRAY element target carries its OWN subscript list, and the
        # bound variables must be substituted INTO it — not replaced by it.
        # `DATA ( MM( 1, J ), J = 1, 4 )` is `MM(1,1) MM(1,2) MM(1,3) MM(1,4)`,
        # not `MM(1) MM(2) MM(3) MM(4)`.  Getting this wrong is silent: the
        # flattened form `mm(k)` on a rank-2 `f2c::arr` is a 0-based FLAT
        # access, so it lands on a real element and compiles.  LAPACK's
        # `slaruv.f` writes its 128x4 multiplier table that way, so all 128
        # rows collapsed onto `MM(1..4, 1)` and only the last row survived —
        # the RNG then produced `ISEED = (0,0,0,0)`, an absorbing state, and
        # `SQRT15`'s rejection loop never terminated (12 LIN testers hung).
        if tt == "ArrayRef":
            name = t.get("name", "").lower()
            indices = t.get("indices", [])
            idx_strs = [FortranASTToHIRPass._implied_do_call_arg_str(idx, bound_vars)
                        for idx in indices]
            if idx_strs:
                return [f"{name}({', '.join(idx_strs)})"]
            return [name]

        return []

    @staticmethod
    def _implied_do_call_arg_str(arg: Any, bound_vars: Dict[str, int]) -> str:
        """Render one ImpliedDo call argument, substituting bound vars."""
        if isinstance(arg, dict):
            arg_tt = arg.get("__type__", "")
            if arg_tt == "Identifier":
                var_name = arg.get("name", "").lower()
                return str(bound_vars.get(var_name, var_name))
            if arg_tt == "Literal":
                return str(arg.get("value", ""))
            return "?"
        return str(arg)

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        self._ctx = ctx
        self._assoc_scopes = []
        all_units: List[HirUnit] = []

        files = input_data.get("files", [])
        for finfo in files:
            # Reset BEFORE the skip: the compiled-line set is per file, and a
            # file skipped for status != 'ok' must not leave the previous
            # file's set bound for whatever is evaluated next.
            self._compiled_lines = None
            if finfo.get("status") != "ok":
                continue
            source_path = finfo.get("source_path", "")
            file_id = finfo.get("id", "")
            units = finfo.get("units", [])
            # This file's build's conditional-compilation branch scope, in the
            # line numbers the parsed units were stamped with (see
            # ``_line_compiled``).  Per FILE, not per unit: it is one answer
            # about one source text, and every unit parsed out of it shares it.
            #
            # The set is normally what ``step2_preproc`` computed, carried here
            # by ``step3_parse`` — and it is carried even when that answer was
            # ``None`` ("no conditional group here", or the question could not
            # be put).  The KEY being absent, on the other hand, means the
            # caller lowered HIR from its own parse and never asked: the
            # native-module index does exactly that, and leaving it unasked
            # made the whole branch scope inert on that path while the
            # converted path used it — two answers for one source file.  So it
            # is DERIVED here in that case, from the same authority
            # (``src/hir/branch_scope.py``) and the same source.
            if "compiled_lines" in finfo:
                _cl = finfo["compiled_lines"]
            else:
                _cl = self._branch_scope_of(source_path, ctx)
            self._compiled_lines = None if _cl is None else frozenset(_cl)
            # A unit this build does not compile is dropped (`_convert_unit`),
            # but the cpp directives its body carries are STRUCTURE, not code:
            # they keep the emitted file's `#ifdef`/`#endif` stream balanced,
            # and the C++ compiler needs them even though the unit itself is
            # gone.  They are handed to the next converted unit, exactly as a
            # buffered top-level directive is handed to the unit that follows
            # (`Parser._flush_directives`).  Without this the dead unit's
            # `#ifdef` vanished while the `#endif` flushed into the live unit
            # stayed, so the emitted `.cpp` had an orphan `#endif` and did not
            # compile — a shape the dead unit never reached before the gate
            # existed.
            pending_directives: List[HirStmt] = []
            for unit_dict in units:
                self._current_file_id = file_id
                try:
                    hir_unit = self._convert_unit(unit_dict, source_path, file_id,
                                                  leading=pending_directives)
                except PipelineError as e:
                    self._dc.error(
                        "E013",
                        f"{source_path}: {e}")
                    hir_unit = None
                if hir_unit is None:
                    pending_directives.extend(
                        self._directives_of(unit_dict.get("body", [])))
                    continue
                pending_directives = []
                all_units.append(hir_unit)

        ctx.hir_units = all_units
        self._dc.note("N003", f"Converted {len(all_units)} unit(s) to typed HIR")
        return PassResult.success(input_data, diagnostics=self._dc)

    # ═══════════════════════════════════════════════════════════════
    # Unit conversion
    # ═══════════════════════════════════════════════════════════════

    def _directives_of(self, body: Sequence[Any]) -> List[HirStmt]:
        """The cpp-directive HIR statements of *body*, in order.

        Used to rescue the directives a dropped unit carried (see ``run``):
        a directive is structure the emitted file needs whether or not the
        unit around it is part of the program being built.
        """
        from src.hir.nodes import HirCppDirective
        return [HirCppDirective(text=n.get("text", ""))
                for n in body
                if isinstance(n, dict) and n.get("__type__") == "CppDirective"]

    def _resolve_function_return_type(self, unit: Dict[str, Any], hir: HirUnit,
                                      kind: HirUnitKind) -> None:
        """Resolve a FUNCTION unit's return type from its header/declarations."""
        if kind != HirUnitKind.FUNCTION:
            return
        ret_type = unit.get("return_type", "")
        ret_kind = unit.get("return_kind", 0)
        if ret_type in ("INTEGER", "REAL", "COMPLEX", "LOGICAL"):
            hir.return_type = self._scalar_cpp_type(ret_type, ret_kind)
        elif ret_type in ("DOUBLE PRECISION", "DOUBLE"):
            hir.return_type = self._scalar_cpp_type(ret_type, 0)
        elif ret_type.upper().startswith("CHARACTER"):
            import re
            if re.match(r'CHARACTER\*\(?\*\)?', ret_type, re.IGNORECASE):
                length = -1
            else:
                m2 = re.match(r'CHARACTER\*(\d+)', ret_type, re.IGNORECASE)
                length = int(m2.group(1)) if m2 \
                    else (ret_kind if ret_kind > 0 else 1)
            hir.return_type = CppStringType(length=length)
        elif ret_type.startswith("TYPE(") and ret_type.endswith(")"):
            from src.abi.mangle import derived_type_name
            hir.return_type = CppNamedType(
                name=derived_type_name(ret_type[5:-1].strip().lower()))
        elif not ret_type:
            # No explicit return type — scan body declarations for a variable
            # matching the function (or RESULT) name.
            hir.return_type = self._return_type_from_body_decl(unit)

    def _scalar_cpp_type(self, var_type: str, kind: int,
                         length: int = 0) -> CppType:
        """Map a scalar Fortran declaration to CppType via the type-mapping
        authority (src/type_mapping.py).

        FUNCTION return-type resolution must never hand-build
        CppFundamentalType names: the kind/flag-aware Fortran→C++ table lives
        in src/type_mapping.py (e.g. REAL with kind=8 → ``f2c_r8``, an
        8-byte double).  Hand-built names drift — REAL+kind=8 emitted as
        ``f2c_real`` (4-byte float in the default i4 config) corrupts the ABI
        when a native-Fortran caller reads an 8-byte double return value.
        """
        from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
        from src.ast_nodes import FortranType
        file_flags = flags_for_file(self._ctx, getattr(self, '_current_file_id', ''))
        flags = TypeMappingFlags(
            int_width=file_flags.int_width,
            real_width=file_flags.real_width,
            compiler=file_flags.compiler,
        )
        return fortran_to_cpp_type(
            FortranType.from_decl(var_type, kind, length), flags)

    def _return_type_from_body_decl(self, unit: Dict[str, Any]) -> Optional[CppType]:
        """Resolve a FUNCTION return type from its body declarations."""
        func_name = unit.get("name", "").lower()
        result_name = unit.get("result_name", "").lower()
        for item in unit.get("body", []):
            if not (isinstance(item, dict)
                    and item.get("__type__") == "Declaration"):
                continue
            var_type = item.get("var_type", "")
            for vi in item.get("variables", []):
                vname = vi.get("name", "").lower()
                if vname != func_name and vname != result_name:
                    continue
                if var_type.startswith("TYPE(") and var_type.endswith(")"):
                    from src.abi.mangle import derived_type_name
                    return CppNamedType(
                        name=derived_type_name(
                            var_type[5:-1].strip().lower()))
                if var_type == "CHARACTER":
                    char_len = vi.get("char_len", 1)
                    if char_len == -1 or char_len == "*":
                        char_len = -1
                    elif not char_len or char_len == 0:
                        char_len = 1
                    # The DECLARATION's own deferred marker (``LEN=:``) is not
                    # derivable from ``char_len``: the parser normalizes the
                    # deferred type parameter to 0, which is indistinguishable
                    # from "no length stated", and it is exactly the case that
                    # falls to the ``char_len == 1`` default below — turning
                    # ``character(len=:), allocatable :: r`` into a ONE-BYTE
                    # result.  The result of such a function is the caller's
                    # ``f2c::fortran_char`` descriptor
                    # (``unit_hir.is_deferred_char_return``), so a value type
                    # here silently truncated every assignment the callee made
                    # to it (measured: len=1 where gfortran reports 8).  Both
                    # the marker and the ALLOCATABLE attribute are read from
                    # the declaration — the same places the variable path reads
                    # them — because the descriptor object this ABI is
                    # implemented for is the ALLOCATABLE one.
                    _deferred = bool(item.get("length_deferred")
                                     or vi.get("char_len") == -2)
                    _attrs = [str(a).upper()
                              for a in (item.get("attributes") or [])]
                    _allocatable = "ALLOCATABLE" in _attrs
                    if _deferred:
                        char_len = 0
                    # CHARACTER's KIND type parameter rides along: it selects
                    # the character SET, so a function returning an ISO 10646
                    # (UCS-4) string is a different Fortran type from one
                    # returning the default-kind string — which is what lets a
                    # generic interface tell such specifics apart.
                    return CppStringType(
                        length=char_len,
                        deferred=_deferred,
                        allocatable=_allocatable,
                        char_kind=item.get("kind", 0) or 0)
                if var_type in ("INTEGER", "REAL", "COMPLEX", "LOGICAL"):
                    vkind = item.get("kind", 0) or vi.get("kind", 0)
                    return self._scalar_cpp_type(var_type, vkind)
                if var_type in ("DOUBLE PRECISION", "DOUBLE"):
                    return self._scalar_cpp_type(var_type, 0)
        return None

    def _precollect_param_values(self, body_nodes: List[Any]) -> None:
        """Pre-collect PARAMETER values for dimension/DATA resolution."""
        for node in body_nodes:
            if isinstance(node, dict) and node.get("__type__") == "Declaration":
                var_type = node.get("var_type", "").upper()
                attrs = [a.upper() for a in node.get("attributes", [])]
                is_param = var_type == "PARAMETER" or "PARAMETER" in attrs
                if is_param:
                    for vi in node.get("variables", []):
                        if isinstance(vi, dict):
                            vname = vi.get("name", "").lower()
                            raw_init = vi.get("initial_value")
                            if raw_init is not None:
                                if isinstance(raw_init, (int, float)):
                                    self._param_values[vname] = raw_init
                                elif isinstance(raw_init, dict) and raw_init.get("__type__") == "Literal":
                                    vv = raw_init.get("value")
                                    if isinstance(vv, (int, float)):
                                        self._param_values[vname] = vv

    def _precollect_array_decls(self, body_nodes: List[Any]) -> None:
        """Record array declarations (with element counts) from the body."""
        for node in body_nodes:
            if isinstance(node, dict) and node.get("__type__") == "Declaration":
                dimensions = node.get("dimensions", None) or node.get("dim", [])
                # Check if this declaration has DIMENSION attribute
                attrs = node.get("attributes", [])
                has_dim_attr = any(a.upper() in ('DIMENSION', 'DIM') for a in attrs)
                for vi in node.get("variables", []):
                    if isinstance(vi, dict):
                        vname = vi.get("name", "").lower()
                        if has_dim_attr or vi.get("dimension", []) or dimensions:
                            self._known_arrays.add(vname)
                            # Track array rank (dimension count) to
                            # disambiguate ``a(1:)`` (1-D slice) from the
                            # parser's ``a(1,:)`` shorthand (2-D: scalar
                            # first index + ``:`` second) in
                            # ``_convert_array_ref_expr``.
                            dims = vi.get("dimension", []) or dimensions
                            self._array_ranks[vname] = len(dims)
                            elem_count = self._compute_array_size(dims)
                            if elem_count is None:
                                total = 1
                                all_resolved = True
                                for d in dims:
                                    if isinstance(d, list) and len(d) == 1:
                                        val = d[0]
                                        if isinstance(val, str) and val in self._param_values:
                                            total *= int(self._param_values[val])
                                        else:
                                            all_resolved = False
                                            break
                                    elif isinstance(d, (int, float)):
                                        total *= int(d)
                                    else:
                                        all_resolved = False
                                        break
                                if all_resolved:
                                    elem_count = total
                            if elem_count is not None:
                                self._known_array_sizes[vname] = elem_count

    def _precollect_stmt_funcs(self, body_nodes: List[Any]) -> None:
        """Record DIMENSION statements, Cray pointees, and statement functions."""
        for node in body_nodes:
            # Also handle DIMENSION-only statements
            if isinstance(node, dict) and node.get("__type__") == "Dimension":
                for vi in node.get("variables", []):
                    if isinstance(vi, str):
                        self._known_arrays.add(vi.lower())
            # Cray pointer pointees are array-like (POINTER (ptr, arr(*)))
            if isinstance(node, dict) and node.get("__type__") == "PointerStmt":
                for pair in node.get("pairs", []):
                    pname = pair.get("pointee", "").lower()
                    if pname:
                        self._known_arrays.add(pname)
            # Statement function definition: name(args) = expr where name is not a known array
            if isinstance(node, dict) and node.get("__type__") == "Assignment":
                target = node.get("target", {})
                if target.get("__type__") == "ArrayRef":
                    name = target.get("name", "").lower()
                    if not name or name in self._known_arrays:
                        continue
                    indices = target.get("indices", [])
                    if indices and all(
                        isinstance(idx, dict) and idx.get("__type__") == "Identifier"
                        for idx in indices
                    ):
                        self._unit_stmt_funcs.add(name)

    def _scan_entry_points(self, body_nodes: List[Any], optional_names: Set[str],
                           value_names: Set[str],
                           polymorphic_names: Optional[Set[str]] = None
                           ) -> Tuple[List[HirEntry], List[Any]]:
        """Split body into statement list and embedded ENTRY points.

        Returns ``(entry_list, body_stmts)``: ENTRY Subroutine/Function
        nodes embedded in a unit body become HirEntry with the body
        position where the entry starts; the nodes themselves are removed
        from the statement body.
        """
        entry_list = []
        body_stmts: List[Any] = []
        for node in body_nodes:
            if isinstance(node, dict) and node.get("__type__") in ("Subroutine", "Function"):
                # This is an ENTRY point embedded in the function body
                ename = node.get("name", "").lower()
                entry_params = self._convert_params(node.get("params", []),
                                                     optional_names, value_names,
                                                     polymorphic_names)
                body_pos = len(body_stmts)  # position in the body where entry starts
                entry_list.append(HirEntry(name=ename, params=entry_params,
                                          body_index=body_pos))
                # Don't add the Subroutine node itself — _convert_body will filter it out
                # (Subroutine/Function returns None from _convert_stmt).
                # The body after this point belongs to the entry.
            else:
                body_stmts.append(node)
        return entry_list, body_stmts

    def _collect_parser_entries(self, unit: Dict[str, Any], body_stmts: List[Any],
                                entry_list: List[HirEntry], optional_names: Set[str]) -> None:
        """Read ENTRY points from the parser's ``entries`` field when present.

        Adjusts body positions: the parser sets body_pos on the ORIGINAL
        body (before Subroutine/ENTRY nodes are removed), so the number of
        prior entries is subtracted to get the position in the cleaned body.
        """
        valid_body_len = len(body_stmts)
        parser_entries = unit.get("entries", [])
        for ei, entry in enumerate(parser_entries):
            body_pos = entry.get("body_pos", -1)
            if body_pos < 0 or body_pos >= valid_body_len + len(parser_entries):
                continue  # skip entries with invalid body positions
            # Adjust body_pos: parser sets body_pos on the ORIGINAL body
            # (before Subroutine/ENTRY nodes are removed). Subtract the
            # number of prior entries to get the position in the cleaned body.
            corrected_pos = body_pos - ei
            if corrected_pos < 0 or corrected_pos >= valid_body_len:
                continue
            entry_list.append(HirEntry(
                name=entry.get("name", ""),
                params=self._convert_params(entry.get("params", []),
                                            optional_names),
                body_index=corrected_pos,
            ))

    def _build_hir_unit(self, unit: Dict[str, Any], kind: HirUnitKind, source_file: str,
                       file_id: str, body_stmts: List[Any], optional_names: Set[str],
                       value_names: Set[str], entry_list: List[HirEntry],
                       polymorphic_names: Optional[Set[str]] = None,
                       leading: Optional[List[HirStmt]] = None) -> HirUnit:
        """Construct the HirUnit and attach ENTRY points, return type, result_name.

        *leading* is emitted before the unit's own body: it carries the cpp
        directives a dropped sibling unit left behind (``run``), which must
        stay in the file's ``#ifdef``/``#endif`` stream.
        """
        body = list(leading or []) + self._convert_body(body_stmts)
        hir = HirUnit(
            kind=kind,
            name=unit.get("name", ""),
            source_file=source_file,
            file_id=file_id,
            is_elemental=unit.get("is_elemental", False),
            is_pure=unit.get("is_pure", False),
            is_bind_c=unit.get("is_bind_c", False),
            bind_c_name=unit.get("bind_c_name", "") or "",
            private_default=unit.get("private_default", False),
            private_names=[n.lower() for n in unit.get("private_names", [])],
            public_names=[n.lower() for n in unit.get("public_names", [])],
            params=self._convert_params(unit.get("params", []), optional_names,
                                        value_names, polymorphic_names),
            body=body,
        )
        hir.entries = entry_list
        if not entry_list:
            self._collect_parser_entries(unit, body_stmts, entry_list, optional_names)
        self._resolve_function_return_type(unit, hir, kind)

        # Store result_name for RESULT clause handling in lowering
        result_name = unit.get("result_name", "").lower()
        if result_name:
            hir.result_name = result_name
        return hir

    def _convert_contained_units(self, unit: Dict[str, Any], source_file: str,
                                 file_id: str, hir: HirUnit) -> None:
        """Convert CONTAINS children (host association) into ``hir.contains``.

        Children see the host's symbols via host association (arrays, sizes,
        statement functions, PARAMETERs).  The host env is captured once so
        sibling contains units each start from the same baseline;
        inherited_params is copied because _convert_unit clears
        self._param_values in place.
        """
        host_arrays = self._known_arrays
        host_sizes = self._known_array_sizes
        host_ranks = self._array_ranks
        host_stmt_funcs = self._unit_stmt_funcs
        host_params = dict(self._param_values)
        for child in unit.get("contains", []):
            child_hir = self._convert_unit(
                child, source_file, file_id,
                inherited_arrays=host_arrays,
                inherited_sizes=host_sizes,
                inherited_ranks=host_ranks,
                inherited_stmt_funcs=host_stmt_funcs,
                inherited_params=host_params,
            )
            if child_hir:
                hir.contains.append(child_hir)

    def _convert_unit(self, unit: dict, source_file: str, file_id: str = "",
                      inherited_arrays: Optional[Set[str]] = None,
                      inherited_sizes: Optional[Dict[str, int]] = None,
                      inherited_ranks: Optional[Dict[str, int]] = None,
                      inherited_stmt_funcs: Optional[Set[str]] = None,
                      inherited_params: Optional[Dict[str, Any]] = None,
                      leading: Optional[List[HirStmt]] = None) -> Optional[HirUnit]:
        utype = unit.get("__type__", "")
        kind = _UNIT_KIND_MAP.get(utype)
        if kind is None:
            return None

        # A program unit can itself sit inside a conditional-compilation branch
        # (`#ifdef X` … `CONTAINS` … `#endif`).  Then the SAME branch scope that
        # excludes a dead statement (below, the `s.compiled` stamp) excludes
        # the whole unit: its header line is not one this file's build
        # compiles, so the unit declares nothing of the program being built.
        # Converting it anyway is what left a dead branch's procedure with a
        # converted body but no local declarations — every reference to its
        # locals then resolved to no symbol (H007) and its expressions typed
        # `None` (H008), and the HIR gate failed the unit, so the whole FILE
        # produced no `.cpp` (`gap_preproc_inactive_branch_procedure`).  The
        # branch cut belongs to the C++ compiler, but only for code that IS
        # part of the program; a unit the build does not compile has no C++
        # to keep, exactly as a dead COMMON must not lay out the block
        # (`common_in_a_dead_branch_does_not_lay_out_the_block`).  `False`
        # only: a unit with no line (a synthetic implied program) or a file
        # with no branch answer counts as compiled (`branch_scope.is_compiled`).
        _uline = unit.get("line", 0) or 0
        if self._line_compiled(_uline) is False:
            return None

        self._param_values.clear()
        if inherited_params:
            self._param_values.update(inherited_params)

        # Pre-scan body for array declarations to disambiguate ArrayRef vs
        # FunctionCall AND statement function definitions (so FunctionCall to
        # stmt func names is NOT marked as intrinsic — they shadow the
        # intrinsic).  CONTAINS units start from the host's environment
        # (host association: internal procedures inherit the host unit's
        # variables); their own declarations are added on top below.
        self._known_arrays: set = set(inherited_arrays or ())
        self._known_array_sizes: dict = dict(inherited_sizes or {})
        self._array_ranks: dict = dict(inherited_ranks or {})
        self._unit_stmt_funcs: set = set(inherited_stmt_funcs or ())
        body_nodes = unit.get("body", [])

        self._precollect_param_values(body_nodes)
        self._precollect_array_decls(body_nodes)
        self._precollect_stmt_funcs(body_nodes)

        # Scan body for ENTRY points (Subroutine nodes embedded in body)
        optional_names = self._collect_optional_param_names(body_nodes)
        value_names = self._collect_value_param_names(body_nodes)
        polymorphic_names = self._collect_polymorphic_param_names(body_nodes)
        entry_list, body_stmts = self._scan_entry_points(
            body_nodes, optional_names, value_names, polymorphic_names)

        hir = self._build_hir_unit(
            unit, kind, source_file, file_id, body_stmts,
            optional_names, value_names, entry_list,
            polymorphic_names=polymorphic_names, leading=leading)
        self._convert_contained_units(unit, source_file, file_id, hir)
        return hir

    def _convert_params(self, params: List[Any],
                        optional_names: Optional[Set[str]] = None,
                        value_names: Optional[Set[str]] = None,
                        polymorphic_names: Optional[Set[str]] = None) -> List[HirParam]:
        result = []
        if optional_names is None:
            optional_names = set()
        if value_names is None:
            value_names = set()
        if polymorphic_names is None:
            polymorphic_names = set()
        for p in params:
            if isinstance(p, dict):
                pname = p.get("name", "")
                result.append(HirParam(
                    name=pname,
                    is_alternate_return=(p.get("type") == "alt_return"),
                    is_optional=(pname.lower() in optional_names),
                    is_value=(pname.lower() in value_names),
                    is_polymorphic=(pname.lower() in polymorphic_names),
                ))
            elif isinstance(p, str) and p == "*":
                result.append(HirParam(name="", is_alternate_return=True))
        return result

    def _collect_polymorphic_param_names(self, body: list) -> Set[str]:
        """Scan declaration statements for a CLASS(t) (polymorphic) type-spec.

        ``is_polymorphic`` is the declaration's own fact (the parser records
        it before normalizing the type-spec to TYPE(t)); this collects it for
        the params of the unit that owns the body, exactly as
        ``_collect_optional_param_names`` collects OPTIONAL.
        """
        names: Set[str] = set()
        for node in body:
            if not isinstance(node, dict):
                continue
            if node.get("__type__") != "Declaration":
                continue
            if not node.get("is_polymorphic", False):
                continue
            for vi in node.get("variables", []):
                if isinstance(vi, dict):
                    vname = vi.get("name", "").lower()
                    if vname:
                        names.add(vname)
        return names

    def _collect_optional_param_names(self, body: list) -> Set[str]:
        """Scan declaration statements for OPTIONAL attribute."""
        optional_names: Set[str] = set()
        for node in body:
            if not isinstance(node, dict):
                continue
            if node.get("__type__") == "Declaration":
                attrs = [a.upper() for a in node.get("attributes", [])]
                if "OPTIONAL" in attrs:
                    for vi in node.get("variables", []):
                        if isinstance(vi, dict):
                            vname = vi.get("name", "").lower()
                            if vname:
                                optional_names.add(vname)
        return optional_names

    def _collect_value_param_names(self, body: list) -> Set[str]:
        """Scan declaration statements for the VALUE attribute (BIND(C)).

        VALUE parameters are passed by value (C convention) instead of by
        reference, so they must be recorded on the HirParam.
        """
        value_names: Set[str] = set()
        for node in body:
            if not isinstance(node, dict):
                continue
            if node.get("__type__") == "Declaration":
                attrs = [a.upper() for a in node.get("attributes", [])]
                if "VALUE" in attrs:
                    for vi in node.get("variables", []):
                        if isinstance(vi, dict):
                            vname = vi.get("name", "").lower()
                            if vname:
                                value_names.add(vname)
        return value_names

    # ═══════════════════════════════════════════════════════════════
    # Body / statement conversion
    # ═══════════════════════════════════════════════════════════════

    def _convert_body(self, body: Sequence[Any]) -> List[HirStmt]:
        stmts = []
        for node in body:
            if not isinstance(node, dict):
                continue
            if node.get("__type__", "") == "BlockConstruct":
                # BLOCK ... END BLOCK (F2008 8.1.4): ALForce has no block
                # scoping, so the block's inner statements (declarations and
                # executable code) are flattened into the enclosing body.
                # This is the single expansion point — the parser emits one
                # BlockConstruct node per construct, whatever construct body
                # (program, IF/ELSEIF/ELSE, DO, SELECT, WHERE, FORALL) it
                # appears in.
                stmts.extend(self._convert_body(node.get("body", [])))
                continue
            if node.get("__type__", "") == "AssociateConstruct":
                stmts.extend(self._convert_associate(node))
                continue
            s = self._convert_stmt(node)
            if s is not None:
                # Preserve the source position so diagnostics can render a
                # source-line/caret excerpt (audit finding #6).
                s.source_loc = SourceLocation(
                    file=node.get("source_file", "") or "",
                    line=node.get("line", 0) or 0,
                    col=node.get("col", 0) or 0,
                )
                s.compiled = self._line_compiled(node.get("line", 0) or 0)
                stmts.append(s)
        return stmts

    def _branch_scope_of(self, source_path: str,
                         ctx: Any) -> Optional[List[int]]:
        """The build's branch scope for *source_path*, derived from the file.

        The fallback for a caller that lowers HIR without a ``step2_preproc``
        answer (see ``run``).  Same authority (``src/hir/branch_scope.py``)
        and same source text as the pipeline path; what this site does not
        have is the pipeline's include-dir list, so it offers the per-file
        compile flags' own (``compile_commands.json`` records them per file)
        — and ``branch_scope.compiled_lines`` always adds the source's own
        directory, which is where an ``#include "..."`` of a sibling lives.
        A file whose includes genuinely need another directory, or whose text
        the preprocessor refuses, gets ``None``: every branch is then
        analysed, which is the pre-existing behaviour and the only safe
        answer when the question cannot be put.
        """
        from src.hir import branch_scope
        if not source_path or not os.path.isfile(source_path):
            return None
        try:
            with open(source_path, "r", encoding="utf-8",
                      errors="replace") as f:
                text = f.read()
        except OSError:
            return None
        if not branch_scope.has_conditional_directives(text):
            return None
        _flags = flags_for_file(ctx, getattr(self, "_current_file_id", ""))
        lines = branch_scope.compiled_lines(
            text, source_path, defines=list(_flags.defines or ()),
            include_dirs=list(_flags.include_dirs or ()))
        return None if lines is None else sorted(lines)

    def _line_compiled(self, line: int) -> Optional[bool]:
        """Does this file's build compile source *line*?  See ``HirStmt.compiled``.

        The answer is the one ``step2_preproc`` got from the preprocessor over
        this file's own macro state (``compiled_lines`` on the parse result).
        It is a statement-level property, assigned here because this is the
        only layer that still sees a HIR statement next to its source line —
        the statement is the unit every later consumer works with, and a
        per-name fold downstream has no line to ask about.

        ``None`` when the file carries no conditional-compilation answer at
        all (no group in the file, or it could not be decided), and also for a
        statement the parser stamped with no line (a derived-type block is
        one): the statement is then treated as compiled, exactly as it was
        before this existed.  Only a real line the answer NAMES as uncompiled
        is ``False``.
        """
        if self._compiled_lines is None or line <= 0:
            return None
        return line in self._compiled_lines

    def _convert_associate(self, node: dict) -> List[HirStmt]:
        """Expand an ASSOCIATE construct (F2003 8.1.3) into its body.

        Each associate name denotes its selector inside the block; the name
        is NOT a fresh variable, so the body's references to it must resolve
        to the selector.  The alias scope is pushed while the body converts
        (``_convert_expr_inner`` resolves through it), which also gives the
        right nesting for ASSOCIATE inside ASSOCIATE.

        Only a variable selector — a designator — is an alias.  A selector
        that is an expression (a function reference, an arithmetic
        expression, an array section) makes the name a NEW variable whose
        value is the expression, which needs a type-inferred temporary;
        lowering such a name as if it were the expression would be silently
        wrong (e.g. an assignment to the name would target the expression),
        so it is refused loudly instead.
        """
        scope: Dict[str, Any] = {}
        for assoc in node.get("associations", []):
            if not isinstance(assoc, dict):
                continue
            aname = (assoc.get("name", "") or "").lower()
            target = assoc.get("target")
            if not aname or not isinstance(target, dict):
                continue
            if not self._is_alias_designator(target):
                raise PipelineError(
                    f"ASSOCIATE selector for '{aname}' is not a variable "
                    f"designator (expression selectors are not supported)")
            scope[aname] = target
        self._assoc_scopes.append(scope)
        try:
            return self._convert_body(node.get("body", []))
        finally:
            self._assoc_scopes.pop()

    def _is_alias_designator(self, node: Any) -> bool:
        """Whether an ASSOCIATE selector names a variable the name can alias.

        True for a designator: a variable name, a component chain rooted in
        one, an array ELEMENT (scalar subscripts only), or a character
        substring.  False for anything else — a function reference, an array
        section (a range subscript), or an arbitrary expression.

        ``v(2)`` arrives from the expression parser as a ``FunctionCall``
        (call-vs-array is decided later by ``_known_arrays``), so it counts
        as an element designator only when its name is a known array.
        """
        if not isinstance(node, dict):
            return False
        tt = node.get("__type__", "")
        if tt == "Identifier":
            return True
        if tt == "MemberAccess":
            return self._is_alias_designator(node.get("target"))
        if tt == "ArrayRef":
            # An element designator has scalar subscripts; a range (a list
            # entry) is a section, which is not an aliasable variable.
            return all(not isinstance(i, list)
                       for i in node.get("indices", []))
        if tt == "FunctionCall":
            args = node.get("args", [])
            return (node.get("name", "").lower() in self._known_arrays
                    and all(not isinstance(a, list) for a in args))
        if tt == "SubstringRef":
            return self._is_alias_designator(node.get("target"))
        return False

    def _resolve_assoc_name(self, low: str
                            ) -> Optional[Tuple[Dict[str, Any], Any]]:
        """Innermost ASSOCIATE binding for *low*: ``(scope, selector_ast)``.

        Returns None when the name is not an associate name.  The caller
        removes the binding for the duration of converting the selector, so
        a self-alias (``associate (lexer => lexer)``) resolves to the OUTER
        name rather than recursing forever.
        """
        for scope in reversed(self._assoc_scopes):
            if low in scope:
                return scope, scope[low]
        return None

    def _subscript_selector(self, selector: Any, indices: list,
                            node: dict) -> Optional[dict]:
        """``selector(subscripts)`` as an AST node, or None when the selector
        cannot be an array base.

        An associate name used as an array base (``ngs(1)`` with
        ``ngs => wannier_plot%supercell``) is a subscript of the SELECTOR,
        so the base is replaced by the selector's own base — the variable
        name, or a MemberArrayRef for a component chain.

        None means the associate name is not being used as an array of its
        selector (a scalar selector, or one this path cannot express).  The
        caller then keeps its ordinary behaviour, which reports the
        unresolvable associate name (H007) instead of silently reading it as
        a function or array of a variable that does not exist.
        """
        if not isinstance(selector, dict):
            return None
        base = selector.get("__type__", "")
        loc = {k: node.get(k) for k in ("line", "col", "source_file", "label")}
        if base == "Identifier":
            name = selector.get("name", "")
            if name.lower() not in self._known_arrays:
                return None
            return {"__type__": "ArrayRef", "name": name,
                    "indices": indices, **loc}
        if base == "MemberAccess":
            return {
                "__type__": "MemberArrayRef",
                "target": selector.get("target"),
                "member": selector.get("member", ""),
                "indices": indices,
                **loc,
            }
        return None

    def _convert_io_stmt(self, node: dict, label: int) -> Optional[HirIoStmt]:
        # Detect internal file: unit is a CHARACTER variable
        raw_unit = node.get("unit")
        io_list_raw = node.get("io_list", [])
        io_type = node.get("io_type", "")
        if io_type in ("READ", "WRITE"):
            # READ/WRITE carry the full unit expression in the internal_file
            # slot (parser disambiguation for CHARACTER internal files);
            # keep the existing internal-file detection path.
            internal_file = self._resolve_io_internal_file(
                node, raw_unit, node.get("internal_file", None))
        else:
            # OPEN/CLOSE/REWIND/BACKSPACE/ENDFILE/INQUIRE: the unit slot may
            # hold a full expression (array element, function call — parsed
            # by _parse_open_close_stmt / _parse_file_position_stmt).  Convert
            # it to HIR here; it must never be mis-routed through the
            # READ/WRITE internal-file detection.
            internal_file = None
            if isinstance(raw_unit, dict):
                converted = self._convert_expr(raw_unit)
                # Keep the raw dict on conversion failure — never silently
                # fall back to a default unit.
                if converted is not None:
                    raw_unit = converted

        raw_file = node.get("file", "") or ""
        raw_file, file_expr = self._resolve_io_file_expr(raw_file)

        def _split_char_spec(key: str) -> tuple:
            """Split a char-expr I/O specifier into (literal, expression).

            The parser records a bare-identifier specifier value (e.g.
            FORM=FORMAT, ACTION=ACTION — F2018 R1209 scalar-default-char-expr)
            as an Identifier dict; a quoted value stays a plain string.
            """
            raw = node.get(key, "") or ""
            expr = self._convert_expr(raw) if isinstance(raw, dict) else None
            return ("" if expr is not None else raw), expr

        def _as_input_ref(key: str) -> Any:
            """Convert a scalar-int-expr INPUT specifier (POS=/REC=).

            An expression-dict value (array element ``rec(i)`` or derived-type
            component ``r%ipos``) becomes typed HIR so lowering renders the
            full designator; a bare integer/name stays as-is.  This is the same
            one-field-two-shapes contract ``iostat_var`` already uses.
            """
            raw = node.get(key)
            if isinstance(raw, dict):
                converted = self._convert_expr(raw)
                if converted is not None:
                    return converted
            return raw

        status, status_expr = _split_char_spec("status")
        access, access_expr = _split_char_spec("access")
        form, form_expr = _split_char_spec("form")
        action, action_expr = _split_char_spec("action")
        position, position_expr = _split_char_spec("position")
        delim, delim_expr = _split_char_spec("delim")
        pad, pad_expr = _split_char_spec("pad")
        blank, blank_expr = _split_char_spec("blank")

        fmt_expr_raw = node.get("fmt_expr")
        fmt_expr = self._convert_expr(fmt_expr_raw) if isinstance(fmt_expr_raw, dict) else None
        raw_iostat_var = node.get("iostat_var", "")
        iostat_var = self._convert_expr(raw_iostat_var) \
            if isinstance(raw_iostat_var, dict) else raw_iostat_var
        # INQUIRE value specifiers are assigned after construction (not
        # splatted, so the kwargs stay type-checkable): an expression-dict
        # value becomes HIR so lowering renders the full designator
        # (``x%filesize``); a bare name stays a string.
        stmt = HirIoStmt(
            io_type=node.get("io_type", ""),
            unit=raw_unit,
            fmt=str(node.get("fmt", "")),
            fmt_label=node.get("fmt_label", 0),
            fmt_expr=fmt_expr,
            rec=_as_input_ref("rec"),
            internal_file=internal_file,
            io_list=[self._convert_expr(i) for i in io_list_raw
                     if isinstance(i, dict)],
            file=raw_file,
            file_expr=file_expr,
            status=status,
            status_expr=status_expr,
            access=access,
            access_expr=access_expr,
            form=form,
            form_expr=form_expr,
            recl=node.get("recl"),
            action=action,
            action_expr=action_expr,
            position=position,
            position_expr=position_expr,
            delim=delim,
            delim_expr=delim_expr,
            pad=pad,
            pad_expr=pad_expr,
            blank=blank,
            blank_expr=blank_expr,
            pos=_as_input_ref("pos"),
            err_label=node.get("err_label", 0),
            end_label=node.get("end_label", 0),
            iostat_var=iostat_var,
            newunit=node.get("newunit", "") or "",
            advance=node.get("advance", "") or "",
            nml_group=node.get("nml_group", "") or "",
            namelist_vars=node.get("namelist_vars", []) or [],
            label=label,
        )
        for _k, _v in _io_inquire_specs(node).items():
            if isinstance(_v, dict):
                _v = self._convert_expr(_v)
            setattr(stmt, _k, _v)
        return stmt

    def _resolve_io_internal_file(self, node: Dict[str, Any], raw_unit: Any,
                                  internal_file: Any) -> Optional[HirExpr]:
        """Convert an internal-file unit to typed HIR (never raw AST dict)."""
        if not internal_file and isinstance(raw_unit, dict) \
                and raw_unit.get("__type__") in ("Identifier", "FunctionCall"):
            internal_file = raw_unit
        if not isinstance(internal_file, dict):
            return internal_file
        # Every expression shape the parser can produce here converts via
        # _convert_expr; a None result means an unrecognized node (a
        # conversion gap).
        converted = self._convert_expr(internal_file)
        if converted is None:
            self._dc.warning(
                "W004",
                f"Unsupported internal-file expression "
                f"({node.get('__type__', '?')} io unit) — treating as "
                "external unit")
        return converted

    def _resolve_io_file_expr(self, raw_file: Any) -> Tuple[str, Optional[HirExpr]]:
        """Convert a FILE= expression; returns (raw_file, file_expr)."""
        if isinstance(raw_file, dict):
            return "", self._convert_expr(raw_file)
        if not raw_file:
            return raw_file, None
        # Strip Fortran string delimiters ('...' or "...") — the parser keeps
        # them for FILE/name attributes to distinguish strings from variables.
        if (raw_file[0] == "'" and raw_file[-1] == "'") or \
           (raw_file[0] == '"' and raw_file[-1] == '"'):
            return (raw_file[1:-1] if len(raw_file) >= 2 else raw_file), None
        # Bare string without Fortran quotes = variable reference.
        return "", self._convert_expr(
            {"__type__": "Identifier", "name": raw_file})


    def _convert_data_stmt(self, node: dict, label: int) -> Optional[HirDataStmt]:
        from src.hir.nodes import HirDataStmt
        targets = node.get("targets", [])
        values = node.get("values", [])

        pairs: List[HirDataPair] = []
        vi = 0
        # Use target_groups/value_groups from parser to determine grouping
        target_groups = node.get("target_groups", [])
        value_groups = node.get("value_groups", [])

        # Expand DataRepeatCount values using known PARAMETER values
        if any(isinstance(v, dict) and v.get("__type__") == "DataRepeatCount" for v in values):
            new_values = []
            new_value_groups = []
            vi_exp = 0
            for vg in value_groups:
                cnt_in_group = 0
                for _ in range(vg):
                    if vi_exp < len(values):
                        v = values[vi_exp]
                        if isinstance(v, dict) and v.get("__type__") == "DataRepeatCount":
                            cnt_name = v.get("count_name", "")
                            cnt_val = self._param_values.get(cnt_name, 1)
                            if isinstance(cnt_val, str) and cnt_val.strip().lstrip('-').isdigit():
                                cnt_val = int(cnt_val.strip())
                            elif not isinstance(cnt_val, int):
                                cnt_val = 1
                            inner_v = v.get("value")
                            for _ in range(cnt_val):
                                new_values.append(inner_v)
                            cnt_in_group += cnt_val
                        else:
                            new_values.append(v)
                            cnt_in_group += 1
                        vi_exp += 1
                new_value_groups.append(cnt_in_group)
            values = new_values
            value_groups = new_value_groups

        if target_groups and value_groups and len(target_groups) == len(value_groups):
            vi = self._pair_data_grouped(targets, values, target_groups, value_groups, pairs, vi)
        else:
            vi = self._pair_data_sequential(targets, values, pairs, vi)
        if pairs:
            return HirDataStmt(pairs=pairs, label=label)
        return None

    def _pair_data_grouped(self, targets: List[Any], values: List[Any],
                           target_groups: List[int], value_groups: List[int],
                           pairs: List[HirDataPair], vi: int) -> int:
        """Pair DATA targets/values using the parser's target_groups/value_groups."""
        group_target_start = 0
        for gi in range(len(target_groups)):
            nt = target_groups[gi]
            nv = value_groups[gi]
            # Track how many values have been consumed in this group
            group_values_consumed = 0
            for ti_in_group in range(nt):
                target_idx = group_target_start + ti_in_group
                if target_idx >= len(targets) or vi >= len(values):
                    break
                t = targets[target_idx]
                tname = self._data_target_name(t)
                t_lo, t_hi = self._data_get_substring_bounds(t)
                if not tname:
                    r = self._pair_data_nameless_implied(
                        t, ti_in_group, nt, nv, group_values_consumed,
                        values, vi, pairs)
                    if r is not None:
                        vi, group_values_consumed = r
                    else:
                        vi += 1
                        group_values_consumed += 1
                    continue
                # Determine how many values this target needs
                vcount = self._data_target_value_count(t)
                r = self._pair_data_named_implied(
                    t, ti_in_group, nt, nv, vcount, group_values_consumed,
                    values, vi, pairs)
                if r is not None:
                    vi, group_values_consumed = r
                    continue
                # Non-ImpliedDo targets
                n_consume = nv - group_values_consumed \
                    if ti_in_group == nt - 1 \
                    else min(vcount, nv - group_values_consumed)
                if n_consume > 0:
                    consumed = self._convert_data_values(values, vi, n_consume)
                    if len(consumed) > 1:
                        pairs.append(HirDataPair(target=tname, value=consumed[0],
                                                 target_substr_lo=t_lo, target_substr_hi=t_hi,
                                                 array_values=consumed))
                    elif len(consumed) == 1:
                        pairs.append(HirDataPair(target=tname, value=consumed[0],
                                                 target_substr_lo=t_lo, target_substr_hi=t_hi))
                vi += n_consume
                group_values_consumed += n_consume
            group_target_start += nt
        return vi

    def _pair_data_nameless_implied(self, t: Any, ti_in_group: int, nt: int, nv: int,
                                    group_values_consumed: int, values: List[Any],
                                    vi: int, pairs: List[HirDataPair]
                                    ) -> Optional[Tuple[int, int]]:
        """Pair a nameless ImpliedDo DATA target; returns (vi, consumed)."""
        if not (isinstance(t, dict) and t.get("__type__") == "ImpliedDo"
                and (isinstance(t.get("body"), list)
                     or (isinstance(t.get("body"), dict)
                         and t["body"].get("__type__")
                         in ("ImpliedDo", "FunctionCall")))):
            return None
        expanded = self._expand_implied_do_target(t, None, self._param_values)
        n_consume = len(expanded)
        if ti_in_group != nt - 1:
            n_consume = min(n_consume, nv - group_values_consumed)
        if n_consume > 0:
            for j in range(n_consume):
                ve = self._convert_expr(values[vi + j]) \
                    if vi + j < len(values) \
                    and isinstance(values[vi + j], dict) else None
                if ve is not None:
                    pairs.append(HirDataPair(target=expanded[j], value=ve))
        return vi + n_consume, group_values_consumed + n_consume

    def _pair_data_named_implied(self, t: Any, ti_in_group: int, nt: int, nv: int,
                                 vcount: int, group_values_consumed: int,
                                 values: List[Any], vi: int,
                                 pairs: List[HirDataPair]) -> Optional[Tuple[int, int]]:
        """Pair a named ImpliedDo DATA target; returns (vi, consumed).

        Same expansion as ``_pair_implied_do_array`` — the targets come from
        ``_expand_implied_do_target`` so the DO variable lands in the body's
        own subscripts.  This was a second copy of the counter-as-only-
        subscript logic; two copies of a wrong rule is one too many (R61).
        """
        if not (isinstance(t, dict) and t.get("__type__") == "ImpliedDo"):
            return None
        n_consume = nv - group_values_consumed \
            if ti_in_group == nt - 1 \
            else min(vcount, nv - group_values_consumed)
        if n_consume > 0:
            expanded = self._expand_implied_do_target(t, None, self._param_values)
            for j in range(n_consume):
                ve = self._convert_expr(values[vi + j]) \
                    if vi + j < len(values) \
                    and isinstance(values[vi + j], dict) else None
                if ve is not None and j < len(expanded):
                    pairs.append(HirDataPair(target=expanded[j], value=ve))
        return vi + n_consume, group_values_consumed + n_consume

    def _convert_data_values(self, values: List[Any], vi: int,
                             n_consume: int) -> List[HirExpr]:
        """Convert *n_consume* values starting at *vi*; drops None results."""
        converted = []
        for j in range(n_consume):
            if vi + j >= len(values) or not isinstance(values[vi + j], dict):
                continue
            ve = self._convert_expr(values[vi + j])
            if ve is not None:
                converted.append(ve)
        return converted

    def _pair_data_sequential(self, targets: List[Any], values: List[Any],
                              pairs: List[HirDataPair], vi: int) -> int:
        """Pair DATA targets/values sequentially (no group info)."""
        for ti, t in enumerate(targets):
            tname = self._data_target_name(t)
            t_lo, t_hi = self._data_get_substring_bounds(t)
            vcount = self._data_target_value_count(t)
            if not tname:
                new_vi = self._pair_implied_do_no_name(t, values, pairs, vi)
                if new_vi is not None:
                    vi = new_vi
                    continue
                vi += vcount
                continue
            if isinstance(t, dict) and t.get("__type__") == "ImpliedDo":
                new_vi = self._pair_implied_do_array(t, values, pairs, vi, vcount)
                if new_vi is not None:
                    vi = new_vi
                    continue
            # Single target — consume 1 value, or all remaining for last bare identifier
            if ti == len(targets) - 1 and vi < len(values):
                remaining = []
                for v in values[vi:]:
                    if not isinstance(v, dict):
                        continue
                    conv = self._convert_expr(v)
                    if conv is not None:
                        remaining.append(conv)
                is_bare_ident = not (isinstance(t, dict) and t.get("__type__") in ("ArrayRef",))
                if len(remaining) > 1 and is_bare_ident:
                    ve: Optional[HirExpr] = remaining[0]
                    pairs.append(HirDataPair(target=tname, value=ve,
                                             target_substr_lo=t_lo, target_substr_hi=t_hi,
                                             array_values=remaining))
                else:
                    ve = self._convert_expr(values[vi]) if isinstance(values[vi], dict) else None
                    if ve is not None:
                        pairs.append(HirDataPair(target=tname, value=ve,
                                                 target_substr_lo=t_lo, target_substr_hi=t_hi))
            elif vi < len(values):
                ve = self._convert_expr(values[vi]) if isinstance(values[vi], dict) else None
                if ve is not None:
                    pairs.append(HirDataPair(target=tname, value=ve,
                                             target_substr_lo=t_lo, target_substr_hi=t_hi))
            vi += 1
        return vi

    def _pair_implied_do_no_name(self, t: Any, values: List[Any],
                                 pairs: List[HirDataPair], vi: int) -> Optional[int]:
        """Expand a nameless ImpliedDo DATA target; returns new ``vi`` or None."""
        if not isinstance(t, dict) or t.get("__type__") != "ImpliedDo":
            return None
        body = t.get("body")
        if not (isinstance(body, list)
                or (isinstance(body, dict)
                    and body.get("__type__") in ("ImpliedDo", "FunctionCall"))):
            return None
        expanded = self._expand_implied_do_target(t)
        n_consume = len(expanded)
        if n_consume > 0 and vi + n_consume <= len(values):
            for j in range(n_consume):
                ve = self._convert_expr(values[vi + j]) \
                    if isinstance(values[vi + j], dict) else None
                if ve is not None:
                    pairs.append(HirDataPair(target=expanded[j], value=ve))
        return vi + n_consume

    def _pair_implied_do_array(self, t: Any, values: List[Any],
                               pairs: List[HirDataPair], vi: int,
                               vcount: int) -> Optional[int]:
        """Expand a named ImpliedDo DATA target; returns new ``vi`` or None.

        The expansion comes from ``_expand_implied_do_target``, which
        substitutes the DO variable into the body's own subscript list.  This
        method used to build ``f"{arr_name}({counter})"`` instead — dropping
        the body's subscripts entirely and renumbering from 1 on every DATA
        statement (see the ArrayRef note in ``_expand_implied_do_target``).
        """
        if not isinstance(t, dict) or t.get("__type__") != "ImpliedDo":
            return None
        expanded = self._expand_implied_do_target(t)
        if not (expanded and vcount > 1 and vi + vcount <= len(values)):
            return None
        for j in range(vcount):
            ve = self._convert_expr(values[vi + j]) \
                if isinstance(values[vi + j], dict) else None
            if ve is not None and j < len(expanded):
                pairs.append(HirDataPair(target=expanded[j], value=ve))
        return vi + vcount

    def _data_target_name(self, t: dict) -> str:
        tname = t.get("name", "").lower() if isinstance(t, dict) else str(t).lower()
        if isinstance(t, dict) and t.get("__type__") == "ArrayRef":
            idx_strs = []
            for idx in t.get("indices", []):
                if isinstance(idx, list):
                    # Range index (substring lo:hi) — skip, handled separately
                    continue
                if isinstance(idx, dict) and idx.get("__type__") == "Literal":
                    idx_strs.append(str(idx.get("value", 1)))
                elif isinstance(idx, dict):
                    e = self._convert_expr(idx)
                    if e and hasattr(e, 'value'):
                        idx_strs.append(str(e.value))
                    else:
                        idx_strs.append("?")
                else:
                    idx_strs.append(str(idx))
            if idx_strs:
                tname = f"{tname}({', '.join(idx_strs)})"
        elif isinstance(t, dict) and t.get("__type__") == "ImpliedDo":
            body = t.get("body", {})
            tname = body.get("name", "").lower() if isinstance(body, dict) else ""
        elif isinstance(t, dict) and t.get("__type__") == "SubstringRef":
            # s(lo:hi) or arr(i)(lo:hi) — extract base name from inner target
            inner = t.get("target", {})
            if isinstance(inner, dict) and inner.get("__type__") == "ArrayRef":
                tname = self._data_target_name(inner)
            elif isinstance(inner, dict):
                tname = inner.get("name", "").lower()
        return tname

    def _data_get_substring_bounds(self, t: dict) -> tuple:
        """Extract (lo, hi) HirExpr from substring range, or (None, None)."""
        if not isinstance(t, dict):
            return None, None
        if t.get("__type__") == "ArrayRef":
            for idx in t.get("indices", []):
                if isinstance(idx, list) and len(idx) == 2:
                    lo = self._convert_expr(idx[0]) if isinstance(idx[0], dict) else None
                    hi = self._convert_expr(idx[1]) if isinstance(idx[1], dict) else None
                    return lo, hi
        elif t.get("__type__") == "SubstringRef":
            lo = self._convert_expr(t.get("start")) if isinstance(t.get("start"), dict) else None
            hi = self._convert_expr(t.get("end")) if isinstance(t.get("end"), dict) else None
            return lo, hi
        return None, None

    def _data_target_value_count(self, t: dict) -> int:
        """Number of values this target consumes."""
        if isinstance(t, dict) and t.get("__type__") == "ImpliedDo":
            start_n = t.get("start", {})
            end_n = t.get("end", {})
            if isinstance(start_n, dict) and isinstance(end_n, dict):
                sv = start_n.get("value", 1) if start_n.get("__type__") == "Literal" else 1
                ev = end_n.get("value", 1) if end_n.get("__type__") == "Literal" else 1
                if isinstance(sv, (int, float)) and isinstance(ev, (int, float)):
                    step_n = t.get("step", {})
                    step_v = step_n.get("value", 1) if isinstance(step_n, dict) else 1
                    return (int(ev) - int(sv)) // int(step_v) + 1
            return 1
        # Bare array identifier (e.g. DATA a /1,2,3/ where a is dimension(3))
        if isinstance(t, dict) and t.get("__type__") == "Identifier":
            name = t.get("name", "").lower()
            if name in self._known_array_sizes:
                return self._known_array_sizes[name]
        return 1

    def _convert_select_case(self, node: dict, label: int) -> HirSelectCase:
        sc = HirSelectCase(
            expression=self._convert_expr(node.get("expression")),
            label=label,
        )
        for case_pair in node.get("cases", []):
            if isinstance(case_pair, (list, tuple)) and len(case_pair) == 2:
                selectors, body = case_pair
                sc.cases.append(HirCase(
                    selectors=self._convert_selectors(selectors),
                    body=self._convert_body(body),
                ))
        sc.default_body = self._convert_body(node.get("default_body", []))
        return sc

    def _convert_allocate(self, node: dict, label: int) -> HirAllocate:
        allocs = []
        for a in node.get("allocations", []):
            allocs.append(HirAllocation(
                name=a.get("name", ""),
                # The shape is a subscript-triplet list ([[lo, hi(, step)], ...]),
                # so it goes through the same converter array subscripts use.
                # A bare _convert_expr per element returns None for the list
                # form — the "already a literal value" branch has no case for
                # it — which lowered ALLOCATE(v(lo:hi)) to a ZERO-size resize
                # (round-20 audit E1).
                shape=self._convert_mixed_indices(a.get("shape", [])),
                target=self._convert_expr(a.get("target"))
                if a.get("target") else None,
                char_len=self._convert_expr(a.get("char_len"))
                if a.get("char_len") else None,
            ))
        return HirAllocate(
            allocations=allocs,
            stat_var=node.get("stat_var", ""),
            # R928 SOURCE=/MOLD=: statement-level like stat_var (the
            # alloc-opt-list is a sibling of the allocation list).  Each is an
            # expression, so it goes through the ordinary expression converter
            # — that is what puts its names in front of every HIR walker.
            source=self._convert_expr(node.get("source"))
            if node.get("source") else None,
            mold=self._convert_expr(node.get("mold"))
            if node.get("mold") else None,
            label=label)

    def _convert_deallocate(self, node: dict, label: int) -> HirDeallocate:
        names, targets = [], []
        for a in node.get("allocations", []):
            if isinstance(a, dict):
                names.append(str(a.get("name", "")))
                tgt = a.get("target")
                targets.append(self._convert_expr(tgt) if tgt is not None else None)
            else:
                names.append(str(a))
                targets.append(None)
        return HirDeallocate(
            names=names, targets=targets,
            stat_var=str(node.get("stat_var", "")), label=label)

    def _convert_where(self, node: dict, label: int) -> HirWhere:
        elsewhere_list = []
        for eb in node.get("elsewhere_body", []):
            if isinstance(eb, dict):
                else_mask = self._convert_expr(eb.get("mask_expr"))
                else_body = self._convert_body(eb.get("body", []))
            elif isinstance(eb, (list, tuple)) and len(eb) == 2:
                # Parser produces [mask_expr_or_null, [stmts]] tuples
                else_mask = self._convert_expr(eb[0]) if eb[0] is not None else None
                if isinstance(eb[1], (list, tuple)):
                    # ``_convert_body`` declares ``list`` but only iterates,
                    # so the parser's tuple form is equally valid at runtime.
                    # Widen the parameter below rather than copying here.
                    else_body = self._convert_body(eb[1])
                else:
                    else_body = []
            else:
                else_mask = None
                else_body = []
            elsewhere_list.append(HirElsewhere(mask=else_mask, body=else_body))
        return HirWhere(
            mask=self._convert_expr(node.get("mask_expr")),
            body=self._convert_body(node.get("body", [])),
            elsewhere=elsewhere_list,
            label=label,
        )

    def _convert_forall(self, node: dict, label: int) -> HirForall:
        indices = []
        for idx_spec in node.get("indices", []):
            if isinstance(idx_spec, (list, tuple)) and len(idx_spec) >= 3:
                indices.append(HirForallIndex(
                    var=idx_spec[0].lower() if isinstance(idx_spec[0], str) else str(idx_spec[0]),
                    start=self._convert_expr(idx_spec[1]),
                    end=self._convert_expr(idx_spec[2]),
                    step=self._convert_expr(idx_spec[3]) if len(idx_spec) > 3 and idx_spec[3] is not None else None,
                ))
        return HirForall(
            indices=indices,
            mask=self._convert_expr(node.get("mask")),
            body=self._convert_body(node.get("body", [])),
            label=label,
        )

    def _convert_pointer_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        from src.hir.nodes import HirCrayPointerStmt, HirCrayPointerPair
        pairs = []
        for pair in node.get("pairs", []):
            if isinstance(pair, dict):
                pairs.append(HirCrayPointerPair(
                    pointer_name=pair.get("pointer", "").lower(),
                    pointee_name=pair.get("pointee", "").lower(),
                    pointee_dims=pair.get("dims", []),
                ))
        if pairs:
            return HirCrayPointerStmt(pairs=pairs, label=label)
        return None

    def _convert_assign_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert an Assignment or CALL statement node into HIR."""
        tt = node.get("__type__", "")
        if tt == "Assignment":
            return HirAssignment(
                target=self._convert_expr(node.get("target")),
                value=self._convert_expr(node.get("value")),
                label=label,
                is_assign_stmt=node.get("is_assign_stmt", False),
            )

        if tt == "Call":
            # The keyword->argument binding is resolved by NAME, not carried
            # as an index: the comprehension below drops non-dict entries, so a
            # positional index into the AST list would drift from the HIR list
            # (round-25 audit, F5).
            _ast_args = node.get("args", [])
            _kw_names = {i: n for n, i in (node.get("keyword_args") or [])}
            _hir_args: List[HirCallArg] = []
            _reorder: List[Any] = []
            for _i, _a in enumerate(_ast_args):
                if not isinstance(_a, dict):
                    continue
                _name = _kw_names.get(_i)
                if _name is not None:
                    _reorder.append((_name.lower(), len(_hir_args)))
                _hir_args.append(HirCallArg(expr=self._convert_expr(_a)))
            return HirCall(
                name=node.get("name", "").lower(),
                args=_hir_args,
                alt_return_labels=node.get("alternate_return_labels", []),
                keyword_args=_reorder,
                called_via=self._convert_expr(node.get("called_via")),
                label=label,
            )
        return None

    def _convert_if_block(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert a structured IF-block node into HIR."""
        tt = node.get("__type__", "")
        if tt == "IfBlock":
            hir_if = HirIf(
                condition=self._convert_expr(node.get("condition")),
                label=label,
            )
            hir_if.then_body = self._convert_body(node.get("then_body", []))
            for eb in node.get("else_if_blocks", []):
                hir_if.else_if_blocks.append(HirElseIf(
                    condition=self._convert_expr(eb.get("condition")),
                    body=self._convert_body(eb.get("then_body", [])),
                ))
            hir_if.else_body = self._convert_body(node.get("else_body", []))
            hir_if.endif_label = node.get("endif_label", 0)
            return hir_if
        return None

    def _convert_arithmetic_if(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert an arithmetic IF node into HIR."""
        tt = node.get("__type__", "")
        if tt == "ArithmeticIf":
            return HirArithmeticIf(
                condition=self._convert_expr(node.get("expression")),
                neg_label=node.get("neg_label", 0),
                zero_label=node.get("zero_label", 0),
                pos_label=node.get("pos_label", 0),
                label=label,
            )
        return None

    def _convert_do_loop(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert a DO-loop node into HIR."""
        tt = node.get("__type__", "")
        if tt == "DoLoop":
            return HirDoLoop(
                var_name=node.get("var_name", ""),
                start=self._convert_expr(node.get("start")),
                end=self._convert_expr(node.get("end")),
                step=self._convert_expr(node.get("step")),
                body=self._convert_body(node.get("body", [])),
                is_do_while=node.get("is_do_while", False),
                while_condition=self._convert_expr(node.get("while_condition")),
                terminal_label=label,
                label=node.get("stmt_label", 0),   # statement label (restart target)
                construct_name=node.get("construct_name", ""),
            )
        return None

    def _convert_goto_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert a GOTO / computed-GOTO node into HIR."""
        tt = node.get("__type__", "")
        if tt in ("Goto", "ComputedGoto"):
            # Goto stores label list in "allowed_labels" (parser field);
            # ComputedGoto stores them in "labels".  Unify into computed_labels.
            labels = node.get("labels", []) or node.get("allowed_labels", [])
            return HirGoto(
                target_label=node.get("target_label", 0),
                is_computed=(tt == "ComputedGoto"),
                computed_labels=labels,
                computed_expr=self._convert_expr(node.get("expression")),
                is_assigned=node.get("is_assigned", False),
                label_variable=node.get("label_variable", ""),
                label=label,
            )
        return None

    def _convert_return_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert a RETURN statement node into HIR."""
        tt = node.get("__type__", "")
        if tt == "Return":
            return HirReturn(
                alternate_index=node.get("alternate_index", 0),
                alternate_var=node.get("alternate_var", ""),
                label=label,
            )
        return None

    def _convert_stop_continue(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert STOP / CONTINUE / CYCLE / EXIT / ASTNode nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "Stop":
            return HirStop(message=str(node.get("message", "")), label=label)

        if tt in ("Continue", "CONTINUE"):
            return HirContinue(label=label)

        if tt == "Cycle":
            return HirCycle(
                construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)

        if tt == "Exit":
            return HirExit(
                construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)

        if tt == "ASTNode":
            nt = node.get("node_type", 0)
            # Node type 19 = CONTINUE, 20 = CYCLE, 21 = EXIT
            if nt == 19:
                return HirContinue(label=label)
            if nt == 20:
                return HirCycle(
                    construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)
            if nt == 21:
                return HirExit(
                    construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)
        return None

    def _convert_io_format_data(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert I/O, FORMAT, DATA, and EQUIVALENCE statement nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "IoStatement":
            return self._convert_io_stmt(node, label)

        if tt == "Format":
            return HirFormat(
                format_string=node.get("format_string", ""),
                label=label,
                string_lits=node.get("_string_lits"),
            )

        if tt == "DataStmt":
            return self._convert_data_stmt(node, label)

        if tt == "Equivalence":
            from src.hir.nodes import HirEquivStmt, HirEquivMember
            groups = []
            for raw_group in node.get("groups", []):
                members = []
                for m in raw_group:
                    if isinstance(m, dict):
                        members.append(HirEquivMember(
                            name=m.get("name", "").lower(),
                            indices=m.get("indices", []),
                            offset=m.get("offset", 0),
                            substr_start=m.get("substr_start"),
                            substr_end=m.get("substr_end"),
                        ))
                if len(members) >= 2:
                    groups.append(members)
            if groups:
                return HirEquivStmt(groups=groups, label=label)
            return None
        return None

    def _convert_alloc_dealloc(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert ALLOCATE / DEALLOCATE / pointer-assignment / NULLIFY / Cray-pointer nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "Allocate":
            return self._convert_allocate(node, label)

        if tt == "Deallocate":
            return self._convert_deallocate(node, label)

        if tt == "PointerAssignment":
            raw_target = node.get("target", {})
            pointer_name = raw_target.get("name", "").lower()
            # ``obj%comp => ...``: the target is a data-ref, not a bare name,
            # so the member chain is carried as an expression (a
            # MemberAccess has no ``name`` and the statement used to be
            # dropped whole).
            pointer_target = None
            if isinstance(raw_target, dict) \
                    and raw_target.get("__type__") in ("MemberAccess",
                                                       "MemberArrayRef"):
                pointer_target = self._convert_expr(raw_target)
            value = node.get("value", {})
            # Detect array section target: p => a(lo:hi)
            if isinstance(value, dict) and value.get("__type__", "") == "ArrayRef":
                raw_indices = value.get("indices", [])
                if raw_indices and isinstance(raw_indices[0], list) and len(raw_indices) == 1:
                    range_pair = raw_indices[0]
                    tgt_name = value.get("name", "").lower()
                    lo_expr = self._convert_expr(range_pair[0]) if len(range_pair) > 0 and isinstance(range_pair[0], dict) else None
                    hi_expr = self._convert_expr(range_pair[1]) if len(range_pair) > 1 and isinstance(range_pair[1], dict) else None
                    return HirPointerAssignment(
                        pointer_name=pointer_name,
                        target=HirVariable(name=tgt_name),
                        is_array=True,
                        array_bounds=[lo_expr, hi_expr],
                        pointer_target=pointer_target,
                        label=label,
                    )
            return HirPointerAssignment(
                pointer_name=pointer_name,
                target=self._convert_expr(value),
                is_array=False,
                pointer_target=pointer_target,
                label=label,
            )

        if tt == "NullifyStmt":
            targets = [self._convert_expr(t)
                       for t in node.get("targets", [])]
            return HirNullify(targets=[t for t in targets if t is not None],
                              label=label)

        if tt == "PointerStmt":
            return self._convert_pointer_stmt(node, label)
        return None

    def _convert_where_forall(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert WHERE / FORALL construct nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "WhereConstruct":
            return self._convert_where(node, label)

        if tt == "ForallConstruct":
            return self._convert_forall(node, label)
        return None

    def _convert_decl_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert USE / declaration / structure / interface-block nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "UseStmt":
            from src.hir.nodes import HirUseStmt
            module_name = node.get("module_name", "").lower()
            only_flag = node.get("only_flag", False)
            raw_pairs = node.get("rename_pairs", [])
            pairs = []
            for p in raw_pairs:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    pairs.append((p[0].lower(), p[1].lower()))
                elif isinstance(p, str):
                    pairs.append((p.lower(), p.lower()))
            return HirUseStmt(module_name=module_name, only_flag=only_flag,
                              rename_pairs=pairs, label=label)

        if tt == "Declaration":
            return self._convert_declaration(node, label)

        if tt in ("TypeDeclaration", "StructureDeclaration"):
            from src.hir.nodes import (HirStructureDef, HirStructureMember,
                                       HirStructureBinding)
            from src.abi.mangle import derived_type_name
            # The C++ name this type is emitted under, resolved through the
            # ABI authority so the definition and every TYPE(x) reference
            # escape identically (a libc struct tag like ``file_handle`` must
            # not be redefined — see AbiTarget.derived_type_name).
            name = derived_type_name(node.get("name", "").lower())
            members = []
            for m in node.get("members", []):
                if isinstance(m, dict):
                    raw_len_expr = m.get("length_expr")
                    members.append(HirStructureMember(
                        name=m.get("name", "").lower(),
                        var_type=m.get("var_type", "INTEGER"),
                        kind=m.get("kind", 0),
                        kind_name=(m.get("kind_name", "") or "").lower(),
                        char_len=m.get("char_len", 0),
                        length_name=(m.get("length_name", "") or "").lower(),
                        length_inquiry=bool(m.get("length_inquiry", False)),
                        length_expr=self._convert_expr(raw_len_expr)
                        if raw_len_expr else None,
                        dimension=m.get("dimension", []),
                        # The component's default initializer (F2018 R742
                        # ``component-init``) is an EXPRESSION, so it is
                        # converted like every other expression position —
                        # exactly as ``length_expr`` two lines above is.
                        # Carrying the raw parse dict here left the HIR
                        # holding a serialized AST fragment, so the one
                        # constant-expression authority (``src/param_expr``,
                        # which reads HIR nodes) could not be asked about it
                        # and the member mapping had to re-derive a
                        # literal-only rule of its own — which silently
                        # dropped every initializer that was not a bare
                        # literal (``integer :: f = -1``, ``= 2*3``, ``= n``).
                        initial_value=self._convert_expr(
                            m.get("initial_value")),
                        is_pointer=m.get("is_pointer", False),
                        is_allocatable=m.get("is_allocatable", False),
                        nopass=bool(m.get("nopass", False)),
                    ))
            bindings = [
                HirStructureBinding(
                    name=(b.get("name", "") or "").lower(),
                    target=(b.get("target", "") or "").lower(),
                    nopass=bool(b.get("nopass", False)),
                    pass_arg=(b.get("pass_arg", "") or "").lower(),
                    generics=[str(g).lower()
                              for g in (b.get("generics", []) or [])],
                )
                for b in node.get("bindings", []) if isinstance(b, dict)
            ]
            return HirStructureDef(name=name, members=members,
                                   bindings=bindings, label=label)

        if tt == "InterfaceBlock":
            from src.hir.nodes import HirInterfaceBlock
            name = node.get("name", "").lower()
            procs = [p.lower() for p in node.get("procedures", [])]
            bind_c = {k.lower(): v
                      for k, v in (node.get("bind_c_names", {}) or {}).items()}
            bind_c_params = {
                k.lower(): v
                for k, v in (node.get("bind_c_params", {}) or {}).items()}
            proc_ret = {
                k.lower(): v
                for k, v in (node.get("proc_return_types", {}) or {}).items()}
            bind_c_result = {
                k.lower(): v
                for k, v in (node.get("bind_c_result", {}) or {}).items()}
            # The interface procedure's dummy list, in dummy-argument order:
            # each entry is ``[name, [attrs...]]`` (the AST serializes the
            # parser's tuples as lists), kept as ``(name, tuple(attrs))``.
            proc_params = {
                k.lower(): [(str(e[0]).lower(), tuple(str(a).upper()
                                                      for a in (e[1] or ())))
                            for e in (v or [])]
                for k, v in (node.get("proc_params", {}) or {}).items()}
            return HirInterfaceBlock(name=name, procedures=procs,
                                     bind_c_names=bind_c,
                                     bind_c_params=bind_c_params,
                                     bind_c_result=bind_c_result,
                                     proc_return_types=proc_ret,
                                     proc_params=proc_params, label=label)
        return None

    def _convert_stmt(self, node: dict) -> Optional[HirStmt]:
        tt = node.get("__type__", "")
        label = node.get("label", 0)

        if tt in ("Assignment", "Call"):
            return self._convert_assign_stmt(node, label)
        if tt == "IfBlock":
            return self._convert_if_block(node, label)
        if tt == "ArithmeticIf":
            return self._convert_arithmetic_if(node, label)
        if tt == "DoLoop":
            return self._convert_do_loop(node, label)
        if tt in ("Goto", "ComputedGoto"):
            return self._convert_goto_stmt(node, label)
        if tt == "Return":
            return self._convert_return_stmt(node, label)
        if tt in ("Stop", "Continue", "CONTINUE", "Cycle", "Exit", "ASTNode"):
            return self._convert_stop_continue(node, label)
        if tt in ("IoStatement", "Format", "DataStmt", "Equivalence"):
            return self._convert_io_format_data(node, label)
        if tt == "SelectCase":
            return self._convert_select_case(node, label)
        if tt in ("Allocate", "Deallocate", "PointerAssignment",
                  "NullifyStmt", "PointerStmt"):
            return self._convert_alloc_dealloc(node, label)
        if tt in ("WhereConstruct", "ForallConstruct"):
            return self._convert_where_forall(node, label)
        if tt == "CppDirective":
            from src.hir.nodes import HirCppDirective
            return HirCppDirective(text=node.get("text", ""))
        if tt == "OmpDirective":
            from src.hir.nodes import HirOmpDirective
            return HirOmpDirective(payload=node.get("payload", ""))
        if tt in ("Declaration", "TypeDeclaration", "StructureDeclaration",
                  "UseStmt", "InterfaceBlock"):
            return self._convert_decl_stmt(node, label)

        # ── Unsupported / pass-through ──
        return None

    def _convert_declaration(self, node: dict, label: int) -> Optional[HirDeclaration]:
        """Convert a Declaration dict node to HirDeclaration."""
        from src.hir.nodes import HirDeclaration
        var_type, raw_length = self._normalize_decl_header(node)
        if var_type is None:
            return None

        # Meta statements (PARAMETER / COMMON / DIMENSION / SAVE / EXTERNAL /
        # NAMELIST / IMPLICIT) carry a keyword, not a Fortran type — classify
        # ONCE here; both the HirDeclaration and its HirSymbols read it
        # (flang R802: these are attr-spec statements).
        vt_upper = var_type.upper()
        is_meta = vt_upper in (
            "DIMENSION", "SAVE", "EXTERNAL", "NAMELIST", "PARAMETER",
            "COMMON", "IMPLICIT", "PROCEDURE", "",
        )

        raw_len_expr = node.get("length_expr")
        length_expr = self._convert_expr(raw_len_expr) if raw_len_expr else None

        decl = HirDeclaration(
            var_type=var_type,
            kind=node.get("kind", 0),
            kind_name=node.get("kind_name", ""),
            length=raw_length,
            length_name=node.get("length_name", ""),
            length_inquiry=bool(node.get("length_inquiry", False)),
            length_expr=length_expr,
            length_deferred=bool(node.get("length_deferred", False)),
            common_name=node.get("common_name", ""),
            implicit_rules=dict(node.get("implicit_rules", {})),
            attributes=list(node.get("attributes", [])),
            label=label,
            is_meta=is_meta,
        )

        # Convert variables to HirSymbol
        for vi in node.get("variables", []):
            if not isinstance(vi, dict):
                continue
            vname = vi.get("name", "").lower()
            if not vname:
                continue
            dims = self._convert_decl_dimensions(vi)
            raw_init = vi.get("initial_value")
            init_val = self._convert_expr(raw_init) if raw_init is not None else None
            cpp_type = self._convert_decl_cpp_type(
                var_type, is_meta, node, vi, dims)
            decl.variables.append(self._make_decl_symbol(
                vname, vi, dims, init_val, cpp_type, is_meta, var_type))

        return decl

    def _make_decl_symbol(self, vname: str, vi: Dict[str, Any], dims: List[HirDim],
                          init_val: Optional[HirExpr], cpp_type: Optional[CppType],
                          is_meta: bool, var_type: str) -> HirSymbol:
        """Build one HirSymbol from a declaration variable."""
        return HirSymbol(
            name=vname,
            cpp_name=vname,
            cpp_type=cpp_type,
            fortran_type="" if is_meta else vi.get("type", var_type),
            is_array=len(dims) > 0,
            dimensions=dims,
            init_value=init_val,
            is_common=var_type.upper() == "COMMON",
        )

    def _normalize_decl_header(self, node: dict) -> tuple:
        """Normalize declaration var_type and CHARACTER length.

        Skips standalone empty-type/DIMENSION declarations that carry no
        dimensions (handled by SymbolCollectorPass) unless the variables have
        dimensions, so downstream passes see array declarations like
        SUBR(2), AIJ(4).  Normalizes ``CHARACTER*(*)`` length ``*`` → -1.
        """
        var_type = node.get("var_type", "")
        if not var_type:
            has_dims = any(
                vi.get("dimension", []) if isinstance(vi, dict) else False
                for vi in node.get("variables", []))
            if not has_dims:
                return None, None
            var_type = "DIMENSION"
        raw_length = node.get("length", 0)
        if var_type.upper() == "CHARACTER" and raw_length == "*":
            raw_length = -1
        # Variable-level char_len: CHARACTER s*(*) sets char_len=-1 on each
        # variable while the declaration length may stay 0.
        if raw_length != -1 and var_type.upper() == "CHARACTER":
            for vi in node.get("variables", []):
                if isinstance(vi, dict) and vi.get("char_len", 0) == -1:
                    raw_length = -1
                    break
        return var_type, raw_length

    def _convert_decl_dimensions(self, vi: dict) -> list:
        """Convert a variable's raw dimension list to a HirDim list."""
        dims = []
        for d in vi.get("dimension", []):
            if isinstance(d, list):
                dims.append(self._convert_dim_pair(d))
            elif isinstance(d, int):
                dims.append(HirDim(lower=None, upper=d))
            else:
                raw_dim = str(d).lower() if isinstance(d, str) else ""
                if raw_dim and raw_dim in self._param_values:
                    dims.append(HirDim(
                        lower=None, upper=int(self._param_values[raw_dim])))
                else:
                    dims.append(HirDim(dim_expr=raw_dim))
        return dims

    def _convert_dim_pair(self, d: list) -> HirDim:
        """Convert one raw dimension pair to HirDim (resolving PARAMETERs)."""
        lo = None
        hi = None
        raw = ""
        lo_expr = None
        hi_expr = None
        if len(d) == 1:
            # A(N) or A(*) — single extent or assumed-size.
            hi = d[0] if isinstance(d[0], int) else None
            if isinstance(d[0], dict):
                # Expression extent (e.g. A(MAX(2*2+6,25))): keep the parsed
                # expression — it is not a symbolic string.
                hi_expr = self._convert_expr(d[0])
            raw = str(d[0]).lower() if isinstance(d[0], str) and hi is None else ""
            if hi is None and raw and raw in self._param_values:
                hi = int(self._param_values[raw])
                raw = ""
        else:
            # A(lo:hi) — explicit bounds.
            lo = d[0] if isinstance(d[0], int) else None
            hi = d[-1] if isinstance(d[-1], int) else None
            if isinstance(d[0], dict):
                lo_expr = self._convert_expr(d[0])
            if isinstance(d[-1], dict):
                hi_expr = self._convert_expr(d[-1])
            raw = d[-1] if isinstance(d[-1], str) and hi is None else ""
            if lo is None and isinstance(d[0], str) \
                    and d[0].lower() in self._param_values:
                lo = int(self._param_values[d[0].lower()])
            if hi is None and raw and raw in self._param_values:
                hi = int(self._param_values[raw])
                raw = ""
        if lo is None and hi is None and raw:
            return HirDim(dim_expr=raw.lower())
        return HirDim(lower=lo, upper=hi,
                      dim_expr=raw.lower() if raw else "",
                      lower_expr=lo_expr, upper_expr=hi_expr)

    def _const_char_shape(self, raw_init: Any) -> Optional[int]:
        """The LENGTH a constant CHARACTER initializer fixes, or None.

        F2018 7.4.4.2: a named constant whose length is assumed
        (``CHARACTER(LEN=*), PARAMETER``) takes the length of its value, and
        that value is a constant expression — a literal, a concatenation of
        them, a reference to a sibling constant, or a one-character intrinsic
        call.  The characters come from ``hir.const_expr``'s CHARACTER
        channel, the ONE authority that also answers "what is this constant's
        value" for the PARAMETER renderers, so the length this declaration
        takes and the value the constant is emitted with cannot disagree.

        This runs at the AST→HIR bridge, where the scoped symbol table is not
        populated yet, so only a SELF-CONTAINED value resolves here (literal
        / concatenation / ``ACHAR``); a value that names a sibling constant
        is the later pass's job (``CharLenResolutionPass``, which reads the
        same authority against the populated table).

        An EMPTY value answers None: a zero-length constant is the shape the
        caller's untyped fallback would silently mis-size, and its historical
        behaviour is to leave the declaration for the later passes.
        """
        init = self._convert_expr(raw_init)
        if init is None:
            return None
        from src.hir.const_expr import character_constant_value
        value = character_constant_value(init)
        return len(value) if value else None

    def _convert_decl_cpp_type(self, var_type: str, is_meta: bool,
                               node: dict, vi: dict,
                               dims: Optional[List[HirDim]] = None) -> Optional[CppType]:
        """Resolve the CppType for one declared variable."""
        vt_upper = var_type.upper()
        if vt_upper.startswith("TYPE(") and vt_upper.endswith(")"):
            # Derived-type reference: the C++ struct name comes from the ABI
            # authority (see the HirStructureDef conversion below), so the
            # reference matches the definition — Fortran type names are
            # case-insensitive.
            _tname = var_type[5:-1].strip().lower()
            if _tname == "c_ptr":
                # ISO_C_BINDING C_PTR → void* (the runtime ABI passes dummy
                # args as void*); same mapping as type_mapping.
                from src.cpp_ir.cpp_types import CppPointerType
                return CppPointerType(
                    pointee_type=CppFundamentalType("void", 0))
            from src.abi.mangle import derived_type_name
            return CppNamedType(name=derived_type_name(_tname))
        if vt_upper == "PROCEDURE":
            # ``PROCEDURE(iface) :: name`` — the result type lives in the
            # named abstract interface, which is only reachable once a whole
            # UNIT has been scanned.  TypeDeclPass resolves it there
            # (``_procedure_decl_type``); resolving it here would have to
            # guess, and a guess here is exactly the implicit-REAL fallback
            # this declaration must not get.
            return None
        if not vt_upper or is_meta:
            return None
        from src.type_mapping import (
            fortran_to_cpp_type, TypeMappingFlags,
        )
        from src.ast_nodes import FortranType
        file_flags = flags_for_file(self._ctx, getattr(self, '_current_file_id', ''))
        flags = TypeMappingFlags(
            int_width=file_flags.int_width,
            real_width=file_flags.real_width,
            compiler=file_flags.compiler,
        )
        kind = node.get("kind", 0) or vi.get("kind", 0)
        raw_length = node.get("length", 0)
        raw_dims = vi.get("dimension", [])
        if vt_upper == "CHARACTER":
            # Variable-level char_len is authoritative (CHARACTER s*8 /
            # CHARACTER*8 s).  Assumed-length (char_len < 0) has no concrete
            # cpp_type here — downstream passes resolve it.  Route through the
            # shared fortran_to_cpp_type mapping (never hand-build CppStringType)
            # so a CHARACTER array keeps its rank/extents — the same authority
            # INTEGER/REAL arrays use (gap_module_char_array_index).
            cl = vi.get("char_len", 0) or node.get("length", 0)
            if node.get("length_deferred") or cl == -2:
                # CHARACTER(LEN=:) — deferred-length allocatable/pointer
                # string.  The length is set at ALLOCATE time, so the type
                # carries the deferred marker (f2c::fstring_dyn) instead of a
                # compile-time width.  Route through the shared
                # fortran_to_cpp_type mapping so a CHARACTER array keeps its
                # rank/extents with a deferred element type.
                raw_length = 0
                ft_obj = FortranType.from_decl(
                    var_type, kind, raw_length, raw_dims, deferred=True)
                return fortran_to_cpp_type(ft_obj, flags)
            if cl < 0:
                # CHARACTER(LEN=*): assumed length.  A named constant is not
                # dynamic — ``character(len=*),parameter :: s = 'abc'`` takes
                # the length of its value (F2018 7.4.4.2), and that value sits
                # on this same declaration.  Resolving it HERE, where the
                # declaration's type is decided once for every consumer (the
                # pipeline's SymbolCollectorPass copies ``sym.cpp_type`` when
                # it is set, and the native-module derivation reads the same
                # field), is what keeps the constant from being typed
                # ``f2c::fstring<0>`` — which stores and prints nothing
                # (json_parameters' space/slash/tilde, json_string_utilities'
                # slash/tilde).
                # A dummy argument or function result keeps None (and its
                # -1 marker): its length arrives as the hidden length
                # parameter.
                # NOTE: the *value* is read from the CONVERTED initializer
                # expression, not from the raw AST literal — a constant
                # initializer is not always a literal (``'ab'//'cd'``,
                # ``achar(47)``), and the HIR constant evaluator is the one
                # authority for its characters (``hir.const_expr``).
                _payload = self._const_char_shape(vi.get("initial_value"))
                if _payload is not None:
                    _ft_obj = FortranType.from_decl(
                        var_type, kind, _payload, raw_dims)
                    return fortran_to_cpp_type(_ft_obj, flags)
                return None
            raw_length = cl if cl > 0 else 1  # bare CHARACTER → character*1
        # Array dimensions: use the RESOLVED dims (PARAMETER names inlined,
        # e.g. ``REAL :: arr(n)`` with ``n=3`` PARAMETER → extent ``3``),
        # never the raw symbolic dimension list — a non-constexpr extent
        # reference breaks the C++ array declaration (MYSTRAN PARAMS.f90
        # ``EPSIL(MEPSIL)``).
        if dims and len(dims) == len(raw_dims):
            # dims are HirDim nodes — convert to the raw-list shape
            # (int, symbolic string, ":" or [lo, hi] range) that
            # fortran_to_cpp_type expects.  An explicit (lo:hi) range must
            # stay a two-element list: flattening it to the bare upper
            # expression drops the lower bound, and the extent rule
            # (upper)-(lower)+1 (F2018 8.5.8.3) then computes a wrong,
            # too-small array (e.g. A(0:meldts-1) → 15 elements instead of
            # 16, an out-of-bounds write).
            resolved_dims: List[Any] = []
            for d in dims:
                # A dimension upper bound is one of three shapes, and the
                # raw-list encoding below distinguishes them by Python type:
                # an int (resolved constant), a str (symbolic expression,
                # the "0"/":" placeholders), or a [lo, hi] list.  The
                # variable is therefore genuinely mixed-type; declaring it
                # ``int`` was simply wrong (it was inferred from the first
                # branch and contradicted by the other two).
                _upper: Any
                if d.upper is not None:
                    _upper = int(d.upper)
                elif d.dim_expr:
                    _upper = d.dim_expr
                elif d.upper_expr is not None:
                    # Expression bound (e.g. MAX(2*2+6,25)): not
                    # representable as a raw dim at the type-mapping layer —
                    # placeholder "0" (unknown extent).  The authoritative
                    # extent is recomputed by DeclResolutionPass
                    # (_array_layout) from the HIR expression.
                    _upper = "0"
                else:
                    _upper = ":"
                if d.lower is not None and d.lower != 1:
                    resolved_dims.append([d.lower, _upper])
                else:
                    resolved_dims.append(_upper)
            raw_dims = resolved_dims
        ft_obj = FortranType.from_decl(var_type, kind, raw_length, raw_dims)
        return fortran_to_cpp_type(ft_obj, flags)

    def _convert_selectors(self, selectors: list) -> List[HirCaseSelector]:
        result = []
        for sel in selectors:
            if isinstance(sel, dict):
                result.append(HirCaseSelector(
                    is_default=sel.get("is_default", False),
                    low=self._convert_expr(sel.get("low")),
                    high=self._convert_expr(sel.get("high")),
                ))
        return result

    # ═══════════════════════════════════════════════════════════════
    # Expression conversion
    # ═══════════════════════════════════════════════════════════════

    def _convert_expr(self, node: Any) -> Optional[HirExpr]:
        """Convert a dict-AST expression node to HIR, preserving its source
        position for diagnostics and the source-mapping table (audit A1)."""
        result = self._convert_expr_inner(node)
        if result is not None and isinstance(node, dict):
            result.source_loc = SourceLocation(
                file=node.get("source_file", "") or "",
                line=node.get("line", 0) or 0,
                col=node.get("col", 0) or 0,
            )
        return result

    def _convert_expr_inner(self, node: Any) -> Optional[HirExpr]:
        if node is None:
            return None
        if not isinstance(node, dict):
            # Already a literal value
            if isinstance(node, int):
                return HirLiteral(value=node, lit_type="INTEGER")
            if isinstance(node, float):
                return HirLiteral(value=node, lit_type="REAL")
            if isinstance(node, str):
                return HirLiteral(value=node, lit_type="CHARACTER")
            return None

        tt = node.get("__type__", "")

        if tt == "Literal":
            return self._convert_literal_expr(node)
        if tt == "Identifier":
            low = node.get("name", "").lower()
            # An ASSOCIATE name denotes its selector: resolve the reference
            # to the selector's AST and convert THAT (see _resolve_assoc_name
            # for the self-alias guard).
            found = self._resolve_assoc_name(low)
            if found is not None:
                scope, target = found
                del scope[low]
                try:
                    return self._convert_expr(target)
                finally:
                    scope[low] = target
            return HirVariable(name=low)
        if tt == "BinaryOp":
            return HirBinaryOp(
                op=node.get("op", ""),
                left=self._convert_expr(node.get("left")),
                right=self._convert_expr(node.get("right")),
            )
        if tt == "UnaryOp":
            return HirUnaryOp(
                op=node.get("op", ""),
                operand=self._convert_expr(node.get("operand")),
            )
        if tt == "ArrayRef":
            return self._convert_array_ref_expr(node)
        if tt == "FunctionCall":
            return self._convert_call_expr(node)
        if tt == "MemberAccess":
            return HirMemberAccess(
                target=self._convert_expr(node.get("target")),
                member=node.get("member", "").lower(),
            )
        if tt == "MemberArrayRef":
            return self._convert_member_array_ref(node)
        if tt == "ImpliedDo":
            return self._convert_implied_do_expr(node)
        if tt == "ArrayConstructor":
            return self._convert_array_constructor(node)
        if tt == "SubstringRef":
            return self._convert_substring_ref_expr(node)
        return None

    def _convert_literal_expr(self, node: Dict[str, Any]) -> HirLiteral:
        lit_type = node.get("lit_type", "INTEGER")
        value = node.get("value")
        kind = node.get("kind", 0) or 0
        kind_name = node.get("kind_name", "") or ""
        if lit_type in ("COMPLEX", "DOUBLE_COMPLEX") and isinstance(value, list):
            # The result lands in ``HirLiteral.value`` (declared ``Any``: the
            # complex form is a two-element component list, every other form
            # is a scalar).  An element is a HirVariable when the parser gave
            # a bare component name and an Optional[HirExpr] otherwise.
            converted: List[Any] = []
            for v in value:
                if isinstance(v, str):
                    converted.append(HirVariable(name=v.lower()))
                else:
                    converted.append(self._convert_expr(v))
            value = converted
        return HirLiteral(value=value, lit_type=lit_type, kind=kind,
                          kind_name=kind_name)

    def _convert_array_ref_expr(self, node: Dict[str, Any]) -> HirExpr:
        raw_indices = node.get("indices", [])
        # ``name(subscripts)`` where name is an ASSOCIATE name is a subscript
        # of the selector, not of a variable called ``name``.
        found = self._resolve_assoc_name(node.get("name", "").lower())
        if found is not None:
            scope, selector = found
            low = node.get("name", "").lower()
            del scope[low]
            try:
                sub = self._subscript_selector(
                    selector, node.get("indices", []), node)
                if sub is not None:
                    converted = self._convert_expr(sub)
                    if converted is not None:
                        return converted
            finally:
                scope[low] = selector
        # Detect range/slice: indices[i] is a list → a(1:2) style
        if raw_indices and isinstance(raw_indices[0], list):
            # Single range with 1D array or CHARACTER var → substring/slice
            if len(raw_indices) == 1:
                range_pair = raw_indices[0]
                name = node.get("name", "").lower()
                # Fortran section shorthand: a(1,:) → parser emits [[Literal(1), None]]
                # (single range with start=scalar, end=None).  For known arrays, expand
                # to proper multi-dim HirArrayRef: [scalar, [None, None]].
                # A rank-1 array's a(1:) / a(:) is a plain 1-D slice and must
                # NOT be expanded (it would become a 2-arg .slice({1,1},{1,1})
                # on a 1-D runtime array — gap_matvec).  rank unknown → keep
                # the historical expansion.
                if (name in self._known_arrays
                        and range_pair[0] is not None
                        and range_pair[1] is None
                        and self._array_ranks.get(name, 2) > 1):
                    # a(scalar, :) → HirArrayRef(name, [scalar, [None, None]])
                    first_idx = self._convert_expr(range_pair[0])
                    return HirArrayRef(
                        name=name,
                        indices=[first_idx, [None, None]],
                    )
                # 1D slice: a(1:2) → HirSubstringRef (used for both strings and array slices)
                start = self._convert_expr(range_pair[0]) if len(range_pair) > 0 else None
                end = self._convert_expr(range_pair[1]) if len(range_pair) > 1 else None
                step = self._convert_expr(range_pair[2]) if len(range_pair) > 2 and range_pair[2] is not None else None
                return HirSubstringRef(
                    name=name,
                    start=start, end=end, step=step,
                )
            # Multi-dimensional slice: a(1:2, 3) → HirArrayRef with mixed indices
            conv_indices = self._convert_mixed_indices(raw_indices)
            return HirArrayRef(
                name=node.get("name", "").lower(),
                indices=conv_indices,
            )
        # Mixed scalar + range: e.g. a(1, 1:36) where indices = [1, [1, 36]]
        # raw_indices[0] is a scalar, but some raw_indices[i] is a list (range)
        has_any_range = any(isinstance(i, list) for i in raw_indices)
        if has_any_range:
            conv_indices = self._convert_mixed_indices(raw_indices)
            return HirArrayRef(
                name=node.get("name", "").lower(),
                indices=conv_indices,
            )
        return HirArrayRef(
            name=node.get("name", "").lower(),
            indices=[self._convert_expr(i) for i in raw_indices],
        )

    def _convert_mixed_indices(self, raw_indices: List[Any]) -> List[Any]:
        """Convert raw array indices (scalars and ranges) to HirExpr lists."""
        # Element type is ``Any`` because a range index contributes a nested
        # ``List[Optional[HirExpr]]`` while a scalar contributes a bare
        # ``Optional[HirExpr]`` — the mixed shape the callers' HirArrayRef
        # indices are built to accept.
        conv: List[Any] = []
        for idx in raw_indices:
            if isinstance(idx, list):
                conv.append([self._convert_expr(i) for i in idx])
            else:
                conv.append(self._convert_expr(idx))
        return conv

    def _convert_call_expr(self, node: Dict[str, Any]) -> HirExpr:
        raw_name = node.get("name", "")
        # ``name(args)`` where name is an ASSOCIATE name: call-vs-array is
        # decided by the SELECTOR's symbol, not by one called ``name``, and
        # neither a scalar selector nor an unknown call may be read as a
        # function reference.  Resolve it as a subscript of the selector so
        # a section/element selector lowers correctly; when the selector is
        # not an array the ordinary path below reports the unresolvable name.
        found = self._resolve_assoc_name(raw_name.lower())
        if found is not None:
            scope, selector = found
            del scope[raw_name.lower()]
            try:
                sub = self._subscript_selector(
                    selector, node.get("args", []), node)
                if sub is not None:
                    converted = self._convert_expr(sub)
                    if converted is not None:
                        return converted
            finally:
                scope[raw_name.lower()] = selector
        # Check if this is actually an array reference (not a function call)
        if raw_name.lower() in self._known_arrays:
            raw_indices = node.get("args", [])
            return HirArrayRef(
                name=raw_name.lower(),
                indices=[self._convert_expr(a) for a in raw_indices],
            )
        from src.intrinsics import INTRINSIC_NAMES
        # If the name shadows an intrinsic via a statement function definition,
        # do NOT mark it as intrinsic — the statement function takes precedence.
        is_intrin = node.get("is_intrinsic", False)
        if raw_name.lower() not in self._unit_stmt_funcs:
            is_intrin = is_intrin or raw_name.upper() in INTRINSIC_NAMES
        # The HIR argument list is built from the dict entries only (a
        # non-dict entry converts to nothing), so a keyword's AST index is
        # remapped onto the HIR list — the same reason the CALL statement
        # branch above carries the binding by NAME (round-25 audit, F5).
        raw_args = node.get("args", [])
        hir_args: List[HirCallArg] = [
            HirCallArg(expr=self._convert_expr(a)) for a in raw_args
            if isinstance(a, dict)]
        return HirFunctionCall(
            name=raw_name.lower(),
            args=hir_args,
            is_intrinsic=is_intrin,
            keyword_args=self._remap_keyword_pairs(
                node.get("keyword_args"), raw_args),
        )

    def _convert_member_array_ref(self, node: Dict[str, Any]) -> HirExpr:
        # Derived type member + array subscript: s%flags(1) → s.flags[0]
        target_node = node.get("target")
        member = node.get("member", "").lower()
        raw_indices = node.get("indices", [])
        # The member's own subscripts stay on the member-access chain
        # (``arr(i)%member(j)`` → HirMemberAccess(target=arr(i), member,
        # indices=[j])).
        conv_target = self._convert_expr(target_node) \
            if isinstance(target_node, dict) else None
        if raw_indices and isinstance(raw_indices[0], list):
            # A single 1-D range is a slice of the member array (kept as
            # HirSubstringRef so reads/writes lower through the slice paths,
            # including the f2c::ido member projection); multi-dimensional
            # ranges stay on the member-access chain (HirMemberAccess.indices
            # elements may be [lo, hi] pairs, lowered to .slice(...)).
            if len(raw_indices) == 1 and all(
                    isinstance(i, (list, tuple)) for i in raw_indices):
                range_pair = raw_indices[0]
                start = self._convert_expr(range_pair[0]) \
                    if len(range_pair) > 0 and isinstance(range_pair[0], dict) else None
                end = self._convert_expr(range_pair[1]) \
                    if len(range_pair) > 1 and isinstance(range_pair[1], dict) else None
                return HirSubstringRef(
                    name=member,
                    start=start, end=end,
                    indices=list(getattr(conv_target, 'indices', [])),
                    target=conv_target,
                )
            return HirMemberAccess(
                target=conv_target,
                member=member,
                indices=[self._convert_expr(i) if not isinstance(i, list)
                         else [self._convert_expr(x) for x in i]
                         for i in raw_indices],
            )
        return HirMemberAccess(
            target=conv_target,
            member=member,
            indices=[self._convert_expr(i) for i in raw_indices],
            # ``o%binding(dummy=value)`` — the expression spelling of a
            # type-bound reference — carries the same association a call
            # does; remapped onto the HIR index list (see
            # ``_convert_call_expr``), so the recorded index addresses the
            # actual it was written at.
            keyword_args=self._remap_keyword_pairs(
                node.get("keyword_args"), raw_indices),
        )

    @staticmethod
    def _remap_keyword_pairs(pairs: Any, raw_args: Any) -> List[Any]:
        """``(name_lower, hir_index)`` from an AST keyword binding, dropping
        an entry whose index addresses an argument that does not survive
        conversion (a non-dict element of the AST list)."""
        out: List[Any] = []
        for _n, _i in (pairs or []):
            if not isinstance(_i, int) or not (0 <= _i < len(raw_args)):
                continue
            if not isinstance(raw_args[_i], dict):
                continue
            out.append((str(_n).lower(),
                        sum(1 for _a in raw_args[:_i] if isinstance(_a, dict))))
        return out

    def _convert_implied_do_expr(self, node: Dict[str, Any]) -> HirImpliedDo:
        raw_body = node.get("body", [])
        if isinstance(raw_body, dict):
            raw_body = [raw_body]
        return HirImpliedDo(
            body=[self._convert_expr(b) for b in raw_body
                  if isinstance(b, (dict, list))],
            var=node.get("var", "").lower(),
            start=self._convert_expr(node.get("start")),
            end=self._convert_expr(node.get("end")),
            step=self._convert_expr(node.get("step")),
        )

    def _convert_array_constructor(self, node: Dict[str, Any]) -> HirArrayConstructor:
        raw_spec = node.get("type_spec")
        type_spec: Optional[CppType] = None
        if isinstance(raw_spec, dict):
            # F2018 R770: the stated element type.  Mapped by the SAME
            # authority every declaration uses (``_scalar_cpp_type``, which
            # routes through src/type_mapping.py), never hand-built — the
            # element type has to agree with what a variable of that
            # declaration is emitted as.
            ft = str(raw_spec.get("var_type", "") or "")
            if ft.upper().startswith("TYPE(") and ft.upper().endswith(")"):
                from src.abi.mangle import derived_type_name
                type_spec = CppNamedType(name=derived_type_name(
                    ft[5:-1].strip().lower()))
            elif ft:
                type_spec = self._scalar_cpp_type(
                    ft, raw_spec.get("kind", 0) or 0,
                    raw_spec.get("length", 0) or 0)
        return HirArrayConstructor(
            elements=[self._convert_expr(e) for e in node.get("values", [])],
            type_spec=type_spec,
        )

    def _convert_substring_ref_expr(self, node: Dict[str, Any]) -> HirSubstringRef:
        name = node.get("name", "").lower()
        indices = []
        target = node.get("target")
        if isinstance(target, dict):
            t_tt = target.get("__type__", "")
            if t_tt == "ArrayRef":
                name = target.get("name", name).lower()
                for idx in target.get("indices", []):
                    conv = self._convert_expr(idx)
                    if conv is not None:
                        indices.append(conv)
            elif t_tt == "FunctionCall":
                name = target.get("name", name).lower()
                for idx in target.get("args", []):
                    conv = self._convert_expr(idx)
                    if conv is not None:
                        indices.append(conv)
        return HirSubstringRef(
            name=name,
            start=self._convert_expr(node.get("start")),
            end=self._convert_expr(node.get("end")),
            indices=indices,
        )


def _io_inquire_specs(node: dict) -> dict:
    """Extract INQUIRE specifier values from an I/O node.

    A value the parser kept as an expression DICT (an array element, a
    function call, or a derived-type component designator like
    ``x%filesize``) is left as a dict here; the statement builder converts it
    to HIR (it has the pass's ``_convert_expr``).  A bare name stays a string.
    """
    return {
        "exist_var": node.get("exist_var"),
        "opened_var": node.get("opened_var"),
        "named_var": node.get("named_var"),
        "number_var": node.get("number_var"),
        "recl_var": node.get("recl_var"),
        "nextrec_var": node.get("nextrec_var"),
        "name_var": node.get("name_var"),
        "sequential_var": node.get("sequential_var"),
        "direct_var": node.get("direct_var"),
        "access_var": node.get("access_var"),
        "blank_var": node.get("blank_var"),
        "formatted_var": node.get("formatted_var"),
        "form_var": node.get("form_var"),
        # POS=/SIZE= (round-24 audit, F-8): SIZE was dropped entirely here,
        # and POS only survived because it shares a name with the READ/WRITE
        # input field.
        "pos_var": node.get("pos_var"),
        "size_var": node.get("size_var"),
        # Round-25 audit, F4/F6: ACTION/POSITION/DELIM/PAD, the four
        # CHARACTER-valued queries.  Note this list and the parser's
        # ``_assign_inquire_spec`` map are the SAME set maintained twice; they
        # had drifted, so a specifier could be parsed and then dropped here.
        # ``tests/unit/test_inquire_char_specifiers.py`` pins them: it runs a
        # program using every value specifier and asserts each one reaches the
        # emitted call, so the next drift fails a test instead of a corpus run.
        # (Round-26 audit R26-5: this comment used to name a file that was
        # never created — the guard is real, only the path was wrong.)
        "action_var": node.get("action_var"),
        "unformatted_var": node.get("unformatted_var"),
        "stream_var": node.get("stream_var"),
        "position_var": node.get("position_var"),
        "delim_var": node.get("delim_var"),
        "pad_var": node.get("pad_var"),
    }
