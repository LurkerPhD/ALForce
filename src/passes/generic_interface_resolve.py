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
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from src.passes.infrastructure import Pass, PassContext, PassResult
# ``_visible_params`` is CalleeSignaturePass's authority for "which of a
# callee's declared params occupy call-site argument positions" (an
# alternate-return specifier does not).  A generic candidate is matched here
# against the same projection, so the arity compared is the one every
# call-site consumer indexes by.
from src.passes.callee_signature_pass import CalleeSignaturePass
from src.hir.implicit import default_implicit_type_name
from src.hir.keyword_args import associate_actuals
from src.hir.type_identity import (cpp_type_identity, literal_cpp_type,
                                   association_identity,
                                   elemental_actual_identity)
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
                          "module_proc_map", "callee_signatures"}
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
        #
        # ENTRY points are procedures too (F2018 15.6.2.5): a generic
        # interface may name one as its specific (``module procedure c, d``
        # where ``c`` is an ENTRY of function ``d``), and the candidate must
        # be matched against that entry's OWN dummy list — function ``d``'s
        # dummies are a different procedure's.  ``CalleeSignaturePass``
        # already registers each entry with its own params; this index is the
        # view the matcher reads, so entries are added here (a real contained
        # subprogram of the same name wins).  A value is a ``HirUnit`` or a
        # ``HirEntry`` — both carry ``params``, which is what the matcher and
        # ``_visible_params`` read, plus ``is_elemental`` on a unit.
        contained_index: Dict[str, Any] = {}
        for hu in h_units:
            for child in getattr(hu, 'contains', []):
                cname = child.name.lower()
                if cname:
                    contained_index[cname] = child
        for hu in h_units:
            for child in getattr(hu, 'contains', []):
                for entry in (getattr(child, 'entries', None) or []):
                    ename = (getattr(entry, 'name', '') or '').lower()
                    if ename:
                        contained_index.setdefault(ename, entry)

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
        # Every converted procedure's dummy list, keyed by name — the
        # CalleeSignaturePass authority.  ``contained_index`` above only holds
        # CONTAINS children, so a specific that is an ordinary FILE-LEVEL
        # procedure (``SUBROUTINE hello_x`` beside ``INTERFACE hello``) had no
        # signature here at all, the candidate was not "typable", and the
        # generic name reached the emitter unresolved ('hello_' was not
        # declared — gap_dg_generic_12).
        self._sigs: Dict[str, Any] = getattr(ctx, 'callee_signatures', None) or {}
        # Variable → comparable type identity, through the SAME view the
        # dummy side is matched through (``cpp_type_identity``): a flat
        # ``.name`` view dropped every type whose class carries no name, so a
        # CHARACTER actual was absent here and fell through to the
        # implicit-typing fallback — which cannot match a ``CHARACTER(LEN=*)``
        # dummy.
        type_cache: Dict[str, str] = {}
        for name, sym in gs.items():
            ident = association_identity(sym.cpp_type)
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
        iface_memo: Dict[str, Tuple[Dict[str, Set[str]],
                                    Dict[str, Dict[str, str]]]] = {}
        closure_memo: Dict[str, Set[str]] = {}

        for hu in h_units:
            unit_interface_map, unit_contained, _owners = \
                self._interface_scope_for(
                    hu, contained_index, modules_by_name,
                    iface_memo, closure_memo)
            # An actual whose type is not a bare name or a literal is
            # answered by the ONE type authority, exactly as
            # OperatorOverloadResolvePass asks it (same prepare/enter_unit
            # protocol).  Re-deriving a subset here is what left a
            # call-valued actual (``check(hypot(x8,y8))``) untyped, so no
            # specific could be matched and the generic name reached the
            # emitter undeclared.
            from src.passes.expr_type_resolution import ExprTypeResolutionPass
            typer = ExprTypeResolutionPass()
            typer.prepare(ctx)
            typer.enter_unit(hu)
            try:
                self._walk_body(hu.body, unit_interface_map, unit_contained,
                                type_cache, ctx.int_width, ctx.real_width,
                                module_proc_map, (hu.name or "").lower(),
                                typer, _owners)
            finally:
                typer.leave_unit()
            for child in getattr(hu, 'contains', []):
                # A CONTAINS child has its OWN scope; its dummies must be
                # answered by it, not by the host.
                from src.symbol_table import unit_scope_key
                typer.enter_unit(child, host_key=unit_scope_key(hu))
                try:
                    self._walk_body(child.body, unit_interface_map,
                                    unit_contained, type_cache, ctx.int_width,
                                    ctx.real_width, module_proc_map,
                                    (child.name or "").lower(), typer,
                                    _owners)
                finally:
                    typer.leave_unit()

        return PassResult.success(input_data)

    @staticmethod
    def _interface_scope_for(hu: HirUnit,
                             contained_index: Dict[str, HirUnit],
                             modules_by_name: Dict[str, HirUnit],
                             memo: Dict[str, Tuple[Dict[str, Set[str]],
                                                   Dict[str, Dict[str, str]]]],
                             closure_memo: Dict[str, Set[str]],
                             ) -> Tuple[Dict[str, List[str]],
                                        Dict[str, HirUnit],
                                        Dict[str, Dict[str, str]]]:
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
            use_imports_name, use_local_names,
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
        # The module each visible generic's SPECIFICS are defined by (see
        # ``module_visible_generics``).  A resolved reference must mangle the
        # specific at THAT module's symbol: two modules may each declare a
        # procedure of the same name (``use_5``'s ``x``/``y`` both define
        # ``sub``), so the flat ``module_proc_map`` cannot answer it.
        #
        # Keyed by the GENERIC and then by the SPECIFIC, not by the generic
        # alone: one generic name may be declared by several interface blocks
        # in different scopes — a local block plus a USE-renamed one — and
        # then its specifics come from different modules
        # (gap_dg_interface_63's ``MyGet``: ``other_get`` is ``B_mod``'s,
        # ``get_1``/``get_2`` are ``A_mod``'s).
        scoped_owners: Dict[str, Dict[str, str]] = {}

        def _merge(acc: str, specifics: Any, owner: str,
                   own_only: Any = None) -> None:
            """Add *specifics* to generic *acc*, each with its OWN owner.

            F2018 15.4.3.4.7: interface blocks declaring the same generic name
            in one scoping unit denote ONE generic, so its specific set is the
            UNION of every declaration — a local block does not hide a
            USE-associated one of the same name, it extends it.  Keeping only
            the first declaration dropped every specific of the others, and a
            reference that selected one of those stayed spelled as the generic
            (gap_dg_interface_63 emitted ``get_``/``myget_`` undefined).

            *own_only* is the subset of *specifics* the owner is responsible
            for (a block's ``module procedure`` names).  Every other specific
            is named by an interface BODY — an EXTERNAL procedure the block
            declares, which the declaring module has no symbol for
            (gap_dg_interface_4's ``f77_blas_generic`` declares ``RECOPY``).
            """
            _have = scoped_ifaces.setdefault(acc, [])
            _own = scoped_owners.setdefault(acc, {})
            for sp in specifics:
                if sp not in _have:
                    _have.append(sp)
                if owner and (own_only is None or sp in own_only) \
                        and sp not in _own:
                    _own[sp] = owner

        # ── (a) Interfaces declared in the family itself (host association) ──
        # Their ``module procedure`` specifics are module procedures of the
        # module declaring the block (F2018 R1507) — the unit itself when it
        # is a MODULE.  A specific named by an interface BODY is an EXTERNAL
        # procedure, and a block in any non-module unit names procedures the
        # module graph does not own, so no owner is recorded there and
        # ``module_proc_owner`` answers.
        _family_owner = (hu.name or "").lower() \
            if hu.kind == HirUnitKind.MODULE else ""
        for u in family:
            for stmt in getattr(u, 'body', []) or []:
                if branch_scope.is_compiled(stmt) \
                        and isinstance(stmt, HirInterfaceBlock) and stmt.name \
                        and stmt.procedures:
                    _merge(stmt.name.lower(), list(stmt.procedures),
                           _family_owner,
                           {p.lower() for p in
                            (getattr(stmt, 'module_procedures', None)
                             or stmt.procedures)})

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
                exports, owners, _cyclic = module_visible_generics(
                    target, modules_by_name, memo)
                for acc, specifics in exports.items():
                    if not use_imports_name(stmt, acc):
                        continue
                    _sp_owners = owners.get(acc) or {}
                    # EVERY local spelling this USE binds the entity under
                    # (``only: a=>g, b=>g`` binds both).
                    for local in use_local_names(stmt, acc):
                        # The owners already name the module per SPECIFIC, so
                        # each is applied to its own name; a specific with no
                        # recorded owner keeps none (it is an EXTERNAL
                        # procedure the declaring block only describes).
                        _merge(local, sorted(specifics), "")
                        scoped_owners[local].update(
                            {sp: m for sp, m in _sp_owners.items()
                             if sp in specifics})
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
                # An ENTRY point of a visible child is a visible specific too
                # (F2018 15.6.2.5): a generic may name ``c`` where ``c`` is
                # the ENTRY of function ``d``.  A real contained subprogram of
                # the same spelling wins (it was registered just above).
                for entry in (getattr(child, 'entries', None) or []):
                    ename = (getattr(entry, 'name', '') or '').lower()
                    if ename and ename in contained_index:
                        scoped_procs.setdefault(ename,
                                                contained_index[ename])
        return scoped_ifaces, scoped_procs, scoped_owners

    def _walk_body(self, body: List[HirStmt], interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit], type_cache: Dict[str, str],
                   int_width: int = 4, real_width: int = 4,
                   module_proc_map: Optional[Dict[str, str]] = None,
                   unit_name: str = "", typer: Any = None,
                   owners: Optional[Dict[str, Dict[str, str]]] = None) -> None:
        """Walk body statements, resolving generic calls in-place.

        *unit_name* is the unit whose scope answers for the walk's variables —
        a dummy's type is that unit's declaration, never another file's
        same-named one (the flat ``type_cache`` is only a fallback).
        """
        for stmt in body:
            self._walk_stmt(stmt, interface_map, contained_index, type_cache,
                        int_width, real_width, module_proc_map, unit_name,
                        typer, owners)

    def _walk_stmt(self, stmt: HirStmt, interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit], type_cache: Dict[str, str],
                   int_width: int = 4, real_width: int = 4,
                   module_proc_map: Optional[Dict[str, str]] = None,
                   unit_name: str = "", typer: Any = None,
                   owners: Optional[Dict[str, Dict[str, str]]] = None) -> None:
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
                               int_width, real_width, module_proc_map, unit_name,
                               typer, owners)

        def _visit(call: Union[HirCall, HirFunctionCall]) -> None:
            self._resolve_call(call, interface_map, contained_index, type_cache,
                               int_width, real_width, module_proc_map, unit_name,
                               typer, owners)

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
                                module_proc_map, unit_name, typer, owners)

    def _resolve_call(self, call: Union[HirCall, HirFunctionCall],
                      interface_map: Dict[str, List[str]],
                      contained_index: Dict[str, HirUnit],
                      type_cache: Dict[str, str],
                      int_width: int = 4, real_width: int = 4,
                      module_proc_map: Optional[Dict[str, str]] = None,
                      unit_name: str = "", typer: Any = None,
                      owners: Optional[Dict[str, Dict[str, str]]] = None) -> None:
        """If the call targets a generic interface, resolve to specific procedure."""
        cname = call.name.lower()
        specific_procs = interface_map.get(cname)
        if not specific_procs:
            return
        # F2018 10.1.6.2 p3 / 10.1.6.3: a name the scoping unit declares
        # INTRINSIC denotes the intrinsic there, whatever a generic interface
        # of the same spelling is visible as.  Answering from the unit's own
        # scope is what keeps that declaration authoritative: `intrinsic
        # ichar` inside a module that also declares `interface ichar` makes
        # `ichar(c)` the intrinsic (gap_dg_whole_file_35), and rewriting it
        # to the specific produced a derived-type result inside an integer
        # expression.
        _gs = self._gs
        if isinstance(_gs, ScopedSymbolTable) and unit_name:
            _own = _gs.lookup_in_unit(unit_name, cname)
            if _own is not None and getattr(_own, 'is_intrinsic_name', False):
                return

        arg_types = self._get_arg_types(call, type_cache, int_width, real_width,
                                        unit_name, typer)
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
        # An EMPTY list is a call with NO actuals, not an unresolvable one:
        # ``cross_product()`` / ``impl_pure_a()`` name a generic whose specific
        # takes no dummy either, and ``_match_procedure`` decides that
        # correctly from the candidate's own (empty) dummy list.  Treating it
        # as "nothing to match" left every zero-argument generic reference
        # spelled as the generic -> H008
        # (gap_dg_pr17615, gap_dg_short_circuiting, gap_dg_proc_ptr_41).

        matched = self._match_procedure(specific_procs, arg_types,
                                        contained_index, module_proc_map,
                                        getattr(call, 'keyword_args', None) or [])
        if matched:
            call.name = matched
            # Fortran reserves no name (F2018 6.3.2), so a generic interface
            # may carry an INTRINSIC's own spelling — the standard's example
            # is ``INTERFACE LEN`` — and the reference then denotes the
            # specific, not the intrinsic.  ``ast_to_hir`` marks a call whose
            # name is in ``INTRINSIC_NAMES`` intrinsic, and that mark must
            # fall with the name: leaving it made the lowering take the
            # intrinsic path for a rewritten name and emit the specific as a
            # bare call (``len_(string)``, measured on
            # gap_dg_allocate_with_source_24).
            if isinstance(call, HirFunctionCall):
                call.is_intrinsic = False
            # The module the specific belongs to travels with the rewritten
            # name: an INTERFACE block's ``module procedure`` names are
            # module procedures of the module DECLARING the block (F2018
            # R1507), and the flat ``module_proc_map`` answers with only one
            # owner per bare name — wrong when two modules define the same
            # procedure name (gap_dg_use_5).
            _owner = ((owners or {}).get(cname) or {}).get(matched, "")
            if _owner:
                call.module_owner = _owner

    def _get_arg_types(self, call: Union[HirCall, HirFunctionCall],
                       type_cache: Dict[str, str],
                       int_width: int = 4, real_width: int = 4,
                       unit_name: str = "", typer: Any = None) -> Optional[List[str]]:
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
                        atype = association_identity(_own.cpp_type)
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
                # A complex expression: ask the ONE type authority rather
                # than declining (see run()).  A call-valued actual is the
                # commonest shape (``check(hypot(x8,y8))``).
                if typer is not None:
                    ident = association_identity(typer.resolve(expr))
                    if ident is not None:
                        arg_types.append(ident)
                        continue
                return None  # Complex expression — can't resolve
        return arg_types

    def _match_procedure(self, specific_procs: List[str], arg_types: List[str],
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
        # An ARRAY actual makes the choice between an elemental and a
        # non-elemental specific a rule, not an ordering: F2018 12.4.4.1
        # admits the elemental candidate by applying its scalar dummy
        # element-wise, but the non-elemental one whose dummy already has the
        # actual's shape is the specific the second part of 12.4.4.1
        # requires.  Scanning the candidates in interface order bound the
        # generic to whichever the source listed first, so ``interface
        # SpecElem / module procedure SpecProc / module procedure ElemProc /
        # end interface`` called the elemental and produced ``E`` where the
        # reference produces ``S`` (measured: gap_dg_generic_18 — the sibling
        # generic there holds the same candidate SET in the other order and
        # answers differently).
        #
        # Two passes over the SAME interface order: the first refuses the
        # element-wise widening, so only a candidate whose dummies already
        # have the actuals' shape can win; the second allows it, which is
        # what still resolves a generic whose only specifics are elemental.
        #
        # A specific that is an ordinary FILE-LEVEL procedure has no
        # ``contains`` parent, so its declaration is not in
        # ``contained_index``; CalleeSignaturePass registered it all the same
        # (it walks every unit of the conversion).  Its own dummy list is the
        # same authority — an INTERFACE body and a procedure definition state
        # the same dummies (F2018 15.4.3.2) — so a candidate is matched
        # against it exactly as the contained case is (gap_dg_generic_12).
        #
        # Both kinds are candidates of ONE set: whether a specific's
        # declaration is a CONTAINS child or a file-level procedure is a
        # property of where it is DEFINED, not of how selectable it is.
        # Returning as soon as the contained candidates failed left every
        # file-level candidate unexamined, and a call that only the latter
        # can serve was left spelled as the generic (gap_dg_interface_4's
        # ``f77_blas_generic`` declares the EXTERNAL ``RECOPY`` beside
        # ``f77_blas_extra``'s contained ``SDCOPY``).
        def _candidates() -> List[Any]:
            """Each specific's ``(name, params, is_elemental)``, interface order."""
            out: List[Any] = []
            for sp in specific_procs:
                if sp in contained_index:
                    out.append((sp, contained_index[sp].params,
                                bool(getattr(contained_index[sp],
                                             'is_elemental', False))))
                    continue
                rec = (self._sigs or {}).get(sp.lower())
                if rec is None:
                    continue
                out.append((sp, rec.get('params') or [],
                            bool(rec.get('is_elemental', False))))
            return out

        _cands = _candidates()
        # A signature WAS available for at least one candidate -> a miss must
        # stay a miss (H008) rather than become an untyped guess.
        _had_sig = bool(_cands)
        for _allow_elemental in (False, True):
            for sp, params, elemental in _cands:
                if self._matches(sp, params, arg_types, keyword_pairs,
                                 elemental, _allow_elemental):
                    return sp
        if _had_sig:
            # A signature WAS available for at least one candidate and none
            # matched — adding an untyped guess could only mask that.
            return None
        procs = module_proc_map or {}
        if len(specific_procs) == 1 and specific_procs[0] in procs:
            return specific_procs[0]
        return None

    def _matches(self, _specific: str, params: Any,
                 arg_types: List[str], keyword_pairs: Any,
                 elemental: bool, allow_elemental: bool = True) -> bool:
        """Whether the candidate whose declared dummies are *params* applies.

        The one matching rule, shared by a CONTAINS child's ``HirParam``
        list and the ``callee_signatures`` record of a file-level procedure —
        both are a procedure's declared dummy list, which is what F2018
        15.5.2.4 associates actuals with.

        ``allow_elemental`` False refuses the element-wise widening even for
        an elemental candidate, so that an array actual can be offered to a
        candidate whose dummies already have its shape first.
        """
        params = CalleeSignaturePass._visible_params(params)
        slots = associate_actuals(len(arg_types), keyword_pairs,
                                  [getattr(p, 'name', '') for p in params])
        if slots is None:
            return False
        for hp, slot in zip(params, slots):
            if slot is None:
                # The dummies no actual binds are the ones the call omits
                # — every one of them must be OPTIONAL.
                if not hp.is_optional:
                    return False
                continue
            # ``cpp_type_identity`` answers "is this the same Fortran
            # type as that?" for a dummy as well as an actual.
            # ``cpp_type.name`` — the flat view this used to read —
            # answers None for every type whose class carries no name
            # (a CHARACTER dummy), so such a specific could never be
            # matched by anything.
            actual_ident = arg_types[slot]
            if elemental and allow_elemental:
                actual_ident = (elemental_actual_identity(actual_ident)
                                or actual_ident)
            if association_identity(hp.cpp_type) != actual_ident:
                return False
        return True
