"""
GenericInterfaceResolvePass — resolve generic interface calls to specific procedures.

Runs AFTER ParamTypeResolutionPass (param cpp_types resolved) and
BEFORE ForwardDeclPass (so no spurious forward decls are generated).

Walks HIR units and replaces HirCall/HirFunctionCall targets that
reference generic interface names (from ctx.interface_map) with the
correct specific procedure name, matched by argument types.

This is pure analysis + simple string-name rewrite — no lowering.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional, Set, Union

from src.passes.infrastructure import Pass, PassContext, PassResult
# ``_visible_params`` is CalleeSignaturePass's authority for "which of a
# callee's declared params occupy call-site argument positions" (an
# alternate-return specifier does not).  A generic candidate is matched here
# against the same projection, so the arity compared is the one every
# call-site consumer indexes by.
from src.passes.callee_signature_pass import CalleeSignaturePass
from src.hir.implicit import default_implicit_type_name
from src.hir.keyword_args import associate_actuals
from src.hir.type_identity import cpp_type_identity, literal_cpp_type
from src.symbol_table import ScopedSymbolTable
from src.hir import branch_scope
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirStmt, HirCall, HirCallArg,
    HirFunctionCall, HirVariable, HirLiteral,
)
# The single authority for "which HIR attribute holds a sub-expression".
# This pass walks it so that a generic call ANYWHERE in an expression is
# rewritten — not only one that is the whole right-hand side.
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS
from src.hir.nodes import hir_expr_positions


def _walk_expr_calls(expr: Any, visit: Any) -> None:
    """Visit every ``HirCall`` / ``HirFunctionCall`` inside *expr*, recursively.

    ``visit`` is called with each call node found.  Traversal follows
    ``hir_expr_positions`` (the class-keyed authority), so a call nested at
    any depth (``gen(j) + 1``, ``f(g(x))``, ``a(f(i))``) is reached — and,
    since round 24, so are the positions the flat tuples missed: a
    ``CASE`` selector bound (``HirCase.selectors -> HirCaseSelector.low/high``)
    is not an ``HirExpr``-typed field and was reachable only through the
    wrapper, and ``ImpliedDo.body`` was visited twice (once by the child-attr
    loop and once by ``hasattr(node, 'body')``-style probes elsewhere).

    A node is visited BEFORE its children, so a caller that rewrites a name
    in place still sees the children under their original spelling.
    """
    if expr is None:
        return
    if isinstance(expr, (HirCall, HirFunctionCall)):
        visit(expr)
    if isinstance(expr, list):
        for item in expr:
            _walk_expr_calls(item, visit)
        return
    if not hasattr(expr, '__dataclass_fields__'):
        return
    for _child in hir_expr_positions(expr):
        _walk_expr_calls(_child, visit)


class GenericInterfaceResolvePass(Pass):
    """Resolve generic interface calls to specific procedures.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: HirCall.name / HirFunctionCall.name rewritten)
    """

    name = "generic-interface-resolve"
    description = "Resolve generic interface calls to specific procedures"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"interface_map", "hir_units", "global_symbols",
                          "module_proc_map"}
    produces: Set[str] = {"hir_units"}

    # The symbol table the walk resolves variable types against.  Assigned
    # in ``run``; a unit test that drives the walk without ``run`` leaves it
    # ``None``, and the flat ``type_cache`` answers instead.
    _gs: Optional[ScopedSymbolTable] = None

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        interface_map: Dict[str, List[str]] = ctx.interface_map or {}
        if not interface_map:
            return PassResult.success(input_data)

        h_units = ctx.hir_units or []
        gs = ctx.global_symbols

        # ── Index contained subprograms for type lookup ──
        contained_index: Dict[str, HirUnit] = {}
        for hu in h_units:
            for child in getattr(hu, 'contains', []):
                cname = child.name.lower()
                if cname:
                    contained_index[cname] = child

        # ── Build variable → CppType name cache ──
        #
        # This is a NAME-keyed FLAT view (every scope's symbols merged, last
        # writer wins) and is only a FALLBACK: a dummy named ``scale`` exists
        # in dozens of routines, single- and double-precision alike, so the
        # flat answer for it is whichever routine was registered last.
        # ``_get_arg_types`` asks the CALLING UNIT's own scope first
        # (``lookup_in_unit``, the authority a dummy must be answered by) and
        # reaches here only when that scope has nothing.
        #
        # Measured (full LAPACK): ``LA_ISNAN(scale)`` in ``slassq`` took the
        # DOUBLE ``scale`` that ``dlassq`` registered, so the argument no
        # longer matched the single-precision ``SISNAN`` specific and the
        # generic call was left unresolved — the bare ``la_isnan`` reached the
        # emitter ('la_isnan' was not declared in this scope).
        self._gs = gs
        # Variable → comparable type identity, through the SAME view the
        # dummy side is matched through (``cpp_type_identity``): a flat
        # ``.name`` view dropped every type whose class carries no name, so a
        # CHARACTER actual was absent here and fell through to the
        # implicit-typing fallback — which cannot match a ``CHARACTER(LEN=*)``
        # dummy.
        type_cache: Dict[str, str] = {}
        for name, sym in gs.items():
            ident = cpp_type_identity(sym.cpp_type)
            if ident:
                type_cache[name] = ident

        # ── Process each HirUnit ──
        module_proc_map: Dict[str, str] = ctx.module_proc_map or {}

        # module name → its HIR unit.  Built ONCE per run: every unit's
        # interface scope is derived from the module graph, and rebuilding the
        # index per unit would make the pass quadratic in the number of
        # modules (NASTRAN/LAPACK convert thousands).  Only MODULE units are
        # indexed: a USE statement can only name a module, so a same-named
        # subroutine must not stand in for one.
        modules_by_name: Dict[str, HirUnit] = {}
        for mod in h_units:
            if mod.kind != HirUnitKind.MODULE:
                continue
            mname = (getattr(mod, 'name', '') or '').lower()
            if mname and mname not in modules_by_name:
                modules_by_name[mname] = mod

        # Per-module interface-export memo.  Run-scoped because the module
        # graph does not change during the pass: it makes the transitive walk
        # linear in the graph instead of re-walking each module's closure for
        # every unit.
        iface_memo: Dict[str, Dict[str, Set[str]]] = {}
        closure_memo: Dict[str, Set[str]] = {}

        for hu in h_units:
            unit_interface_map, unit_contained = self._interface_scope_for(
                hu, contained_index, modules_by_name,
                iface_memo, closure_memo)
            self._walk_body(hu.body, unit_interface_map, unit_contained,
                            type_cache, ctx.int_width, ctx.real_width,
                            module_proc_map, (hu.name or "").lower())
            for child in getattr(hu, 'contains', []):
                # A CONTAINS child has its OWN scope; its dummies must be
                # answered by it, not by the host.
                self._walk_body(child.body, unit_interface_map, unit_contained,
                                type_cache, ctx.int_width, ctx.real_width,
                                module_proc_map, (child.name or "").lower())

        return PassResult.success(input_data)

    @staticmethod
    def _interface_scope_for(hu: HirUnit,
                             contained_index: Dict[str, HirUnit],
                             modules_by_name: Dict[str, HirUnit],
                             memo: Dict[str, Dict[str, Set[str]]],
                             closure_memo: Dict[str, Set[str]],
                             ) -> "tuple[Dict[str, List[str]], Dict[str, HirUnit]]":
        """The generic interfaces + procedure table *hu* may resolve against.

        A unit sees only:

        * interface blocks declared in its OWN tree (itself plus its
          ``contains`` children), and
        * the blocks it reaches through USE — use association makes a generic
          interface public, so the caller in the repro (a bare subroutine with
          ``use gm``) legitimately resolves against the interface ``gm``
          declares.

        Both the NAME a unit may resolve and the SPECIFICS that name selects
        come from the declaring module's own INTERFACE block, carried here by
        the shared authority (``src.hir.use_visibility.module_visible_generics``)
        — never from the flat, last-writer-wins ``ctx.interface_map``, which
        would let a module the unit never USEd decide the answer when two
        modules declare a generic under the same spelling.  The shared walk
        applies the ONLY/rename and PRIVATE-visibility rules at every hop,
        because use association is transitive (F2018 11.2.2 / 19.3.1).  Walking
        it locally instead got three things wrong, each a distinct failure:

        * one hop only dropped a generic declared in a module reached through
          an intermediate facade.  Measured (json-fortran, jf_test_34):
          ``json_core`` is declared in ``json_value_module``, the caller
          reaches it through the facade ``json_module`` (which only does
          ``use json_value_module``), the reference stayed spelled as the
          generic, and the untyped HirFunctionCall tripped the H008 gate.
        * ignoring ONLY/rename made the chain a claim about *everything* the
          reached modules declare, so a name the unit never imported could be
          rewritten to another module's specific — a silent wrong answer
          (``use facade, only: other`` still imported the facade's
          re-exported ``gen``).
        * ignoring the declaring module's visibility leaked a PRIVATE generic.

        The name the shared walk yields is the spelling accessible in the used
        module; it is then translated through THIS unit's own USE statement
        (the ``local => declared`` half), so ``use spec, only: mygen => gen``
        binds ``mygen`` to ``gen``'s specifics.

        The procedure table is narrowed the same way: a specific procedure's
        signature is only admissible when it is defined in a unit this one can
        see.  ``contained_index`` (every MODULE in the conversion) is the
        authority for "defined in the conversion"; a name outside it may still
        be a native module procedure, which ``_match_procedure`` handles
        without a signature.
        """
        from src.hir.nodes import HirInterfaceBlock, HirUseStmt
        from src.hir.use_visibility import (
            module_use_closure, module_visible_generics,
            use_imports_name, use_local_name,
        )

        family = [hu] + list(getattr(hu, 'contains', []) or [])

        # A generic is resolved by the SPELLING THE CALL SITE USES, so the
        # scope map is keyed by that spelling; a USE rename
        # (``use spec, only: mygen => gen``) binds ``mygen`` while the specific
        # list belongs to the DECLARED ``gen``.  The specifics come from the
        # DECLARING module's own INTERFACE block (the shared walk carries
        # them), never from ``interface_map`` — that map is flat and
        # last-writer-wins, so reading the list back out of it lets a module
        # the unit never USEd decide the answer.
        scoped_ifaces: Dict[str, List[str]] = {}

        # ── (a) Interfaces declared in the family itself (host association) ──
        for u in family:
            for stmt in getattr(u, 'body', []) or []:
                if branch_scope.is_compiled(stmt) \
                        and isinstance(stmt, HirInterfaceBlock) and stmt.name \
                        and stmt.procedures:
                    scoped_ifaces[stmt.name.lower()] = list(stmt.procedures)

        # ── (b) Interfaces reachable through USE, through this unit's own USE ──
        # ``reached`` is the union of the direct targets' USE closures, so the
        # graph is summarized once (module_use_closure's memo) and this unit's
        # cost is O(direct targets), not O(closure).
        #
        # The generic names come from the transitive walk, which applies each
        # hop's visibility and ONLY/rename gate, so a name reached through an
        # intermediate facade is included exactly as if the chain were direct.
        reached: Set[str] = set()
        for u in family:
            for stmt in getattr(u, 'body', []) or []:
                if not (isinstance(stmt, HirUseStmt) and stmt.module_name):
                    continue
                target = stmt.module_name.lower()
                exports, _cyclic = module_visible_generics(
                    target, modules_by_name, memo)
                for acc, specifics in exports.items():
                    if use_imports_name(stmt, acc):
                        # setdefault: the unit's OWN declaration (step a) and
                        # any earlier USE win, matching the precedence the
                        # shared walk applies within a module.
                        scoped_ifaces.setdefault(use_local_name(stmt, acc),
                                                 sorted(specifics))
                reached |= module_use_closure(target, modules_by_name,
                                              closure_memo)

        # ── (c) Narrow the procedure table ──
        # A contained subprogram is visible here when its host is the unit
        # itself, its CONTAINS tree, or a module THIS unit reaches through USE
        # — never a module some OTHER unit used, or a call could resolve
        # against a procedure the unit cannot see.  Collected by walking the
        # visible hosts' OWN CONTAINS lists (not by scanning every contained
        # subprogram against every host), so the cost is the visible subtree,
        # not |contained_index| x |visible|.
        visible = family + [modules_by_name[n] for n in reached
                            if n in modules_by_name]
        scoped_procs: Dict[str, HirUnit] = {}
        for u in visible:
            for child in getattr(u, 'contains', []) or []:
                cname = (getattr(child, 'name', '') or '').lower()
                if cname in contained_index:
                    scoped_procs[cname] = contained_index[cname]
        return scoped_ifaces, scoped_procs

    def _walk_body(self, body: List[HirStmt], interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit], type_cache: Dict[str, str],
                   int_width: int = 4, real_width: int = 4,
                   module_proc_map: Optional[Dict[str, str]] = None,
                   unit_name: str = "") -> None:
        """Walk body statements, resolving generic calls in-place.

        *unit_name* is the unit whose scope answers for the walk's variables —
        a dummy's type is that unit's declaration, never another file's
        same-named one (the flat ``type_cache`` is only a fallback).
        """
        for stmt in body:
            self._walk_stmt(stmt, interface_map, contained_index, type_cache,
                        int_width, real_width, module_proc_map, unit_name)

    def _walk_stmt(self, stmt: HirStmt, interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit], type_cache: Dict[str, str],
                   int_width: int = 4, real_width: int = 4,
                   module_proc_map: Optional[Dict[str, str]] = None,
                   unit_name: str = "") -> None:
        """Rewrite every generic call reachable from *stmt*.

        Every expression-bearing attribute is walked through the SHARED
        traversal, not a hand-picked few.  The previous version inspected only
        ``stmt`` itself, ``stmt.value`` (and only when the value WAS a call),
        and the I/O list — so ``k = gen(j) + 1``, whose call sits in the
        assignment's ``left`` subtree, was never resolved and the generic name
        reached the emitter (round-20 audit, group C, finding 6).
        """
        if isinstance(stmt, (HirCall, HirFunctionCall)):
            self._resolve_call(stmt, interface_map, contained_index, type_cache,
                               int_width, real_width, module_proc_map, unit_name)

        def _visit(call: Union[HirCall, HirFunctionCall]) -> None:
            self._resolve_call(call, interface_map, contained_index, type_cache,
                               int_width, real_width, module_proc_map, unit_name)

        # Expressions: every position this STATEMENT's class holds, through
        # the class-keyed authority.  There used to be two more loops here —
        # a hand-spelled eight-name tuple ('target', 'value', 'condition',
        # ...) and a pass over the flat HIR_EXPR_CHILD_ATTRS/ITEM_ATTRS — so
        # this one statement had three different notions of where its
        # expressions were (round-24 audit, F-1..F-5 class).
        for _child in hir_expr_positions(stmt):
            _walk_expr_calls(_child, _visit)

        # Bodies: recursion into nested statement lists, through the shared
        # body-attribute authority.
        for attr in CONSTRUCT_BODY_ATTRS:
            children = getattr(stmt, attr, None)
            if isinstance(children, list):
                self._walk_body(children, interface_map, contained_index,
                                type_cache, int_width, real_width,
                                module_proc_map, unit_name)

    def _resolve_call(self, call: Union[HirCall, HirFunctionCall],
                      interface_map: Dict[str, List[str]],
                      contained_index: Dict[str, HirUnit],
                      type_cache: Dict[str, str],
                      int_width: int = 4, real_width: int = 4,
                      module_proc_map: Optional[Dict[str, str]] = None,
                      unit_name: str = "") -> None:
        """If the call targets a generic interface, resolve to specific procedure."""
        cname = call.name.lower()
        specific_procs = interface_map.get(cname)
        if not specific_procs:
            return

        arg_types = self._get_arg_types(call, type_cache, int_width, real_width,
                                        unit_name)
        if arg_types is None:
            # At least one actual's type is not determinable here, so this
            # pass can neither match a specific nor prove none is applicable.
            # Record the abstention on the node (see
            # ``HirFunctionCall.generic_undetermined``): a reference that is
            # ALSO a derived type must not be taken for the structure
            # constructor on the strength of "still spelled as the generic",
            # because that verdict would be this pass's abstention read as a
            # rejection.
            if isinstance(call, HirFunctionCall):
                call.generic_undetermined = True
            return
        if not arg_types:
            return

        matched = self._match_procedure(specific_procs, arg_types,
                                        contained_index, module_proc_map,
                                        getattr(call, 'keyword_args', None) or [])
        if matched:
            call.name = matched

    def _get_arg_types(self, call: Union[HirCall, HirFunctionCall],
                       type_cache: Dict[str, str],
                       int_width: int = 4, real_width: int = 4,
                       unit_name: str = "") -> Optional[List[str]]:
        """Get C++ type names for each argument in the call.

        A variable's type is its OWNING UNIT's declaration.  ``type_cache`` is
        name-keyed and flat, so a dummy as ordinary as ``scale`` resolves to
        whichever of the dozens of same-named symbols was registered last —
        measured: ``LA_ISNAN(scale)`` in ``slassq`` took ``dlassq``'s DOUBLE
        ``scale``, stopped matching the single-precision ``SISNAN``, and the
        generic call reached the emitter unresolved.  Ask the unit's own scope
        first (``lookup_in_unit`` — the authority a dummy is answered by, the
        same rule ``cross_file`` uses), and fall back to the flat cache only
        when that scope has nothing.
        """
        arg_types: List[str] = []
        for a in call.args:
            expr = a.expr if isinstance(a, HirCallArg) else a
            if expr is None:
                arg_types.append("void")
            elif isinstance(expr, HirVariable):
                vname = expr.name.lower()
                atype = None
                # The scoped table the full pipeline installs resolves a name
                # against the CALLING UNIT's own scope.  A unit test may hand
                # the pass a plain dict, which has no notion of units — fall
                # through to the flat cache there (the behaviour before this
                # lookup existed).
                _gs = self._gs
                if isinstance(_gs, ScopedSymbolTable) and unit_name:
                    _own = _gs.lookup_in_unit(unit_name, vname)
                    if _own is not None:
                        atype = cpp_type_identity(_own.cpp_type)
                if atype is None:
                    atype = type_cache.get(vname)
                if atype:
                    arg_types.append(atype)
                else:
                    # Fallback: implicit typing
                    arg_types.append(default_implicit_type_name(vname))
            elif isinstance(expr, HirLiteral):
                # The literal's emitted type — see
                # ``hir.type_identity.literal_cpp_type`` (a KIND suffix
                # overrides the file's default width, so a kind-suffixed
                # actual must not be matched at the default width).
                ident = cpp_type_identity(
                    literal_cpp_type(expr, int_width, real_width))
                if ident is None:
                    # A literal whose type this build does not model — the
                    # authority never guesses — cannot be proven to match any
                    # dummy, so the argument list is unresolvable, exactly as
                    # for the untypable complex expression below.  Dropping the
                    # actual instead would shift every later argument.
                    return None
                arg_types.append(ident)
            else:
                return None  # Complex expression — can't resolve
        return arg_types

    @staticmethod
    def _match_procedure(specific_procs: List[str], arg_types: List[str],
                         contained_index: Dict[str, HirUnit],
                         module_proc_map: Optional[Dict[str, str]] = None,
                         keyword_pairs: Any = (),
                         ) -> Optional[str]:
        """Find the first specific procedure whose param types match arg types.

        A specific procedure's signature is only available when the interface
        and the procedure live in the SAME translation unit (``contained_index``
        holds this unit's ``contains`` children).  When the interface is
        declared in a consuming unit but its specific procedures are module
        procedures of a module defined ELSEWHERE — the ordinary
        ``interface gen / module procedure gi / end interface`` in a caller
        with ``use gm`` — no signature is reachable here at all.

        In that case, ``module_proc_map`` (procedure → owning module, built by
        ModuleUsePass from the native module sources) still proves each name IS
        a module procedure; a generic interface whose list has exactly one such
        name is then unambiguous and is resolved without a signature.  With two
        or more, guessing would silently bind the wrong procedure, so the call
        is left alone for the verifier to report rather than mis-resolved.

        A candidate whose DECLARED arity exceeds the call's argument count is
        still applicable when the surplus dummies are OPTIONAL: Fortran
        associates the actuals with the leading dummies and every dummy left
        over must be one the call may omit (F2018 15.5.2.4 — an actual cannot
        skip a dummy that has no default).  Comparing the argument count
        against the declared arity dropped exactly that candidate, and the
        generic name then reached the emitter verbatim
        (``check(error, 0);`` → 'check' was not declared in this scope).

        *keyword_pairs* is the call's ``(dummy_name, actual_index)`` binding,
        and each candidate is matched through the SAME association rule the
        lowering uses (``src/hir/keyword_args.py``): an actual written
        ``dummy=value`` binds to the dummy it NAMES (F2018 15.5.2.4), so
        comparing the actual list against the dummy list positionally would
        answer a different question and pick the wrong specific for a
        reference whose keyword order differs from the dummy order — or, for
        the corpus shape this exists for, pick none at all and leave the
        reference untyped -> H008 (``gap_generic_function_keyword_actual``).

        The names are used as written: a keyword actual of a generic
        reference names the dummy of the SPECIFIC the reference selects
        (F2018 12.5.2.4 — the interface block declares no dummies of its
        own), which is exactly the candidate's own dummy list this compares
        against.  No rewriting is needed here, unlike the type-bound form
        (``src/hir/bindings.py``), where the binding's spelling may differ
        from the specific's.
        """
        typable = [sp for sp in specific_procs if sp in contained_index]
        for sp in typable:
            child = contained_index[sp]
            params = CalleeSignaturePass._visible_params(child.params)
            slots = associate_actuals(len(arg_types), keyword_pairs,
                                      [getattr(p, 'name', '') for p in params])
            if slots is None:
                continue
            match = True
            for hp, slot in zip(params, slots):
                if slot is None:
                    # The dummies no actual binds are the ones the call omits
                    # — every one of them must be OPTIONAL.
                    if not hp.is_optional:
                        match = False
                        break
                    continue
                # ``cpp_type_identity`` answers "is this the same Fortran
                # type as that?" for a dummy as well as an actual.
                # ``cpp_type.name`` — the flat view this used to read —
                # answers None for every type whose class carries no name
                # (a CHARACTER dummy), so such a specific could never be
                # matched by anything.
                if cpp_type_identity(hp.cpp_type) != arg_types[slot]:
                    match = False
                    break
            if match:
                return sp

        if typable:
            # Signatures were available for at least one candidate and none
            # matched — adding an untyped guess could only mask that.
            return None
        procs = module_proc_map or {}
        if len(specific_procs) == 1 and specific_procs[0] in procs:
            return specific_procs[0]
        return None
