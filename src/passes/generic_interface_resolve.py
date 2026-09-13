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
from src.hir.implicit import default_implicit_type_name
from src.abi.names import (default_int_type_name, default_real_type_name,
                           default_logical_type_name, complex_ctor_name)
from src.hir.nodes import (
    HirUnit, HirStmt, HirCall, HirCallArg,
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
        type_cache: Dict[str, str] = {}
        for name, sym in gs.items():
            if sym.cpp_type is not None and hasattr(sym.cpp_type, 'name') and sym.cpp_type.name:
                type_cache[name] = sym.cpp_type.name

        # ── Process each HirUnit ──
        module_proc_map: Dict[str, str] = ctx.module_proc_map or {}

        for hu in h_units:
            unit_interface_map, unit_contained = self._interface_scope_for(
                hu, h_units, interface_map, contained_index)
            self._walk_body(hu.body, unit_interface_map, unit_contained,
                            type_cache, ctx.int_width, ctx.real_width,
                            module_proc_map)
            for child in getattr(hu, 'contains', []):
                self._walk_body(child.body, unit_interface_map, unit_contained,
                                type_cache, ctx.int_width, ctx.real_width,
                                module_proc_map)

        return PassResult.success(input_data)

    @staticmethod
    def _interface_scope_for(hu: HirUnit, h_units: List[HirUnit],
                             interface_map: Dict[str, List[str]],
                             contained_index: Dict[str, HirUnit],
                             ) -> "tuple[Dict[str, List[str]], Dict[str, HirUnit]]":
        """The interface map + procedure table *hu* may resolve against.

        ``ctx.interface_map`` merges EVERY unit's INTERFACE blocks into one
        flat table, and ``h_units`` holds every MODULE in the conversion — so
        unit A would otherwise resolve a call against unit B's generic
        interface, and a ``module procedure`` of an unrelated module passed as
        the same file would supply the signature.

        A unit sees only:

        * interface blocks declared in its OWN tree (itself plus its
          ``contains`` children), and
        * for a module, the blocks of the modules it transitively USEs —
          use association makes a generic interface public, so the caller in
          the repro (a bare subroutine with ``use gm``) legitimately resolves
          against the interface ``gm`` declares.

        The procedure table is narrowed the same way: a specific procedure's
        signature is only admissible when it is defined in a unit this one can
        see.  ``contained_index`` (every MODULE in the conversion) is the
        authority for "defined in the conversion"; a name outside it may still
        be a native module procedure, which ``_match_procedure`` handles
        without a signature.
        """
        from src.hir.nodes import HirInterfaceBlock, HirUseStmt

        family = [hu] + list(getattr(hu, 'contains', []) or [])
        visible = list(family)

        # Interface blocks are HIR nodes in the unit's own body; a unit also
        # sees those of every module it USEs (use association).
        used: set = set()
        for u in family:
            for stmt in getattr(u, 'body', []) or []:
                if isinstance(stmt, HirUseStmt) and stmt.module_name:
                    used.add(stmt.module_name.lower())
        for mod in h_units:
            if (getattr(mod, 'name', '') or '').lower() in used:
                visible.append(mod)

        declared: set = set()
        for u in visible:
            for stmt in getattr(u, 'body', []) or []:
                if isinstance(stmt, HirInterfaceBlock) and stmt.name \
                        and stmt.procedures:
                    declared.add(stmt.name.lower())

        # The procedure table is narrowed the same way: a specific procedure's
        # signature is only admissible when it is defined in a unit this one
        # can see.  ``contained_index`` (every MODULE of the conversion) is the
        # authority for "defined in the conversion"; a name outside it may
        # still be a native module procedure, which ``_match_procedure``
        # handles without a signature.
        scoped_procs = {
            cname: child for cname, child in contained_index.items()
            if any(child in getattr(u, 'contains', []) for u in visible)
        }
        scoped_ifaces = {n: interface_map[n] for n in declared
                         if n in interface_map}
        return scoped_ifaces, scoped_procs

    def _walk_body(self, body: List[HirStmt], interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit], type_cache: Dict[str, str],
                   int_width: int = 4, real_width: int = 4,
                   module_proc_map: Optional[Dict[str, str]] = None) -> None:
        """Walk body statements, resolving generic calls in-place."""
        for stmt in body:
            self._walk_stmt(stmt, interface_map, contained_index, type_cache,
                        int_width, real_width, module_proc_map)

    def _walk_stmt(self, stmt: HirStmt, interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit], type_cache: Dict[str, str],
                   int_width: int = 4, real_width: int = 4,
                   module_proc_map: Optional[Dict[str, str]] = None) -> None:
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
                               int_width, real_width, module_proc_map)

        def _visit(call: Union[HirCall, HirFunctionCall]) -> None:
            self._resolve_call(call, interface_map, contained_index, type_cache,
                               int_width, real_width, module_proc_map)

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
                                module_proc_map)

    def _resolve_call(self, call: Union[HirCall, HirFunctionCall],
                      interface_map: Dict[str, List[str]],
                      contained_index: Dict[str, HirUnit],
                      type_cache: Dict[str, str],
                      int_width: int = 4, real_width: int = 4,
                      module_proc_map: Optional[Dict[str, str]] = None) -> None:
        """If the call targets a generic interface, resolve to specific procedure."""
        cname = call.name.lower()
        specific_procs = interface_map.get(cname)
        if not specific_procs:
            return

        arg_types = self._get_arg_types(call, type_cache, int_width, real_width)
        if not arg_types:
            return

        matched = self._match_procedure(specific_procs, arg_types,
                                        contained_index, module_proc_map)
        if matched:
            call.name = matched

    @staticmethod
    def _get_arg_types(call: Union[HirCall, HirFunctionCall],
                       type_cache: Dict[str, str],
                       int_width: int = 4, real_width: int = 4) -> Optional[List[str]]:
        """Get C++ type names for each argument in the call."""
        arg_types: List[str] = []
        for a in call.args:
            expr = a.expr if isinstance(a, HirCallArg) else a
            if expr is None:
                arg_types.append("void")
            elif isinstance(expr, HirVariable):
                vname = expr.name.lower()
                atype = type_cache.get(vname)
                if atype:
                    arg_types.append(atype)
                else:
                    # Fallback: implicit typing
                    arg_types.append(default_implicit_type_name(vname))
            elif isinstance(expr, HirLiteral):
                lit_type = expr.lit_type
                # A literal's type is the file's DEFAULT kind, so the name
                # must carry THAT width — a hardcoded f2c_i4 fails to match
                # an f2c_i8 specific procedure under -i8.
                if lit_type == 'INTEGER':
                    arg_types.append(default_int_type_name(int_width))
                elif lit_type == 'REAL':
                    arg_types.append(default_real_type_name(real_width))
                elif lit_type == 'COMPLEX':
                    arg_types.append(complex_ctor_name(True))
                elif lit_type == 'LOGICAL':
                    arg_types.append(default_logical_type_name(int_width))
                else:
                    arg_types.append(default_int_type_name(int_width))
            else:
                return None  # Complex expression — can't resolve
        return arg_types

    @staticmethod
    def _match_procedure(specific_procs: List[str], arg_types: List[str],
                         contained_index: Dict[str, HirUnit],
                         module_proc_map: Optional[Dict[str, str]] = None,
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
        """
        typable = [sp for sp in specific_procs if sp in contained_index]
        for sp in typable:
            child = contained_index[sp]
            params = child.params
            if len(params) != len(arg_types):
                continue
            match = True
            for hp, atype in zip(params, arg_types):
                if hp.cpp_type is None:
                    match = False
                    break
                pname = hp.cpp_type.name if hasattr(hp.cpp_type, 'name') else None
                if pname != atype:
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
