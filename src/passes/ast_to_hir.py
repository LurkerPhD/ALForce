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
from typing import Dict, List, Set, Any, Optional

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation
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
    CppType, CppFundamentalType, CppArrayType, CppStringType, CppNamedType,
)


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

    def __init__(self):
        self._dc = DiagnosticCollector()
        self._param_values: Dict[str, Any] = {}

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
    def _expand_implied_do_target(t: dict, bound_vars: Optional[Dict[str, int]] = None) -> List[str]:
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
                results.extend(FortranASTToHIRPass._expand_implied_do_target(item, bound_vars))
            return results
        tt = t.get("__type__", "") if isinstance(t, dict) else ""

        if tt == "ImpliedDo":
            var = t.get("var", "")
            start_raw = t.get("start", {})
            end_raw = t.get("end", {})
            step_raw = t.get("step")

            start = start_raw.get("value", 1) if isinstance(start_raw, dict) else int(start_raw)
            end = end_raw.get("value", 1) if isinstance(end_raw, dict) else int(end_raw)
            step = step_raw.get("value", 1) if isinstance(step_raw, dict) else (int(step_raw) if step_raw else 1)

            body = t.get("body", {})

            results = []
            val = start
            while val <= end:
                new_vars = dict(bound_vars)
                new_vars[var] = val
                results.extend(FortranASTToHIRPass._expand_implied_do_target(body, new_vars))
                val += step
            return results

        if tt == "FunctionCall":
            name = t.get("name", "").lower()
            args = t.get("args", [])
            idx_strs = []
            for arg in args:
                if isinstance(arg, dict):
                    arg_tt = arg.get("__type__", "")
                    if arg_tt == "Identifier":
                        var_name = arg.get("name", "").lower()
                        idx_strs.append(str(bound_vars.get(var_name, var_name)))
                    elif arg_tt == "Literal":
                        idx_strs.append(str(arg.get("value", "")))
                    else:
                        idx_strs.append("?")
                else:
                    idx_strs.append(str(arg))
            if idx_strs:
                return [f"{name}({', '.join(idx_strs)})"]
            return [name]

        return []

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        self._ctx = ctx
        all_units: List[HirUnit] = []

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            source_path = finfo.get("source_path", "")
            file_id = finfo.get("id", "")
            units = finfo.get("units", [])
            for unit_dict in units:
                hir_unit = self._convert_unit(unit_dict, source_path, file_id)
                if hir_unit is not None:
                    all_units.append(hir_unit)

        ctx.hir_units = all_units
        self._dc.note("N003", f"Converted {len(all_units)} unit(s) to typed HIR")
        return PassResult.success(input_data, diagnostics=self._dc)

    # ═══════════════════════════════════════════════════════════════
    # Unit conversion
    # ═══════════════════════════════════════════════════════════════

    def _convert_unit(self, unit: dict, source_file: str, file_id: str = "",
                      inherited_arrays: Optional[Set[str]] = None,
                      inherited_sizes: Optional[Dict[str, int]] = None,
                      inherited_stmt_funcs: Optional[Set[str]] = None,
                      inherited_params: Optional[Dict[str, Any]] = None) -> Optional[HirUnit]:
        utype = unit.get("__type__", "")
        kind = _UNIT_KIND_MAP.get(utype)
        if kind is None:
            return None

        self._param_values.clear()
        if inherited_params:
            self._param_values.update(inherited_params)

        # Pre-scan body for array declarations to disambiguate ArrayRef vs FunctionCall
        # AND statement function definitions (so FunctionCall to stmt func names
        # is NOT marked as intrinsic — they shadow the intrinsic).
        # CONTAINS units start from the host's environment (host association:
        # internal procedures inherit the host unit's variables); their own
        # declarations are added on top below.
        self._known_arrays: set = set(inherited_arrays or ())
        self._known_array_sizes: dict = dict(inherited_sizes or {})
        self._unit_stmt_funcs: set = set(inherited_stmt_funcs or ())
        body_nodes = unit.get("body", [])

        # Pre-collect PARAMETER values for dimension/DATA resolution
        for node in body_nodes:
            if isinstance(node, dict) and node.get("__type__") == "Declaration":
                var_type = node.get("var_type", "").upper()
                if var_type == "PARAMETER":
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

        for node in body_nodes:
            if isinstance(node, dict) and node.get("__type__") == "Declaration":
                var_type = node.get("var_type", "")
                dimensions = node.get("dimensions", None) or node.get("dim", [])
                # Check if this declaration has DIMENSION attribute
                attrs = node.get("attributes", [])
                has_dim_attr = any(a.upper() in ('DIMENSION', 'DIM') for a in attrs)
                for vi in node.get("variables", []):
                    if isinstance(vi, dict):
                        vname = vi.get("name", "").lower()
                        if has_dim_attr or vi.get("dimension", []) or dimensions:
                            self._known_arrays.add(vname)
                            # Track array element count for DATA distribution
                            dims = vi.get("dimension", []) or dimensions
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

        # Scan body for ENTRY points (Subroutine nodes embedded in Function/Subroutine body)
        body_nodes = unit.get("body", [])
        entry_list = []
        body_stmts = []
        # Collect optional param names from declarations (before body filtering)
        optional_names = self._collect_optional_param_names(body_nodes)
        value_names = self._collect_value_param_names(body_nodes)
        for node in body_nodes:
            if isinstance(node, dict) and node.get("__type__") in ("Subroutine", "Function"):
                # This is an ENTRY point embedded in the function body
                ename = node.get("name", "").lower()
                entry_params = self._convert_params(node.get("params", []),
                                                     optional_names, value_names)
                body_pos = len(body_stmts)  # position in the body where entry starts
                entry_list.append(HirEntry(name=ename, params=entry_params,
                                          body_index=body_pos))
                # Don't add the Subroutine node itself — _convert_body will filter it out
                # (Subroutine/Function returns None from _convert_stmt).
                # The body after this point belongs to the entry.
            else:
                body_stmts.append(node)

        hir = HirUnit(
            kind=kind,
            name=unit.get("name", ""),
            source_file=source_file,
            file_id=file_id,
            is_elemental=unit.get("is_elemental", False),
            is_recursive=unit.get("is_recursive", False),
            is_pure=unit.get("is_pure", False),
            is_bind_c=unit.get("is_bind_c", False),
            private_default=unit.get("private_default", False),
            private_names=[n.lower() for n in unit.get("private_names", [])],
            public_names=[n.lower() for n in unit.get("public_names", [])],
            params=self._convert_params(unit.get("params", []), optional_names,
                                        value_names),
            body=self._convert_body(body_stmts),
        )
        hir.entries = entry_list

        # Also read entries from parser's entries field (some parsers populate this)
        if not entry_list:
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
                hir.entries.append(HirEntry(
                    name=entry.get("name", ""),
                    params=self._convert_params(entry.get("params", []),
                                                optional_names),
                    body_index=corrected_pos,
                ))

        # Return type for functions
        if kind == HirUnitKind.FUNCTION:
            ret_type = unit.get("return_type", "")
            ret_kind = unit.get("return_kind", 0)
            # Use return_kind to set proper size for non-default kind types
            if ret_type == "INTEGER":
                size = ret_kind if ret_kind > 0 else 4
                hir.return_type = CppFundamentalType("f2c_integer", size)
            elif ret_type in ("REAL",):
                size = ret_kind if ret_kind > 0 else 4
                hir.return_type = CppFundamentalType("f2c_real", size)
            elif ret_type in ("COMPLEX",):
                size = (ret_kind if ret_kind > 0 else 4) * 2
                hir.return_type = CppFundamentalType("f2c_complex", size)
            elif ret_type in ("DOUBLE PRECISION", "DOUBLE"):
                hir.return_type = CppFundamentalType("f2c_double", 8)
            elif ret_type == "LOGICAL":
                size = ret_kind if ret_kind > 0 else 4
                hir.return_type = CppFundamentalType("f2c_logical", size)
            elif ret_type.upper().startswith("CHARACTER"):
                import re
                m = re.match(r'CHARACTER\*\(?\*\)?', ret_type, re.IGNORECASE)
                if m:
                    length = -1
                else:
                    m2 = re.match(r'CHARACTER\*(\d+)', ret_type, re.IGNORECASE)
                    length = int(m2.group(1)) if m2 else (ret_kind if ret_kind > 0 else 1)
                hir.return_type = CppStringType(length=length)

            # Also handle CHARACTER*(*) via body declaration scan below
            elif ret_type.startswith("TYPE(") and ret_type.endswith(")"):
                type_name = ret_type[5:-1].strip().lower()
                hir.return_type = CppNamedType(name=type_name)
            elif not ret_type:
                # No explicit return type in function header — scan body
                # declarations for a variable matching the function name.
                func_name = unit.get("name", "").lower()
                result_name = unit.get("result_name", "").lower()
                for item in unit.get("body", []):
                    if isinstance(item, dict) and item.get("__type__") == "Declaration":
                        var_type = item.get("var_type", "")
                        for vi in item.get("variables", []):
                            vname = vi.get("name", "").lower()
                            if vname == func_name or vname == result_name:
                                if var_type.startswith("TYPE(") and var_type.endswith(")"):
                                    type_name = var_type[5:-1].strip().lower()
                                    hir.return_type = CppNamedType(name=type_name)
                                elif var_type == "CHARACTER":
                                    char_len = vi.get("char_len", 1)
                                    if char_len == -1 or char_len == "*":
                                        char_len = -1
                                    elif not char_len or char_len == 0:
                                        char_len = 1
                                    hir.return_type = CppStringType(length=char_len)
                                elif var_type == "INTEGER":
                                    vkind = vi.get("kind", 0)
                                    size = vkind if vkind > 0 else 4
                                    hir.return_type = CppFundamentalType("f2c_integer", size)
                                elif var_type == "REAL":
                                    vkind = vi.get("kind", 0)
                                    size = vkind if vkind > 0 else 4
                                    hir.return_type = CppFundamentalType("f2c_real", size)
                                elif var_type == "COMPLEX":
                                    vkind = vi.get("kind", 0)
                                    size = (vkind if vkind > 0 else 4) * 2
                                    hir.return_type = CppFundamentalType("f2c_complex", size)
                                elif var_type in ("DOUBLE PRECISION", "DOUBLE"):
                                    hir.return_type = CppFundamentalType("f2c_double", 8)
                                elif var_type == "LOGICAL":
                                    vkind = vi.get("kind", 0)
                                    size = vkind if vkind > 0 else 4
                                    hir.return_type = CppFundamentalType("f2c_logical", size)
                                break

        # Store result_name for RESULT clause handling in lowering
        result_name = unit.get("result_name", "").lower()
        if result_name:
            hir.result_name = result_name

        # CONTAINS (recursive) — children see the host's symbols via host
        # association (arrays, sizes, statement functions, PARAMETERs). The
        # host env is captured once so sibling contains units each start from
        # the same baseline; inherited_params is copied because _convert_unit
        # clears self._param_values in place.
        host_arrays = self._known_arrays
        host_sizes = self._known_array_sizes
        host_stmt_funcs = self._unit_stmt_funcs
        host_params = dict(self._param_values)
        for child in unit.get("contains", []):
            child_hir = self._convert_unit(
                child, source_file, file_id,
                inherited_arrays=host_arrays,
                inherited_sizes=host_sizes,
                inherited_stmt_funcs=host_stmt_funcs,
                inherited_params=host_params,
            )
            if child_hir:
                hir.contains.append(child_hir)

        return hir

    def _convert_params(self, params: list,
                        optional_names: Set[str] = None,
                        value_names: Set[str] = None) -> List[HirParam]:
        result = []
        if optional_names is None:
            optional_names = set()
        if value_names is None:
            value_names = set()
        for p in params:
            if isinstance(p, dict):
                pname = p.get("name", "")
                result.append(HirParam(
                    name=pname,
                    is_alternate_return=(p.get("type") == "alt_return"),
                    is_optional=(pname.lower() in optional_names),
                    is_value=(pname.lower() in value_names),
                ))
            elif isinstance(p, str) and p == "*":
                result.append(HirParam(name="", is_alternate_return=True))
        return result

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

    def _convert_body(self, body: list) -> List[HirStmt]:
        stmts = []
        for node in body:
            if not isinstance(node, dict):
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
                stmts.append(s)
        return stmts

    def _convert_stmt(self, node: dict) -> Optional[HirStmt]:
        tt = node.get("__type__", "")
        label = node.get("label", 0)

        # ── Assignments ──
        if tt == "Assignment":
            return HirAssignment(
                target=self._convert_expr(node.get("target")),
                value=self._convert_expr(node.get("value")),
                label=label,
                is_assign_stmt=node.get("is_assign_stmt", False),
            )

        # ── CALL ──
        if tt == "Call":
            return HirCall(
                name=node.get("name", "").lower(),
                args=[HirCallArg(expr=self._convert_expr(a)) for a in node.get("args", [])
                      if isinstance(a, dict)],
                alt_return_labels=node.get("alternate_return_labels", []),
                label=label,
            )

        # ── IF block ──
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

        # ── Arithmetic IF ──
        if tt == "ArithmeticIf":
            return HirArithmeticIf(
                condition=self._convert_expr(node.get("expression")),
                neg_label=node.get("neg_label", 0),
                zero_label=node.get("zero_label", 0),
                pos_label=node.get("pos_label", 0),
                label=label,
            )

        # ── DO loop ──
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
                construct_name=node.get("construct_name", ""),
            )

        # ── GOTO ──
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

        # ── RETURN ──
        if tt == "Return":
            return HirReturn(
                alternate_index=node.get("alternate_index", 0),
                alternate_var=node.get("alternate_var", ""),
                label=label,
            )

        # ── STOP ──
        if tt == "Stop":
            return HirStop(message=str(node.get("message", "")), label=label)

        # ── CONTINUE / CYCLE / EXIT ──
        if tt in ("Continue", "CONTINUE"):
            return HirContinue(label=label)
        if tt == "Cycle":
            return HirCycle(
                construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)
        if tt == "Exit":
            return HirExit(
                construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)
        # ASTNode with node_type discriminator (parser can emit these instead
        # of named types for some Fortran constructs)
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
            # Other ASTNode types are unsupported — return None (silently skip)

        # ── I/O ──
        if tt == "IoStatement":
            # Detect internal file: unit is a CHARACTER variable
            raw_unit = node.get("unit")
            io_list_raw = node.get("io_list", [])
            internal_file = node.get("internal_file", None)
            if not internal_file and isinstance(raw_unit, dict) and raw_unit.get("__type__") in ("Identifier", "FunctionCall"):
                internal_file = raw_unit
            if isinstance(internal_file, dict):
                internal_file_hir = self._convert_expr(internal_file)
                if internal_file_hir is not None:
                    internal_file = internal_file_hir

            raw_file = node.get("file", "") or ""
            file_expr = None
            if isinstance(raw_file, dict):
                file_expr = self._convert_expr(raw_file)
                raw_file = ""  # expression handled via file_expr
            elif raw_file:
                # Strip Fortran string delimiters ('...' or "...") — parser retains them
                # for FILE/name attributes to distinguish string literals from variable refs.
                if (raw_file[0] == "'" and raw_file[-1] == "'") or \
                   (raw_file[0] == '"' and raw_file[-1] == '"'):
                    raw_file = raw_file[1:-1] if len(raw_file) >= 2 else raw_file
                else:
                    # Bare string without Fortran quotes = variable reference
                    file_expr = self._convert_expr({"__type__": "Identifier", "name": raw_file})
                    raw_file = ""

            fmt_expr_raw = node.get("fmt_expr")
            fmt_expr = self._convert_expr(fmt_expr_raw) if isinstance(fmt_expr_raw, dict) else None
            return HirIoStmt(
                io_type=node.get("io_type", ""),
                unit=raw_unit,
                fmt=str(node.get("fmt", "")),
                fmt_label=node.get("fmt_label", 0),
                fmt_expr=fmt_expr,
                rec=node.get("rec"),
                internal_file=internal_file,
                io_list=[self._convert_expr(i) for i in io_list_raw
                         if isinstance(i, dict)],
                file=raw_file,
                file_expr=file_expr,
                status=node.get("status", "") or "",
                access=node.get("access", "") or "",
                form=node.get("form", "") or "",
                recl=node.get("recl"),
                action=node.get("action", "") or "",
                position=node.get("position", "") or "",
                delim=node.get("delim", "") or "",
                pad=node.get("pad", "") or "",
                blank=node.get("blank", "") or "",
                pos=node.get("pos"),
                # ── INQUIRE specifiers ──
                exist_var=node.get("exist_var"),
                opened_var=node.get("opened_var"),
                named_var=node.get("named_var"),
                number_var=node.get("number_var"),
                recl_var=node.get("recl_var"),
                nextrec_var=node.get("nextrec_var"),
                name_var=node.get("name_var"),
                sequential_var=node.get("sequential_var"),
                direct_var=node.get("direct_var"),
                access_var=node.get("access_var"),
                blank_var=node.get("blank_var"),
                formatted_var=node.get("formatted_var"),
                form_var=node.get("form_var"),
                err_label=node.get("err_label", 0),
                end_label=node.get("end_label", 0),
                iostat_var=node.get("iostat_var", ""),
                newunit=node.get("newunit", "") or "",
                advance=node.get("advance", "") or "",
                nml_group=node.get("nml_group", "") or "",
                namelist_vars=node.get("namelist_vars", []) or [],
                label=label,
            )

        # ── FORMAT ──
        if tt == "Format":
            return HirFormat(
                format_string=node.get("format_string", ""),
                label=label,
                string_lits=node.get("_string_lits"),
            )

        # ── SELECT CASE ──
        if tt == "SelectCase":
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

        # ── ALLOCATE / DEALLOCATE ──
        if tt == "Allocate":
            allocs = []
            for a in node.get("allocations", []):
                allocs.append(HirAllocation(
                    name=a.get("name", ""),
                    shape=[self._convert_expr(s) for s in a.get("shape", [])],
                ))
            return HirAllocate(allocations=allocs,
                               stat_var=node.get("stat_var", ""), label=label)

        if tt == "Deallocate":
            return HirDeallocate(
                names=[str(n) for n in node.get("allocations", [])],
                stat_var=str(node.get("stat_var", "")), label=label)

        # ── F90 pointer assignment ──
        if tt == "PointerAssignment":
            pointer_name = node.get("target", {}).get("name", "").lower()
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
                        label=label,
                    )
            return HirPointerAssignment(
                pointer_name=pointer_name,
                target=self._convert_expr(value),
                is_array=False,
                label=label,
            )

        # ── NULLIFY ──
        if tt == "NullifyStmt":
            names = [n.lower() for n in node.get("names", [])]
            return HirNullify(names=names, label=label)

        # ── WHERE ──
        if tt == "WhereConstruct":
            elsewhere_list = []
            for eb in node.get("elsewhere_body", []):
                if isinstance(eb, dict):
                    else_mask = self._convert_expr(eb.get("mask_expr"))
                    else_body = self._convert_body(eb.get("body", []))
                elif isinstance(eb, (list, tuple)) and len(eb) == 2:
                    # Parser produces [mask_expr_or_null, [stmts]] tuples
                    else_mask = self._convert_expr(eb[0]) if eb[0] is not None else None
                    else_body = self._convert_body(eb[1]) if isinstance(eb[1], (list, tuple)) else []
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

        # ── FORALL ──
        if tt == "ForallConstruct":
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

        # ── Pointer statement (Cray pointer: pointer(ptr, a(5))) ──
        if tt == "PointerStmt":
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

        # ── DATA statement ──
        if tt == "DataStmt":
            from src.hir.nodes import HirDataStmt, HirDataPair
            targets = node.get("targets", [])
            values = node.get("values", [])

            def _target_name(t: dict) -> str:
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
                        tname = _target_name(inner)
                    elif isinstance(inner, dict):
                        tname = inner.get("name", "").lower()
                return tname

            def _get_substring_bounds(t: dict):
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

            def _target_value_count(t: dict) -> int:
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

            pairs = []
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
                # Proper grouped DATA: each group has N targets and M values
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
                        tname = _target_name(t)
                        t_lo, t_hi = _get_substring_bounds(t)
                        if not tname:
                            if isinstance(t, dict) and t.get("__type__") == "ImpliedDo" and (isinstance(t.get("body"), list) or (isinstance(t.get("body"), dict) and t["body"].get("__type__") in ("ImpliedDo", "FunctionCall"))):
                                expanded = self._expand_implied_do_target(t)
                                n_consume = len(expanded)
                                if ti_in_group != nt - 1:
                                    n_consume = min(n_consume, nv - group_values_consumed)
                                if n_consume > 0:
                                    for j in range(n_consume):
                                        ve = self._convert_expr(values[vi + j]) if vi + j < len(values) and isinstance(values[vi + j], dict) else None
                                        if ve is not None:
                                            pairs.append(HirDataPair(target=expanded[j], value=ve))
                                vi += n_consume
                                group_values_consumed += n_consume
                                continue
                            vi += 1
                            group_values_consumed += 1
                            continue
                        # Determine how many values this target needs
                        vcount = _target_value_count(t)
                        # Handle ImpliedDo: expand to individual assignments
                        if isinstance(t, dict) and t.get("__type__") == "ImpliedDo":
                            arr_name = t.get("body", {}).get("name", "").lower() if isinstance(t.get("body"), dict) else ""
                            start_val = t.get("start", {}).get("value", 1) if isinstance(t.get("start"), dict) else 1
                            if ti_in_group == nt - 1:
                                # Last target: consume remaining values in group
                                n_consume = nv - group_values_consumed
                            else:
                                n_consume = min(vcount, nv - group_values_consumed)
                            if n_consume > 0 and arr_name:
                                step_val = t.get("step", {}).get("value", 1) if isinstance(t.get("step"), dict) else 1
                                for j in range(n_consume):
                                    ve = self._convert_expr(values[vi + j]) if vi + j < len(values) and isinstance(values[vi + j], dict) else None
                                    if ve is not None:
                                        idx = int(start_val) + j * int(step_val) if isinstance(start_val, int) else j + 1
                                        pairs.append(HirDataPair(target=f"{arr_name}({idx})", value=ve))
                            vi += n_consume
                            group_values_consumed += n_consume
                            continue
                        # Non-ImpliedDo targets
                        if ti_in_group == nt - 1:
                            # Last target in group: consume remaining values
                            n_consume = nv - group_values_consumed
                        else:
                            n_consume = min(vcount, nv - group_values_consumed)
                        if n_consume > 0:
                            consumed = [self._convert_expr(v) for v in values[vi:vi+n_consume]
                                         if isinstance(v, dict) and self._convert_expr(v) is not None]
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
            else:
                # Fallback: sequential pairing
                for ti, t in enumerate(targets):
                    tname = _target_name(t)
                    t_lo, t_hi = _get_substring_bounds(t)
                    vcount = _target_value_count(t)
                    if not tname:
                        if isinstance(t, dict) and t.get("__type__") == "ImpliedDo" and (isinstance(t.get("body"), list) or (isinstance(t.get("body"), dict) and t["body"].get("__type__") in ("ImpliedDo", "FunctionCall"))):
                            expanded = self._expand_implied_do_target(t)
                            n_consume = len(expanded)
                            if n_consume > 0 and vi + n_consume <= len(values):
                                for j in range(n_consume):
                                    ve = self._convert_expr(values[vi + j]) if isinstance(values[vi + j], dict) else None
                                    if ve is not None:
                                        pairs.append(HirDataPair(target=expanded[j], value=ve))
                            vi += n_consume
                            continue
                        vi += vcount
                        continue
                    if isinstance(t, dict) and t.get("__type__") == "ImpliedDo":
                        arr_name = t.get("body", {}).get("name", "").lower() if isinstance(t.get("body"), dict) else ""
                        if arr_name and vcount > 1 and vi + vcount <= len(values):
                            start_val = t.get("start", {}).get("value", 1) if isinstance(t.get("start"), dict) else 1
                            step_val = t.get("step", {}).get("value", 1) if isinstance(t.get("step"), dict) else 1
                            for j in range(vcount):
                                ve = self._convert_expr(values[vi + j]) if isinstance(values[vi + j], dict) else None
                                if ve is not None:
                                    idx = int(start_val) + j * int(step_val) if isinstance(start_val, int) else j + 1
                                    pairs.append(HirDataPair(target=f"{arr_name}({idx})", value=ve))
                            vi += vcount
                            continue
                    # Single target — consume 1 value, or all remaining for last bare identifier
                    if ti == len(targets) - 1 and vi < len(values):
                        remaining = [self._convert_expr(v) for v in values[vi:]
                                     if isinstance(v, dict) and self._convert_expr(v) is not None]
                        is_bare_ident = not (isinstance(t, dict) and t.get("__type__") in ("ArrayRef",))
                        if len(remaining) > 1 and is_bare_ident:
                            ve = remaining[0]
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
            if pairs:
                return HirDataStmt(pairs=pairs, label=label)
            return None

        # ── Equivalence ──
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

        # ── UseStmt ──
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

        # ── Declaration ──
        if tt == "Declaration":
            return self._convert_declaration(node, label)

        # ── Structure / Type declaration ──
        if tt in ("TypeDeclaration", "StructureDeclaration"):
            from src.hir.nodes import HirStructureDef, HirStructureMember
            name = node.get("name", "").lower()
            members = []
            for m in node.get("members", []):
                if isinstance(m, dict):
                    members.append(HirStructureMember(
                        name=m.get("name", "").lower(),
                        var_type=m.get("var_type", "INTEGER"),
                        kind=m.get("kind", 0),
                        char_len=m.get("char_len", 0),
                        dimension=m.get("dimension", []),
                        initial_value=m.get("initial_value"),
                        is_pointer=m.get("is_pointer", False),
                    ))
            return HirStructureDef(name=name, members=members, label=label)

        # ── Interface block ──
        if tt == "InterfaceBlock":
            from src.hir.nodes import HirInterfaceBlock
            name = node.get("name", "").lower()
            procs = [p.lower() for p in node.get("procedures", [])]
            return HirInterfaceBlock(name=name, procedures=procs, label=label)

        # ── Unsupported / pass-through ──
        return None

    def _convert_declaration(self, node: dict, label: int) -> Optional[HirDeclaration]:
        """Convert a Declaration dict node to HirDeclaration."""
        from src.hir.nodes import HirDeclaration, HirSymbol
        var_type = node.get("var_type", "")

        # Skip standalone DIMENSION/empty-type declarations — handled by SymbolCollectorPass.
        # But function params with DIMENSION need a HirDeclaration so lowering creates CppVarDecls.
        # Also emit HirDeclaration for non-param DIMENSION if variables have dimensions
        # (so downstream passes can see array declarations like SUBR(2), AIJ(4)).
        if not var_type:
            has_dims = any(vi.get("dimension", []) if isinstance(vi, dict) else False
                          for vi in node.get("variables", []))
            if not has_dims:
                return None
            var_type = "DIMENSION"

        # Normalize CHARACTER*(*) length: "*" → -1
        raw_length = node.get("length", 0)
        if var_type.upper() == "CHARACTER" and raw_length == "*":
            raw_length = -1
        # Also check variable-level char_len: CHARACTER s*(*) sets char_len=-1 on
        # each variable but declaration length may stay 0.
        if raw_length != -1 and var_type.upper() == "CHARACTER":
            for vi in node.get("variables", []):
                if isinstance(vi, dict) and vi.get("char_len", 0) == -1:
                    raw_length = -1
                    break

        # Meta statements (PARAMETER / COMMON / DIMENSION / SAVE / EXTERNAL /
        # NAMELIST / IMPLICIT) carry a keyword, not a Fortran type — classify
        # ONCE here; both the HirDeclaration and its HirSymbols read it
        # (flang R802: these are attr-spec statements).
        vt_upper = var_type.upper()
        is_meta = vt_upper in (
            "DIMENSION", "SAVE", "EXTERNAL", "NAMELIST", "PARAMETER",
            "COMMON", "IMPLICIT", "",
        )

        decl = HirDeclaration(
            var_type=var_type,
            kind=node.get("kind", 0),
            length=raw_length,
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
            dims = []
            for d in vi.get("dimension", []):
                if isinstance(d, list):
                    lo = None
                    hi = None
                    raw = ""
                    if len(d) == 1:
                        # Fortran DIMENSION A(N) or A(*) — single extent or assumed-size
                        hi = d[0] if isinstance(d[0], int) else None
                        raw = str(d[0]).lower() if isinstance(d[0], str) and hi is None else ""
                        if hi is None and raw and raw in self._param_values:
                            hi = int(self._param_values[raw])
                            raw = ""
                    else:
                        # Fortran DIMENSION A(lo:hi) — explicit bounds
                        lo = d[0] if isinstance(d[0], int) else None
                        hi = d[-1] if isinstance(d[-1], int) else None
                        raw = d[-1] if isinstance(d[-1], str) and hi is None else ""
                        if lo is None and isinstance(d[0], str) and d[0].lower() in self._param_values:
                            lo = int(self._param_values[d[0].lower()])
                        if hi is None and raw and raw in self._param_values:
                            hi = int(self._param_values[raw])
                            raw = ""
                    if lo is None and hi is None and raw:
                        dims.append(HirDim(dim_expr=raw.lower()))
                    else:
                        dims.append(HirDim(lower=lo, upper=hi, dim_expr=raw.lower() if raw else ""))
                elif isinstance(d, int):
                    dims.append(HirDim(lower=None, upper=d))
                else:
                    raw_dim = str(d).lower() if isinstance(d, str) else ""
                    if raw_dim and raw_dim in self._param_values:
                        dims.append(HirDim(lower=None, upper=int(self._param_values[raw_dim])))
                    else:
                        dims.append(HirDim(dim_expr=raw_dim))

            # Resolve initial value
            init_val = None
            raw_init = vi.get("initial_value")
            if raw_init is not None:
                init_val = self._convert_expr(raw_init)

            cpp_type = None
            if vt_upper == "CHARACTER":
                cl = vi.get("char_len", 0) or node.get("length", 0)
                if cl == 0:
                    cl = 1  # bare CHARACTER → character*1
                if cl > 0:
                    cpp_type = CppStringType(length=cl)
            elif vt_upper and not is_meta:
                from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
                from src.ast_nodes import FortranType
                flags = TypeMappingFlags(
                    int_width=self._ctx.int_width,
                    real_width=self._ctx.real_width,
                    compiler=self._ctx.fortran_compiler,
                )
                kind = node.get("kind", 0) or vi.get("kind", 0)
                raw_length = node.get("length", 0)
                ft_obj = FortranType.from_decl(var_type, kind, raw_length,
                                               vi.get("dimension", []))
                cpp_type = fortran_to_cpp_type(ft_obj, flags)

            decl.variables.append(HirSymbol(
                name=vname,
                cpp_name=vname,
                cpp_type=cpp_type,
                fortran_type="" if is_meta else vi.get("type", var_type),
                is_array=len(dims) > 0,
                dimensions=dims,
                init_value=init_val,
                is_common=var_type.upper() == "COMMON",
            ))

        return decl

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

    def _convert_expr(self, node) -> Optional[HirExpr]:
        if node is None:
            return None
        if not isinstance(node, dict):
            # Already a literal value
            if isinstance(node, (int, float)):
                return HirLiteral(value=node, lit_type="INTEGER")
            if isinstance(node, str):
                return HirLiteral(value=node, lit_type="CHARACTER")
            return None

        tt = node.get("__type__", "")

        if tt == "Literal":
            lit_type = node.get("lit_type", "INTEGER")
            value = node.get("value")
            if lit_type in ("COMPLEX", "DOUBLE_COMPLEX") and isinstance(value, list):
                converted = []
                for v in value:
                    if isinstance(v, str):
                        converted.append(HirVariable(name=v.lower()))
                    else:
                        converted.append(self._convert_expr(v))
                value = converted
            return HirLiteral(
                value=value,
                lit_type=lit_type,
            )

        if tt == "Identifier":
            return HirVariable(name=node.get("name", "").lower())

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
            raw_indices = node.get("indices", [])
            # Detect range/slice: indices[i] is a list → a(1:2) style
            if raw_indices and isinstance(raw_indices[0], list):
                # Single range with 1D array or CHARACTER var → substring/slice
                if len(raw_indices) == 1:
                    range_pair = raw_indices[0]
                    name = node.get("name", "").lower()
                    # Fortran section shorthand: a(1,:) → parser emits [[Literal(1), None]]
                    # (single range with start=scalar, end=None).  For known arrays, expand
                    # to proper multi-dim HirArrayRef: [scalar, [None, None]].
                    if (name in self._known_arrays
                            and range_pair[0] is not None
                            and range_pair[1] is None):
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
                conv_indices = []
                for idx in raw_indices:
                    if isinstance(idx, list):
                        # Range: emit as list of HirExpr
                        conv_indices.append([self._convert_expr(i) for i in idx])
                    else:
                        conv_indices.append(self._convert_expr(idx))
                return HirArrayRef(
                    name=node.get("name", "").lower(),
                    indices=conv_indices,
                )
            # Mixed scalar + range: e.g. a(1, 1:36) where indices = [1, [1, 36]]
            # raw_indices[0] is a scalar, but some raw_indices[i] is a list (range)
            has_any_range = any(isinstance(i, list) for i in raw_indices)
            if has_any_range:
                conv_indices = []
                for idx in raw_indices:
                    if isinstance(idx, list):
                        conv_indices.append([self._convert_expr(i) for i in idx])
                    else:
                        conv_indices.append(self._convert_expr(idx))
                return HirArrayRef(
                    name=node.get("name", "").lower(),
                    indices=conv_indices,
                )
            return HirArrayRef(
                name=node.get("name", "").lower(),
                indices=[self._convert_expr(i) for i in raw_indices],
            )

        if tt == "FunctionCall":
            raw_name = node.get("name", "")
            # Check if this is actually an array reference (not a function call)
            if raw_name.lower() in self._known_arrays:
                raw_indices = node.get("args", [])
                return HirArrayRef(
                    name=raw_name.lower(),
                    indices=[self._convert_expr(a) for a in raw_indices],
                )
            from src.ast_nodes import INTRINSIC_NAMES
            # If the name shadows an intrinsic via a statement function definition,
            # do NOT mark it as intrinsic — the statement function takes precedence.
            is_intrin = node.get("is_intrinsic", False)
            if raw_name.lower() not in self._unit_stmt_funcs:
                is_intrin = is_intrin or raw_name.upper() in INTRINSIC_NAMES
            return HirFunctionCall(
                name=raw_name.lower(),
                args=[HirCallArg(expr=self._convert_expr(a)) for a in node.get("args", [])],
                is_intrinsic=is_intrin,
            )

        if tt == "MemberAccess":
            return HirMemberAccess(
                target=self._convert_expr(node.get("target")),
                member=node.get("member", "").lower(),
            )

        if tt == "MemberArrayRef":
            # Derived type member + array subscript: s%flags(1) → s.flags[0]
            target_name = node.get("target_name", "").lower()
            member = node.get("member", "").lower()
            name = f"{target_name}.{member}"
            raw_indices = node.get("indices", [])
            # Detect range/slice: indices[i] is a list → items(1:2) style
            if raw_indices and isinstance(raw_indices[0], list):
                if len(raw_indices) == 1:
                    range_pair = raw_indices[0]
                    start = self._convert_expr(range_pair[0]) if len(range_pair) > 0 else None
                    end = self._convert_expr(range_pair[1]) if len(range_pair) > 1 else None
                    return HirSubstringRef(name=name, start=start, end=end)
                conv_indices = []
                for idx in raw_indices:
                    if isinstance(idx, list):
                        conv_indices.append([self._convert_expr(i) for i in idx])
                    else:
                        conv_indices.append(self._convert_expr(idx))
                return HirArrayRef(name=name, indices=conv_indices)
            has_any_range = any(isinstance(i, list) for i in raw_indices)
            if has_any_range:
                conv_indices = []
                for idx in raw_indices:
                    if isinstance(idx, list):
                        conv_indices.append([self._convert_expr(i) for i in idx])
                    else:
                        conv_indices.append(self._convert_expr(idx))
                return HirArrayRef(name=name, indices=conv_indices)
            return HirArrayRef(
                name=name,
                indices=[self._convert_expr(i) for i in raw_indices],
            )

        if tt == "ImpliedDo":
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

        if tt == "ArrayConstructor":
            return HirArrayConstructor(
                elements=[self._convert_expr(e) for e in node.get("values", [])],
            )

        if tt == "SubstringRef":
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

        return None