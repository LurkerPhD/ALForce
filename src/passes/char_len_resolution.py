"""
CharLenResolutionPass — resolve USE-imported CHARACTER length-specifier symbols.

Fortran allows a CHARACTER length type parameter to be any named constant,
including one imported from another module, and to be a ``LEN(sym)`` inquiry::

    MODULE M
      CHARACTER(31), PARAMETER :: BLNK = ' '
    END MODULE M
    ...
    USE M, ONLY: BLNK
    CHARACTER(LEN=LEN(BLNK)) :: S   ! length = 31

The parser can only fold a length specifier it can resolve from the *current*
unit's local PARAMETER table.  A USE-imported named constant (or a ``LEN()``
inquiry over one) is not visible at parse time, so ``HirDeclaration.length_name``
/ ``length_inquiry`` carry the symbol forward and this pass resolves it — once
ModuleUsePass has promoted the module's named constants (into ``global_symbols``
for converted modules, or ``external_module_use`` for modules staying native) —
then rewrites the declaration's ``length`` and the declared symbols'
``cpp_type`` accordingly.

This pass is pure analysis + a targeted type fixup, mirroring
``KindResolutionPass`` (which does the same for KIND selectors): it reads the
scoped symbol table / external-module map (the semantic authority for "what does
this name denote") and never re-derives symbol information from the HIR.
"""

from __future__ import annotations
from typing import Optional, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.passes.kind_resolution import _eval_kind_constant
from src.passes.module_type_snapshots import sync_module_type_snapshots
from src.hir.nodes import HirDeclaration, HirUnitKind
from src.cpp_ir.cpp_types import CppArrayType, CppStringType


class CharLenResolutionPass(Pass):
    """Resolve USE-imported CHARACTER length-specifier symbols to lengths."""

    name = "char-len-resolution"
    description = "Resolve CHARACTER length-specifier named constants / LEN() inquiries to integer lengths"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "module_vars",
                          "external_module_use"}
    produces: Set[str] = {"hir_units", "global_symbols", "module_vars",
                          "external_module_use"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        for hu in ctx.hir_units:
            self._resolve_unit(hu, ctx)
            for child in getattr(hu, 'contains', []):
                self._resolve_unit(child, ctx)
        return PassResult.success(input_data)

    def _resolve_unit(self, hu, ctx: PassContext) -> None:
        key = (hu.file_id, hu.name.lower())
        result_names = self._result_var_names(hu)
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration) or not stmt.length_name:
                continue
            length = self._resolve_length(
                stmt.length_name, stmt.length_inquiry, key, ctx)
            declares_result = any(
                sym.name.lower() in result_names for sym in stmt.variables)
            if length is None or length < 1:
                # The length symbol is not a resolvable named constant — an
                # automatic-length CHARACTER whose length is a dummy argument,
                # or an unresolvable name.  Degrade to the assumed-length (-1)
                # marker (the historical star-form behavior) so CharLenPass
                # emits the hidden-length ABI, never a silently wrong width-1
                # type.
                self._degrade_assumed(stmt, ctx)
                if declares_result:
                    # Keep the unit return type in sync with the result
                    # declaration: the automatic-length ABI (hidden result
                    # buffer + length) is exactly the assumed-length one.
                    hu.return_type = CppStringType(length=-1)
                continue
            stmt.length = length
            stmt.length_name = ""  # resolved — clear the marker
            for sym in stmt.variables:
                self._retype_symbol(sym, length, ctx, hu.name.lower())
            if declares_result:
                hu.return_type = CppStringType(length=length)

    def _result_var_names(self, hu) -> Set[str]:
        """Return variable names that are this FUNCTION's result variable."""
        if hu.kind != HirUnitKind.FUNCTION:
            return set()
        names = {hu.name.lower()}
        result_name = (getattr(hu, 'result_name', '') or '').lower()
        if result_name:
            names.add(result_name)
        return names

    def _degrade_assumed(self, stmt: HirDeclaration, ctx: PassContext) -> None:
        """Drop an unresolvable length specifier back to assumed-length.

        ``CHARACTER*(N)`` / ``CHARACTER x*(N)`` where ``N`` is a dummy
        argument is an automatic-length CHARACTER, whose C++ ABI is exactly
        the assumed-length one (a hidden length parameter).  An unresolvable
        symbol therefore restores the ``length == -1`` marker so CharLenPass
        classifies the parameter/declaration correctly.
        """
        stmt.length = -1
        stmt.length_name = ""
        gs = ctx.global_symbols
        for sym in stmt.variables:
            sym.cpp_type = None
            gsym = gs.get(sym.name.lower())
            if gsym is not None:
                gsym.cpp_type = None

    def _resolve_length(self, name: str, inquiry: bool, key, ctx: PassContext
                        ) -> Optional[int]:
        """Resolve one length-specifier symbol to an integer length.

        ``LEN(sym)`` (``inquiry``) yields *sym*'s CHARACTER length; a bare
        ``sym`` yields *sym*'s value (an integer named constant).  Consults the
        external-module map first (modules staying native Fortran), then the
        global symbol table (converted modules / same-file named constants).
        """
        name = (name or "").lower()
        if not name:
            return None

        ext_imports = (ctx.external_module_use or {}).get(key, {})
        info = ext_imports.get(name)
        if info is not None:
            return self._length_from_info(info, inquiry, ctx)

        gs = ctx.global_symbols
        sym = gs.lookup_global(name)
        if sym is None:
            return None
        if inquiry:
            cpp_type = getattr(sym, 'cpp_type', None)
            if isinstance(cpp_type, CppStringType):
                return cpp_type.length
            return None
        return _eval_kind_constant(getattr(sym, 'init_value', None), gs)

    def _length_from_info(self, info: dict, inquiry: bool, ctx: PassContext
                          ) -> Optional[int]:
        """Resolve a length from an external-module-use info dict."""
        cpp_type = info.get("cpp_type")
        if inquiry:
            if isinstance(cpp_type, CppStringType):
                return cpp_type.length
            # LEN() of an array of CHARACTER: element type carries the length.
            if isinstance(cpp_type, CppArrayType) \
                    and isinstance(cpp_type.element_type, CppStringType):
                return cpp_type.element_type.length
            return None
        init = info.get("init_value")
        if init is None:
            return None
        try:
            return int(init)
        except (ValueError, TypeError):
            return None

    def _retype_symbol(self, sym, length: int, ctx: PassContext,
                       module_name: str = "") -> None:
        """Rewrite one declared symbol's cpp_type for the resolved length."""
        new_scalar = CppStringType(length=length)
        existing = getattr(sym, 'cpp_type', None)
        if isinstance(existing, CppArrayType):
            new_type = CppArrayType(
                element_type=new_scalar,
                extents=list(existing.extents),
                lower_bounds=list(existing.lower_bounds),
                is_c_array=existing.is_c_array,
                is_assumed_size=existing.is_assumed_size,
                is_assumed_shape=existing.is_assumed_shape,
                view_base=existing.view_base,
            )
        else:
            new_type = new_scalar
        sym.cpp_type = new_type
        # Keep the scoped symbol table consistent: expression lowering resolves
        # variable references through global_symbols.
        gs = ctx.global_symbols
        gsym = gs.get(sym.name.lower())
        if gsym is not None:
            gsym.cpp_type = new_type
        # ModuleUsePass snapshots each module variable's type BEFORE this pass
        # resolves the LEN()/named-constant length, so its ``module_vars`` /
        # ``external_module_use`` entries still carry the placeholder length.
        # Lowering reads those snapshots to emit the module global and the
        # cross-file ``extern`` declaration, so they must be refreshed to the
        # resolved length (shape preserved) — the same snapshot sync
        # KindResolutionPass performs for kind selectors.
        sync_module_type_snapshots(ctx, module_name, sym.name.lower(),
                                   new_scalar)
