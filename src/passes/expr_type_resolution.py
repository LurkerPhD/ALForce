"""
ExprTypeResolutionPass — fill the Fortran semantic type onto every HIR
expression (audit 3.5 H008).

``HirExpr.cpp_type`` is the single field that records *what Fortran type an
expression has* (kind / width / array-ness).  Today only the HOLLERITH
channel writes it; every other expression reaches lowering with ``cpp_type
is None``, so lowering re-derives types ad hoc (audit §3.5 / H008 plan §3).
This pass fills the field for ALL expression kinds at the pre-lowering gate,
from the existing pass-layer authorities:

  - variables / array refs  → the scoped symbol table (``HirSymbol.cpp_type``)
  - literals                → the literal's own kind + flag widths
  - binary / unary ops      → Fortran result-kind promotion
  - calls                   → ``callee_signatures[].return_type``
  - member access           → ``struct_defs`` member types
  - substrings              → the referenced variable's CHARACTER type
  - implied-DO / constructors → element type of the body

The field holds the *semantic* type only — emission-form decisions (COMMON
``common_ref`` wrapping, Cray-pointee dereference, hidden length parameters,
``f2c_double`` vs ``f2c_r8`` ABI width) remain lowering/ABI concerns and are
NOT encoded here (H008 plan §3.3/§3.7).

An expression whose type cannot be resolved is left ``None`` (never guessed);
the pre-lowering gate's H008 check is the enforcement point.
"""

from __future__ import annotations
from typing import Dict, Optional, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import (
    HirExpr, HirLiteral, HirVariable, HirArrayRef, HirSubstringRef,
    HirBinaryOp, HirUnaryOp, HirFunctionCall, HirMemberAccess,
    HirImpliedDo, HirArrayConstructor, HirUnit,
)
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
    CppNamedType, is_void_cpp_type,
)
from src.abi.names import (
    F2C_INTEGER_CTOR, F2C_REAL_CTOR, F2C_DOUBLE_CTOR, F2C_LOGICAL_CTOR,
)
from src.type_mapping import TypeMappingFlags, double_precision_size
from src.cpp_ir.cpp_types import is_integer_cpp_type


_REAL_FUNDAMENTAL_NAMES = frozenset({
    "f2c_real", "f2c_r4", "f2c_r8", "f2c_double", "f2c_r16",
})
_COMPLEX_FUNDAMENTAL_NAMES = frozenset({
    "f2c_complex", "f2c_dcomplex", "f2c_c8", "f2c_c16", "f2c_c32",
})


def _arith_rank(t: Optional[CppType]) -> int:
    """Arithmetic promotion rank: complex(3) > real(2) > integer(1)."""
    if is_integer_cpp_type(t):
        return 1
    if isinstance(t, CppFundamentalType) \
            and t.name in _REAL_FUNDAMENTAL_NAMES:
        return 2
    if isinstance(t, CppFundamentalType) \
            and t.name in _COMPLEX_FUNDAMENTAL_NAMES:
        return 3
    return 0


def _promote(lt: Optional[CppType], rt: Optional[CppType]) -> Optional[CppType]:
    """Fortran arithmetic result kind (F2018 10.1.5): higher rank wins,
    same rank keeps the wider kind.  Conservative — unknown kinds (None or
    non-arithmetic) yield None rather than a guessed type."""
    if lt is None or rt is None:
        return None
    if lt == rt:
        return lt
    rl, rr = _arith_rank(lt), _arith_rank(rt)
    if rl == 0 or rr == 0:
        return None
    if rl != rr:
        return lt if rl > rr else rt
    return lt if getattr(lt, 'size', 0) >= getattr(rt, 'size', 0) else rt


class ExprTypeResolutionPass(Pass):
    """Resolve the Fortran semantic type of every HIR expression."""

    name = "expr-type-resolution"
    description = "Resolve the Fortran semantic CppType of every HIR expression"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "callee_signatures",
                          "array_result_functions", "struct_defs"}
    produces: Set[str] = {"hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        flags = TypeMappingFlags(int_width=ctx.int_width,
                                 real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)
        self._ctx = ctx
        self._flags = flags
        self._struct_member_types = self._build_struct_member_types(ctx)
        self._unresolved = 0
        for hu in ctx.hir_units or []:
            self._resolve_unit(hu)
        return PassResult.success(input_data)

    # ── Struct member type index ─────────────────────────────────

    @staticmethod
    def _build_struct_member_types(ctx) -> Dict[str, Dict[str, CppType]]:
        """``{struct_name: {member_name: CppType}}`` from ctx.struct_defs."""
        result: Dict[str, Dict[str, CppType]] = {}
        for file_defs in (ctx.struct_defs or {}).values():
            for sd in file_defs:
                result[sd.name] = {m.name: m.type for m in sd.members}
        return result

    # ── Unit / statement walk ────────────────────────────────────

    def _resolve_unit(self, hu: HirUnit) -> None:
        gs = self._ctx.global_symbols
        for scope_hu in ([hu] + list(getattr(hu, 'contains', []))):
            gs.set_current_unit(scope_hu.name.lower())
            try:
                for stmt in scope_hu.body:
                    self._walk(stmt)
            finally:
                gs.set_current_unit(None)

    def _walk(self, node) -> None:
        """Recursively resolve every HirExpr in a statement tree."""
        from dataclasses import fields, is_dataclass

        if isinstance(node, HirExpr):
            if node.cpp_type is None:
                node.cpp_type = self._resolve_expr(node)
                if node.cpp_type is None:
                    self._unresolved += 1
            # Nested expression children are walked below regardless.
        if is_dataclass(node):
            for f in fields(node):
                val = getattr(node, f.name)
                if isinstance(val, list):
                    for v in val:
                        if is_dataclass(v):
                            self._walk(v)
                elif is_dataclass(val):
                    self._walk(val)

    # ── Per-kind semantic resolution ─────────────────────────────

    def _resolve_expr(self, expr: HirExpr) -> Optional[CppType]:
        if isinstance(expr, HirLiteral):
            return self._literal_type(expr)
        if isinstance(expr, HirVariable):
            return self._symbol_type(expr.name)
        if isinstance(expr, HirArrayRef):
            return self._array_element_type(expr.name)
        if isinstance(expr, HirSubstringRef):
            return self._symbol_type(expr.name)
        if isinstance(expr, HirBinaryOp):
            return self._binary_type(expr)
        if isinstance(expr, HirUnaryOp):
            return self._unary_type(expr)
        if isinstance(expr, HirFunctionCall):
            return self._call_type(expr)
        if isinstance(expr, HirMemberAccess):
            return self._member_type(expr)
        if isinstance(expr, HirImpliedDo):
            return self._first_element_type(expr.body)
        if isinstance(expr, HirArrayConstructor):
            return self._first_element_type(expr.elements)
        return None

    def _symbol_type(self, name: str) -> Optional[CppType]:
        gs = self._ctx.global_symbols
        low = (name or "").lower()
        sym = gs.lookup_current(low)
        if sym is None:
            # COMMON members live in the global scope (they are excluded from
            # per-unit lookup by design — H007's scope-pollution guard) but
            # their STORAGE type is a legitimate expression type.
            sym = gs.lookup_global(low)
        if sym is None:
            return None
        t = getattr(sym, 'cpp_type', None)
        if t is not None:
            return t
        # A FUNCTION name with no explicit return type (or an ENTRY) carries
        # its return type via the callee signature / the default implicit
        # rule — never leave the function-name reference untyped
        # (array_declaration_3.f ``func1 = 0``, atan2.f ``ZON3 = ...``).
        if getattr(sym, 'is_procedure', False):
            sig = (self._ctx.callee_signatures or {}).get(low)
            if sig is not None:
                ret = sig.get("return_type")
                if ret is not None and not is_void_cpp_type(ret):
                    return ret
            from src.hir.implicit import default_implicit_cpp_type
            return default_implicit_cpp_type(
                low, self._ctx.int_width, self._ctx.real_width)
        return None

    def _literal_type(self, expr: HirLiteral) -> Optional[CppType]:
        lt = (expr.lit_type or "INTEGER").upper()
        iw, rw = self._ctx.int_width, self._ctx.real_width
        if lt == "INTEGER":
            return CppFundamentalType(F2C_INTEGER_CTOR, iw)
        if lt == "REAL":
            return CppFundamentalType(F2C_REAL_CTOR, rw)
        if lt == "DOUBLE":
            return CppFundamentalType(F2C_DOUBLE_CTOR,
                                      double_precision_size(self._flags))
        if lt == "LOGICAL":
            return CppFundamentalType(F2C_LOGICAL_CTOR, iw)
        if lt == "CHARACTER":
            s = str(expr.value or "")
            if len(s) >= 2 and s[0] in "'\"" and s[-1] == s[0]:
                s = s[1:-1].replace(s[0] * 2, s[0])
            return CppStringType(length=len(s))
        if lt == "COMPLEX":
            return CppFundamentalType("f2c_complex", rw * 2)
        if lt == "DOUBLE_COMPLEX":
            return CppFundamentalType("f2c_dcomplex", 16)
        if lt == "HOLLERITH":
            # Hollerith is a typeless integer constant in Fortran: default
            # integer kind.  The target type (REAL*8 etc.) is written by
            # char_to_hollerith / hollerith_resolve_pass AFTER this pass.
            return CppFundamentalType(F2C_INTEGER_CTOR, iw)
        return None

    def _string_type(self, name: str) -> Optional[CppType]:
        return self._symbol_type(name)

    def _array_element_type(self, name: str) -> Optional[CppType]:
        """Element type of an array reference ``a(i)`` (semantically scalar)."""
        t = self._symbol_type(name)
        if isinstance(t, CppArrayType):
            return t.element_type
        return t

    def _binary_type(self, expr: HirBinaryOp) -> Optional[CppType]:
        if expr.op == "=":
            return self._resolve(expr.right) or self._resolve(expr.left)
        if expr.op == "//":
            return CppStringType(length=0)
        if expr.op in ("+", "-", "*", "/", "**"):
            lt = self._resolve(expr.left)
            rt = self._resolve(expr.right)
            arr_t = lt if isinstance(lt, CppArrayType) else \
                (rt if isinstance(rt, CppArrayType) else None)
            if arr_t is not None:
                # Fortran whole-array arithmetic: element-wise, result keeps
                # the array shape; element kind follows scalar promotion.
                elem_l = lt.element_type if isinstance(lt, CppArrayType) else lt
                elem_r = rt.element_type if isinstance(rt, CppArrayType) else rt
                elem = _promote(elem_l, elem_r)
                if elem is None:
                    return None
                return CppArrayType(
                    element_type=elem,
                    extents=list(arr_t.extents),
                    lower_bounds=list(arr_t.lower_bounds),
                    is_c_array=arr_t.is_c_array,
                    is_assumed_size=arr_t.is_assumed_size,
                    is_assumed_shape=arr_t.is_assumed_shape,
                    view_base=arr_t.view_base,
                )
            return _promote(lt, rt)
        # Comparison (.EQ./.LT./.../==/!=) and logical (.AND./.OR./...) and
        # equivalence operators yield LOGICAL.
        return CppFundamentalType(F2C_LOGICAL_CTOR, self._ctx.int_width)

    def _unary_type(self, expr: HirUnaryOp) -> Optional[CppType]:
        if expr.op == "-":
            return self._resolve(expr.operand)
        if expr.op == ".NOT.":
            return CppFundamentalType(F2C_LOGICAL_CTOR, self._ctx.int_width)
        return None

    def _call_type(self, expr: HirFunctionCall) -> Optional[CppType]:
        # Intrinsic calls have no callee signature; their result type lives
        # in the runtime/intrinsic domain (resolved during lowering), so the
        # semantic field stays None and H008 exempts them.
        if expr.is_intrinsic:
            return None
        sig = (self._ctx.callee_signatures or {}).get(expr.name.lower())
        if sig is not None:
            ret = sig.get("return_type")
            if ret is not None:
                return None if is_void_cpp_type(ret) else ret
        # Unknown/external callee (not in the conversion set) or FUNCTION
        # whose hu.return_type is None: fall back to the symbol table — the
        # function-name symbol carries the return type, and EXTERNAL /
        # implicit functions resolve through the default implicit rule.
        return self._symbol_type(expr.name)

    def _member_type(self, expr: HirMemberAccess) -> Optional[CppType]:
        sname = self._resolve_struct_name(expr.target)
        if sname is None:
            return None
        member = (expr.member or "").lower()
        return (self._struct_member_types.get(sname, {})
                .get(member))

    def _resolve_struct_name(self, target) -> Optional[str]:
        """Lowercase struct name a target expression yields (mirrors
        lowering._resolve_struct_name, using the semantic field only)."""
        if isinstance(target, (HirVariable, HirArrayRef)):
            t = self._symbol_type(target.name)
            if isinstance(t, CppNamedType):
                return t.name
            if isinstance(t, CppArrayType) and isinstance(t.element_type, CppNamedType):
                return t.element_type.name
            return None
        if isinstance(target, HirMemberAccess):
            inner = self._member_type(target)
            if isinstance(inner, CppNamedType):
                return inner.name
            if isinstance(inner, CppArrayType) and isinstance(inner.element_type, CppNamedType):
                return inner.element_type.name
        return None

    def _first_element_type(self, exprs) -> Optional[CppType]:
        for e in exprs or []:
            t = self._resolve(e)
            if t is not None:
                return t
        return None

    def _resolve(self, expr: HirExpr) -> Optional[CppType]:
        """Resolve an already-walked expression's type (may already be set)."""
        if expr is None:
            return None
        if expr.cpp_type is None:
            expr.cpp_type = self._resolve_expr(expr)
        return expr.cpp_type
