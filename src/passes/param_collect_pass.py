"""
ParamCollectPass — collect PARAMETER constants for file-scope emission.

Populates ``ctx.param_globals``: List of (name, cpp_type, init_value) tuples.
Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import List, Optional, Any
import re

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.cpp_ir.cpp_types import CppType, CppFundamentalType, CppArrayType, CppStringType
from src.type_mapping import TypeMappingFlags, fortran_to_cpp_type
from src.ast_nodes import FortranType
from src.hir.nodes import (
    HirDeclaration, HirLiteral, HirVariable, HirBinaryOp,
    HirUnaryOp, HirFunctionCall,
)


class ParamCollectPass(Pass):
    """Collect PARAMETER constants for file-scope emission."""

    name = "param-collect"
    description = "Collect PARAMETER constants for file-scope emission"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"param_globals", "param_def_source"}

    def __init__(self):
        self._param_values = {}
        self._param_def_source: Dict[str, str] = {}
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        result = []
        seen = set()
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)
        self._param_values = {}

        for hu in ctx.hir_units:
            ctx.global_symbols.set_current_unit(hu.name.lower())
            self._scan_hir_unit(hu, result, flags, ctx, seen)
        ctx.global_symbols.set_current_unit(None)

        ctx.param_globals = result
        ctx.param_def_source = self._param_def_source
        return PassResult.success(input_data, diagnostics=self._dc)

    def _scan_hir_unit(self, hu, result: list, flags: TypeMappingFlags,
                        ctx: PassContext = None, seen: set = None):
        if seen is None:
            seen = set()
        body = hu.body

        # First pass: collect simple integer PARAMETER values
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type != "PARAMETER" and "PARAMETER" not in [a.upper() for a in stmt.attributes]:
                continue
            for sym in stmt.variables:
                vname = sym.name.lower()
                init_expr = sym.init_value
                if vname and init_expr is not None:
                    if isinstance(init_expr, HirLiteral) and init_expr.lit_type == "INTEGER":
                        self._param_values[vname] = init_expr.value

        # Second pass: collect all PARAMETER values with full expression resolution
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type != "PARAMETER" and "PARAMETER" not in [a.upper() for a in stmt.attributes]:
                continue

            for sym in stmt.variables:
                vname = sym.name.lower()
                init_expr = sym.init_value
                if not vname or init_expr is None:
                    continue
                if vname in seen:
                    continue
                seen.add(vname)

                # Determine target cpp_type
                gs_sym = ctx.global_symbols.get(vname) if ctx else None
                if gs_sym and gs_sym.cpp_type:
                    cpp_type = gs_sym.cpp_type
                else:
                    ft = sym.fortran_type or "INTEGER"
                    from src.ast_nodes import FortranType
                    if ft.startswith("CHARACTER"):
                        cl = 0
                        if isinstance(sym.cpp_type, CppStringType):
                            cl = sym.cpp_type.length
                        cpp_type = CppStringType(length=cl) if cl > 0 else CppFundamentalType("char", 1)
                    else:
                        ft_obj = FortranType.from_decl(ft, stmt.kind, 0)
                        cpp_type = fortran_to_cpp_type(ft_obj, flags)

                init_str = self._resolve_hir_expr(init_expr, flags, cpp_type)

                if init_str:
                    self._param_values[vname] = init_str
                result.append((vname, cpp_type, init_str))
                src_file = getattr(hu, 'source_file', None)
                if src_file and vname not in self._param_def_source:
                    self._param_def_source[vname] = src_file

        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(child, result, flags, ctx, seen)

    @staticmethod
    def _fortran_char_to_cpp(s: str) -> str:
        if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
            quote = s[0]
            s = s[1:-1]
            s = s.replace(quote * 2, quote)
        s = s.replace("\\", "\\\\").replace('"', '\\"')
        return s

    def _has_non_constexpr_dep(self, expr) -> bool:
        if expr is None:
            return False
        if isinstance(expr, HirVariable):
            name = expr.name.lower()
            return name not in self._param_values
        if isinstance(expr, HirBinaryOp):
            return self._has_non_constexpr_dep(expr.left) or self._has_non_constexpr_dep(expr.right)
        if isinstance(expr, HirUnaryOp):
            return self._has_non_constexpr_dep(expr.operand)
        return False

    def _resolve_hir_expr(self, expr, flags, target_cpp_type: Optional[Any] = None) -> str:
        """Resolve a PARAMETER initializer expression to a C++ literal string.

        Operates on HIR expression nodes, not raw AST dicts.
        """
        if expr is None:
            return ""

        # HirLiteral
        if isinstance(expr, HirLiteral):
            lit_type = expr.lit_type
            value = expr.value
            if lit_type in ("INTEGER",):
                return str(value)
            if lit_type in ("REAL", "DOUBLE"):
                v = str(value)
                if "." not in v and "e" not in v.lower():
                    v += ".0"
                return v
            if lit_type == "LOGICAL":
                sv = str(value).upper()
                return "true" if sv in (".TRUE.", ".T.", "TRUE") else "false"
            if lit_type == "CHARACTER":
                return f'"{self._fortran_char_to_cpp(str(value))}"'
            if lit_type == "HOLLERITH":
                h_str = str(value)
                m = re.match(r'(\d+)[Hh](.*)', h_str)
                if m:
                    count = int(m.group(1))
                    chars = m.group(2)[:count]
                    chars = chars.replace("\\", "\\\\").replace('"', '\\"')
                    template_type = "f2c_integer"
                    if target_cpp_type is not None:
                        ct = target_cpp_type
                        if isinstance(ct, CppArrayType):
                            ct = ct.element_type
                        if isinstance(ct, CppFundamentalType) and ct.name:
                            template_type = ct.name
                    return f'f2c::hollerith<{template_type}>("{chars}")'
                return str(value)
            if lit_type == "COMPLEX":
                if isinstance(value, (list, tuple)) and len(value) >= 2:
                    re_str = self._resolve_hir_expr(value[0], flags)
                    im_str = self._resolve_hir_expr(value[1], flags)
                    if re_str and im_str:
                        return f"f2c_complex{{{re_str}, {im_str}}}"
                return str(value)
            return str(value)

        # HirVariable — reference to another PARAMETER
        if isinstance(expr, HirVariable):
            name = expr.name.lower()
            if name in self._param_values:
                val = self._param_values[name]
                if val is not None:
                    return str(val)
                return name
            return ""

        # HirBinaryOp
        if isinstance(expr, HirBinaryOp):
            if self._has_non_constexpr_dep(expr):
                return ""
            op = expr.op.strip()
            left = expr.left
            right = expr.right
            lv = self._resolve_hir_expr(left, flags)
            rv = self._resolve_hir_expr(right, flags)
            try:
                li = int(lv); ri = int(rv)
                if op == "+": return str(li + ri)
                if op == "-": return str(li - ri)
                if op == "*": return str(li * ri)
                if op == "/": return str(li // ri) if ri != 0 else ""
                if op == "**": return str(li ** ri) if ri >= 0 else ""
            except (ValueError, TypeError):
                pass
            try:
                lf = float(lv); rf = float(rv)
                if op == "+": return str(lf + rf)
                if op == "-": return str(lf - rf)
                if op == "*": return str(lf * rf)
                if op == "/": return str(lf / rf)
                if op == "**": return str(lf ** rf)
            except (ValueError, TypeError):
                pass
            return ""

        # HirUnaryOp
        if isinstance(expr, HirUnaryOp):
            op = expr.op.strip()
            operand = expr.operand
            ov = self._resolve_hir_expr(operand, flags)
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

        # HirFunctionCall — intrinsic function in PARAMETER expression
        if isinstance(expr, HirFunctionCall):
            name = expr.name.upper()
            from src.intrinsics import FORTRAN_INTRINSIC_TO_C
            c_name = FORTRAN_INTRINSIC_TO_C.get(name)
            if c_name:
                resolved_args = [self._resolve_hir_expr(a, flags) if not isinstance(a, HirLiteral) else self._resolve_hir_expr(a, flags)
                                for a in expr.args]
                # Handle HirCallArg wrappers
                raw_args = []
                for a in expr.args:
                    inner = getattr(a, 'expr', a)
                    raw_args.append(self._resolve_hir_expr(inner, flags))
                if all(raw_args):
                    return f"{c_name}({', '.join(raw_args)})"
            return ""

        # Fallback
        return ""

    def _resolve_init(self, init_val, flags, target_cpp_type: Optional[Any] = None) -> str:
        """Legacy fallback for raw dict AST nodes — delegates to HIR resolver.

        Only reached if a pass before us has not yet converted to HIR.
        """
        # Check if this is actually a HIR expression passed by mistake
        from src.hir.nodes import HirExpr as _HirExpr
        if isinstance(init_val, _HirExpr):
            return self._resolve_hir_expr(init_val, flags, target_cpp_type)
        return ""
