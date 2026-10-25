"""
CharLenPass — Detect CHARACTER*(*) parameters for hidden length arguments.

Populates:
  - ``ctx.assumed_char_params`` — {func_name_lower: [param_index, ...]}
  - ``ctx.assumed_char_returns`` — set of function names with CHARACTER*(*) return
  - ``ctx.char_dummy_len_specs`` — {unit: {dummy: spec expr}} — the LEN a
    CHARACTER dummy's DECLARATION fixes (F2018 8.5.8: a dummy's length is
    its declaration's, not the actual's)
  - ``ctx.global_symbols[name].is_assumed_char = True``
  - ``HirParam.is_assumed_char = True`` on hir_units params

Reads from ``ctx.hir_units`` (typed HIR) — no raw AST dict access.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.symbol_table import (ScopedSymbolTable, qualified_scope_name,
                              unit_scope_key)
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirDeclaration, HirExpr, HirParam, HirStmt,
    HirVariable, HirFunctionCall, HirCallArg, HirLiteral,
)


def _written_key(node: Any) -> Any:
    """The WRITTEN structure of an HIR expression, for equality of spelling.

    ``HirExpr`` nodes compare field by field, ``source_loc`` included, so the
    same specifier written on two lines (`len(x)` in two ALLOCATE statements)
    is "different" — an artefact of where it was written, not of what it says.
    Analysis state (``cpp_type``) is excluded for the same reason: it is what
    later passes derived, not what the source stated.  Lists and plain values
    are carried through so two specifiers can be compared as one tree.
    """
    import dataclasses as _dc
    if isinstance(node, list):
        return tuple(_written_key(x) for x in node)
    if node is None or not _dc.is_dataclass(node):
        return node
    return (type(node).__name__,) + tuple(
        (f.name, _written_key(getattr(node, f.name)))
        for f in _dc.fields(node)
        if f.name not in ("source_loc", "cpp_type"))


class CharLenPass(Pass):
    """Detect CHARACTER*(*) parameters needing hidden length args."""

    name = "char-len"
    description = "Detect CHARACTER*(*) parameters and function returns needing hidden length args"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units"}
    produces: Set[str] = {"assumed_char_params", "assumed_char_returns",
                          "char_return_len_specs", "char_dummy_len_specs",
                          "callee_local_array_dims",
                          "callee_local_params", "hoisted_params",
                          "global_symbols", "hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        result: Dict[str, List[int]] = {}
        char_returns: Set[str] = set()
        len_specs: Dict[str, HirExpr] = {}
        dummy_len_specs: Dict[str, Dict[str, HirExpr]] = {}
        # {unit: {local array: dims}} — a specifier may name the
        # callee's OWN array (an initialisation expression), and the
        # caller can only evaluate that through these dims.
        local_array_dims: Dict[str, Dict[str, Any]] = {}
        # {unit: {local constant: the file-scope identifier it is PUBLISHED
        # under}} — a specifier may also name one of the callee's own
        # PARAMETERs, and the caller cannot evaluate THAT in its own scope
        # either: the same spelling there denotes a different entity.
        local_params: Dict[str, Dict[str, str]] = {}
        # {(unit, constant): published identifier} — what emission reads to
        # place such a constant at file scope instead of in the body.
        hoisted: Dict[Tuple[str, str], str] = {}
        # Names withdrawn from ``len_specs`` because two same-named units
        # disagree about the result length (see ``_scan_return``).  ``len_specs``
        # alone cannot express it: a deleted key is indistinguishable from one
        # never seen, so a later unit specifying either length would re-publish
        # the very answer that was withdrawn.
        self._conflicting: Set[str] = set()
        # A published constant's identifier must be unique in the FILE (the
        # file-scope namespace is one).  Only published constants can collide
        # with each other — no Fortran identifier starts with the prefix — so
        # one set per file settles it, from the same disambiguation a
        # file-scope PARAMETER already uses.
        self._hoist_names: Dict[str, Set[str]] = {}
        self._published_by_unit: Dict[str, Set[str]] = {}
        gs = ctx.global_symbols

        for hu in ctx.hir_units:
            gs.set_current_unit(hu.name.lower() if hu.name else None,
                                file_id=hu.file_id or "")
            self._scan_units(hu, result, char_returns, len_specs, gs,
                             dummy_len_specs=dummy_len_specs,
                             local_array_dims=local_array_dims,
                             local_params=local_params, hoisted=hoisted)
        gs.set_current_unit(None)

        ctx.assumed_char_params = result
        ctx.assumed_char_returns = char_returns
        ctx.char_return_len_specs = len_specs
        ctx.char_dummy_len_specs = dummy_len_specs
        ctx.callee_local_array_dims = local_array_dims
        ctx.callee_local_params = local_params
        ctx.hoisted_params = hoisted

        # Mark assumed-char return functions on global symbol
        for func_name in char_returns:
            if func_name in gs:
                gs[func_name].is_assumed_char = True

        return PassResult.success(input_data)

    @staticmethod
    def _mark_params(params: List[HirParam], indexes: List[int],
                     gs: ScopedSymbolTable) -> None:
        """Write the flag onto the params of the unit that was just scanned.

        The annotation lands HERE, on the unit whose own body produced these
        indexes, and never through a lookup by name.  ``result`` is keyed by
        bare lowercase name, so a name several units share — LAPACK's ``_64``
        mirrors copy ``TESTING/LIN/alaerh.f`` into ten ``xlintst*_64_sources/``
        directories, ten identical ``SUBROUTINE ALAERH_64`` — collapses to one
        entry, and the write-back that re-found the unit by name annotated
        only the FIRST and stopped.  The other nine kept fixed-length dummies
        while their bodies still referenced the assumed-length slot, so the
        hidden length parameter they were never given fell back to a padding
        placeholder:

            alaerh_64.cpp:73: error: '_f2c_len_subnam_safe' was not declared
            F2C_ABI_PROC(lsamen_64)(..., _f2c_len_subnam_safe, 5)

        144 errors, in exactly 9 of the 10 copies — the shape of that ``break``.
        """
        for idx in indexes:
            if idx < len(params):
                params[idx].is_assumed_char = True
                pname = params[idx].name.lower()
                if pname in gs:
                    gs[pname].is_assumed_char = True

    def _scan_units(self, hu: HirUnit, result: Dict[str, List[int]],
                    char_returns: Set[str], len_specs: Dict[str, HirExpr],
                    gs: ScopedSymbolTable,
                    host_key: Optional[Tuple[str, str]] = None,
                    dummy_len_specs: Optional[
                        Dict[str, Dict[str, HirExpr]]] = None,
                    local_array_dims: Optional[
                        Dict[str, Dict[str, Any]]] = None,
                    local_params: Optional[Dict[str, Dict[str, str]]] = None,
                    hoisted: Optional[Dict[Tuple[str, str], str]] = None
                    ) -> None:
        """Scan a HirUnit (and its contains) for CHARACTER*(*) params and returns.

        Each unit is scanned in its OWN scope — a CONTAINS child's symbols
        live under the child, not under the host (mirror of
        ArrayResultPass's walk), so a name shared with the host resolves to
        the symbol this unit actually declared.
        """
        gs.set_current_unit(hu.name.lower() if hu.name else None,
                            host_key=host_key, file_id=hu.file_id or "")
        if hu.kind in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION):
            self._scan_unit(hu, result, gs)
            self._scan_entries(hu, result, gs)
            self._scan_return(hu, char_returns, len_specs, gs,
                              host_key=host_key, local_params=local_params,
                              hoisted=hoisted)
            if dummy_len_specs is not None:
                self._scan_dummy_len_specs(hu, dummy_len_specs, gs)
            if local_array_dims is not None:
                _dims = self._local_array_dims(hu)
                if _dims:
                    local_array_dims[hu.name.lower()] = _dims
        for child in hu.contains:
            self._scan_units(child, result, char_returns, len_specs, gs,
                             host_key=unit_scope_key(hu),
                             dummy_len_specs=dummy_len_specs,
                             local_array_dims=local_array_dims,
                             local_params=local_params, hoisted=hoisted)

    def _scan_return(self, hu: HirUnit, char_returns: Set[str],
                     len_specs: Dict[str, HirExpr],
                     gs: ScopedSymbolTable,
                     host_key: Optional[Tuple[str, str]] = None,
                     local_params: Optional[Dict[str, Dict[str, str]]] = None,
                     hoisted: Optional[Dict[Tuple[str, str], str]] = None
                     ) -> None:
        """Detect a CHARACTER*(*) SCALAR function return.

        The ``return_type`` is the RESULT's element type, so an ARRAY-valued
        result carries an assumed-length element here while its ABI is the
        array result slot, not the hidden string buffer.  Recording it as an
        assumed-char return added a ``_ret_<name>_`` buffer+length parameter
        the array ABI does not have (measured: the callee's slot list was
        shifted by two against a call site that passes the array result), so
        the ARRAY case is excluded by the fact that decides it — the result
        SYMBOL's rank, the same authority ArrayResultPass reads.

        Alongside the name, the result DECLARATION's length specifier is
        published (``len_specs``).  ``CharLenResolutionPass`` degraded the
        declaration to the assumed-length marker precisely because that
        specifier is not a compile-time constant — it names the callee's own
        dummies (``CHARACTER(LEN(s))``) — so the length of the hidden result
        buffer is a CALL-SITE question: the caller renders the specifier
        against the actuals it binds to those dummies.  Without it the call
        site can only emit an undeclared ``_f2c_retbuf_<fn>`` reference.
        """
        from src.cpp_ir.cpp_types import CppStringType
        from src.type_mapping import is_char_result_descriptor_type
        if hu.kind != HirUnitKind.FUNCTION:
            return
        # Two declarations state the hidden-result-slot ABI, and BOTH must be
        # published here — this set is what tells the CALL SITE to use that
        # convention (``lowering.expr_hir._lower_user_call``), and
        # ``unit_hir.is_assumed_char_return`` answers the same question for
        # the callee's own signature: ``CHARACTER*(*)`` (assumed length) and
        # ``CHARACTER(LEN=:), ALLOCATABLE`` (deferred).  A deferred result's
        # object is the caller's descriptor, and leaving it out of this set
        # made the call site emit no hidden result arguments at all while the
        # callee's signature declared them — a mismatch the compiler reported
        # as a wrong argument count (measured on
        # gap_char_dummy_len_slot_in_expr_call).  The deferred test is the one
        # predicate that owns it (``type_mapping.is_char_result_descriptor_type``),
        # the same one the signature side reads, so the two cannot drift.
        if not (isinstance(hu.return_type, CppStringType)
                and (hu.return_type.length == -1
                     or is_char_result_descriptor_type(hu.return_type))):
            return
        result_name = (getattr(hu, 'result_name', '') or hu.name or '').lower()
        result_sym = gs.get(result_name)
        # An ARRAY-valued result is NOT an assumed-char return (its ABI is the
        # array result slot — see above), but the LENGTH SPECIFIER of its
        # CHARACTER ELEMENTS is still a call-site question: a caller that
        # asks ``LEN`` of the returned array asks for that element width, and
        # the specifier names the callee's dummies exactly as the scalar case
        # does (``function same(xx) result(yy);
        # character(len=len(xx)) :: yy(size(xx))``).  So the spec is
        # published for both ranks and only the ABI set is rank-filtered.
        _is_array_result = (result_sym is not None and result_sym.is_array)
        if not _is_array_result:
            char_returns.add(hu.name.lower())
        spec = self._decl_len_spec(hu, result_name, gs)
        if spec is None:
            # The DECLARATION states no length: it is DEFERRED
            # (``CHARACTER(LEN=:), ALLOCATABLE``).  F2018 9.7.1.2 makes the
            # ALLOCATE statement's type-spec the place that ESTABLISHES the
            # allocated object's type parameters, so that specifier — not the
            # declaration — is the result's element width.  A deferred-length
            # array result therefore published nothing here, and the call site
            # could not size its element width at all (measured:
            # gap_dg_deferred_character_8's ``g``: "has a run-time CHARACTER
            # result width but CharLenPass published no length specifier").
            spec = self._alloc_len_spec(hu, result_name)
        if spec is None:
            return
        key = hu.name.lower()
        if key in self._conflicting:
            # Already withdrawn: a THIRD same-named unit specifying the length
            # of one of the two that disagreed must not re-publish it (the
            # entry is gone, so the ``prev is None`` branch below would).
            return
        prev = len_specs.get(key)
        if prev is None:
            len_specs[key] = spec
            self._publish_local_params(hu, key, spec, host_key, gs,
                                       local_params, hoisted)
        elif prev != spec:
            # Two DIFFERENT units share this name and state DIFFERENT result
            # lengths (LAPACK's ten same-named ALAERH_64 copies are the
            # documented shape of a name-keyed collapse here).  The call site
            # looks the callee up by bare name, so it cannot tell them apart:
            # publishing either one would size the other's hidden result
            # buffer wrongly — a silent wrong length, which the char-len
            # invariant forbids.  Withdraw the entry so the caller keeps its
            # loud fallback instead of a plausible-looking wrong width — and
            # record the withdrawal, so it stays withdrawn.
            del len_specs[key]
            self._conflicting.add(key)
            # Any constant this unit had published served the specifier that
            # is now withdrawn.  Leaving it emitted would be a file-scope
            # object nothing names.
            for _pub in self._published_by_unit.pop(key, ()):
                if hoisted is not None:
                    hoisted.pop((key, _pub), None)
                if local_params is not None:
                    local_params.get(key, {}).pop(_pub, None)

    def _publish_local_params(self, hu: HirUnit, unit_key: str,
                              spec: HirExpr,
                              host_key: Optional[Tuple[str, str]],
                              gs: ScopedSymbolTable,
                              local_params: Optional[
                                  Dict[str, Dict[str, str]]],
                              hoisted: Optional[Dict[Tuple[str, str], str]]
                              ) -> None:
        """Publish the callee's OWN constants the result specifier names.

        The specifier is a specification expression written in the CALLEE's
        scope (F2018 7.5.2 / 8.5.8.2) and evaluated at the CALL SITE, so its
        leaves have to mean the same object in both places.  A DUMMY leaf is
        bound to an actual; a leaf that resolves to a module entity renders
        as written; but a leaf that resolves to a constant the callee
        declares ITSELF denotes an object that exists only in the callee —
        and the caller's scope may well hold a DIFFERENT entity of the same
        spelling, so rendering it as written silently sizes the caller's
        result buffer with the wrong value.

        Measured: ``MODULE Fruits`` has a PUBLIC ``names`` array and its
        function ``Get`` has a PRIVATE ``names`` PARAMETER with different
        elements; ``Get``'s result length is ``LEN_TRIM(names(i))``.  The
        caller ``fruity`` rendered the MODULE's ``names`` and sized the buffer
        6 instead of 5 (" 6Mango" where gfortran writes " 5Mango", STOP 2).

        The rule is the one gfortran itself applies (its own tree dump hoists
        such a constant to file scope and reads it from the caller): the
        constant is PUBLISHED under a unit-qualified internal-linkage name and
        emitted ONCE at file scope, so the callee's body and the caller's
        specifier name the same object.  Nothing is copied or re-evaluated.

        Only the specifier's own leaves are considered — the names it
        references, from the one class-keyed expression authority — so a
        constant nothing reads costs nothing.
        """
        if hoisted is None:
            return
        from src.abi.names import hoisted_param_name
        from src.abi.mangle import unique_suffix as _unique_suffix
        from src.hir.nodes import expr_referenced_names
        # The specifier is in the CALLEE's scope, so its leaves resolve there.
        # ``_scan_return`` reached here with the unit's scope already current,
        # so ``lookup_current`` is the declaring scope itself and never a
        # host's or a module's entity of the same spelling.
        for leaf in expr_referenced_names(spec):
            sym = gs.lookup_current(leaf)
            if sym is None or not getattr(sym, 'is_parameter', False):
                continue
            scope = qualified_scope_name(hu, host_key, gs)
            used = self._hoist_names.setdefault(hu.file_id or "", set())
            name = hoisted_param_name(scope, leaf)
            if name in used:
                name = _unique_suffix(name, used)
            used.add(name)
            hoisted[(unit_key, leaf)] = name
            self._published_by_unit.setdefault(unit_key, set()).add(leaf)
            if local_params is not None:
                local_params.setdefault(unit_key, {})[leaf] = name

    @staticmethod
    def _local_array_dims(hu: HirUnit) -> Dict[str, Any]:
        """The callee's OWN array declarations: ``{name: [HirDim]}``.

        A result-length specifier is written in the CALLEE's scope (F2018
        7.5.2), and its leaves are not only dummies: a declaration's bounds
        may be an INITIALISATION expression, which is legal in a specification
        expression even when it names a local array —
        ``character(0) :: h4(1:minval([(1,i=1,0)],1))``,
        ``character(0) :: sv1(size(x,1):size(h4))``,
        ``character(lbound(sv2,1)-3) :: f`` — and gfortran accepts exactly
        this (measured: it REJECTS a plain local in the same position but
        accepts the empty-array form, gap_dg_array_constructor_22).

        The caller has no other way to evaluate such a bound: the published
        signature carries only the dummies, and the caller's scope does not
        hold another unit's locals (measured: ``gs.get('sv2')`` is empty at
        the call site).  So the dims are published here, from the same HIR
        declarations ``_decl_len_spec`` already reads, and the call site
        substitutes them.
        """
        out: Dict[str, Any] = {}
        for stmt in (getattr(hu, 'body', []) or []):
            if not isinstance(stmt, HirDeclaration):
                continue
            for sym in getattr(stmt, 'variables', []) or []:
                dims = getattr(sym, 'dimensions', None)
                if dims:
                    out[(sym.name or '').lower()] = list(dims)
        return out

    @staticmethod
    def _decl_len_spec(hu: HirUnit, var_name: str,
                       gs: ScopedSymbolTable) -> Optional[HirExpr]:
        """A CHARACTER declaration's LENGTH specifier, as an HIR expr.

        The three spellings ``CharLenResolutionPass`` retains on a
        declaration it degraded to assumed length (``length_expr`` tree,
        ``length_name`` + ``length_inquiry`` for a ``LEN(sym)`` inquiry,
        bare ``length_name`` for an integer variable length) are normalized
        to ONE expression here, so the call-site renderer has a single node
        kind to walk.  ``None`` when the declaration states no specifier —
        the caller then keeps its historical fallback rather than guessing.
        """
        if not var_name:
            return None
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if not (stmt.var_type or "").upper().startswith("CHARACTER"):
                continue
            if not any(sym.name.lower() == var_name
                       for sym in stmt.variables):
                continue
            if stmt.length > 0 and stmt.length_expr is None \
                    and not stmt.length_name:
                # A COMPILE-TIME length: the declaration states it directly,
                # and that value — not the actual's — is the dummy's LEN.
                return HirLiteral(value=stmt.length, lit_type="INTEGER")
            if stmt.length_expr is not None:
                return stmt.length_expr
            if stmt.length_name:
                name = stmt.length_name.lower()
                # A bare ``length_name`` is the parser's spelling for BOTH a
                # ``LEN(X)`` inquiry (``length_inquiry``) and an INTEGER kind
                # parameter ``X`` used directly as the length.  A known
                # CHARACTER symbol is the inquiry even without the flag; any
                # other name is the integer, and it stays a bare reference for
                # the caller's renderer to BIND to the actual this call passes
                # for that dummy.
                from src.cpp_ir.cpp_types import CppStringType as _StrT
                sym = gs.get(name)
                if stmt.length_inquiry or (sym is not None
                                           and isinstance(sym.cpp_type, _StrT)):
                    # The inquiry the declaration was written with, rebuilt as
                    # the same intrinsic call so the shared renderer answers it
                    # exactly as a body ``LEN(x)`` does.
                    return HirFunctionCall(
                        name="LEN",
                        args=[HirCallArg(expr=HirVariable(name=name))],
                        is_intrinsic=True)
                return HirVariable(name=name)
            return None
        return None

    @staticmethod
    def _alloc_len_spec(hu: HirUnit, var_name: str) -> Optional[HirExpr]:
        """The element width a unit's ALLOCATEs establish for its RESULT.

        A ``CHARACTER(LEN=:), ALLOCATABLE`` result states no length in its
        declaration — the length does not exist until the object is
        allocated, and F2018 9.7.1.2 makes the ALLOCATE statement's
        type-spec (``ALLOCATE (CHARACTER(LEN=expr) :: res(...))``) the point
        that establishes the allocated object's type parameters.  That
        specifier is therefore this result's element width, written in the
        CALLEE's scope over its dummies exactly like a declared one, and the
        call site renders it against the actuals it binds
        (``lowering.expr_hir._result_len_for_caller``).

        Published ONLY when the unit's allocations of the result AGREE on one
        specifier.  Two paths allocating different widths state no single
        width a call site could use, and an ALLOCATE written without a
        type-spec leaves the length unstated altogether; in both cases the
        honest answer is ``None`` and the call site keeps its loud refusal
        rather than sizing the width by whichever statement came first.

        "Agree" is the WRITTEN expression's structure (``_written_key``): the
        same specifier written on two different lines carries two different
        source locations and would otherwise compare unequal.
        """
        from src.hir.nodes import HirAllocate, CONSTRUCT_BODY_ATTRS
        if not var_name:
            return None
        specs: List[Optional[HirExpr]] = []

        def _scan(body: List[HirStmt]) -> None:
            for stmt in body or []:
                if isinstance(stmt, HirAllocate):
                    for alloc in stmt.allocations:
                        if (alloc.name or "").lower() == var_name:
                            specs.append(alloc.char_len)
                for attr in CONSTRUCT_BODY_ATTRS:
                    nested = getattr(stmt, attr, None)
                    if isinstance(nested, list):
                        _scan(nested)

        _scan(hu.body)
        if not specs or any(s is None for s in specs):
            return None
        key = _written_key(specs[0])
        if any(_written_key(s) != key for s in specs[1:]):
            return None
        return specs[0]

    def _scan_dummy_len_specs(self, hu: HirUnit,
                              out: Dict[str, Dict[str, HirExpr]],
                              gs: ScopedSymbolTable) -> None:
        """Publish each CHARACTER dummy's DECLARED length specifier.

        F2018 8.5.8 states a dummy's length as a property of its DECLARATION
        (only ``CHARACTER(LEN=*)`` takes the actual's).  The HIR declaration
        is where that specifier lives, so it is normalized here once and
        every consumer reads the same record: the caller renders it against
        the actuals (``char_return_len_specs``'s mechanism, for dummies) and
        the callee binds its view from it.  A specifier that names the
        callee's own dummies (``LEN(a)-20``) is already retained by
        CharLenResolutionPass on the degraded declaration, which is why this
        asks the declaration rather than the degraded symbol type.
        """
        params = {p.name.lower() for p in hu.params if p.name}
        if not params:
            return
        specs: Dict[str, HirExpr] = {}
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if not (stmt.var_type or "").upper().startswith("CHARACTER"):
                continue
            for sym in stmt.variables:
                name = (sym.name or "").lower()
                if name not in params:
                    continue
                spec = self._decl_len_spec(hu, name, gs)
                if spec is not None:
                    specs[name] = spec
        if specs:
            out.setdefault(hu.name.lower(), {}).update(specs)

    def _scan_unit(self, hu: HirUnit, result: Dict[str, List[int]],
                   gs: ScopedSymbolTable) -> None:
        """Scan a single Subroutine/Function unit for CHARACTER*(*) params."""
        uname = hu.name.lower()
        param_index = self._build_param_index(hu.params)
        if not param_index:
            return
        assumed = self._find_assumed_char_params(hu.body, param_index)
        assumed += self._implicit_assumed_char_params(hu.params, gs)
        if assumed:
            result[uname] = sorted(set(assumed))
            self._mark_params(hu.params, assumed, gs)

    @staticmethod
    def _implicit_assumed_char_params(params: List[HirParam],
                                      gs: ScopedSymbolTable) -> List[int]:
        """Indexes of dummies typed CHARACTER(LEN=*) by an IMPLICIT rule.

        ``IMPLICIT CHARACTER(LEN=*)(Q)`` (F2018 R865) is legal, and a dummy
        it types has no CHARACTER declaration — so the body walk above, which
        reads declarations, cannot see it.  The semantic authority is the
        symbol table: ``ImplicitResolverPass`` recorded the rule's ``-1``
        assumed-length marker on the dummy's cpp_type (host association
        included, for a CONTAINS child), the same marker a declaration
        carries.  A dummy whose symbol has it gets the same assumed-length
        ABI as the declared spelling.
        """
        from src.cpp_ir.cpp_types import CppStringType
        out: List[int] = []
        for idx, hp in enumerate(params):
            pname = (hp.name or "").lower()
            if not pname:
                continue
            sym = gs.get(pname)
            sym_type = getattr(sym, 'cpp_type', None) if sym is not None else None
            if isinstance(sym_type, CppStringType) and sym_type.length < 0:
                out.append(idx)
        return out

    def _scan_entries(self, hu: HirUnit, result: Dict[str, List[int]],
                      gs: ScopedSymbolTable) -> None:
        """Scan ENTRY points within a unit for CHARACTER*(*) params."""
        for entry in hu.entries:
            ename = entry.name.lower()
            if not ename:
                continue
            eparam_index = self._build_param_index(entry.params)
            if not eparam_index:
                continue
            eassumed = self._find_assumed_char_params(hu.body, eparam_index)
            if eassumed:
                result[ename] = sorted(set(eassumed))
                self._mark_params(entry.params, eassumed, gs)

    @staticmethod
    def _build_param_index(params: List[HirParam]) -> Dict[str, int]:
        """Build {param_name_lower: index} map from HirParam list."""
        result: Dict[str, int] = {}
        for pi, hp in enumerate(params):
            if hp.name:
                result[hp.name.lower()] = pi
        return result

    @staticmethod
    def _find_assumed_char_params(body: List[HirStmt],
                                   param_index: Dict[str, int]) -> List[int]:
        """Find CHARACTER*(*) params in a HIR body.

        CHARACTER*(*) is signalled by HirDeclaration.length == -1
        (normalized by AST→HIR conversion).
        """
        assumed: List[int] = []
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type.upper() != "CHARACTER":
                continue
            if stmt.length != -1:
                continue
            for sym in stmt.variables:
                pname = sym.name.lower()
                if pname in param_index:
                    assumed.append(param_index[pname])
        return assumed
