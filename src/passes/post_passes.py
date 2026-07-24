"""
Post-lowering passes — run after the transformer produces CppIR.

- SaveParamPass:     register SAVE and PARAMETER attributes in symtab
- ParamCollectPass:  collect PARAMETER values for file-scope constants
- BlockDataGenPass:  generate BlockData constructor functions
"""

from __future__ import annotations
from typing import Dict, List, Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.cpp_ir.cpp_types import CppType, CppFundamentalType
from src.cpp_ir.nodes import (
    CppFunction, CppGlobalVar, CppVarDecl, CppExprStmt,
    CppIf,
)
from src.cpp_ir.cpp_types import CppFundamentalType as CFType
from src.cpp_ir.expressions import CppRawExpr
from src.type_mapping import TypeMappingFlags


# ═══════════════════════════════════════════════════════════════════
# SaveParamPass
# ═══════════════════════════════════════════════════════════════════

class SaveParamPass(Pass):
    """Register SAVE and PARAMETER attributes from declarations.

    Walks all units to find SAVE and PARAMETER declarations and
    marks corresponding symbols in ctx.global_symbols.

    Populates nothing — modifies ctx.global_symbols in-place.
    """

    name = "save-param"
    description = "Register SAVE and PARAMETER symbol attributes"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan(unit, ctx)

        return PassResult.success(input_data)

    def _scan(self, unit: dict, ctx: PassContext):
        body = unit.get("body", [])
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "Declaration":
                continue
            vt = stmt.get("var_type", "")
            if vt == "SAVE":
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if vname and vname in ctx.global_symbols:
                        ctx.global_symbols[vname].is_save = True
            elif vt == "PARAMETER":
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if vname and vname in ctx.global_symbols:
                        ctx.global_symbols[vname].is_parameter = True

        for child in unit.get("contains", []):
            self._scan(child, ctx)


# ═══════════════════════════════════════════════════════════════════
# ParamCollectPass  
# ═══════════════════════════════════════════════════════════════════

class ParamCollectPass(Pass):
    """Collect PARAMETER constants for file-scope emission.

    Runs after lowering.  Reads parse_result to collect PARAMETER
    declarations with resolved values.

    Populates ``ctx.param_globals``:
        List of (name, cpp_type, init_value) tuples.
    """

    name = "param-collect"
    description = "Collect PARAMETER constants for file-scope emission"
    input_type = dict
    output_type = dict

    def __init__(self):
        self._param_values = {}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        result = []
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width)
        self._param_values = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan_unit(unit, result, flags, ctx)

        ctx.param_globals = result
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, result: list, flags: TypeMappingFlags, ctx: PassContext = None):
        body = unit.get("body", [])
        # Collect known PARAMETER simple values first
        for stmt in body:
            if not isinstance(stmt, dict): continue
            if stmt.get("__type__") != "Declaration": continue
            if stmt.get("var_type") != "PARAMETER": continue
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                init_val = vi.get("initial_value")
                if vname and isinstance(init_val, dict) and init_val.get("__type__") == "Literal" and init_val.get("lit_type") == "INTEGER":
                    self._param_values[vname] = init_val.get("value", 0)
        # Second pass: collect all PARAMETER values (with expression resolution)
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "Declaration":
                continue
            if stmt.get("var_type") != "PARAMETER":
                continue

            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                init_val = vi.get("initial_value")
                if not vname or init_val is None:
                    continue
                init_str = self._resolve_init(init_val, flags)

                # Use pre-resolved type from global_symbols
                sym = ctx.global_symbols.get(vname) if ctx else None
                if sym and sym.cpp_type:
                    cpp_type = sym.cpp_type
                else:
                    # Fallback: derive from PARAMETER metadata
                    ft = vi.get("type", "INTEGER")
                    cl = vi.get("char_len", 0) or stmt.get("length", 1)
                    from src.cpp_ir.cpp_types import CppStringType
                    from src.type_mapping import fortran_to_cpp_type
                    from src.ast_nodes import FortranType
                    if ft == "CHARACTER" and cl > 0:
                        cpp_type = CppStringType(length=cl)
                    elif ft == "CHARACTER":
                        cpp_type = CppFundamentalType("char", 1)
                    else:
                        ft_obj = FortranType.from_decl(ft if ft not in ("PARAMETER",) else "INTEGER", stmt.get("kind", 0), cl)
                        cpp_type = fortran_to_cpp_type(ft_obj, flags)

                result.append((vname, cpp_type, init_str))

        for child in unit.get("contains", []):
            self._scan_unit(child, result, flags, ctx)

    @staticmethod
    def _fortran_char_to_cpp(s: str) -> str:
        """Convert a Fortran CHARACTER literal value to a C++ string literal.

        Handles Fortran escaping: '' → ' inside single-quoted strings,
        and "" → " inside double-quoted strings. Backslash is literal in Fortran.
        """
        if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
            quote = s[0]
            s = s[1:-1]
            # Fold doubled quotes: '' → '  or  "" → "
            s = s.replace(quote * 2, quote)
        # Escape for C++: literal backslash → \\, double-quote → \"
        s = s.replace("\\", "\\\\").replace('"', '\\"')
        return s

    def _resolve_init(self, init_val, flags) -> str:
        if isinstance(init_val, dict):
            tt = init_val.get("__type__", "")
            lit_type = init_val.get("lit_type", "INTEGER")
            value = init_val.get("value", "")
            if tt == "Identifier":
                name = init_val.get("name", "").lower()
                if name in self._param_values:
                    return str(self._param_values[name])
                return "0"
            if tt == "BinaryOp":
                left = init_val.get("left", {})
                right = init_val.get("right", {})
                op = init_val.get("op", "").strip()
                lv = self._resolve_init(left, flags)
                rv = self._resolve_init(right, flags)
                try:
                    li = int(lv)
                    ri = int(rv)
                    if op == "+": return str(li + ri)
                    if op == "-": return str(li - ri)
                    if op == "*": return str(li * ri)
                    if op == "/": return str(li // ri) if ri != 0 else ""
                except (ValueError, TypeError):
                    pass
                return ""
            if lit_type in ("REAL", "DOUBLE"):
                v = str(value)
                if "." not in v and "e" not in v.lower():
                    v += ".0"
                return v
            if lit_type == "LOGICAL":
                return "true" if str(value).upper() in (".TRUE.", ".T.", "TRUE") else "false"
            if lit_type == "CHARACTER":
                return f'"{self._fortran_char_to_cpp(str(value))}"'
            return str(value)
        return str(init_val)


# ═══════════════════════════════════════════════════════════════════
# BlockDataGenPass
# ═══════════════════════════════════════════════════════════════════

class BlockDataGenPass(Pass):
    """Generate BlockData constructor CppIR functions.

    Reads ctx.blockdata_inits (from BlockDataPass) and produces
    constructor functions stored in ctx.blockdata_constructors.
    """

    name = "blockdata-gen"
    description = "Generate BlockData constructor functions"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        inits = getattr(ctx, 'blockdata_inits', []) or []
        constructors = []

        for bd in inits:
            cname = bd.get("common_name", "")
            vars_list = bd.get("vars", [])
            data_inits = bd.get("inits", {})

            if not data_inits or not cname:
                continue

            # Compute offsets
            offsets = {}
            offset = 0
            for vname, vtype, vdims in vars_list:
                elem_size = self._type_size(vtype)
                if vdims:
                    arr_size = 1
                    for d in vdims:
                        if isinstance(d, list):
                            lo, hi = d[0], d[-1] if len(d) >= 2 else (1, d[0])
                            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                                arr_size *= (int(hi) - int(lo) + 1)
                        elif isinstance(d, (int, float)):
                            arr_size *= int(d)
                    var_size = arr_size * elem_size
                else:
                    var_size = elem_size
                offsets[vname] = offset
                offset += var_size

            cb_sym = f"{cname}_"
            init_stmts = []
            for var_name, init_val in data_inits.items():
                var_offset = offsets.get(var_name.lower(), 0)
                cpp_type_str = "f2c_integer"
                for vn, vt, _ in vars_list:
                    if vn == var_name.lower():
                        cpp_type_str = self._cpp_type(vt)
                        break
                init_stmts.append(
                    CppExprStmt(expr_obj=CppRawExpr(
                        text=f"*reinterpret_cast<{cpp_type_str}*>({cb_sym} + {var_offset}) = {init_val}"))
                )

            if init_stmts:
                guard = "_f2c_comdata_init"
                body = [CppVarDecl(name=guard, type=CppFundamentalType("bool", 1),
                                    init="false", is_static=True)]
                body.append(CppIf(cond_obj=CppRawExpr(text=f"!{guard}"),
                                  then_body=init_stmts))
                body.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{guard} = true")))

                constructors.append(CppFunction(
                    name="_f2c_blockdata_init",
                    return_type=CppFundamentalType("void", 0),
                    params=[],
                    body=body,
                    comment="BLOCK DATA initialization",
                    is_constructor=True,
                ))

        ctx.blockdata_constructors = constructors
        return PassResult.success(input_data)

    @staticmethod
    def _type_size(ftype: str) -> int:
        if ftype in ("INTEGER", "LOGICAL"): return 4
        if ftype in ("REAL",): return 4
        if ftype in ("DOUBLE PRECISION",): return 8
        if ftype in ("COMPLEX",): return 8
        return 4

    @staticmethod
    def _cpp_type(ftype: str) -> str:
        if ftype == "INTEGER": return "f2c_integer"
        if ftype == "REAL": return "f2c_real"
        if ftype in ("DOUBLE PRECISION",): return "f2c_double"
        if ftype == "COMPLEX": return "f2c_complex"
        if ftype == "LOGICAL": return "f2c_logical"
        return "f2c_integer"