"""
ParamCollectPass — collect PARAMETER constants for file-scope emission.

Populates ``ctx.param_globals``: List of (name, cpp_type, init_value,
source_file) tuples.  Reads from ``ctx.hir_units`` (HIR) instead of the
raw AST dict.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any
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
    produces: Set[str] = {"param_globals"}

    def __init__(self) -> None:
        self._param_values = {}
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        result = []
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)
        self._param_values = {}

        # A PARAMETER is a program-unit-scoped compile-time constant: a
        # same-named PARAMETER in a DIFFERENT file is an independent entity
        # (Fortran emits no link-time symbol for a named constant; cross-unit
        # module PARAMETERs are inlined at their use sites — ModuleUsePass).
        # Deduplicate per source file only, so every file keeps its OWN
        # declarations instead of merging them into one project-wide symbol
        # (gap_char_param_global_ref).
        seen_by_file: Dict[str, set] = {}
        for hu in ctx.hir_units:
            ctx.global_symbols.set_current_unit(hu.name.lower())
            self._scan_hir_unit(hu, result, flags, ctx, seen_by_file)
        ctx.global_symbols.set_current_unit(None)

        ctx.param_globals = result
        return PassResult.success(input_data, diagnostics=self._dc)

    def _scan_hir_unit(self, hu, result: list, flags: TypeMappingFlags,
                        ctx: PassContext = None,
                        seen_by_file: dict = None) -> None:
        src_file = getattr(hu, 'source_file', None) or "_unknown_"
        if seen_by_file is not None:
            seen = seen_by_file.setdefault(src_file, set())
        else:
            seen = set()
        body = hu.body

        self._collect_simple_int_params(body)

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
                self._collect_param_symbol(
                    sym, stmt, hu, vname, init_expr, flags, ctx, result, seen)

        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(child, result, flags, ctx, seen_by_file)

    def _collect_simple_int_params(self, body) -> None:
        """First pass: collect simple integer PARAMETER values."""
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type != "PARAMETER" \
                    and "PARAMETER" not in [
                        a.upper() for a in stmt.attributes]:
                continue
            for sym in stmt.variables:
                vname = sym.name.lower()
                init_expr = sym.init_value
                if vname and init_expr is not None \
                        and isinstance(init_expr, HirLiteral) \
                        and init_expr.lit_type == "INTEGER":
                    self._param_values[vname] = init_expr.value

    def _collect_param_symbol(self, sym, stmt, hu, vname, init_expr, flags,
                              ctx, result, seen) -> None:
        """Second pass: collect one PARAMETER with full expression resolution."""
        if vname in seen:
            return
        seen.add(vname)
        cpp_type = self._param_target_type(sym, stmt, vname, ctx, flags)
        init_str = self._resolve_hir_expr(init_expr, flags, cpp_type)
        if init_str:
            self._param_values[vname] = init_str
        # The entry carries its declaring file: PARAMETERs are per-file
        # entities (a same-named PARAMETER in another file is independent),
        # and file-scope emission must know which file owns which entry.
        src_file = getattr(hu, 'source_file', None)
        result.append((vname, cpp_type, init_str, src_file))

    def _param_target_type(self, sym, stmt, vname, ctx, flags) -> CppType:
        """Resolve a PARAMETER's target CppType (symbol or declaration)."""
        gs_sym = ctx.global_symbols.get(vname) if ctx else None
        if gs_sym and gs_sym.cpp_type:
            return gs_sym.cpp_type
        # Meta declarations (PARAMETER etc.) carry fortran_type="" — the
        # default INTEGER applies, matching Fortran's implicit-typing
        # fallback for a bare constant.
        ft = sym.fortran_type or "INTEGER"
        from src.ast_nodes import FortranType
        if ft.startswith("CHARACTER"):
            cl = 0
            if isinstance(sym.cpp_type, CppStringType):
                cl = sym.cpp_type.length
            return CppStringType(length=cl) if cl > 0 \
                else CppFundamentalType("char", 1)
        ft_obj = FortranType.from_decl(ft, stmt.kind, 0)
        return fortran_to_cpp_type(ft_obj, flags)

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
        if isinstance(expr, HirLiteral):
            return self._resolve_literal_expr(expr, flags, target_cpp_type)
        if isinstance(expr, HirVariable):
            name = expr.name.lower()
            if name in self._param_values:
                val = self._param_values[name]
                if val is not None:
                    return str(val)
                return name
            return ""
        if isinstance(expr, HirBinaryOp):
            return self._resolve_binary_expr(expr, flags)
        if isinstance(expr, HirUnaryOp):
            return self._resolve_unary_expr(expr, flags)
        if isinstance(expr, HirFunctionCall):
            return self._resolve_call_expr(expr, flags)
        return ""

    def _resolve_literal_expr(self, expr, flags, target_cpp_type) -> str:
        """Resolve a HirLiteral PARAMETER initializer to a C++ literal."""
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
            return self._resolve_hollerith_literal(expr, target_cpp_type)
        if lit_type == "COMPLEX":
            if isinstance(value, (list, tuple)) and len(value) >= 2:
                re_str = self._resolve_hir_expr(value[0], flags)
                im_str = self._resolve_hir_expr(value[1], flags)
                if re_str and im_str:
                    return f"f2c_complex{{{re_str}, {im_str}}}"
        return str(value)

    def _resolve_hollerith_literal(self, expr, target_cpp_type) -> str:
        """Resolve a HOLLERITH literal via ``f2c::hollerith<T>``."""
        h_str = str(expr.value)
        m = re.match(r'(\d+)[Hh](.*)', h_str)
        if not m:
            return str(expr.value)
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

    def _resolve_binary_expr(self, expr, flags) -> str:
        """Resolve a constant HirBinaryOp PARAMETER initializer."""
        if self._has_non_constexpr_dep(expr):
            return ""
        op = expr.op.strip()
        lv = self._resolve_hir_expr(expr.left, flags)
        rv = self._resolve_hir_expr(expr.right, flags)
        try:
            li = int(lv)
            ri = int(rv)
            if op == "+":
                return str(li + ri)
            if op == "-":
                return str(li - ri)
            if op == "*":
                return str(li * ri)
            if op == "/":
                return str(li // ri) if ri != 0 else ""
            if op == "**":
                return str(li ** ri) if ri >= 0 else ""
        except (ValueError, TypeError):
            pass
        try:
            lf = float(lv)
            rf = float(rv)
            if op == "+":
                return str(lf + rf)
            if op == "-":
                return str(lf - rf)
            if op == "*":
                return str(lf * rf)
            if op == "/":
                return str(lf / rf)
            if op == "**":
                return str(lf ** rf)
        except (ValueError, TypeError):
            pass
        return ""

    def _resolve_unary_expr(self, expr, flags) -> str:
        """Resolve a constant HirUnaryOp PARAMETER initializer."""
        op = expr.op.strip()
        ov = self._resolve_hir_expr(expr.operand, flags)
        try:
            oi = int(ov)
            if op == "-":
                return str(-oi)
            if op == "+":
                return str(oi)
        except (ValueError, TypeError):
            pass
        try:
            of = float(ov)
            if op == "-":
                return str(-of)
            if op == "+":
                return str(of)
        except (ValueError, TypeError):
            pass
        return ""

    def _resolve_call_expr(self, expr, flags) -> str:
        """Resolve an intrinsic function call in a PARAMETER expression."""
        name = expr.name.upper()
        from src.intrinsics import FORTRAN_INTRINSIC_TO_C
        c_name = FORTRAN_INTRINSIC_TO_C.get(name)
        if not c_name:
            return ""
        raw_args = []
        for a in expr.args:
            inner = getattr(a, 'expr', a)
            raw_args.append(self._resolve_hir_expr(inner, flags))
        if all(raw_args):
            return f"{c_name}({', '.join(raw_args)})"
        return ""
