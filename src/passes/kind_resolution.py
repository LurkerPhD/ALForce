"""
KindResolutionPass — resolve kind-selector symbol references in type declarations.

Fortran allows a kind type parameter to be any named constant, including one
imported from another module::

    MODULE M
      INTEGER, PARAMETER :: DOUBLE = 8
    END MODULE M
    ...
    USE M, ONLY: DOUBLE
    REAL(DOUBLE) :: X          ! REAL*8

The parser can only fold kind selectors it can resolve from the *current*
unit's local PARAMETER table.  A USE-imported constant is not visible at
parse time, so ``Declaration.kind_name`` carries the symbol name forward and
this pass resolves it — once ModuleUsePass has promoted the module's named
constants into the global symbol table — then rewrites the declaration's
``kind`` and the declared symbols' ``cpp_type`` accordingly.

This pass is pure analysis + a targeted type fixup: it reads the scoped
symbol table (the semantic authority for "what does this name denote") and
never re-derives symbol information from the HIR.
"""

from __future__ import annotations
from typing import Optional, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import is_void_cpp_type
from src.hir.nodes import (
    HirDeclaration, HirLiteral, HirVariable, HirBinaryOp, HirUnaryOp,
    HirUnitKind, HirStructureDef,
)
from src.passes.module_type_snapshots import apply_array_shape, \
    sync_module_type_snapshots
from src.ast_nodes import FortranType
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags


def _eval_kind_constant(expr, gs, seen: Optional[set] = None) -> Optional[int]:
    """Evaluate a constant integer expression to a kind value.

    Resolves the named-constant forms a kind type parameter can take: a
    literal (``DOUBLE = 8``), a simple integer expression, or a reference to
    another named constant.  Returns ``None`` when the expression is not
    statically resolvable to an integer (callers then leave the declaration
    untouched rather than silently picking a wrong kind).
    """
    if seen is None:
        seen = set()
    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        if str(expr.lit_type).upper() in ("INTEGER", "REAL", "DOUBLE"):
            try:
                return int(expr.value)
            except (ValueError, TypeError):
                return None
        return None
    if isinstance(expr, HirUnaryOp):
        v = _eval_kind_constant(expr.operand, gs, seen)
        if v is None:
            return None
        return -v if expr.op == "-" else v
    if isinstance(expr, HirBinaryOp):
        left = _eval_kind_constant(expr.left, gs, seen)
        right = _eval_kind_constant(expr.right, gs, seen)
        if left is None or right is None:
            return None
        if expr.op == "+":
            return left + right
        if expr.op == "-":
            return left - right
        if expr.op == "*":
            return left * right
        if expr.op == "/":
            return left // right if right != 0 else None
        return None
    if isinstance(expr, HirVariable):
        name = expr.name.lower()
        if name in seen:
            return None  # circular reference
        seen.add(name)
        sym = gs.lookup_global(name)
        if sym is None:
            # ISO_FORTRAN_ENV kind parameters (REAL32, INT64, ...) are
            # intrinsic-module entities, not symbols: their numeric value
            # comes from the intrinsic tables.
            from src.intrinsics import intrinsic_module_kind
            return intrinsic_module_kind(name)
        if not sym.is_parameter:
            # A KIND type parameter (and a CHARACTER length type parameter)
            # must be a named constant.  A non-PARAMETER symbol whose
            # ``init_value`` is a variable initializer (e.g. ``INTEGER ::
            # N = 0``) is NOT a constant expression — resolving it here would
            # fold ``CHARACTER(N)`` / ``KIND(N)`` to the initializer value
            # and silently pick a wrong width.  Only PARAMETER symbols carry
            # a constant value (SCONTR's LSETLN vs PENTIUM_II_KIND's BYTE).
            return None
        return _eval_kind_constant(sym.init_value if sym else None, gs, seen)
    return None


class KindResolutionPass(Pass):
    """Resolve USE-imported kind-selector symbols to integer kind values."""

    name = "kind-resolution"
    description = "Resolve kind-selector named constants to integer kind values"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "module_vars",
                          "external_module_use"}
    produces: Set[str] = {"hir_units", "global_symbols", "module_vars",
                           "external_module_use"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        gs = ctx.global_symbols
        flags = TypeMappingFlags(int_width=ctx.int_width,
                                 real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)

        for hu in ctx.hir_units:
            gs.set_current_unit(hu.name.lower())
            self._resolve_unit(hu, gs, flags, ctx)
            for child in getattr(hu, 'contains', []):
                gs.set_current_unit(child.name.lower(),
                                    host_name=hu.name.lower())
                self._resolve_unit(child, gs, flags, ctx)

        gs.set_current_unit(None)
        return PassResult.success(input_data)

    def _resolve_unit(self, hu, gs, flags: TypeMappingFlags, ctx: PassContext) -> None:
        unit_name = hu.name.lower()
        for stmt in hu.body:
            if isinstance(stmt, HirStructureDef):
                # A derived-type member may carry a USE-imported kind selector
                # (REAL(DOUBLE)) exactly like a module variable: the parser
                # folds only local PARAMETERs, so ``member.kind_name`` holds
                # the symbol and this pass resolves it against the global
                # symbol table.  TypeDeclPass maps the member AFTER this
                # pass, so rewriting ``member.kind`` here gives the struct
                # body the correct element width (f2c_r8, not f2c_real).
                for member in stmt.members:
                    if not member.kind_name:
                        continue
                    kind = _eval_kind_constant(
                        HirVariable(name=member.kind_name), gs)
                    if kind is None:
                        continue
                    member.kind = kind
                continue
            if not isinstance(stmt, HirDeclaration):
                continue
            if not stmt.kind_name:
                continue
            kind = _eval_kind_constant(HirVariable(name=stmt.kind_name), gs)
            if kind is None:
                continue
            stmt.kind = kind
            self._retype_declaration(stmt, kind, gs, flags, ctx, unit_name, hu)

    def _retype_declaration(self, stmt: HirDeclaration, kind: int, gs,
                            flags: TypeMappingFlags, ctx: PassContext,
                            unit_name: str, hu) -> None:
        """Rewrite each declared symbol's cpp_type for the resolved kind."""
        result_names: set = set()
        if hu.kind == HirUnitKind.FUNCTION:
            result_names.add(hu.name.lower())
            if hu.result_name:
                result_names.add(hu.result_name.lower())
        for sym in stmt.variables:
            ft = sym.fortran_type
            if not ft:
                continue
            new_scalar = fortran_to_cpp_type(
                FortranType.from_decl(ft, kind, stmt.length), flags)
            if new_scalar is None or is_void_cpp_type(new_scalar):
                continue
            new_type = apply_array_shape(sym.cpp_type, new_scalar)
            if new_type is None:
                continue
            sym.cpp_type = new_type
            # Keep the scoped symbol table consistent: expression lowering
            # resolves variable references through global_symbols.
            gsym = gs.get(sym.name.lower())
            if gsym is not None:
                gsym.cpp_type = new_type
            # Keep the FUNCTION's own return type consistent with its re-typed
            # result declaration: lowering reads ``hu.return_type`` directly
            # for the C++ signature and return variable (the result decl is
            # not lowered as a local), so a stale default type would desync
            # from the re-typed declaration — e.g. ``REAL(DOUBLE) :: F`` with
            # DOUBLE=8 must give an 8-byte return (f2c_r8), not f2c_real.
            if sym.name.lower() in result_names:
                hu.return_type = new_scalar
            # ModuleUsePass snapshots each module variable's type BEFORE this
            # pass resolves the kind selector, so its ``module_vars`` /
            # ``external_module_use`` entries still carry the default (4-byte)
            # element type.  Lowering reads those snapshots to emit the
            # ``extern`` declaration, so they must be refreshed to the resolved
            # element type (shape flags preserved) — otherwise a USE-imported
            # module array like REAL(DOUBLE) :: me(:,:) degrades to 4-byte
            # floats and the C++ side strides the native 8-byte storage wrong.
            sync_module_type_snapshots(
                ctx, unit_name, sym.name.lower(), new_scalar)
