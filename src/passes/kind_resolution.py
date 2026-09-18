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
from typing import Any, Dict, Optional, Set

from src.symbol_table import ScopedSymbolTable
from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import is_void_cpp_type
from src.hir.nodes import (
    HirDeclaration, HirVariable,
    HirUnit, HirUnitKind, HirStructureDef,
)
from src.hir.const_expr import eval_kind_constant as _eval_kind_constant
from src.passes.module_type_snapshots import apply_array_shape, \
    sync_module_type_snapshots
from src.ast_nodes import FortranType
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags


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
            self._resolve_tree(hu, gs, flags, ctx, host_name=None)

        gs.set_current_unit(None)
        return PassResult.success(input_data)

    def _resolve_tree(self, hu: HirUnit, gs: ScopedSymbolTable,
                      flags: TypeMappingFlags, ctx: PassContext,
                      host_name: Optional[str]) -> None:
        """Resolve kinds for *hu* and every unit nested under it.

        The walk MUST be recursive: F2018 11.1.4 lets a CONTAINS child
        contain further children, and LA_XISNAN uses exactly that —
        ``LA_XISNAN`` holds ``SISNAN``, which holds ``SLAISNAN``.  A
        one-level walk resolved ``SISNAN``/``DISNAN`` and never reached
        ``SLAISNAN``/``DLAISNAN``, so their ``kind_name='wp'`` was left
        unresolved and the declaration stayed at the flag default width
        (``f2c_r4``).  ``DLAISNAN``'s ``x != y`` then compared two
        single-precision views of one 8-byte storage and was false for
        every input, so ``DISNAN`` — the NaN predicate behind
        ``dlange``/``dlanhs``/``dlansf``/``zlanhf`` and ?GGEVX's DIF test
        — always answered ``.FALSE.``.

        *host_name* is the enclosing unit's name, passed explicitly for the
        same reason ``_enter_child_context`` does: host association must be
        exact even when two hosts have a same-named child.
        """
        gs.set_current_unit(hu.name.lower(), host_name=host_name,
                            file_id=hu.file_id or "")
        self._resolve_unit(hu, gs, flags, ctx)
        for child in getattr(hu, 'contains', []):
            self._resolve_tree(child, gs, flags, ctx,
                               host_name=hu.name.lower())

    def _resolve_unit(self, hu: HirUnit, gs: ScopedSymbolTable, flags: TypeMappingFlags, ctx: PassContext) -> None:
        unit_name = hu.name.lower()
        # A kind selector is routinely a USE-RENAMED alias of the module's own
        # constant -- LAPACK's SRC/*.f90 declare `use LA_CONSTANTS, only:
        # wp=>dp` and then `real(wp) :: c, f, g`.  `Declaration.kind_name`
        # records the LOCAL spelling (`wp`), and an alias is never a symbol, so
        # eval_kind_constant's lookup misses and the declaration is left at the
        # flag default width.  For dlartg/zlartg/dlassq/zlassq that default is
        # f2c_r4 while the constant is real64: the routine is then compiled with
        # 4-byte formal parameters, the caller passes doubles in XMM, and the
        # callee reads the low half -- DLARTG(2.0,3.0) returned c=5.26e-315,
        # s=0, r=0, so DGBBRD/DSBTRD produced D=0 and `dbb`/`dsb`/`svd` failed
        # from their smallest case with a ULPINV sentinel.
        #
        # module_rename_map is the existing authority for this (ModuleUsePass
        # fills it, ExprTypeResolutionPass already dereferences it); the same
        # key shape is used here rather than building a second alias table.
        rkey = (hu.file_id, unit_name)
        renames = (getattr(ctx, 'module_rename_map', None) or {}).get(rkey, {})

        # The unit's OWN parameter declarations, keyed by name.  A kind
        # selector must resolve against these first, and NOT through
        # ``gs.lookup_current``: that scope is keyed by unit NAME, and LAPACK
        # ships four same-named programs in one directory --
        # TESTING/EIG/{d,s,c,z}chkdmd.f90 are all `PROGRAM DMD_TEST`, each
        # declaring `WP` (s/c = real32, d/z = real64).  The name-keyed scope
        # therefore collides and dchkdmd's `REAL(KIND=WP)` picked a sibling's
        # real32: DA/DL/DR came out f2c_r4 (measured; the same file converted
        # alone gives f2c_r8), and DLATM1 then wrote doubles through a 4-byte
        # allocation -- "Invalid write of size 8 ... after a block of size 40",
        # surfacing later as `free(): invalid pointer` in DTREVC3.
        # Same defect class as R59: key by the unit itself, not by its name.
        own_params: Dict[str, Any] = {}
        for _stmt in hu.body:
            if not isinstance(_stmt, HirDeclaration):
                continue
            # The declaration's own attribute list is the authority here, not
            # HirSymbol.is_parameter: on a HIR declaration produced by
            # ast_to_hir that flag is False even for `integer, parameter :: WP
            # = real32` (the symbol-table copy carries it, the declaration
            # copy does not), so filtering on it collected nothing at all.
            _attrs = {str(a).upper() for a in (_stmt.attributes or [])}
            if "PARAMETER" not in _attrs:
                continue
            for _sym in _stmt.variables:
                own_params.setdefault(_sym.name.lower(), _sym)

        def _resolve_kind(kind_name: str) -> Optional[int]:
            """This unit's own PARAMETER first, then the alias/global path."""
            low = kind_name.lower()
            own = own_params.get(low)
            if own is not None:
                return _eval_kind_constant(own.init_value, gs)
            return _eval_kind_constant(
                HirVariable(name=renames.get(low, kind_name)), gs)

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
                    kind = _resolve_kind(member.kind_name)
                    if kind is None:
                        continue
                    member.kind = kind
                continue
            if not isinstance(stmt, HirDeclaration):
                continue
            if not stmt.kind_name:
                continue
            kind = _resolve_kind(stmt.kind_name)
            if kind is None:
                continue
            stmt.kind = kind
            self._retype_declaration(stmt, kind, gs, flags, ctx, unit_name, hu)

    def _retype_declaration(self, stmt: HirDeclaration, kind: int, gs: ScopedSymbolTable,
                            flags: TypeMappingFlags, ctx: PassContext,
                            unit_name: str, hu: HirUnit) -> None:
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
