"""
ParamCollectPass — collect PARAMETER constants for file-scope emission.

Populates ``ctx.param_globals``: List of (name, cpp_type, init_value,
source_file) tuples.  Reads from ``ctx.hir_units`` (HIR) instead of the
raw AST dict.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.cpp_ir.cpp_types import (CppType, CppFundamentalType, CppStringType)
from src.type_mapping import (
    TypeMappingFlags, fortran_rule_to_cpp_type, fortran_to_cpp_type,
)
from src.hir.nodes import (
    HirDeclaration, HirLiteral, HirExpr, HirSymbol, HirStmt, HirUnit,
)
from src.hir.implicit import collect_implicit_rules
from src.hir import branch_scope
from src.symbol_table import unit_scope_key
from src.abi.mangle import unique_suffix as _unique_suffix
from src.param_expr import resolve_hir_param_expr, seed_param_values_from_imports


class ParamCollectPass(Pass):
    """Collect PARAMETER constants for file-scope emission."""

    name = "param-collect"
    description = "Collect PARAMETER constants for file-scope emission"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "external_module_use",
                          "struct_defs", "module_rename_map"}
    produces: Set[str] = {"param_globals", "param_values_by_unit",
                          "global_symbols"}

    def __init__(self) -> None:
        self._param_values: Dict[str, str] = {}
        self._dc = DiagnosticCollector()
        # Derived-type components (struct → [(component, declared_default), ...]),
        # read from the type-definition authority so a derived-type PARAMETER's
        # structure-constructor initializer folds to an aggregate in the type's
        # own declaration order, with its own declared defaults.
        self._struct_types: Dict[str, list] = {}
        # USE-rename aliases of the unit whose declarations are being folded
        # (see ``_scan_hir_unit``); empty until ``run`` reads the authority.
        self._rename_map: Dict[Tuple[str, str], Dict[str, str]] = {}
        self._renames: Dict[str, str] = {}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        result: List[tuple] = []
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)
        self._param_values = {}
        # Declaring file → the file-scope definition names already spoken for
        # by that file's MODULE constants (see ``_collect_param_symbol``).
        self._file_def_names: Dict[Optional[str], Set[str]] = {}
        # ``id(HirSymbol)`` → the scope key ``(file_id, unit)`` that DECLARES
        # that constant.  A use-associated name resolves to the *declaring
        # module's own symbol object* (ModuleUsePass installs that object into
        # the using unit's scope), so identity is what says which unit's value
        # a spelling denotes — never the spelling, which two modules of one
        # file may both declare (see ``_unit_param_values``).
        self._param_sym_owner: Dict[int, Tuple[Optional[str], str]] = {}
        from src.hir.struct_ctor import struct_type_map
        self._struct_types = struct_type_map(ctx.struct_defs)

        # A PARAMETER is a program-unit-scoped compile-time constant: a
        # same-named PARAMETER in a DIFFERENT file is an independent entity
        # (Fortran emits no link-time symbol for a named constant; cross-unit
        # module PARAMETERs are inlined at their use sites — ModuleUsePass).
        # Deduplicate per source file only, so every file keeps its OWN
        # declarations instead of merging them into one project-wide symbol
        # (gap_char_param_global_ref).
        seen_by_file: Dict[str, set] = {}
        # name → rendered constant, per DECLARING unit of this file: the
        # program-unit scope a BLOCK DATA constant fold must resolve against.
        # Two units of one file may declare same-named PARAMETERs with
        # different values (Fortran scopes a PARAMETER to its program unit);
        # the flat file-level table is first-wins, so a fold that read it
        # would take whichever unit happened to be scanned first (audit
        # round-18 F-3).
        # Key is (file_id, declaring unit) — the shape of the context field it
        # is published to (ctx.param_values_by_unit), not a unit name alone.
        self._unit_param_values: Dict[Tuple[Optional[str], str],
                                      Dict[str, str]] = {}
        # The same scoping for DECLARATIONS rather than rendered text: a
        # constant expression may reference a sibling named constant's VALUE
        # (``expect(*) = s0(:)(2:3)`` slices every element of ``s0``), and a
        # named constant's declaration IS that value (F2018 19.3.1).  Only
        # the declaring unit's own PARAMETER declarations are visible here —
        # the same scope ``_unit_param_values`` records.
        self._unit_const_decls: Dict[Tuple[Optional[str], str],
                                     Dict[str, HirExpr]] = {}
        # USE-rename aliases are dereferenced against the DECLARING unit's own
        # map (keyed like ``module_rename_map``); ``_scan_hir_unit`` picks the
        # current unit's half, so a CONTAINS child folds against the scope it
        # actually sees — the same host-association extension ModuleUsePass
        # publishes to every consumer.
        self._rename_map = getattr(ctx, 'module_rename_map', None) or {}
        self._renames = {}
        for hu in ctx.hir_units:
            ctx.global_symbols.set_current_unit(hu.name.lower(),
                file_id=hu.file_id or "")
            # Seed the constant table with THIS unit's USE-imported module
            # PARAMETERs so a local PARAMETER initializer that references one
            # (REAL*8, PARAMETER :: ALPHA = ONE, where ONE is USE CONSTANTS_1)
            # resolves — otherwise ALPHA's init renders empty and the whole
            # PARAMETER is dropped, leaving bare alpha/beta references
            # (gap_param_refs_module_param / MYSTRAN EPSCALC).
            seed_param_values_from_imports(
                self._param_values, ctx.external_module_use,
                hu.file_id, hu.name.lower(), flags=flags)
            self._scan_hir_unit(hu, result, flags, ctx, seen_by_file)
        ctx.global_symbols.set_current_unit(None)

        ctx.param_globals = result
        ctx.param_values_by_unit = self._unit_param_values
        return PassResult.success(input_data, diagnostics=self._dc)

    def _scan_hir_unit(self, hu: HirUnit, result: list, flags: TypeMappingFlags,
                        ctx: Optional[PassContext] = None,
                        seen_by_file: Optional[dict] = None,
                        host_key: Optional[Tuple[str, str]] = None) -> None:
        # Resolve PARAMETER definition names in the unit that DECLARES them:
        # run() entered the top-level unit, but the recursion into CONTAINS
        # children must switch to the child's own scope (host association
        # via *host_key*) — otherwise a child-local PARAMETER whose name
        # collides with a global procedure resolves the file-scope emission
        # name against the host module's scope and falls through to the
        # global procedure symbol (gap_param_proc_name_collision: emitted
        # `static f2c_r8 zero_` while the use sites read the local `zero`).
        if ctx is not None:
            ctx.global_symbols.set_current_unit(
                hu.name.lower() if hu.name else None, host_key=host_key,
                file_id=hu.file_id or "")
        # The unit whose declarations are being folded: its USE-rename aliases
        # are what its initializers may be spelled with (an alias is never a
        # symbol, so the fold must dereference it before the constant table).
        self._renames = self._rename_map.get(
            (hu.file_id, (hu.name or "").lower()), {})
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
            # A declaration inside a conditional branch THIS FILE'S BUILD does
            # not compile declares nothing of the program being built, so it
            # must not enter either table: json_kinds declares ``IK`` in every
            # branch of its chain and the first (``int8``, 1 byte) used to win
            # over the build's own (``int32``).  See src/hir/branch_scope.py.
            if not branch_scope.is_compiled(stmt):
                continue

            for sym in stmt.variables:
                vname = sym.name.lower()
                init_expr = sym.init_value
                if not vname or init_expr is None:
                    continue
                self._collect_param_symbol(
                    sym, stmt, hu, vname, init_expr, flags, ctx, result, seen)

        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(child, result, flags, ctx, seen_by_file,
                                host_key=unit_scope_key(hu))

    def _collect_simple_int_params(self, body: List[HirStmt]) -> None:
        """First pass: collect simple integer PARAMETER values."""
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type != "PARAMETER" \
                    and "PARAMETER" not in [
                        a.upper() for a in stmt.attributes]:
                continue
            if not branch_scope.is_compiled(stmt):
                continue
            for sym in stmt.variables:
                vname = sym.name.lower()
                init_expr = sym.init_value
                if vname and init_expr is not None \
                        and isinstance(init_expr, HirLiteral) \
                        and init_expr.lit_type == "INTEGER":
                    self._param_values[vname] = init_expr.value

    def _collect_param_symbol(self, sym: HirSymbol, stmt: HirDeclaration,
                              hu: HirUnit, vname: str,
                              init_expr: HirExpr, flags: TypeMappingFlags,
                              ctx: Optional[PassContext], result: list,
                              seen: set) -> None:
        """Second pass: collect one PARAMETER with full expression resolution.

        Recorded TWICE: in the declaring-unit table (``_unit_param_values``,
        per program unit) and in the emission list.  The two scopes are
        independent: ``seen`` implements the dedup that keeps one SCOPE's
        constant from being emitted twice, but it must not hide a sibling
        unit's same-named constant from the unit-scoped table (audit round-18
        F-3).

        The dedup key is the DECLARING SCOPE — never the name.  A named
        constant is program-unit scoped (F2018 19.3.1) and carries no link
        symbol, and a MODULE is a program unit: two modules of one file are
        two scoping units, so a same-named constant declared in each is two
        entities with two values.  Keying a module constant by name alone
        merged them and kept whichever module was scanned first
        (gap_dg_function_kinds_4: ``i1 = 1`` in ``m1`` and ``i1 = 8`` in
        ``m2``; the using unit's kind selector folded to 1).

        What DOES have to be unique is the C++ name the file-scope definition
        takes, because all module constants of one file share one namespace
        (see the disambiguation at the end of this method).
        """
        from src.hir.nodes import HirUnitKind
        # Record the DECLARATION before folding this initializer, so a
        # constant expression that slices a sibling constant of the SAME unit
        # (``expect(*) = s0(:)(2:3)``) can read that sibling's value — the
        # two declarations are the same declaration list, and Fortran lets
        # either order name the other's VALUE only when it is a constant
        # (F2018 19.3.1), which is what this table holds.
        _unit_low_now = (hu.name or "").lower()
        _unit_key_now: Tuple[Optional[str], str] = (
            getattr(hu, 'file_id', None), _unit_low_now)
        _const_exprs = self._unit_const_decls.setdefault(_unit_key_now, {})
        _const_exprs.setdefault(vname, init_expr)
        # The constants THIS unit's initializer may name, in ITS scope: its
        # own already-collected declarations, the use-associated ones (each
        # read from the module that declares it), and the flat fallback for a
        # name the scoped table cannot attribute (a cross-file import).
        _fold_values = self._visible_param_values(_unit_key_now, ctx)
        cpp_type = self._param_target_type(sym, stmt, vname, ctx, flags, hu)
        cpp_type = self._implied_shape_type(cpp_type, sym, flags, ctx,
                                            const_exprs=_const_exprs)
        init_str = self._resolve_hir_expr(
            init_expr, flags, cpp_type, ctx, const_exprs=_const_exprs,
            unit_key=_unit_key_now, param_values=_fold_values)
        unit_low = (hu.name or "").lower()
        # A module-like scope (MODULE or SUBMODULE) holds ONE entity per
        # name, emitted at file scope under the scope-mangled symbol; a
        # program unit's constant is one entity per unit.
        is_module = getattr(hu, 'kind', None) in (HirUnitKind.MODULE,
                                                  HirUnitKind.SUBMODULE)
        # Declaring-unit table (see run()): a consumer that must resolve a
        # constant in its OWN program unit's scope (the BLOCK DATA fold)
        # reads this instead of the first-wins flat per-file table.
        if init_str:
            # Key mirrors ``ctx.param_values_by_unit`` (and the reader
            # ``lower_to_cppir._param_values_for_unit``): (file_id, unit).
            _unit_key: Tuple[Optional[str], str] = (
                getattr(hu, 'file_id', None), unit_low)
            self._unit_param_values.setdefault(_unit_key, {})[vname] = init_str
        # One entry per DECLARING SCOPE: a module constant is one entity per
        # MODULE (not per file — see the docstring), a program-unit constant
        # one per unit.
        _key = (unit_low, vname)
        if _key in seen:
            return
        seen.add(_key)
        # Remember WHOSE value this spelling denotes, by the identity of the
        # symbol the declaring scope holds (see ``_visible_param_values``).
        # It is the scope's symbol — the object ModuleUsePass installs into
        # every using unit — not the declaration's own copy, because identity
        # is read at the USE site.
        if ctx is not None:
            _decl_sym = ctx.global_symbols.lookup_current(vname)
            if _decl_sym is not None and _decl_sym.is_parameter:
                self._param_sym_owner[id(_decl_sym)] = (
                    getattr(hu, 'file_id', None), unit_low)
        if init_str:
            self._param_values[vname] = init_str
        # The entry carries its declaring file, declaring unit and unit kind:
        # emission must know which file owns the entry, and whether it belongs
        # at file scope (module) or inside the unit's own body.
        src_file = getattr(hu, 'source_file', None)
        # Resolve the file-scope definition name against the DECLARING unit's
        # scope (run() has set current_unit to *hu*) and carry it in the
        # entry.  Re-resolving it later against an arbitrary current unit
        # (e.g. the last-lowered unit of the file) would follow a same-named
        # SAVE local whose cpp_name was disambiguated for a file-scope
        # collision (gap_param_save_static_same_file).
        _gs_sym = ctx.global_symbols.get(vname) if ctx else None
        _cpp_name = (_gs_sym.cpp_name if _gs_sym and _gs_sym.cpp_name
                     else vname)
        # The FILE-SCOPE C++ namespace is shared by every MODULE constant of
        # this file, so each definition needs its own name: two same-named
        # ``constexpr`` at namespace scope in one translation unit is a
        # redefinition.  The DECLARING MODULE identifies the entity, so the
        # loser of the name takes the existing file-scope disambiguation
        # (``abi.mangle.unique_suffix`` — the same '_' convention a SAVE local
        # already uses against a PARAMETER name), and the name is written back
        # onto the declaring module's OWN symbol: that object is what every
        # reference in the module, and every use site that use-associates it,
        # resolves through, so definition and uses cannot disagree.  A
        # program-unit constant is emitted inside its unit's body and takes no
        # part in this namespace.
        if is_module and _gs_sym is not None:
            _taken = self._file_def_names.setdefault(src_file, set())
            if _cpp_name.lower() in _taken:
                _cpp_name = _unique_suffix(_cpp_name, _taken)
                _gs_sym.cpp_name = _cpp_name
            _taken.add(_cpp_name.lower())
        result.append((vname, cpp_type, init_str, src_file, _cpp_name,
                       unit_low, is_module))

    def _param_target_type(self, sym: HirSymbol, stmt: HirDeclaration,
                           vname: str, ctx: Optional[PassContext],
                           flags: TypeMappingFlags, hu: HirUnit) -> CppType:
        """Resolve a PARAMETER's target CppType (symbol or declaration).

        *hu* is the unit that DECLARES the PARAMETER; it is the scope the
        implicit rules are read from and is always supplied by the only
        caller, ``_collect_param_symbol``.
        """
        gs_sym = ctx.global_symbols.get(vname) if ctx else None
        if gs_sym and gs_sym.cpp_type:
            return gs_sym.cpp_type
        # Meta declarations (PARAMETER etc.) carry fortran_type="" and the
        # implicit-typing resolver only mints a type for a name it actually
        # saw referenced in an expression — so a PARAMETER that nothing else
        # uses (e.g. one referenced only by a DATA statement) arrives with no
        # resolved type.  A PARAMETER is a DECLARATION entity: its type is
        # the explicit type declaration or, failing that, the unit's IMPLICIT
        # rules for the name's first letter — never whatever another
        # statement happens to do (audit round-17 F-2).
        ft = sym.fortran_type
        kind = stmt.kind
        implicit = False
        if not ft:
            rules, _is_implicit_none = collect_implicit_rules(hu)
            # A rule value is a ``(type, kind)`` tuple (the module also
            # tolerates the bare type string historical form), so normalize
            # before unpacking — a bare string would otherwise split into two
            # characters and mint a garbage type.
            rule = rules.get(vname[:1], ("INTEGER", 0))
            if isinstance(rule, (tuple, list)):
                ft = rule[0]
                implicit_kind = rule[1] if len(rule) > 1 else 0
            else:
                ft, implicit_kind = rule, 0
            # An explicit IMPLICIT kind (IMPLICIT REAL*8 (A-H,O-Z)) must not
            # be silently demoted to the default width.
            kind = kind or implicit_kind or 0
            implicit = True
        ft = ft or "INTEGER"
        if ft.upper().startswith("CHARACTER"):
            # An EXPLICIT CHARACTER declaration carries its length on the
            # symbol's resolved cpp_type (the rule value does not repeat it).
            if isinstance(sym.cpp_type, CppStringType) and sym.cpp_type.length > 0:
                return sym.cpp_type
            # No declared length: the length IS the rule's kind, so this must
            # go through the SAME authority the implicit-typing consumer uses.
            # R27-3: this branch used to answer a bare ``char`` here, so
            # ``IMPLICIT CHARACTER*10`` kept its width in ImplicitResolverPass
            # and lost it in ParamCollectPass — the two-consumer disagreement
            # this file's shared authority exists to prevent.
            return fortran_rule_to_cpp_type((ft, kind), flags)
        if implicit:
            # The rule value is the SAME shape the implicit-typing consumer
            # (ImplicitResolverPass) receives, so the conversion must be the
            # same one: ``type_mapping.fortran_rule_to_cpp_type`` is the
            # single forward (type, kind) → CppType authority (audit round-18
            # F-2 — the two paths used to disagree on kinded rules, e.g.
            # INTEGER*8 → f2c_integer here vs f2c_i8 there).
            return fortran_rule_to_cpp_type((ft, kind), flags)
        from src.ast_nodes import FortranType
        ft_obj = FortranType.from_decl(ft, kind, 0)
        return fortran_to_cpp_type(ft_obj, flags)

    def _array_value_shape(self, expr: HirExpr,
                           ctx: Optional[PassContext]) -> Optional[list]:
        """The EXTENTS of the array value *expr* denotes, or ``None``.

        An implied-shape declaration's extents are its VALUE's, so the shape
        must be read from the value's own resolved array type — the symbol
        table's for a named entity, the typed HIR node's for an expression.
        A count is not a shape: a rank-two value cannot be reconstructed from
        its element count without inventing an order, so anything whose
        type does not state per-dimension extents answers ``None``.
        """
        from src.cpp_ir.cpp_types import CppArrayType
        from src.hir.nodes import HirVariable
        t = getattr(expr, 'cpp_type', None)
        if not isinstance(t, CppArrayType) and isinstance(expr, HirVariable) \
                and ctx is not None:
            gs_sym = ctx.global_symbols.get((expr.name or "").lower())
            t = getattr(gs_sym, 'cpp_type', None) if gs_sym is not None else None
        if not isinstance(t, CppArrayType):
            return None
        out: list = []
        for e in t.extents or []:
            s = str(e).strip()
            if not s.isdigit() or s == "0":
                return None
            out.append(int(s))
        return out or None

    def _implied_shape_type(self, cpp_type: CppType, sym: HirSymbol,
                            flags: TypeMappingFlags,
                            ctx: Optional[PassContext],
                            const_exprs: Optional[Dict[str, HirExpr]] = None
                            ) -> CppType:
        """State the shape of an IMPLIED-SHAPE named constant.

        ``INTEGER, PARAMETER :: p(*) = [7, 11]`` declares an implied-shape
        array (F2018 5.4.7 / R510): the declaration's ``*`` says the shape
        comes from the VALUE, so the extent is the element count the
        initializer denotes — not the ``0`` placeholder the dimension walk
        (``src/hir/dim_expr``, where ``*`` means a dummy's ASSUMED size)
        produces for a dimension it cannot express.  Left as ``0``, the
        definition is emitted as a zero-element array carrying a non-empty
        initializer, which cannot compile ("too many initializers for
        'f2c_i4 [0]'").

        The count authority is ``param_expr.implied_shape_extent``, the same
        fold that renders the initializer's element list, so the declared
        length and the emitted values cannot disagree.  The corrected type is
        written back to the SYMBOL as well: the definition and every access
        site must read one shape, or the object is declared with one length
        and subscripted against another.

        A POINTER result is not this shape, and neither is a dummy's
        assumed-size ``*``: both are excluded by the gate — an implied shape
        has exactly ONE dimension, spelled ``*``, on a symbol that has an
        array-valued initializer to take the shape from.
        """
        from src.cpp_ir.cpp_types import CppArrayType
        from src.param_expr import implied_shape_extent
        if not isinstance(cpp_type, CppArrayType) or not cpp_type.extents:
            return cpp_type
        dims = getattr(sym, 'dimensions', None) or []
        # Every dimension is spelled ``*``: an implied-shape array may have
        # several (``x(*, *)`` / ``x(11:*, 12:*)``), and the standard takes
        # ALL the extents from the initializer's value (F2018 5.4.7), not
        # just the first.  Requiring exactly one dimension left a rank-two
        # one declared as ``f2c_i4 x[0 * 0] = 0`` — an empty array carrying
        # an initializer (measured: gap_dg_implied_shape_4).
        if not dims or any(getattr(d, 'dim_expr', None) != '*' for d in dims):
            return cpp_type
        if sym.init_value is None:
            return cpp_type
        if len(dims) > 1:
            # The SHAPE (not merely the count) comes from the value, so it
            # is read from that value's own array type — the resolved
            # initializer expression's, which is the one authority that
            # states both the extents and their lower bounds.
            value_shape = self._array_value_shape(sym.init_value, ctx)
            if value_shape is None or len(value_shape) != len(dims):
                return cpp_type
            fixed = CppArrayType(
                element_type=cpp_type.element_type,
                extents=[str(n) for n in value_shape],
                lower_bounds=[str(d.lower if getattr(d, 'lower', None) is not None else 1)
                              for d in dims],
                is_c_array=False,
                is_assumed_size=False,
                is_assumed_shape=False,
                view_base=cpp_type.view_base,
                owning_descriptor=cpp_type.owning_descriptor)
            sym.cpp_type = fixed
            if ctx is not None:
                gs_sym = ctx.global_symbols.get(sym.name.lower())
                if gs_sym is not None:
                    gs_sym.cpp_type = fixed
            return fixed
        count = implied_shape_extent(sym.init_value, self._param_values,
                                     self._renames, flags,
                                     const_exprs=const_exprs)
        if count is None or count < 1:
            # The VALUE may be a NAMED constant array rather than a
            # constructor (``integer, parameter :: x(1) = 7`` then
            # ``z(n(2):*) = x``): its declaration IS its value (F2018
            # 19.3.1), so its extent is that declaration's — the same
            # authority the rank-two branch above reads, and the same
            # question ``_elem_is_array_valued`` asks of a bare name.  A
            # constructor-only fold answered ``None`` here, which left the
            # ``*`` placeholder 0 as the extent: the constant was declared as
            # a zero-element array and ``set_lbound`` then refused to record
            # its lower bound at all (measured: gap_dg_pr68053's
            # ``z(n(2):*)`` reporting LBOUND 1 where the reference says 2).
            value_shape = self._array_value_shape(sym.init_value, ctx)
            if value_shape is None or len(value_shape) != 1:
                return cpp_type
            count = value_shape[0]
        if count is None or count < 1:
            return cpp_type
        # The count IS a compile-time fact, so the raw-C-array flag must be
        # restated with it: ``decl_resolution._mark_param_array_globals``
        # records ``is_c_array`` only for a PARAMETER array whose shape is
        # NOT compile-time, and it ran while this declaration's shape was
        # still the ``*`` placeholder — leaving the flag set on a symbol that
        # now has a constant extent makes the definition (which reads the
        # shape) and the subscript form (which reads the flag) disagree:
        # ``p(3)`` would be written ``p[(3 - 1)]`` against an ``f2c::array``.
        # The predicate is that authority's own.
        # The declaration's own LOWER bounds, when it wrote any: an
        # implied-shape array may spell them beside the ``*``
        # (``z(n(2):*)``), and F2018 5.4.7 takes only the EXTENTS from the
        # value — the bounds stay the declaration's, exactly as the rank-two
        # branch above states.  Forcing "1" here made ``lbound = 1`` correct
        # for ``p(*) = [7, 11]`` and silently wrong for every bounded form.
        #
        # A symbolic lower bound is an EXPRESSION (``n(2)``), not the
        # ``lower`` int slot, so it is rendered through the one bound
        # renderer the array-layout mapper uses — the same call
        # ``decl_resolution`` makes for the same field.
        from src.hir.dim_expr import dim_bound_to_str as _dbs
        _lbs: list = []
        for d in dims:
            if getattr(d, 'lower', None) is not None:
                _lbs.append(str(d.lower))
            elif getattr(d, 'lower_expr', None) is not None:
                _lbs.append(_dbs(d.lower_expr, lambda n: n.lower()) or "1")
            else:
                _lbs.append("1")
        fixed = CppArrayType(
            element_type=cpp_type.element_type,
            extents=[str(count)],
            lower_bounds=_lbs,
            is_c_array=False,
            is_assumed_size=False,
            is_assumed_shape=False,
            view_base=cpp_type.view_base,
            owning_descriptor=cpp_type.owning_descriptor)
        sym.cpp_type = fixed
        if ctx is not None:
            gs_sym = ctx.global_symbols.get(sym.name.lower())
            if gs_sym is not None:
                gs_sym.cpp_type = fixed
        return fixed

    def _fold_param_values(self, scoped: Optional[Dict[str, str]]) -> Dict[str, str]:
        """*scoped* first, the flat table behind it (see ``_resolve_hir_expr``).

        The scoped table holds every constant the DECLARING unit can name
        with the value of the entity that spelling denotes THERE.  The flat
        ``self._param_values`` is name-keyed across the whole file, so with
        two modules declaring one spelling it holds only the last value
        scanned; it is therefore consulted only for a name the scoped table
        cannot answer (a cross-file USE import seeded by
        ``seed_param_values_from_imports``).
        """
        if not scoped:
            return self._param_values
        out = dict(scoped)
        for k, v in self._param_values.items():
            out.setdefault(k, v)
        return out

    def _visible_param_values(self, unit_key: Tuple[Optional[str], str],
                              ctx: Optional[PassContext]) -> Dict[str, str]:
        """``name → rendered value`` for the constants *unit_key* can name.

        The scope is the authority, not the spelling: the unit's own
        declarations (``_unit_param_values``), then every constant its scope
        holds through USE association — read from the module that DECLARES
        it, via ``_param_sym_owner`` (ModuleUsePass installs the declaring
        module's OWN symbol object into the using unit's scope, so identity
        answers "which unit's value does this spelling denote" for the two
        modules of one file, which a name-keyed table cannot).

        A same-file module is defined before the units that USE it (F2018
        11.2.1 / a USE of a module defined later in the same file is not
        accepted by the reference compiler), so the declaring unit is always
        scanned first and its value is already in ``_unit_param_values``.
        """
        out: Dict[str, str] = dict(self._unit_param_values.get(unit_key) or {})
        gs = getattr(ctx, 'global_symbols', None) if ctx is not None else None
        if gs is None:
            return out
        for name in gs.current_scope_keys():
            sym = gs.lookup_current(name)
            if sym is None or not sym.is_parameter:
                continue
            owner = self._param_sym_owner.get(id(sym))
            if owner is None or owner == unit_key:
                continue
            value = (self._unit_param_values.get(owner) or {}).get(name)
            if value:
                out.setdefault(name, value)
        return out

    def _resolve_hir_expr(self, expr: Optional[HirExpr],
                          flags: TypeMappingFlags,
                          target_cpp_type: Optional[Any] = None,
                          ctx: Optional[PassContext] = None,
                          const_exprs: Optional[Dict[str, HirExpr]] = None,
                          unit_key: Optional[Tuple[Any, str]] = None,
                          param_values: Optional[Dict[str, str]] = None) -> str:
        """Resolve a PARAMETER initializer expression to a C++ literal string.

        Operates on HIR expression nodes, not raw AST dicts.  Rendering
        itself lives in the shared ``src/param_expr`` module (the
        single authority for HIR constant-expression rendering — reused by
        ModuleUsePass for USE-imported module PARAMETER inlining), so the
        file-scope and cross-file paths can never diverge on what a constant
        expression renders to.

        *param_values* is the table of constants the spelling refers to in
        the DECLARING unit's scope (``_visible_param_values``); the flat
        ``self._param_values`` is only its fallback for a name the scoped
        table cannot attribute.

        ``ctx`` supplies the DECLARED SHAPE of an array entity by name —
        the symbol table's own ``dimensions`` — so a constant expression
        written as ``RESHAPE([...], SHAPE(a))`` folds even when ``a`` is the
        constant being declared (``SIZE``/``SHAPE`` of a declaration are
        properties of that declaration, not of a value).
        """
        if expr is None:
            return ""
        shape_of = None
        if ctx is not None:
            gs = ctx.global_symbols

            def _bound(d: Any, which: str) -> Optional[int]:
                """One dimension's bound, folded from the DECLARATION.

                A bound is a specification expression (F2018 8.5.8.2), so
                ``integer, dimension(1-min(n,2)/2:n) :: arr`` states a
                bound that is neither a literal nor a bare name.  It is still
                a constant when the names in it are PARAMETERs, and the HIR
                keeps the parsed expression for exactly this question
                (``HirDim.lower_expr`` / ``upper_expr``).  Reading only the
                ``int`` fields answered the DEFAULT lower bound of 1 where the
                declaration says 0 — ``parameter :: i = lbound(arr,1)`` folded
                to 1 and the program's own assertion failed (measured:
                gap_dg_bound_simplification_3).

                ``None`` means "not a compile-time bound", which the callers
                answer as they always have — an omitted lower bound is 1
                (8.5.8.2), and an extent nothing can state stays unresolved.
                """
                from src.hir.const_expr import eval_kind_constant
                if which == "lower":
                    if isinstance(d.lower, int):
                        return d.lower
                    if d.lower_expr is not None:
                        return eval_kind_constant(d.lower_expr, gs)
                    return 1          # an omitted lower bound is 1
                if isinstance(d.upper, int):
                    return d.upper
                if d.upper_expr is not None:
                    return eval_kind_constant(d.upper_expr, gs)
                return None

            def shape_of(name: str) -> Optional[list]:
                sym = gs.get(name) if gs is not None else None
                if sym is None or not sym.is_array or not sym.dimensions:
                    return None
                dims = []
                for d in sym.dimensions:
                    _hi = _bound(d, "upper")
                    if _hi is None:
                        return None
                    lo = _bound(d, "lower")
                    if lo is None:
                        return None
                    # An upper bound BELOW the lower one leaves an empty
                    # range whose extent is 0 (F2018 5.3.8.3), never a
                    # negative count.
                    dims.append(max(_hi - lo + 1, 0))
                return dims

            def lbound_of(name: str) -> Optional[list]:
                # The other half of a section's subscript arithmetic: a
                # constant declared with explicit lower bounds is indexed
                # from them, exactly as the declaration says.
                sym = gs.get(name) if gs is not None else None
                if sym is None or not sym.is_array or not sym.dimensions:
                    return None
                out = []
                for d in sym.dimensions:
                    lo = _bound(d, "lower")
                    if lo is None:
                        return None
                    out.append(lo)
                return out
        _const = dict(const_exprs or {})
        # A named constant's declaration IS its value: the SAME unit's
        # PARAMETER declarations are the base a section/substring fold reads
        # (``expect(*) = s0(:)(2:3)``), so the table handed down holds this
        # unit's declarations merged with the ones already collected.
        if unit_key is not None:
            _const.update(self._unit_const_decls.get(unit_key, {}))
        return resolve_hir_param_expr(
            expr, param_values=self._fold_param_values(param_values),
            target_cpp_type=target_cpp_type,
            struct_types=self._struct_types,
            renames=self._renames, flags=flags,
            array_shape=shape_of,
            array_lbound=lbound_of,
            const_exprs=_const or None) or ""
