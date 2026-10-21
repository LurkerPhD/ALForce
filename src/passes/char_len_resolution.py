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

A ``LEN(sym)`` inquiry may depend on *sym*'s own CHARACTER length, which can
itself be a specification expression resolved by this pass (e.g.
``CHARACTER(LEN(TSET_CHR_LEN))`` with ``CHARACTER(2*BYTE) :: TSET_CHR_LEN``,
BYTE a USE-imported named constant).  Because the pipeline visits units in
path order, the consumer may be processed before the provider; resolution is
therefore iterated to a fixed point — declarations whose LEN() target is not
finalized yet keep their marker and are retried on the next round — so the
resolved lengths never depend on unit processing order.
"""

from __future__ import annotations
from typing import (AbstractSet, Any, Dict, List, Mapping, Optional, Set,
                    Tuple)

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.const_expr import eval_kind_constant as _eval_kind_constant
from src.hir.params import is_parameter_decl
from src.passes.module_type_snapshots import sync_module_type_snapshots
from src.hir.nodes import (
    HirDeclaration, HirUnitKind, HirLiteral, HirUnaryOp, HirBinaryOp,
    HirVariable, HirStructureDef, HirUnit, HirExpr, HirStructureMember,
    HirSymbol,
)
from src.cpp_ir.cpp_types import (CppArrayType, CppNamedType, CppStringType,
                                  CppType, char_kind_of)


class CharLenResolutionPass(Pass):
    """Resolve USE-imported CHARACTER length-specifier symbols to lengths."""

    name = "char-len-resolution"
    description = "Resolve CHARACTER length-specifier named constants / LEN() inquiries to integer lengths"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "module_vars",
                          "external_module_use", "module_rename_map"}
    produces: Set[str] = {"hir_units", "global_symbols", "module_vars",
                          "external_module_use"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        gs = ctx.global_symbols
        # A LEN(sym) length specification may depend on a CHARACTER variable
        # declared in ANOTHER unit whose own length is itself a specification
        # expression (e.g. CHARACTER(LEN(TSET_CHR_LEN)) with TSET_CHR_LEN
        # declared CHARACTER(2*BYTE), BYTE a USE-imported named constant).
        # The pipeline processes units in path order, so a consumer unit may
        # be visited BEFORE the provider unit: reading the provider's
        # still-unresolved placeholder length (1) would silently degrade the
        # consumer to fstring<1>.  Resolve to a fixed point instead —
        # declarations whose LEN() target is not finalized yet keep their
        # marker and are retried on the next round.
        units = self._flatten_units(ctx.hir_units)
        self._decl_index: Optional[Dict[str, List[HirDeclaration]]] = \
            self._build_decl_index(units)
        self._struct_defs = self._build_struct_def_index(units)
        try:
            for _round in range(len(units) + 1):
                progress = False
                deferred = False
                for hu in units:
                    # ``_retype_symbol`` keeps the scoped symbol table in
                    # sync with the resolved declaration length; it must
                    # resolve the unit-scoped symbols, so set the current
                    # unit per unit (same as KindResolutionPass) — without it
                    # ``gs.get`` only sees the global scope and the length-1
                    # placeholder survives on the unit symbol, feeding a
                    # wrong hidden length to call lowering.
                    #
                    # The host-association parent comes from the symbol table
                    # itself: SymbolCollectorPass (pass 2) recorded each
                    # CONTAINS child's host keyed by the child's own
                    # ``(file_id, unit)`` identity, and ``set_current_unit``
                    # derives the host from that record.  A locally built
                    # name-keyed child→host map — what this pass used to pass
                    # here — collapses same-named children (two files' INNER1)
                    # onto one entry, the exact proxy the keyed record
                    # replaced (gap_same_name_contains; AGENTS.md §5/#8).
                    gs.set_current_unit(hu.name.lower(),
                                        file_id=hu.file_id or "")
                    p, d = self._resolve_unit(hu, ctx)
                    progress = progress or p
                    deferred = deferred or d
                if not deferred:
                    break
                if not progress:
                    # A deferred LEN() target that never finalizes (e.g. a
                    # circular length dependency) — degrade the stragglers so
                    # no marker survives into lowering.
                    self._finalize_deferred(units, ctx)
                    break
            else:
                # Round cap reached with a still-open LEN() chain — fall
                # back to assumed-length for the stragglers.
                self._finalize_deferred(units, ctx)
        finally:
            self._decl_index = None
        gs.set_current_unit(None)
        return PassResult.success(input_data)

    @staticmethod
    def _flatten_units(hir_units: List[HirUnit]) -> List[HirUnit]:
        """Flatten top-level units plus their CONTAINS children, in order.

        The units carry their own ``file_id``, so each keeps its identity
        when its scope is entered (``set_current_unit(..., file_id=...)``).
        """
        units = []
        for hu in hir_units:
            units.append(hu)
            for child in getattr(hu, 'contains', []):
                units.append(child)
        return units

    def _build_decl_index(self, units: List[HirUnit]) -> Dict[str, List[HirDeclaration]]:
        """Index variable name → declaring CHARACTER HirDeclaration.

        The scoped symbol table carries each symbol's *current* cpp_type
        (the parse-time placeholder length 1 until this pass resolves it),
        so it cannot answer "is this symbol's length finalized yet?".  That
        answer lives on the declaration's markers (``length_name`` /
        ``length_expr``): a LEN(sym) inquiry may be resolved only once sym's
        own declaration has been resolved (markers cleared).
        """
        index: dict = {}
        for hu in units:
            for stmt in hu.body:
                if not isinstance(stmt, HirDeclaration):
                    continue
                if not (stmt.var_type or "").upper().startswith("CHARACTER"):
                    continue
                for sym in stmt.variables:
                    index.setdefault(sym.name.lower(), []).append(stmt)
        return index

    @staticmethod
    def _build_struct_def_index(units: List[HirUnit]) -> Dict[str, Any]:
        """Derived-type name → its HirStructureDef.

        A constant's VALUE may be a part reference (``z%name`` over a
        constant array of a derived type), and the element's length is then
        the MEMBER's declared CHARACTER length — a fact of the type's own
        definition, which this pass can read before TypeDeclPass maps it.
        """
        out: Dict[str, Any] = {}
        for hu in units:
            for stmt in hu.body:
                if isinstance(stmt, HirStructureDef) and stmt.name:
                    out.setdefault(stmt.name.lower(), stmt)
        return out

    def _member_part_length(self, init: Any,
                            ctx: PassContext) -> Optional[int]:
        """Element CHARACTER length of a part reference over a constant.

        ``character(len=*), parameter :: names2(2) = z%name`` (F2018 7.4.4.2:
        the value is the part reference, and its length is the length of the
        part) — the member's OWN declaration states it, so it is read from the
        type definition rather than guessed from the (absent) character
        channel, which answers a part reference of a non-scalar with None.
        ``None`` when the operand is not such a reference, or the member is
        not a CHARACTER with a compile-time length.
        """
        from src.hir.nodes import HirMemberAccess

        node = init
        # ``z%name`` may arrive with subscripts on the member itself.
        if not isinstance(node, HirMemberAccess):
            return None
        target = node.target
        name = getattr(target, 'name', None)
        if not name:
            return None
        sym = ctx.global_symbols.get(str(name).lower())
        cpp_type = getattr(sym, 'cpp_type', None)
        while isinstance(cpp_type, CppArrayType):
            cpp_type = cpp_type.element_type
        if not isinstance(cpp_type, CppNamedType):
            return None
        struct = self._struct_defs.get((cpp_type.name or '').lower())
        if struct is None:
            return None
        member_name = (node.member or '').lower()
        for member in struct.members:
            if (member.name or '').lower() != member_name:
                continue
            if not (member.var_type or '').upper().startswith("CHARACTER"):
                return None
            length = getattr(member, 'char_len', 0) or 0
            return length if length > 0 else None
        return None

    def _provider_pending(self, name: str) -> bool:
        """True when a LEN(sym) target's own length is not finalized yet.

        A converted unit's CHARACTER variable is finalized once its declaring
        declaration's length markers are cleared (resolved or degraded); a
        name with no converted-unit declaration is a native/external symbol
        whose cpp_type comes from the ModuleUsePass snapshot — authoritative.
        """
        decls = self._decl_index.get((name or "").lower(), []) \
            if self._decl_index else []
        return any(d.length_name or d.length_expr is not None
                   for d in decls)

    def _finalize_deferred(self, units: List[HirUnit],
                           ctx: PassContext) -> None:
        """Degrade declarations still carrying an unresolved LEN() marker."""
        for hu in units:
            ctx.global_symbols.set_current_unit(
                hu.name.lower(), file_id=hu.file_id or "")
            self._resolve_unit(hu, ctx, force_degrade=True)

    def _resolve_unit(self, hu: HirUnit, ctx: PassContext,
                      force_degrade: bool = False) -> Tuple[bool, bool]:
        """Resolve one unit's CHARACTER length specifiers.

        Returns ``(progress, deferred)``:
          - ``progress`` — True when at least one declaration was finalized
            (resolved or degraded) this round.
          - ``deferred``  — True when at least one LEN() inquiry remains
            unresolved because its target symbol's own length is not
            finalized yet; the declaration keeps its marker and is retried
            on the next round.
        """
        key = (hu.file_id, hu.name.lower())
        result_names = self._result_var_names(hu)
        dummy_names = {p.name.lower() for p in hu.params
                       if p.name and not p.is_alternate_return}
        progress = False
        deferred = False
        for stmt in hu.body:
            if isinstance(stmt, HirStructureDef):
                # A derived-type member may carry a USE-imported CHARACTER
                # length specifier (``CHARACTER(LEN=JCARD_LEN) :: method``)
                # exactly like a module variable: the parser folds only local
                # PARAMETERs, so ``member.length_name`` / ``length_inquiry``
                # / ``length_expr`` hold the symbol and this pass resolves it
                # against the same authorities.  TypeDeclPass maps the member
                # AFTER this pass, so rewriting ``member.char_len`` here gives
                # the struct body the correct member width (f2c::fstring<16>,
                # not the parse-time placeholder fstring<1>) — mirroring how
                # KindResolutionPass resolves ``member.kind_name``.
                for member in stmt.members:
                    resolved, member_deferred = self._resolve_member_length(
                        member, key, ctx)
                    progress = progress or resolved
                    deferred = deferred or member_deferred
                continue
            if not isinstance(stmt, HirDeclaration):
                continue
            # A parses-as-assumed length has THREE sources, and the order is
            # the standard's: only if neither an expression nor a symbol
            # resolves is the statement's own KIND the fallback.
            if stmt.length_expr is not None:
                length = self._resolve_expr_length(stmt.length_expr, key, ctx)
            elif stmt.length_name:
                length = self._resolve_length(
                    stmt.length_name, stmt.length_inquiry, key, ctx)
            elif is_parameter_decl(stmt) and (
                    (stmt.length or 0) < 0
                    or self._implicit_assumed_char(stmt, hu)):
                # ``CHARACTER(LEN=*), PARAMETER``: the length is the value's
                # (F2018 7.4.4.2), and that value may be a constant expression
                # the AST→HIR bridge could not see whole — it runs before any
                # symbol table exists, so a value naming a SIBLING constant
                # arrived unresolved (``p = 'ab'//q`` folded only to a
                # zero-length placeholder, and the constant then declared a
                # width-0 object that stores nothing).  Resolving here reads
                # the SAME value authority the PARAMETER renderers use,
                # against the populated table, so the length and the value
                # cannot disagree.
                #
                # Per VARIABLE, not per declaration: one declaration may
                # declare several named constants, and each takes ITS OWN
                # value's length (``a = 'x', b = 'yyyy'`` is 1 and 4 —
                # F2018 7.4.4.2 answers per entity).  A declaration-level
                # length would re-type every sibling to the first one's.
                if self._resolve_param_value_lengths(stmt, key, ctx):
                    progress = True
                continue
            else:
                continue
            declares_result = any(
                sym.name.lower() in result_names for sym in stmt.variables)
            if length is None or length < 1:
                if (length is None and stmt.length_inquiry
                        and self._provider_pending(stmt.length_name)
                        and not force_degrade):
                    # The LEN() target's own length is not finalized yet
                    # (its declaring unit is processed later) — keep the
                    # marker and retry next round instead of reading the
                    # placeholder width.
                    deferred = True
                    continue
                # The length symbol is not a resolvable named constant — an
                # automatic-length CHARACTER whose length is a dummy argument,
                # or an unresolvable name.  Degrade to the assumed-length (-1)
                # marker (the historical star-form behavior) so CharLenPass
                # emits the hidden-length ABI, never a silently wrong width-1
                # type.
                self._degrade_assumed(stmt, ctx, dummy_names)
                if declares_result:
                    # Keep the unit return type in sync with the result
                    # declaration: the automatic-length ABI (hidden result
                    # buffer + length) is exactly the assumed-length one.
                    # The result's CHARACTER KIND rides along — it is the
                    # other half of the result's type (F2018 7.4.4.2).
                    hu.return_type = CppStringType(
                        length=-1, char_kind=stmt.kind or 0)
                progress = True
                continue
            stmt.length = length
            stmt.length_name = ""  # resolved — clear the marker
            stmt.length_expr = None  # resolved — clear the marker
            for sym in stmt.variables:
                self._retype_symbol(sym, length, ctx, hu.name.lower())
            if declares_result:
                hu.return_type = CppStringType(
                    length=length, char_kind=stmt.kind or 0)
            progress = True
        return progress, deferred

    def _resolve_member_length(self, member: HirStructureMember, key: Tuple[str, str],
                               ctx: PassContext) -> Tuple[bool, bool]:
        """Resolve one derived-type member's CHARACTER length specifier.

        Mirrors the declaration path: ``length_expr`` (a specification
        expression) folds through ``_resolve_expr_length``; a bare
        ``length_name`` resolves through ``_resolve_length`` (an integer
        named constant, or a ``LEN(sym)`` inquiry when ``length_inquiry``).
        On success ``member.char_len`` is rewritten so TypeDeclPass maps the
        struct member to the correct ``fstring<N>`` width.

        Returns ``(resolved, deferred)``:
          - ``resolved`` — True when the member's length was resolved.
          - ``deferred`` — True when a ``LEN(sym)`` inquiry stays open
            because *sym*'s own length is not finalized yet (the fixed-point
            contract of the declaration path); the member keeps its marker
            and is retried on the next round.  An unresolvable member keeps
            the parse-time ``char_len`` (the historical degradation) and
            reports neither flag.
        """
        if member.length_expr is not None:
            length = self._resolve_expr_length(member.length_expr, key, ctx)
        elif member.length_name:
            if member.length_inquiry \
                    and self._provider_pending(member.length_name):
                # Same fixed-point rule as the declaration path: do not read
                # the provider's placeholder width on an early round.
                return False, True
            length = self._resolve_length(
                member.length_name, member.length_inquiry, key, ctx)
        else:
            return False, False
        if length is None or length < 1:
            return False, False
        member.char_len = length
        member.length_name = ""  # resolved — clear the marker
        member.length_expr = None  # resolved — clear the marker
        return True, False

    def _resolve_param_value_lengths(self, stmt: HirDeclaration,
                                     key: Tuple[str, str],
                                     ctx: PassContext) -> bool:
        """Give each named constant in *stmt* its own value's LEN.

        F2018 7.4.4.2 answers per named constant, so a declaration declaring
        several (``character(len=*), parameter :: a = 'x', b = 'yyyy'``) has
        one length per variable — each is re-typed from ITS OWN value.  True
        when at least one was resolved.

        The characters come from ``hir.const_expr``'s CHARACTER channel — the
        same authority the PARAMETER renderers read — so this pass cannot
        answer a length that disagrees with the value emitted.  The declaring
        unit's USE-rename aliases and native-module imports are folded in
        through the same bridge the LEN() inquiry path uses, so a value
        spelled with an alias resolves exactly as it does there.
        """
        from src.hir.const_expr import character_constant_value
        ext_imports = (ctx.external_module_use or {}).get(key, {})
        renames = self._renames_for(key, ctx)
        resolved = False
        for sym in stmt.variables:
            value = character_constant_value(
                self._substitute_external_names(sym.init_value, ext_imports),
                ctx.global_symbols, renames=renames)
            if value:
                self._retype_symbol(sym, len(value), ctx)
                resolved = True
                continue
            # An ARRAY named constant's value is an array CONSTRUCTOR, which
            # the scalar CHARACTER channel does not answer (it is not one
            # CHARACTER value).  Its element length is the longest element's:
            # an untyped constructor's element length is that of its values
            # (F2018 7.8), so ``character(*), parameter :: s(*) = ['abcd',
            # 'efgh']`` is length 4.  Left unresolved, every consumer —
            # ``character(len(s))`` and a component default — took the
            # width-0 placeholder and degraded to ``fstring<1>``.
            # A SUBSTRING of a constant array — ``expect(*) = s0(:)(2:3)``
            # — is a constant CHARACTER by its own bounds: the length of a
            # substring is ``hi - lo + 1`` (F2018 9.4.2.2), independent of the
            # base's length, so the element width is stated from the
            # declaration itself.
            sub_len = self._substring_value_length(sym.init_value)
            if sub_len:
                self._retype_symbol(sym, sub_len, ctx)
                resolved = True
                continue
            elem_len = self._constructor_element_length(
                sym.init_value, ext_imports, ctx, renames)
            if elem_len:
                self._retype_symbol(sym, elem_len, ctx)
                resolved = True
                continue
            part_len = self._member_part_length(sym.init_value, ctx)
            if part_len:
                self._retype_symbol(sym, part_len, ctx)
                resolved = True
        return resolved

    @staticmethod
    def _substring_value_length(init: Any) -> Optional[int]:
        """LEN of a constant substring value, or None.

        Both bounds must be constant INTEGERs: the standard fixes a
        substring's length as ``hi - lo + 1`` (F2018 9.4.2.2), so a value
        with literal bounds states its width without reading the base.  An
        OMITTED lower bound is 1 (F2018 9.4.2.1), which is a stated bound, not
        a missing one: ``s(:)(:1)`` has length 1 (pr98017).  An omitted upper
        bound is the base's length, which this helper cannot state without
        reading the base, so it stays unresolved rather than guessed.
        """
        from src.hir.nodes import HirSubstringRef
        if not isinstance(init, HirSubstringRef):
            return None
        lo = 1 if init.start is None \
            else getattr(init.start, 'value', None)
        hi = getattr(getattr(init, 'end', None), 'value', None)
        if not isinstance(lo, int) or not isinstance(hi, int):
            return None
        return hi - lo + 1 if hi >= lo else None

    @staticmethod
    def _implicit_assumed_char(stmt: HirDeclaration, hu: HirUnit) -> bool:
        """Whether *stmt*'s entities take an ASSUMED length from IMPLICIT.

        ``IMPLICIT CHARACTER(LEN=*)(Q)`` is legal (F2018 R865), and an entity
        typed by such a rule takes its length from its own declaration — for
        a named constant, from its value (7.4.4.2).  The rule's length is
        carried as the same ``-1`` assumed-length marker a declaration uses,
        so this asks the unit's rules (``hir.implicit``'s one traversal) for
        a CHARACTER rule of that width and the entity's letter.  An entity
        with its own explicit type is not typed by the rule and is skipped.
        """
        from src.hir.implicit import collect_implicit_rules
        rules, _is_none = collect_implicit_rules(hu)
        for sym in stmt.variables:
            if (sym.fortran_type or "").strip():
                continue
            rule = rules.get((sym.name or " ")[:1].lower())
            if isinstance(rule, (tuple, list)) and len(rule) > 1:
                base, kind = str(rule[0] or "").upper(), rule[1]
                if base.startswith("CHARACTER") and (kind or 0) < 0:
                    return True
        return False

    def _constructor_element_length(self, init: Any,
                                    ext_imports: Mapping[str, Mapping[str, Any]],
                                    ctx: PassContext,
                                    renames: Optional[Mapping[str, str]]
                                    ) -> Optional[int]:
        """Element CHARACTER length of an array-constructor value, or None.

        Every element is read through the same CHARACTER channel the scalar
        case uses, so the length and the emitted values cannot disagree.  An
        ac-implied-do (whose values come from a per-iteration binding this
        pass does not perform) or an element that is not a constant
        CHARACTER leaves the answer None — the caller then keeps its
        placeholder rather than stating a length from a partial walk.
        """
        from src.hir.const_expr import character_constant_value
        from src.hir.nodes import HirArrayConstructor, HirImpliedDo
        if not isinstance(init, HirArrayConstructor):
            return None
        if not init.elements:
            # An EMPTY constructor still states its element type when it
            # carries a type-spec, and F2018 7.4.4.2 makes that spec the
            # element's length: ``character(*), parameter :: t(*) =
            # [ character(31) :: ]`` declares LEN 31 with zero elements.
            # Reading the values instead answered 0, so LEN(t) was 0 where
            # gfortran answers 31 (measured: gap_dg_pr65429, STOP 2).
            _spec = getattr(init, 'type_spec', None)
            _len = getattr(_spec, 'length', None) if _spec is not None else None
            return _len if isinstance(_len, int) and _len > 0 else None
        longest = 0
        for elem in init.elements:
            if elem is None:
                return None
            if isinstance(elem, HirImpliedDo):
                # An ac-implied-do CONTRIBUTES its body's values once per
                # iteration (F2018 7.8), so its elements' lengths count too:
                # ``character(*), parameter :: c(*) = (/(char(96+i), i=1,n)/)``
                # is length 1.  WHICH values the DO iterates is not decided
                # here — ``param_expr.implied_do_values`` owns that rule —
                # and each iteration's body is folded with the do-variable
                # bound to a literal, so a per-iteration width (``repeat(...,
                # i)``) would still be answered exactly.
                from src.param_expr import implied_do_values
                from src.hir.const_expr import eval_kind_constant
                from src.hir.nodes import HirLiteral as _HLit
                # The RANGE is a constant-integer expression (named
                # constants included), folded through the one kind/value
                # authority; ``implied_do_values`` then owns WHICH values
                # that range iterates.
                _bounds: List[Optional[HirLiteral]] = []
                for _b in (elem.start, elem.end,
                           elem.step if elem.step is not None else None):
                    if _b is None:
                        _bounds.append(None)
                        continue
                    _v = eval_kind_constant(_b, ctx.global_symbols,
                                            renames=renames)
                    if _v is None:
                        return None
                    _bounds.append(_HLit(value=_v, lit_type="INTEGER"))
                import dataclasses as _dc
                values = implied_do_values(
                    _dc.replace(elem, start=_bounds[0], end=_bounds[1],
                                step=_bounds[2]), None, renames)
                if not values:
                    return None
                for v in values:
                    body = self._bind_do_variable(elem.body, elem.var,
                                                  _HLit(value=v,
                                                        lit_type="INTEGER"))
                    if body is None:
                        return None
                    for item in body:
                        value = character_constant_value(
                            self._substitute_external_names(item,
                                                            ext_imports),
                            ctx.global_symbols, renames=renames)
                        if value is None:
                            return None
                        longest = max(longest, len(value))
                continue
            value = character_constant_value(
                self._substitute_external_names(elem, ext_imports),
                ctx.global_symbols, renames=renames)
            if value is None:
                return None
            longest = max(longest, len(value))
        return longest or None

    @classmethod
    def _bind_do_variable(cls, body: Any, var: str,
                          replacement: Any) -> Optional[list]:
        """*body* with every reference to the implied-do variable replaced.

        F2018 19.4(6): the do-variable has the scope of the construct, so a
        fold of the body must read it as the iteration's value.  The walk is
        generic over the expression dataclasses (``dataclasses.replace`` on
        each field) so a new node kind cannot silently keep the name.
        """
        import dataclasses as _dc
        from src.hir.nodes import HirExpr, HirVariable

        def walk(node: Any) -> Any:
            if isinstance(node, HirVariable):
                return replacement if node.name.lower() == var.lower() else node
            if not _dc.is_dataclass(node):
                return node
            changes = {}
            for f in _dc.fields(node):
                val = getattr(node, f.name)
                if isinstance(val, list):
                    changes[f.name] = [walk(x) for x in val]
                elif _dc.is_dataclass(val):
                    changes[f.name] = walk(val)
            _obj: Any = node
            return _dc.replace(_obj, **changes) if changes else node

        if not isinstance(body, list):
            return None
        return [walk(b) for b in body]

    def _renames_for(self, key: Tuple[str, str],
                     ctx: PassContext) -> Optional[Mapping[str, str]]:
        """This unit's USE-rename alias map (``{local: declared}``) or None.

        ``ctx.module_rename_map`` is the authority (keyed like the symbol
        scopes, and declared in this pass's ``requires``); a caller without an
        entry folds with the historical single-spelling lookup.
        """
        return (ctx.module_rename_map or {}).get(key)

    def _resolve_expr_length(self, expr: HirExpr, key: Tuple[str, str],
                             ctx: PassContext) -> Optional[int]:
        """Evaluate a CHARACTER length specification expression.

        A length type parameter is a specification expression: an integer
        expression over literal constants and named constants (e.g.
        ``10*JCARD_LEN``).  Named constants resolve through the same two
        authorities ``_resolve_length`` uses — the external-module map first
        (modules staying native Fortran), then the global symbol table
        (converted modules / same-file named constants).  Returns ``None``
        when any name is not a resolvable constant.
        """
        ext_imports = (ctx.external_module_use or {}).get(key, {})
        substituted = self._substitute_external_names(expr, ext_imports)
        return _eval_kind_constant(substituted, ctx.global_symbols)

    def _substitute_external_names(self, expr: Optional[HirExpr],
                                   ext_imports: Mapping[str, Mapping[str, Any]]
                                   ) -> Optional[HirExpr]:
        """Replace external-module named-constant leaves with their values.

        Accepts and returns ``None`` — a declaration whose length
        specification is absent has no names to substitute, and the caller
        passes its (Optional) ``length_expr`` straight through.

        ``_eval_kind_constant`` resolves names through the global symbol table
        only; a length specification expression may reference a named constant
        of a native (unconverted) module, which lives in the external-module
        use map.  Substitute those leaves with their integer value so the
        shared evaluator sees only constants and global symbols.
        """
        if expr is None:
            return None
        if isinstance(expr, HirLiteral):
            return expr
        if isinstance(expr, HirUnaryOp):
            return HirUnaryOp(
                op=expr.op,
                operand=self._substitute_external_names(
                    expr.operand, ext_imports))
        if isinstance(expr, HirBinaryOp):
            return HirBinaryOp(
                op=expr.op,
                left=self._substitute_external_names(expr.left, ext_imports),
                right=self._substitute_external_names(expr.right, ext_imports))
        if isinstance(expr, HirVariable):
            name = expr.name.lower()
            info = ext_imports.get(name)
            if info is not None:
                init: Optional[Any] = info.get("init_value")
                value: Optional[int] = None
                if init is not None:
                    try:
                        value = int(init)
                    except (ValueError, TypeError):
                        value = None
                if value is not None:
                    return HirLiteral(value=value, lit_type="INTEGER")
            return expr
        return expr

    def _result_var_names(self, hu: HirUnit) -> Set[str]:
        """Return variable names that are this FUNCTION's result variable."""
        if hu.kind != HirUnitKind.FUNCTION:
            return set()
        names = {hu.name.lower()}
        result_name = (getattr(hu, 'result_name', '') or '').lower()
        if result_name:
            names.add(result_name)
        return names

    def _degrade_assumed(self, stmt: HirDeclaration, ctx: PassContext,
                         dummy_names: AbstractSet[str] = frozenset()) -> None:
        """Drop an unresolvable length specifier back to assumed-length.

        ``CHARACTER*(N)`` / ``CHARACTER x*(N)`` where ``N`` is a dummy
        argument is an automatic-length CHARACTER, whose C++ ABI is exactly
        the assumed-length one (a hidden length parameter).  An unresolvable
        symbol therefore restores the ``length == -1`` marker so CharLenPass
        classifies the parameter/declaration correctly.

        Only DUMMY declarations may be cleared to ``cpp_type=None`` (their
        assumed-length ABI is re-derived by CharLenPass).  A local automatic
        object (e.g. a CONTAINS subprogram's ``CHARACTER(LEN=host_dummy)`` or
        ``CHARACTER(len_var*byte)`` — the length is a host dummy or a module
        variable, never a named constant) has no hidden-length parameter, so
        clearing its type would leave it permanently untyped and fail the H008
        expression-typing gate on every reference to it.  Instead its length
        is a run-time value fixed at procedure entry: the object becomes
        ``f2c::fstring_dyn`` (the same runtime-length, fixed-once semantics)
        and the length marker is retained so lowering emits
        ``fstring_dyn v; v.resize(<len-expr>);``.  The parse-time placeholder
        ``fstring<1>`` would silently mis-size the object and feed a wrong
        hidden length to every CHARACTER call (CharLenPass never sees the
        declaration — it only classifies parameters and returns).
        """
        stmt.length = -1
        gs = ctx.global_symbols
        for sym in stmt.variables:
            # The declared CHARACTER KIND (F2018 7.4.4.2) is not what this
            # degradation is about, so it travels with each replacement type —
            # losing it would revert the symbol to the default-kind identity.
            _kind = char_kind_of(sym.cpp_type)
            if sym.name.lower() in dummy_names:
                # Assumed-length marker, not None: CharLenPass identifies the
                # parameter via ``stmt.length == -1`` and lowering emits the
                # fstring_view ABI from ``is_assumed_char``, but
                # ExprTypeResolutionPass types every reference from the
                # symbol's ``cpp_type`` — a None here would leave each use of
                # the dummy (e.g. ``WRITE(...,) word``) untyped and fail the
                # H008 gate.
                sym.cpp_type = CppStringType(length=-1, char_kind=_kind)
                gsym = gs.get(sym.name.lower())
                if gsym is not None:
                    gsym.cpp_type = CppStringType(length=-1, char_kind=_kind)
                continue
            # Local automatic-length CHARACTER: replace the placeholder
            # fstring<1> with the runtime-length fstring_dyn.  The length
            # markers (``length_name`` / ``length_inquiry`` /
            # ``length_expr``) are retained — for both dummies and locals —
            # because lowering needs the run-time length expression for the
            # ``resize(...)`` initializer; CharLenPass classifies assumed
            # dummies from ``stmt.length == -1`` alone, never the markers.
            # Arrays (``CHARACTER(LEN=expr) :: A(n)``) get the same
            # element type — every element is a fstring_dyn resized to the
            # run-time length at procedure entry.
            scalar_type = sym.cpp_type
            if isinstance(scalar_type, CppArrayType):
                scalar_type = scalar_type.element_type
            new_type: CppType
            if (isinstance(scalar_type, CppStringType)
                    and not scalar_type.deferred):
                # A POINTER's length is fixed by its own declaration and its
                # storage is the TARGET's, so it is not an automatic-length
                # object: the type records the pointer-shape (a runtime
                # (address, length) view) and the runtime length stays a
                # marker for the lowerer's ``set_len`` — the association
                # itself never resizes anything (F2018 7.4.4.2: only a
                # DEFERRED type parameter takes the target's length).
                # The POINTER attribute is read from THIS declaration: the
                # attribute list is the declaration's own statement of it
                # (symbol_collector applies it to the SYMBOL-TABLE entry, a
                # different object from the ``stmt.variables`` entry walked
                # here).
                _is_ptr = bool(getattr(sym, 'is_f90_pointer', False)) or any(
                    str(_a).strip().upper() == "POINTER"
                    for _a in (stmt.attributes or ()))
                new_scalar = (CppStringType(length=0, deferred=False,
                                            pointer_view=True, char_kind=_kind)
                              if _is_ptr
                              else CppStringType(length=0, deferred=True,
                                                 char_kind=_kind))
                if isinstance(sym.cpp_type, CppArrayType):
                    arr_type = sym.cpp_type
                    new_type = CppArrayType(
                        element_type=new_scalar,
                        extents=list(arr_type.extents),
                        lower_bounds=list(arr_type.lower_bounds),
                        is_c_array=arr_type.is_c_array,
                        is_assumed_size=arr_type.is_assumed_size,
                        is_assumed_shape=arr_type.is_assumed_shape,
                        is_assumed_rank=arr_type.is_assumed_rank,
                        view_base=arr_type.view_base,
                    )
                else:
                    new_type = new_scalar
                sym.cpp_type = new_type
                gsym = gs.get(sym.name.lower())
                if gsym is not None:
                    gsym.cpp_type = new_type

    def _resolve_length(self, name: str, inquiry: bool, key: Tuple[str, str],
                        ctx: PassContext) -> Optional[int]:
        """Resolve one length-specifier symbol to an integer length.

        ``LEN(sym)`` (``inquiry``) yields *sym*'s CHARACTER length; a bare
        ``sym`` yields *sym*'s value (an integer named constant).  Consults the
        external-module map first (modules staying native Fortran), then the
        global symbol table (converted modules / same-file named constants).
        """
        name = (name or "").lower()
        if not name:
            return None

        if inquiry and self._provider_pending(name):
            # LEN(sym) where sym's own length is not finalized yet (a
            # consumer unit is processed before the provider).  sym's
            # cpp_type is still the parse-time placeholder — both in the
            # scoped symbol table and in the ModuleUsePass import snapshot
            # that lowering reads for cross-file ``extern`` declarations —
            # so defer instead of reading it: the provider unit resolves it
            # on a later round.
            return None

        ext_imports = (ctx.external_module_use or {}).get(key, {})
        info = ext_imports.get(name)
        if info is not None:
            return self._length_from_info(info, inquiry, ctx)

        gs = ctx.global_symbols
        # LEN(sym) target is usually a unit-local CHARACTER (JCARD) or a
        # USE-imported name; lookup() resolves unit scope first, then
        # non-COMMON globals — lookup_global() would miss the unit-local
        # declaration and leave LEN(char array) unresolved (fstring<1>).
        sym = gs.lookup(name)
        if sym is None:
            return None
        if inquiry:
            cpp_type = getattr(sym, 'cpp_type', None)
            if isinstance(cpp_type, CppStringType):
                return cpp_type.length
            # LEN() of a CHARACTER array: the element type carries the
            # declared length (mirror of _length_from_info).
            if isinstance(cpp_type, CppArrayType) \
                    and isinstance(cpp_type.element_type, CppStringType):
                return cpp_type.element_type.length
            return None
        if not sym.is_parameter:
            # A bare length specifier names an integer named constant.  A
            # non-PARAMETER symbol (e.g. SCONTR's ``INTEGER :: LSETLN = 0``)
            # is a variable initializer, not a constant expression — never
            # fold the declaration length from it.
            return None
        return _eval_kind_constant(getattr(sym, 'init_value', None), gs)

    def _length_from_info(self, info: Mapping[str, Any], inquiry: bool,
                          ctx: PassContext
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

    def _retype_symbol(self, sym: HirSymbol, length: int, ctx: PassContext,
                       module_name: str = "") -> None:
        """Rewrite one declared symbol's cpp_type for the resolved length."""
        existing = getattr(sym, 'cpp_type', None)
        # The CHARACTER KIND type parameter is not this pass's subject, so it
        # is carried over from the type being replaced — rebuilding without it
        # would silently revert a non-default kind to the default one, and the
        # KIND is what tells two specifics of one generic apart.  An array of
        # CHARACTER carries it on the element type (``char_kind_of``).
        new_scalar = CppStringType(
            length=length, char_kind=char_kind_of(existing))
        new_type: CppType
        if isinstance(existing, CppArrayType):
            new_type = CppArrayType(
                element_type=new_scalar,
                extents=list(existing.extents),
                lower_bounds=list(existing.lower_bounds),
                is_c_array=existing.is_c_array,
                is_assumed_size=existing.is_assumed_size,
                is_assumed_shape=existing.is_assumed_shape,
                is_assumed_rank=existing.is_assumed_rank,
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
