"""
ParamCollectPass — collect PARAMETER constants for file-scope emission.

Populates ``ctx.param_globals``: List of (name, cpp_type, init_value) tuples.
"""

from __future__ import annotations
from typing import List, Optional
import re

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import CppType, CppFundamentalType, CppArrayType
from src.type_mapping import TypeMappingFlags


class ParamCollectPass(Pass):
    """Collect PARAMETER constants for file-scope emission."""

    name = "param-collect"
    description = "Collect PARAMETER constants for file-scope emission"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {"param_globals"}

    def __init__(self):
        self._param_values = {}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        result = []
        seen = set()  # deduplicate param names across units
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width)
        self._param_values = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan_unit(unit, result, flags, ctx, seen)

        ctx.param_globals = result
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, result: list, flags: TypeMappingFlags, ctx: PassContext = None, seen: set = None):
        if seen is None:
            seen = set()
        body = unit.get("body", [])
        def _is_param(stmt):
            return ("PARAMETER" in [a.upper() for a in stmt.get("attributes", [])]
                    or stmt.get("var_type") == "PARAMETER")

        # Collect known PARAMETER simple values first
        for stmt in body:
            if not isinstance(stmt, dict): continue
            if stmt.get("__type__") != "Declaration": continue
            if not _is_param(stmt): continue
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                init_val = vi.get("initial_value")
                if vname and isinstance(init_val, dict):
                    vt = init_val.get("__type__", "")
                    if vt == "Literal" and init_val.get("lit_type") == "INTEGER":
                        self._param_values[vname] = init_val.get("value", 0)
                    elif vt == "FunctionCall":
                        self._param_values[vname] = None  # known but can't arithmetic-eval
        # Second pass: collect all PARAMETER values (with expression resolution)
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "Declaration":
                continue
            if not _is_param(stmt):
                continue

            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                init_val = vi.get("initial_value")
                if not vname or init_val is None:
                    continue
                # Skip duplicate PARAMETER names (same name in multiple units)
                if vname in seen:
                    continue
                seen.add(vname)

                # Determine target cpp_type FIRST (needed for HOLLERITH handling)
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

                init_str = self._resolve_init(init_val, flags, cpp_type)

                if init_str:
                    self._param_values[vname] = init_str
                result.append((vname, cpp_type, init_str))

        for child in unit.get("contains", []):
            self._scan_unit(child, result, flags, ctx, seen)

    @staticmethod
    def _fortran_char_to_cpp(s: str) -> str:
        """Convert a Fortran CHARACTER literal to a C++ string literal."""
        if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
            quote = s[0]
            s = s[1:-1]
            s = s.replace(quote * 2, quote)
        s = s.replace("\\", "\\\\").replace('"', '\\"')
        return s

    def _has_non_constexpr_dep(self, node) -> bool:
        """Check if an expression node depends on non-PARAMETER variables."""
        if not isinstance(node, dict):
            return False
        tt = node.get("__type__", "")
        if tt == "Identifier":
            name = node.get("name", "").lower()
            return name not in self._param_values
        if tt == "BinaryOp":
            left = node.get("left", {})
            right = node.get("right", {})
            return self._has_non_constexpr_dep(left) or self._has_non_constexpr_dep(right)
        if tt == "UnaryOp":
            return self._has_non_constexpr_dep(node.get("operand", {}))
        return False

    def _resolve_init(self, init_val, flags, target_cpp_type: Optional[Any] = None) -> str:
        if isinstance(init_val, dict):
            tt = init_val.get("__type__", "")
            lit_type = init_val.get("lit_type", "INTEGER")
            value = init_val.get("value", "")
            if tt == "Identifier":
                name = init_val.get("name", "").lower()
                if name in self._param_values:
                    val = self._param_values[name]
                    if val is not None:
                        return str(val)
                    return name  # known PARAMETER with function-call value — reference file-scope global
                return ""  # unknown reference — leave empty
            if tt == "BinaryOp":
                left = init_val.get("left", {})
                right = init_val.get("right", {})
                op = init_val.get("op", "").strip()
                # Check for non-constexpr dependency first
                if self._has_non_constexpr_dep(init_val):
                    return ""
                lv = self._resolve_init(left, flags)
                rv = self._resolve_init(right, flags)
                try:
                    li = int(lv)
                    ri = int(rv)
                    if op == "+": return str(li + ri)
                    if op == "-": return str(li - ri)
                    if op == "*": return str(li * ri)
                    if op == "/": return str(li // ri) if ri != 0 else ""
                    if op == "**": return str(li ** ri) if ri >= 0 else ""
                except (ValueError, TypeError):
                    pass
                try:
                    lf = float(lv)
                    rf = float(rv)
                    if op == "+": return str(lf + rf)
                    if op == "-": return str(lf - rf)
                    if op == "*": return str(lf * rf)
                    if op == "/": return str(lf / rf)
                    if op == "**": return str(lf ** rf)
                except (ValueError, TypeError):
                    pass
                return ""
            if tt == "UnaryOp":
                op = init_val.get("op", "").strip()
                operand = init_val.get("operand", {})
                ov = self._resolve_init(operand, flags)
                try:
                    oi = int(ov)
                    if op == "-": return str(-oi)
                    if op == "+": return str(oi)
                except (ValueError, TypeError):
                    pass
                try:
                    of = float(ov)
                    if op == "-": return str(-of)
                    if op == "+": return str(of)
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
            if lit_type == "HOLLERITH":
                # HOLLERITH → f2c::hollerith<T>("text")
                h_str = str(value)
                m = re.match(r'(\d+)[Hh](.*)', h_str)
                if m:
                    count = int(m.group(1))
                    chars = m.group(2)[:count]
                    chars = chars.replace("\\", "\\\\").replace('"', '\\"')
                    # Determine template type from target variable's cpp_type
                    template_type = "f2c_integer"
                    if target_cpp_type is not None:
                        ct = target_cpp_type
                        if isinstance(ct, CppArrayType):
                            ct = ct.element_type
                        if isinstance(ct, CppFundamentalType) and ct.name:
                            template_type = ct.name
                    return f'f2c::hollerith<{template_type}>("{chars}")'
                return str(value)
            if tt == "FunctionCall":
                name = init_val.get("name", "").upper()
                from src.intrinsics import FORTRAN_INTRINSIC_TO_C
                c_name = FORTRAN_INTRINSIC_TO_C.get(name)
                if c_name:
                    args = init_val.get("args", [])
                    resolved_args = [self._resolve_init(a, flags) for a in args]
                    if all(resolved_args):
                        return f"{c_name}({', '.join(resolved_args)})"
                return ""
            if lit_type == "COMPLEX":
                if isinstance(value, list) and len(value) >= 2:
                    re_str = self._resolve_init(value[0], flags)
                    im_str = self._resolve_init(value[1], flags)
                    if re_str and im_str:
                        return f"f2c_complex{{{re_str}, {im_str}}}"
                return str(value)
            return str(value)
        return str(init_val)
