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

from src.passes.infrastructure import Pass, PassContext, PassResult, is_void_cpp_type
from src.hir.nodes import (
    HirDeclaration, HirLiteral, HirVariable, HirBinaryOp, HirUnaryOp,
)
from src.cpp_ir.cpp_types import CppArrayType, CppType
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
                gs.set_current_unit(child.name.lower())
                self._resolve_unit(child, gs, flags, ctx)

        gs.set_current_unit(None)
        return PassResult.success(input_data)

    def _resolve_unit(self, hu, gs, flags: TypeMappingFlags, ctx: PassContext) -> None:
        unit_name = hu.name.lower()
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if not stmt.kind_name:
                continue
            kind = _eval_kind_constant(HirVariable(name=stmt.kind_name), gs)
            if kind is None:
                continue
            stmt.kind = kind
            self._retype_declaration(stmt, kind, gs, flags, ctx, unit_name)

    def _retype_declaration(self, stmt: HirDeclaration, kind: int, gs,
                            flags: TypeMappingFlags, ctx: PassContext,
                            unit_name: str) -> None:
        """Rewrite each declared symbol's cpp_type for the resolved kind."""
        for sym in stmt.variables:
            ft = sym.fortran_type
            if not ft:
                continue
            new_scalar = fortran_to_cpp_type(
                FortranType.from_decl(ft, kind, stmt.length), flags)
            if new_scalar is None or is_void_cpp_type(new_scalar):
                continue
            new_type = self._apply_array_shape(sym.cpp_type, new_scalar)
            if new_type is None:
                continue
            sym.cpp_type = new_type
            # Keep the scoped symbol table consistent: expression lowering
            # resolves variable references through global_symbols.
            gsym = gs.get(sym.name.lower())
            if gsym is not None:
                gsym.cpp_type = new_type
            # ModuleUsePass snapshots each module variable's type BEFORE this
            # pass resolves the kind selector, so its ``module_vars`` /
            # ``external_module_use`` entries still carry the default (4-byte)
            # element type.  Lowering reads those snapshots to emit the
            # ``extern`` declaration, so they must be refreshed to the resolved
            # element type (shape flags preserved) — otherwise a USE-imported
            # module array like REAL(DOUBLE) :: me(:,:) degrades to 4-byte
            # floats and the C++ side strides the native 8-byte storage wrong.
            self._sync_module_type_snapshots(
                ctx, unit_name, sym.name.lower(), new_scalar)

    @staticmethod
    def _sync_module_type_snapshots(ctx: PassContext, module_name: str,
                                    var_name: str, new_scalar: CppType) -> None:
        """Refresh ModuleUsePass type snapshots for one resolved symbol.

        ``ctx.module_vars`` and ``ctx.external_module_use`` are produced by
        ModuleUsePass (Phase 1) before later type-resolution passes run, so a
        module variable whose kind selector / CHARACTER length is a
        USE-imported symbol is snapshotted with the placeholder element type.
        Swap in the resolved scalar element type while preserving each
        snapshot's own array shape (assumed-shape flag, extents, lower
        bounds, ...) — that shape already reflects the module's own
        declaration and is not what kind/length resolution changes.

        Shared by KindResolutionPass and CharLenResolutionPass — both resolve
        a declaration's cpp_type AFTER ModuleUsePass snapshotted it, and both
        must refresh the snapshots lowering reads to emit module globals and
        cross-file ``extern`` declarations.
        """
        var_name = (var_name or "").lower()
        for entry in (ctx.module_vars or {}).get(module_name, []):
            if entry.get("name") == var_name:
                entry["cpp_type"] = KindResolutionPass._apply_array_shape(
                    entry.get("cpp_type"), new_scalar)
        for _key, info_map in (ctx.external_module_use or {}).items():
            for _local, info in info_map.items():
                if info.get("module") == module_name \
                        and info.get("name") == var_name:
                    info["cpp_type"] = KindResolutionPass._apply_array_shape(
                        info.get("cpp_type"), new_scalar)

    @staticmethod
    def _apply_array_shape(existing: Optional[CppType], elem: CppType) -> Optional[CppType]:
        """Preserve an existing array shape while swapping in the new element type."""
        if not isinstance(existing, CppArrayType):
            return elem
        return CppArrayType(
            element_type=elem,
            extents=list(existing.extents),
            lower_bounds=list(existing.lower_bounds),
            is_c_array=existing.is_c_array,
            is_assumed_size=existing.is_assumed_size,
            is_assumed_shape=existing.is_assumed_shape,
            view_base=existing.view_base,
        )
