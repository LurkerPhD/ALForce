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
import dataclasses
from typing import Callable, Dict, Optional, Set, Tuple

from src.symbol_table import ScopedSymbolTable, unit_scope_key
from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import is_void_cpp_type
from src.hir.nodes import (
    HirDeclaration, HirLiteral, HirSymbol, HirVariable, HirUseStmt,
    HirUnit, HirUnitKind, HirStructureDef,
)
from src.hir.const_expr import eval_kind_constant as _eval_kind_constant
from src.hir import branch_scope
from src.passes.module_type_snapshots import apply_array_shape, \
    sync_module_type_snapshots
from src.ast_nodes import FortranType
from src.pipeline_utils import try_int
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags


# Field names per class, for the literal walk below (cached: ``dataclasses.
# fields`` allocates a fresh tuple per call, and the walk asks it per visited
# object — the same reason ``expr_type_resolution`` caches it).
_FIELDS_BY_TYPE: Dict[type, tuple] = {}


def _fields(t: type) -> tuple:
    names = _FIELDS_BY_TYPE.get(t)
    if names is None:
        names = _FIELDS_BY_TYPE[t] = (
            tuple(f.name for f in dataclasses.fields(t))
            if dataclasses.is_dataclass(t) else ())
    return names


def _resolve_literal_kinds(node: object, resolve: Callable[[str], Optional[int]]) -> None:
    """Set ``kind`` on every HIR literal in *node* whose suffix names a constant.

    Descends the whole statement tree.  Nested units are skipped — the caller
    resolves each unit through its own scope, so walking into a child here
    would resolve it against the parent's imports.
    """
    if isinstance(node, HirUnit):
        return
    if isinstance(node, HirLiteral):
        if not node.kind and node.kind_name:
            kind = resolve(node.kind_name)
            if kind is not None:
                node.kind = kind
        return
    for fname in _fields(type(node)):
        val = getattr(node, fname)
        if isinstance(val, list):
            for v in val:
                if _fields(type(v)):
                    _resolve_literal_kinds(v, resolve)
        elif _fields(type(val)):
            _resolve_literal_kinds(val, resolve)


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
        # A PARAMETER's value is the DEFINING module's to state, so the
        # parameter table must be keyed by that module — never by the bare
        # name.  ``global_symbols`` is name-keyed and therefore single-valued
        # per spelling: when two modules declare the same constant name (LAPACK's
        # ``dp`` in la_constants.f90 vs MYSTRAN's own ``dp`` in
        # LSQ_MYSTRAN.f90), one declaration overwrites the other for EVERY
        # reader.  Building the table here from ``hir_units`` keeps both, and
        # makes "which module does this name come from" answerable per USE
        # statement (F2018 8.4.1.2): the imported name denotes the entity of
        # the module that was named, not whatever the flat table last held.
        self._module_params = self._build_module_param_table(ctx.hir_units)

        for hu in ctx.hir_units:
            self._resolve_tree(hu, gs, flags, ctx, host_key=None)

        gs.set_current_unit(None)
        return PassResult.success(input_data)

    @staticmethod
    def _collect_params(hu: HirUnit) -> Dict[str, HirSymbol]:
        """The unit's own PARAMETER declarations, keyed by name.

        The declaration's own attribute list is the authority here, not
        ``HirSymbol.is_parameter``: on a HIR declaration produced by
        ast_to_hir that flag is False even for ``integer, parameter :: WP =
        real32`` (the symbol-table copy carries it, the declaration copy does
        not), so filtering on it collects nothing at all.
        """
        params: Dict[str, HirSymbol] = {}
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            attrs = {str(a).upper() for a in (stmt.attributes or [])}
            if "PARAMETER" not in attrs:
                continue
            # A declaration in a conditional branch the build does not compile
            # is not this unit's constant: json_kinds declares ``IK`` in every
            # branch, and reading the first one typed the generic specific's
            # dummy 1 byte where the build's own branch says 4 (H008).  See
            # src/hir/branch_scope.py.
            if not branch_scope.is_compiled(stmt):
                continue
            for sym in stmt.variables:
                params.setdefault(sym.name.lower(), sym)
        return params

    @classmethod
    def _build_module_param_table(cls, h_units: list) -> Dict[str, Dict[str, HirSymbol]]:
        """module name (lower) → {PARAMETER name (lower): its declaration}."""
        table: Dict[str, Dict[str, HirSymbol]] = {}
        for hu in h_units:
            if hu.kind != HirUnitKind.MODULE or not hu.name:
                continue
            params = cls._collect_params(hu)
            if params:
                table.setdefault(hu.name.lower(), {}).update(params)
        return table

    def _imported_params(self, hu: HirUnit) -> Dict[str, tuple]:
        """Names this unit's USE statements import → (module, declaration).

        Only names an ONLY: list (or a rename) spells out are recorded, and
        that is sufficient for correctness: an ONLY: clause may name only a
        PUBLIC entity, so the list itself is the authority for what is
        imported — no visibility lookup is needed.  A bare ``USE m`` (no ONLY
        clause) imports everything and carries no name list, so it is left to
        the historical name-keyed path rather than guessed at here.

        The module is carried alongside the declaration: a parameter defined in
        terms of another parameter must be chained through ITS OWN module's
        table, or the chain walks back into the polluted global one.
        """
        imported: Dict[str, tuple] = {}
        for stmt in hu.body:
            if not isinstance(stmt, HirUseStmt):
                continue
            mod = (stmt.module_name or "").lower()
            mod_params = self._module_params.get(mod)
            if not mod_params:
                continue
            for _local, _orig in (stmt.rename_pairs or []):
                local = (_local or "").lower()
                sym = mod_params.get((_orig or _local or "").lower())
                # A USE-imported name that the module declares as a plain
                # variable is NOT a constant expression; only a PARAMETER can
                # be a kind selector.
                if sym is not None and local not in imported:
                    imported[local] = (mod, sym)
        return imported

    def _eval_param(self, sym: HirSymbol, params: Dict[str, HirSymbol],
                    gs: ScopedSymbolTable,
                    seen: Optional[set] = None) -> Optional[int]:
        """Evaluate *sym*'s value against ITS OWN module's parameter table.

        ``integer, parameter :: dp = sp`` is a chain, and each hop must also
        be read from the defining module: handing the bare name to the shared
        evaluator would send it back through the name-keyed global table, which
        is exactly the pollution this table exists to avoid.
        """
        seen = set() if seen is None else seen
        expr = getattr(sym, "init_value", None)
        if isinstance(expr, HirVariable):
            low = expr.name.lower()
            target = params.get(low)
            if target is not None and low not in seen:
                return self._eval_param(target, params, gs, seen | {low})
        return _eval_kind_constant(expr, gs)

    def _resolve_tree(self, hu: HirUnit, gs: ScopedSymbolTable,
                      flags: TypeMappingFlags, ctx: PassContext,
                      host_key: Optional[Tuple[str, str]]) -> None:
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

        *host_key* is the enclosing unit's scope key, passed explicitly for
        the same reason ``enter_unit`` takes it elsewhere: host association
        must be exact even when two hosts have a same-named child.
        """
        gs.set_current_unit(hu.name.lower(), host_key=host_key,
                            file_id=hu.file_id or "")
        self._resolve_unit(hu, gs, flags, ctx)
        for child in getattr(hu, 'contains', []):
            self._resolve_tree(child, gs, flags, ctx,
                               host_key=unit_scope_key(hu))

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
        #
        # The SAME rule one level out gives the USE-imported name its width:
        # `use LA_CONSTANTS, only: wp=>dp` denotes LA_CONSTANTS' ``dp``, so the
        # value must be read from LA_CONSTANTS' own declaration and not from
        # the name-keyed global table.  That table holds ONE symbol per
        # spelling, and MYSTRAN declares its own ``dp`` (Source/Modules/
        # LSQ_MYSTRAN.f90:135, ``dp = SELECTED_REAL_KIND(12,60)``) beside
        # LAPACK's (submodules/lapack/SRC/la_constants.f90:89, ``kind(1.d0)``):
        # whichever module registered first owns the entry, and `SELECTED_REAL_
        # KIND` is not a kind the shared evaluator folds, so `wp` resolved to
        # ``None`` and the declaration kept the flag default.  DLARTG's
        # formals came out f2c_r4 while the caller passed doubles -- "interface
        # truncation", not precision drift: DLARTG returned c=5.26e-315, s=0,
        # r=0 for (1.0, -1.0), so `r=0` made every Givens rotation degenerate
        # and DSTEQR reported INFO=2 (no convergence) -- MYSTRAN's "ERROR 1612:
        # LAPACK DRIVER DSYEV CANNOT CONVERGE" in 540 benchmark cases.
        own_params = self._collect_params(hu)
        imported_params = self._imported_params(hu)
        # A PARAMETER of a NATIVE (unconverted) module has no HIR declaration
        # this pass can reach — the module is not in ``hir_units`` — but the
        # importing record carries its value already rendered, from the same
        # renderer the module's own consumers fold their constants with
        # (``module_use_pass._hir_param_init_to_cpp`` → ``src/param_expr``).
        # ``integer, parameter :: dp = kind(1.0d0)`` is the ordinary way a
        # kind selector is declared, and without this the selector stayed at
        # the build's default width (f2c_r4) while the native side the value
        # is handed to used the declared one — the same mixed-build ABI
        # disagreement the pass exists to prevent, one module away.
        ext_params: Dict[str, int] = {}
        for _local, _rec in ((ctx.external_module_use or {})
                             .get((hu.file_id, unit_name), {}) or {}).items():
            if not (_rec or {}).get("is_parameter"):
                continue
            _val = try_int((_rec or {}).get("init_value"))
            if _val is not None:
                # Keyed by the LOCAL spelling — the name the consuming unit
                # writes (``use km, only: dbl => dp`` then ``real(dbl)``).
                # The record's ``name`` field is the DECLARING spelling the
                # linker symbol uses, which is not what a kind selector says.
                ext_params[(_local or "").lower()] = _val

        def _resolve_kind(kind_name: str) -> Optional[int]:
            """Own PARAMETER, then the USE-imported one, then the flat table.

            Order is Fortran name resolution: a unit's own declaration shadows
            a USE-imported one, and a USE-imported entity belongs to the module
            that was named — never to a same-named entity of another module.
            """
            low = kind_name.lower()
            own = own_params.get(low)
            if own is not None:
                return self._eval_param(own, own_params, gs)
            imported = imported_params.get(low)
            if imported is not None:
                mod, sym = imported
                params = self._module_params.get(mod)
                if params is not None:
                    return self._eval_param(sym, params, gs)
            if low in ext_params:
                return ext_params[low]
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

        # A LITERAL's kind suffix names a constant the same way a declaration's
        # does, and the parser could fold only the ones its own unit declared:
        # ``3.3_sp`` with a USE-imported ``sp = SELECTED_REAL_KIND(6)`` carries
        # the NAME forward.  Resolving it here — through the same
        # ``_resolve_kind`` the declarations above use — keeps ONE authority
        # for "what does this kind-selector name denote".  Leaving it at 0
        # made the literal take the file's DEFAULT width, so under ``-r8`` a
        # single-precision literal became a double and the single-precision
        # CMPLX it built was narrowed from that (gap_cmplx_kind_name,
        # i8-gfortran).
        for stmt in hu.body:
            _resolve_literal_kinds(stmt, _resolve_kind)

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
            # ``deferred`` is the DECLARATION's own flag and is not derivable
            # from (ft, kind, length): a ``CHARACTER(KIND=..., LEN=:),
            # ALLOCATABLE`` declaration normalizes LEN=: to length 0, which is
            # indistinguishable from "no length stated".  Rebuilding without
            # it turned the deferred-length descriptor into a length-1
            # ``fstring<1>`` (measured: ``s = 'ok'`` printed ``o``, because the
            # assignment truncated to the wrongly-fixed width).
            new_scalar = fortran_to_cpp_type(
                FortranType.from_decl(
                    ft, kind, stmt.length,
                    deferred=getattr(stmt, 'length_deferred', False)), flags)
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
