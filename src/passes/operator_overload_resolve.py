"""Resolve Fortran operator/assignment overloading (``INTERFACE OPERATOR``).

Scans HIR units for binary operations, assignments, and calls whose
operator/call name is overloaded via a generic interface, and rewrites
them to the specific matched procedure based on argument types.
"""

from __future__ import annotations
import dataclasses
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.lexer.lexer import operator_name as operator_interface_name
from src.hir.bindings import (build_struct_bindings, select_type_bound_generic,
                              select_type_bound_operator, build_struct_extends,
                              type_bound_binding_name as _assignment_binding_name,
                              _extends_ancestor)
from src.hir.owning import is_polymorphic_descriptor
from src.hir.call_args import dummy_is_unlimited_polymorphic
from src.hir.type_identity import (literal_cpp_type,
                                   elemental_actual_identity,
                                   association_identity)
from src.passes.expr_type_resolution import ExprTypeResolutionPass
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS
from src.symbol_table import unit_scope_key
from src.cpp_ir.cpp_types import CppNamedType
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirCall, HirCallArg,
    HirFunctionCall, HirLiteral, HirBinaryOp, HirUnaryOp, HirAssignment,
    HirExpr, HirStmt, HirVariable, HirMemberAccess, HirDeclaration, HirIf,
    HIR_EXPR_ATTRS_BY_CLASS,
)

# The generic-interface name an operator is overloaded under is
# ``operator(<the operator's own spelling>)`` — that is literally how the
# declaration writes it (F2018 R609/R1505, ``INTERFACE OPERATOR(.myop.)`` /
# ``OPERATOR(+)`` / ``OPERATOR(//)``, and R450 for a type's binding).  The
# rule lives on the lexer, which owns the operator VOCABULARY (``is_defined_
# operator``, the intrinsic spellings) and is where the parsers that record
# those declarations already read it from — so this pass, the parser and
# ``hir.bindings`` all name an operator the same way.  A table of operators
# here would be a closed set standing in for an open one: it would resolve the
# spellings whose author listed them and silently drop every other defined
# operator.


def operator_name(op: str) -> str:
    """The generic-interface name operator *op* is overloaded under.

    ``op`` is the HIR operator spelling (``"+"``, ``"//"``, ``".EQ."``,
    ``".myop."``).  A spelling no ``INTERFACE`` declares simply misses in the
    interface map, so no filter is needed here.
    """
    return operator_interface_name(op)


# The generic-spec a DEFINED ASSIGNMENT is declared under (F2018 R453,
# ``ASSIGNMENT ( = )``, lowercased).  One spelling serves every producer and
# every reader: ``INTERFACE ASSIGNMENT(=)`` records it (the module-level
# table's key), a type's ``generic :: assignment(=) => s`` binding carries it
# (R450 — the parser builds both names from the same spec), and this pass
# looks each table up by it.
def _member_type_key(mtype: Any) -> str:
    """The derived-type name a component's C++ type designates, or ``""``.

    An ARRAY component's element type is what a defined assignment is
    declared by — F2018 10.2.1.3 assigns the component element by element,
    so each element is an object of the ELEMENT type and the binding that
    applies is that type's.  Reading the array's own ``name`` (empty: a
    ``CppArrayType`` has none) answered ``""``, so the element type's
    binding table was never consulted and the expansion declined
    (measured: gap_dg_defined_assignment_3).
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CATk
    t = mtype
    if isinstance(t, _CATk):
        t = t.element_type
    return (getattr(t, 'name', '') or '').lower() if t is not None else ''


def _operand_element_type(t: Any) -> Any:
    """The ELEMENT type of an array-shaped operand, or *t* itself.

    Both array spellings this runtime has are unwrapped: the native
    descriptor mirror / owning array (``CppArrayType``, i.e.
    ``f2c::array<T, N>``) and the POINTER array (``ptr_array<T>``, a
    ``CppTemplateType``).  Used where an intrinsic ARRAY assignment is the
    element-wise form of the same statement (F2018 10.2.1.3), so the type
    the component rules are about is the element's.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CATo
    from src.hir.owning import descriptor_element_type as _delem
    if isinstance(t, _CATo):
        return t.element_type if t.element_type is not None else t
    return _delem(t)


ASSIGNMENT_GENERIC = "assignment(=)"


def _is_array_member(member: Any) -> bool:
    """Whether a type's component (a ``CppStructMember``) is an ARRAY.

    The component's declared TYPE is the authority: ``TypeDeclPass`` maps a
    declared ``integer :: foo(2)`` component to a ``CppArrayType`` carrying
    that extent, and a scalar component to a fundamental.  Asking only the
    separate ``array_extents`` field answered False for a component whose
    shape the type states, so an intrinsic derived-type assignment took the
    whole-object copy for an array component that declares a defined
    assignment (measured: gap_dg_defined_assignment_3's
    ``type(component) :: foo(2)``).
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CATm
    return (isinstance(member.type, _CATm) or bool(member.array_extents))


class OperatorOverloadResolvePass(Pass):
    """Resolve overloaded Fortran operators/assignment to concrete procedures.

    Reads ``ctx.interface_map`` (generic interface → specific procedures) and
    ``ctx.hir_units``.  For every binary operation, assignment, and function
    call whose operator/name is overloaded, rewrites the HIR node in place to a
    call of the specific procedure whose parameter types match the argument
    types.  Writes ``ctx.hir_units`` in place; no new ctx fields produced.

    The actual arguments' TYPES are asked of their authority,
    ``ExprTypeResolutionPass`` (F2018 15.5.2.4 — a generic names the specific
    its actuals' types pick out); this pass keeps no second type view.  The one
    answer it makes itself is a LITERAL's, and then from the shared rule
    (``hir.type_identity.literal_cpp_type``) rather than a re-derivation —
    because a literal's C++ type is a function of the KIND WIDTHS, which are
    this pass's inputs and are therefore threaded rather than read back off the
    bound typer (see ``_get_expr_type``).
    """

    name = "operator-overload-resolve"
    description = "Resolve operator/assignment overloading to specific procedures"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"interface_map", "hir_units", "global_symbols",
                          "struct_defs", "external_struct_defs",
                          "callee_signatures"}
    produces: Set[str] = {"hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        interface_map: Dict[str, List[str]] = ctx.interface_map or {}
        # A DEFINED operator may instead be bound by a DERIVED TYPE
        # (``generic :: operator(.in.) => s``, F2018 R450) — the corpus
        # spelling of the json-fortran stem, where ``json_file`` declares
        # ``operator(.in.)`` and ``found = to_unicode(path) .in. me`` is the
        # reference.  That binding lives on the type, not on a module-level
        # interface, so it is read from the SAME authority the rest of the
        # compiler reads a type's bindings from (ctx.struct_defs /
        # external_struct_defs, via ``build_struct_bindings``).
        #
        # The resolution runs HERE, with the module-level one, because a
        # defined operator is ONE construct with ONE answer — "which specific
        # does this reference name?" — and this is the pass whose whole job
        # that is.  It also has to run here rather than in the type pass: the
        # answer is a NODE REWRITE to a call of the specific, and a call is
        # what the downstream ABI classification (CallABIClassifierPass),
        # argument wrapping and hidden-CHARACTER-length slot are all keyed on.
        # Recording the target for the lowering to act on instead left the
        # operands classified as a bare binary expression, so a CHARACTER
        # operand never got its length slot (the JSON-fortran shape the
        # module-level case already had right).
        struct_bindings = (build_struct_bindings(ctx)
                           if (ctx.struct_defs or ctx.external_struct_defs)
                           else {})
        # The two authorities the walkers consult are fixed for the whole run,
        # so they ride on the pass rather than through every walker signature
        # (the walkers already thread the typer and the KIND widths, which
        # vary per call).
        self._ctx = ctx
        self._struct_bindings = struct_bindings
        # Whether ANY converted type binds the assignment generic (R450).
        # The type-bound lookup walks every type's binding table, and a plain
        # assignment is the commonest statement in a corpus, so the answer is
        # taken ONCE from the same authority the lookup reads
        # (``build_struct_bindings`` over ctx.struct_defs) — never a second
        # type view, just its result for one question.
        self._assignment_bound = any(
            ASSIGNMENT_GENERIC in table for table in struct_bindings.values())
        # Per-run counter for the temporaries a component-wise expansion
        # mints (``_mint_value_temp``); a per-statement counter would collide
        # across two such assignments in one unit.
        self._comp_temp_counter = 0
        # The OPERATOR spellings some converted type binds (R450), for the
        # same reason and from the same authority.  An INTRINSIC spelling is
        # overloadable too (``generic :: operator(+) => sum``): the old rule
        # consulted the type-bound table for defined spellings only, so
        # ``h1 + m2`` on a derived type never asked its binding and stayed
        # untyped (gap_dg_typebound_operator_20).
        self._bound_operator_names = frozenset(
            name for table in struct_bindings.values() for name in table
            if name.startswith("operator("))
        if not interface_map and not struct_bindings:
            return PassResult.success(input_data)

        h_units = ctx.hir_units or []

        contained_index: Dict[str, HirUnit] = {}
        for hu in h_units:
            for child in getattr(hu, 'contains', []):
                cname = child.name.lower()
                if cname:
                    contained_index[cname] = child
        # ENTRY points are procedures in their own right and may be the
        # specific a defined operator names (F2018 15.6.2.5):
        # ``INTERFACE OPERATOR(+) / MODULE PROCEDURE cx_cadr, cx_radc`` where
        # ``cx_radc`` is an ENTRY of function ``cx_cadr``.  The candidate must
        # be matched against that entry's OWN dummies (gap_dg_entry_16).
        for hu in h_units:
            for child in getattr(hu, 'contains', []):
                for entry in (getattr(child, 'entries', None) or []):
                    ename = (getattr(entry, 'name', '') or '').lower()
                    if ename:
                        contained_index.setdefault(ename, entry)

        # WHAT TYPE is an actual argument?  That question has ONE authority in
        # this compiler — ``ExprTypeResolutionPass``, the pass that fills every
        # HIR expression's semantic ``cpp_type`` — and matching a specific
        # needs it before the specific can be chosen.  So the authority is
        # ASKED (``prepare``/``enter_unit``/``resolve``) instead of
        # re-derived: a matcher that answered by itself could only re-implement
        # a subset of the typing rules, and that subset is exactly what decides
        # which specific a generic names.  Measured: this pass's own type view
        # stopped at a bare name and a literal, so an operand that is itself an
        # expression (``a .join. b + c``) was untyped and the operator was left
        # unresolved (H008).
        #
        # The KIND widths are threaded through this pass's helpers and handed
        # to the type rule (`tests/unit/test_no_unbound_width_names.py` pins
        # that shape): a literal's C++ type is a function of them (``f2c_i4``
        # vs ``f2c_i8``), so they are an input of the answer, not a constant to
        # read off the bound typer — the same defect class the guard was added
        # for (55e76b90: a call site that silently dropped them).
        int_width = ctx.int_width
        real_width = ctx.real_width
        # The EXTENDS chain a polymorphic dummy's compatibility test walks:
        # ``h1 + m2`` with ``h1`` of a type EXTENDING the type that declares
        # ``operator(+)`` is compatible with the parent's dummy (F2018
        # 15.5.2.4), so the specific is selected through the type
        # definitions' own chain.
        self._struct_extends = build_struct_extends(ctx)
        typer = ExprTypeResolutionPass()
        typer.prepare(ctx)

        # The interface a defined operator is resolved against is the one
        # THIS unit can SEE, not the flat ``interface_map``: that map is keyed
        # by the declaring spelling and is last-writer-wins, so a USE rename
        # (``use a, only: operator(.my.)=>operator(.op.)``) never bound the
        # local spelling to the specific — ``.my.`` stayed an untyped
        # HirUnaryOp and tripped the H008 gate (gap_dg_use_10).  The scope
        # question is asked of the SAME shared authority the ordinary generic
        # resolution asks it of (GenericInterfaceResolvePass), so the two
        # cannot disagree about which names a unit sees.
        modules_by_name: Dict[str, HirUnit] = {}
        for mod in h_units:
            if mod.kind != HirUnitKind.MODULE:
                continue
            mname = (getattr(mod, 'name', '') or '').lower()
            if mname and mname not in modules_by_name:
                modules_by_name[mname] = mod
        self._modules_by_name = modules_by_name
        self._iface_memo: Dict[str, Tuple[Dict[str, Set[str]],
                                          Dict[str, Dict[str, str]]]] = {}
        # Generic name → {specific → owning module}: ONE generic may be
        # declared by several interface blocks whose specifics live in
        # different modules (see GenericInterfaceResolvePass).
        self._iface_owners: Dict[str, Dict[str, str]] = {}
        self._closure_memo: Dict[str, Set[str]] = {}
        self._contained_index = contained_index

        for hu in h_units:
            self._resolve_unit(hu, interface_map, contained_index, typer,
                               int_width, real_width)

        return PassResult.success(input_data)

    def _resolve_unit(self, hu: HirUnit, interface_map: Dict[str, List[str]],
                      contained_index: Dict[str, HirUnit],
                      typer: ExprTypeResolutionPass,
                      int_width: int, real_width: int,
                      host_key: Optional[Tuple[str, str]] = None) -> None:
        """Resolve the operators of *hu* and of its CONTAINS children.

        The typer is scoped to each unit in turn, because a name's type is its
        OWN unit's declaration — a dummy as ordinary as ``a`` is declared once
        per subprogram.
        """
        typer.enter_unit(hu, host_key=host_key)
        try:
            from src.passes.generic_interface_resolve import (
                GenericInterfaceResolvePass as _GIRP)
            scoped_ifaces, _procs, _owners = _GIRP._interface_scope_for(
                hu, self._contained_index, self._modules_by_name,
                self._iface_memo, self._closure_memo)
            self._iface_owners = _owners
            if scoped_ifaces:
                interface_map = scoped_ifaces
            self._walk_body(hu.body, interface_map, contained_index, typer,
                            int_width, real_width)
        finally:
            typer.leave_unit()
        for child in getattr(hu, 'contains', []):
            self._resolve_unit(child, interface_map, contained_index, typer,
                               int_width, real_width,
                               host_key=unit_scope_key(hu))

    def _walk_body(self, body: list, interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit],
                   typer: ExprTypeResolutionPass,
                   int_width: int, real_width: int) -> None:
        i = 0
        while i < len(body):
            stmt = body[i]
            replaced = self._walk_stmt(stmt, interface_map, contained_index,
                                       typer, int_width, real_width)
            if isinstance(replaced, list):
                # A rewrite may expand ONE Fortran statement into several C++
                # ones (the component-wise form of an intrinsic derived-type
                # assignment, see ``_component_defined_assignment``).
                body[i:i + 1] = replaced
                i += len(replaced)
                continue
            if replaced is not None:
                body[i] = replaced
            i += 1

    def _walk_stmt(self, stmt: HirStmt, interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit],
                   typer: ExprTypeResolutionPass,
                   int_width: int, real_width: int) -> Any:
        if isinstance(stmt, HirAssignment):
            # The operands are expression positions like any other, and they
            # are resolved BEFORE the statement is rewritten: a DEFINED
            # ASSIGNMENT replaces the statement with a call WHOSE ARGUMENTS
            # ARE THOSE SAME EXPRESSIONS, so returning that call early left a
            # defined operator inside the right-hand side undispatched and
            # emitted as an intrinsic one on a derived type (``t2 = -t1`` with
            # an ``INTERFACE OPERATOR(-)`` in scope, gap_dg_alloc_comp_assign_8:
            # "no match for 'operator-' (operand type is 'alltype')").
            stmt.target = self._resolve_expr_ops(stmt.target, interface_map,
                                                 contained_index, typer,
                                                 int_width, real_width)
            stmt.value = self._resolve_expr_ops(stmt.value, interface_map,
                                                contained_index, typer,
                                                int_width, real_width)
            result = self._resolve_assignment(stmt, interface_map,
                                              contained_index, typer,
                                              int_width, real_width)
            if result is not None:
                # The rewrite produced a CALL whose arguments are the
                # statement's own operands — expression positions like any
                # other, and the descent below would never reach them because
                # the statement itself is gone.  A defined operator inside the
                # value (``i = -i`` under a defined assignment) stayed
                # unresolved and reached the emitter as a raw ``-(i)``
                # (measured: gap_dg_pr114012).
                self._resolve_expr_ops(result, interface_map,
                                       contained_index, typer,
                                       int_width, real_width)
                return result

        # A DECLARATION's initializers are expression positions too.  They
        # are held one level down, on each HirSymbol's ``init_value``, which
        # the expression-authority descent cannot reach (a symbol is not an
        # expression node).  The ASSOCIATE expression selector is exactly
        # this shape — the bridge mints an ASSOCIATE_TEMP declaration whose
        # initializer IS the selector — so ``associate (x => .op. obj)`` left
        # the defined operator standing and the temp untyped (H008;
        # measured: gap_dg_associate_75).
        if isinstance(stmt, HirDeclaration):
            for sym in getattr(stmt, 'variables', None) or []:
                if getattr(sym, 'init_value', None) is not None:
                    sym.init_value = self._resolve_expr_ops(
                        sym.init_value, interface_map, contained_index, typer,
                        int_width, real_width)

        # Through the shared authority: a private list left SELECT CASE
        # branches and ELSEWHERE unresolvable (round-21 audit, H-3).
        for attr in CONSTRUCT_BODY_ATTRS:
            children = getattr(stmt, attr, None) or []
            if isinstance(children, list):
                self._walk_body(children, interface_map, contained_index,
                                typer, int_width, real_width)

        # EVERY expression position of the statement, through the class-keyed
        # authority — not only an assignment's right-hand side.  A defined
        # operator binds looser than every intrinsic one (F2018 R1022), so it
        # sits at the BOTTOM of whatever expression uses it, but the expression
        # itself may be anywhere: a call argument, a subscript, a DO bound, an
        # IF condition.  Resolving only assignment values and I/O items left
        # the operator unemitted in every other position
        # (gap_defined_operator_dotted_name_variant).
        self._resolve_expr_ops(stmt, interface_map, contained_index, typer,
                               int_width, real_width)

        if hasattr(stmt, 'io_list'):
            for item in (stmt.io_list or []):
                # A generic function call listed directly in the I/O list
                # keeps the name resolution it had here before; the operator
                # descent above already covered the same item's expressions.
                if isinstance(item, HirFunctionCall):
                    self._resolve_func_call(item, interface_map,
                                            contained_index, typer,
                                            int_width, real_width)

        return None

    def _resolve_expr_ops(self, expr: Optional[Any],
                          interface_map: Dict[str, List[str]],
                          contained_index: Dict[str, HirUnit],
                          typer: ExprTypeResolutionPass,
                          int_width: int, real_width: int) -> Optional[Any]:
        """Rewrite every overloaded operator reachable from *expr*, in place.

        Returns *expr* itself, or the node that REPLACED it when *expr* was
        itself an overloaded operator — so a caller holding a slot (a list
        element, a node attribute) can store the replacement.

        The children are rewritten FIRST (bottom-up), so a defined operator
        nested under an intrinsic one is resolved before its parent — the order
        the expressions are evaluated in, and the only order in which the
        parent's operand types are the resolved ones.

        The descent is driven by ``HIR_EXPR_ATTRS_BY_CLASS`` — the same table
        ``hir.nodes.hir_expr_positions`` is built on, read here by ATTRIBUTE
        NAME because a rewriter must write the replacement back into the field
        (that helper hands back values only, which is all a read-only collector
        needs).  It asks what positions THIS node's class holds, so a call
        argument (``f(a .join. b)``) or a subscript bound (``arr(i .join. j)``)
        is reached exactly like a top-level operand; a hand-written list of
        field names is how this walk stayed at the top level before.
        """
        if expr is None or not dataclasses.is_dataclass(expr):
            return expr
        for fname in HIR_EXPR_ATTRS_BY_CLASS.get(type(expr), ()):
            val = getattr(expr, fname, None)
            if isinstance(val, list):
                for i, item in enumerate(val):
                    if isinstance(item, list):
                        # A range pair ``[[lo, hi]]`` — a plain list, not a
                        # node; its elements are the expressions.
                        for k, sub in enumerate(item):
                            item[k] = self._resolve_expr_ops(
                                sub, interface_map, contained_index, typer,
                                int_width, real_width)
                    elif dataclasses.is_dataclass(item):
                        val[i] = self._resolve_expr_ops(
                            item, interface_map, contained_index, typer,
                            int_width, real_width)
            elif dataclasses.is_dataclass(val):
                setattr(expr, fname, self._resolve_expr_ops(
                    val, interface_map, contained_index, typer,
                    int_width, real_width))

        if isinstance(expr, HirUnaryOp):
            resolved = self._resolve_unary_op(expr, interface_map,
                                              contained_index, typer,
                                              int_width, real_width)
            if resolved is not None:
                return resolved
        if isinstance(expr, HirBinaryOp):
            resolved = self._resolve_binary_op(expr, interface_map,
                                               contained_index, typer,
                                               int_width, real_width)
            if resolved is not None:
                return resolved
        return expr

    def _resolve_assignment(self, stmt: HirAssignment,
                            interface_map: Dict[str, List[str]],
                            contained_index: Dict[str, HirUnit],
                            typer: ExprTypeResolutionPass,
                            int_width: int, real_width: int
                            ) -> Union[HirStmt, List[HirStmt], None]:
        """Rewrite a DEFINED ASSIGNMENT to a call of its specific.

        A defined assignment is declared under the generic-spec
        ``assignment(=)`` (F2018 R453) and, exactly like a defined operator,
        by EITHER of two producers: a module-level ``INTERFACE ASSIGNMENT(=)``
        (``ctx.interface_map``) or a DERIVED TYPE's binding (``generic ::
        assignment(=) => s``, R450 — the corpus spelling of the json-fortran
        stem, where ``json_file`` binds it and ``str = f3`` is the reference).
        The two are ONE construct with ONE answer — "which specific does this
        reference name?" — so both are consulted HERE, the mirror image of
        what ``_resolve_binary_op`` already does for a defined operator.

        The operands ARE the actual arguments in both forms: ``str = f3``
        writes the two objects the specific's dummies receive, in dummy
        position, so the specific is picked by the operands' TYPES
        (``select_type_bound_generic`` / ``_match_procedure``).  Both
        producers are tried, module-level first, because ONE program may hold
        both (a converted corpus holds a module-level ``assignment(=)`` for
        one type and a type-bound one for another) and the reference is
        resolved by whichever names a specific its operands match.  Without
        the type-bound arm the assignment stayed a raw ``str = f3`` in the
        C++ — which does not compile, because a Fortran CHARACTER has no
        assignment from a derived type.
        """
        key = ASSIGNMENT_GENERIC
        specific_procs = interface_map.get(key)
        if not specific_procs and not self._assignment_bound:
            # Neither producer declares it: an intrinsic assignment, and
            # there is no generic for it to be one of.  The flag is the same
            # authority (``ctx.struct_defs`` via ``build_struct_bindings``)
            # read once per run, because a plain assignment is the commonest
            # statement there is and the type-bound lookup walks every type.
            return None

        tgt_cpp = self._get_expr_cpp_type(stmt.target, typer,
                                          int_width, real_width)
        val_cpp = self._get_expr_cpp_type(stmt.value, typer,
                                          int_width, real_width)

        matched = None
        _via_binding = ""
        if specific_procs:
            # A module-level ``INTERFACE ASSIGNMENT(=)`` in scope.  Its
            # candidates are compared on type IDENTITY (``_match_procedure``
            # identifies the dummy itself).
            tgt_type = association_identity(tgt_cpp)
            val_type = association_identity(val_cpp)
            if tgt_type and val_type:
                # An operand whose identity is unknown cannot select a
                # specific — the same rule the type-bound path below
                # documents — but it does not stop the OTHER producer from
                # naming one.
                matched = self._match_procedure(
                    specific_procs, [tgt_type, val_type], contained_index,
                    extends=self._struct_extends)
        if matched is None and self._assignment_bound:
            # The assignment is a DERIVED TYPE's binding (R450).  ``str = f3``
            # writes both objects the specific's dummies receive, so the
            # operands are the actuals and their TYPES pick the specific —
            # by the rule for a reference that writes its object as an
            # operand, which is ``select_type_bound_generic``'s.
            matched = select_type_bound_generic(
                key, [tgt_cpp, val_cpp],
                self._struct_bindings,
                self._ctx.callee_signatures,
                extends=self._struct_extends)
            if matched:
                # The SPECIFIC binding the generic names, for the dispatch
                # below.  ``select_type_bound_generic`` answers which
                # PROCEDURE the operands select; the reference that reaches
                # it is ``<variable>%<binding>`` (F2018 R450 makes the
                # generic-spec a set of bindings), so the binding's own name
                # is what a polymorphic object resolves on its dynamic type.
                _via_binding = _assignment_binding_name(
                    self._struct_bindings, key, matched)

        if matched is None:
            # Neither producer binds the TARGET's own type.  It may still be a
            # derived-type object one of whose COMPONENTS has a defined
            # assignment — see ``_component_defined_assignment``.
            return self._component_defined_assignment(stmt, tgt_cpp, val_cpp,
                                                      int_width, real_width)

        # The RIGHT-HAND SIDE is resolved before the call is built.  The
        # statement is rewritten into a CALL here, and this walk dispatches on
        # NODE KIND — a freshly built ``HirCall`` is not re-visited, so without
        # this the RHS kept its operator spelling and the emitted C++ asked
        # the C++ compiler for ``res + char_a(6:6)`` instead of calling the
        # defined specific (measured: gap_dg_alloc_comp_assign_6's
        # ``res = res//char_a(6:6)``).  Bottom-up is the same order
        # ``_resolve_expr_ops`` states: the operand's own operators are
        # resolved before the caller that consumes its value.
        _value = self._resolve_expr_ops(stmt.value, interface_map,
                                        contained_index, typer,
                                        int_width, real_width)
        # A TYPE-BOUND defined assignment is a reference through the
        # variable (R450: the generic-spec names bindings, and
        # ``assignment(=) => s`` is how a type declares ``var = expr`` to
        # reach ``s``).  Spelled as that reference, the call goes through the
        # ONE rule every other type-bound reference does: a POLYMORPHIC
        # variable resolves the binding on its DYNAMIC type (F2018 15.5.2.4),
        # so an extension that overrides the binding is reached — measured:
        # gap_dg_typebound_assignment_7, where ``item2 = item1`` on
        # ``class(itemType), allocatable`` objects allocated as ``myItem``
        # must reach ``myItem``'s override, and a direct call to the parent's
        # procedure left ``item2%name`` unassigned.  For a non-polymorphic
        # variable the same path reaches the same static procedure it always
        # did.
        #
        # WHICH operand the reference goes through is the BINDING's answer,
        # not the statement's: the passed object is the dummy the binding's
        # ``PASS(arg-name)`` spec names (F2018 R447), and ``assignment(=)``'s
        # two actuals are the target and the value in DUMMY order — so
        # ``assign_json_file_to_string(str, me)`` with ``pass(me)`` takes the
        # VALUE as the object and the target as its one written actual.
        # Always using the target made the reference ``s%gen_box_to_char(gb)``
        # on a CHARACTER ``s``, which names no binding at all
        # (measured: gap_type_bound_defined_assign_to_char's ``s = gb``, whose
        # ``HirMemberAccess`` stayed untyped and failed the H008 gate).
        if _via_binding:
            _obj, _other = self._defined_assignment_object(
                _via_binding, matched, stmt.target, _value)
            return HirCall(
                called_via=HirMemberAccess(target=_obj, member=_via_binding),
                args=[HirCallArg(expr=_other)],
                is_defined_assignment=True,
            )
        return HirCall(
            name=matched,
            args=[
                HirCallArg(expr=stmt.target),
                HirCallArg(expr=_value),
            ],
            # This CALL *is* an assignment statement: the left-hand variable
            # is args[0] and the right-hand expression args[1].  The lowering
            # needs that fact to apply the statement-level finalization rule
            # (a function-result temporary is finalized after the assignment,
            # F2018 7.5.6.3(3)) — a plain CALL has no such temporary.
            is_defined_assignment=True,
        )

    def _defined_assignment_object(self, binding_name: str, specific: str,
                                   target: Any, value: Any
                                   ) -> Tuple[Any, Any]:
        """``(object, other actual)`` for a TYPE-BOUND defined assignment.

        ``assignment(=)`` has exactly two dummies — the target and the value,
        in that order (F2018 R453) — and a type-bound binding associates ONE
        of them with the passed object (R447 ``PASS(arg-name)``).  Which one
        is the BINDING DECLARATION's answer, so the reference a caller spells
        must go through THAT operand: ``subroutine assign(str, me)`` with
        ``pass(me)`` makes ``s = gb`` the reference ``gb%assign(s)``, and
        writing ``s%assign(gb)`` instead names no binding on a CHARACTER.

        The position is read from the same two authorities the object-
        inserting lowering reads (``bound_call_params`` + the one
        ``passed_object_dummy`` rule), so the operand chosen here and the
        slot the lowering inserts it at cannot disagree.  A binding whose
        procedure this conversion has no declaration for answers ``None``,
        which ``passed_object_dummy`` documents as the default (the first
        dummy) — the identity this function returns.
        """
        from src.hir.call_args import passed_object_dummy
        binding = None
        for table in (self._struct_bindings or {}).values():
            cand = table.get((binding_name or '').lower())
            if cand is not None and (
                    (getattr(cand, 'target', '') or '').lower()
                    == (specific or '').lower()):
                binding = cand
                break
            if cand is not None and binding is None:
                binding = cand
        from src.hir.bound_dummies import bound_call_params
        params = bound_call_params(self._ctx, specific, binding)
        if passed_object_dummy(binding, params) == 1:
            return value, target
        return target, value

    def _component_defined_assignment(self, stmt: HirAssignment,
                                      tgt_cpp: Optional[Any],
                                      val_cpp: Optional[Any],
                                      int_width: int, real_width: int
                                      ) -> Optional[List[HirStmt]]:
        """Expand an intrinsic derived-type assignment COMPONENT-WISE, or None.

        F2018 10.2.1.3: intrinsic assignment of a derived-type object assigns
        each component, and a component whose TYPE has a defined assignment is
        assigned BY that defined assignment.  A plain C++ struct copy instead
        copies the component — which for a pointer component copies the
        POINTEE (``scalar_ptr``'s intrinsic-assignment overload) where the
        defined ``self%i => x%i`` shares the target.  Measured: an
        ``assignment(=)``-carrying component makes
        ``associated(b%x%i, a%x%i)`` TRUE in gfortran and FALSE in the
        converted code (minimal reproduction, and gap_dg_finalize_46).

        Returns the expansion — the whole-object intrinsic assignment first,
        then one call per component that declares a binding, in declaration
        order — or ``None`` to leave the statement as it is.

        The only refusal is a component whose C++ form is an array: the
        binding takes a scalar element, so a defined assignment over an array
        component would need a loop, and emitting the rest would be a HALF
        expansion that silently changes the program.
        """
        # An expression right-hand side (a structure constructor, a function
        # result) must be evaluated ONCE into a temporary (F2018 10.2.1.3
        # speaks of ``expr``, and gfortran builds exactly that temporary):
        # calling it once per component would evaluate it repeatedly and, for
        # a function reference, call it more than once.  The temporary is the
        # same synthetic local the AST→HIR bridge mints for an ASSOCIATE
        # expression selector (``var_type="ASSOCIATE_TEMP"``): declared here,
        # typed from its initializer by ExprTypeResolutionPass, and emitted
        # as a plain declaration by the lowering.
        prelude: List[Any] = []
        if not isinstance(stmt.target, HirVariable):
            return None
        # A scalar POINTER/ALLOCATABLE operand denotes its POINTEE here: the
        # assignment stores into the target object (F2018 10.2.1.3), so the
        # type the expansion is about is the pointee's on both sides.  The
        # type pass already answers that for a reference; a function result
        # is a DESCRIPTOR value (``p = f()`` where ``f`` returns a pointer),
        # so its element type is what the components belong to.
        from src.hir.owning import descriptor_element_type as _elem_of
        from src.cpp_ir.cpp_types import is_scalar_descriptor_type as _is_desc
        val_type = _elem_of(val_cpp) if _is_desc(val_cpp) else val_cpp
        # An ARRAY operand of a NON-elemental RHS is the same statement
        # applied element by element (F2018 10.2.1.3 makes an intrinsic
        # array assignment element-wise), so the TYPE the component rules are
        # about is the ELEMENT's — and each plan statement below is spoken
        # over the whole designator, which is what makes the call elemental.
        #
        # The element types are read for EVERY right-hand side, variable or
        # expression alike.  This fold used to do so only for a VARIABLE,
        # because the temporary it mints for an expression was declared from
        # the RHS's own type and an array constructor's braced initializer
        # did not construct that type ("cannot convert 'lc' to 'void*'").
        # ``_resolve_associate_temp`` now types an array SELECTOR as the
        # owning container its rank calls for, so the array-constructor form
        # is expressible, and refusing it left the statement as a whole-object
        # C++ struct copy — which copies a POINTER component's pointee where
        # the component's defined assignment inverts it (measured:
        # gap_dg_defined_assignment_12's ``j = [lc(rm(2)), lc(rm(3))]`` then
        # ``if (any (j%lm%c .ne. [-2,-3])) stop 3``).
        value = stmt.value
        _t_el = _operand_element_type(tgt_cpp)
        _v_el = _operand_element_type(val_type)
        if isinstance(_t_el, CppNamedType) or isinstance(_v_el, CppNamedType):
            tgt_cpp, val_type = (_t_el if isinstance(_t_el, CppNamedType)
                                 else tgt_cpp,
                                 _v_el if isinstance(_v_el, CppNamedType)
                                 else val_type)
        if not (isinstance(tgt_cpp, CppNamedType)
                and isinstance(val_type, CppNamedType)
                and tgt_cpp.name == val_type.name):
            return None
        val_name = value.name if isinstance(value, HirVariable) else '_f2c_da_'
        is_expr = not isinstance(value, HirVariable)
        # The plan is built (and may refuse — see the array-component rule
        # below) BEFORE anything is committed, so a refused expansion leaves
        # the statement exactly as it was.
        plan = self._defined_component_calls(
            HirVariable(name=stmt.target.name),
            HirVariable(name=val_name),
            tgt_cpp.name)
        if plan is None or not any(isinstance(n, HirCall) for n in plan):
            # No component declares a binding: the statement IS the intrinsic
            # assignment and is left exactly as written.
            return None
        temp_decl = None
        if is_expr:
            decl, temp = self._mint_value_temp(value)
            prelude.append(decl)
            temp_decl = (temp, tgt_cpp)
            replan = self._defined_component_calls(
                HirVariable(name=stmt.target.name),
                HirVariable(name=temp), tgt_cpp.name)
            if replan is None:
                return None
            plan = replan
        # An UNALLOCATED allocatable target is allocated first (F2018
        # 10.2.1.3 p1: the variable is allocated by the intrinsic assignment)
        # — and ONLY then, so an already-allocated one keeps its storage: a
        # state-dependent defined assignment reads the components' values
        # before assigning them (gap_dg_defined_assignment_2's second call).
        alloc = self._target_allocation(stmt.target.name, shape_from=val_name)
        if alloc is not None:
            plan.insert(0, alloc)
        for node in plan:
            node.source_loc = stmt.source_loc
            node.compiled = stmt.compiled
        # The expansion REPLACES the intrinsic assignment, so the rules the
        # standard states about that assignment must travel with it: the
        # first statement of the EXPANSION proper carries the whole-object
        # designator and the RHS temporary, and the lowering finalizes the
        # variable before anything is defined (F2018 7.5.6.3(1)) and the
        # temporary after the statement completes (7.5.6.3(3)/(5)).  Attached
        # to the plan's first statement and not to the temporary's own
        # declaration, which must be evaluated BEFORE the variable is
        # finalized (7.5.6.3: expr's value is computed first).  Without it
        # the whole-object finalization was simply lost — only the
        # component's own INTENT(OUT) call remained (measured:
        # gap_dg_finalize_46's ``b = a``, whose gfortran run finalizes
        # ``b%x`` twice: once for the object, once for the defined
        # assignment's dummy).
        expansion = prelude + plan
        if expansion:
            first = plan[0] if plan else expansion[0]
            first.expansion_of = stmt.target
            first.expansion_temp = temp_decl
        return expansion

    def _target_allocation(self, name: str,
                           shape_from: Optional[str] = None) -> Optional[Any]:
        """``IF (.NOT. ALLOCATED(name)) ALLOCATE(name)``, or None.

        A non-allocatable target is storage the caller already owns, and a
        POINTER's intrinsic assignment is illegal without association, so
        neither is allocated here.  Emitted at the HIR level (``HirAllocate``)
        so the statement crosses exactly like a source ALLOCATE — the
        lowering owns how a descriptor is allocated.

        An ARRAY target is allocated to the EXPRESSION's shape (F2018 10.2.1.3
        p1), which is what ``MOLD=`` states (F2018 9.7.1.2: MOLD supplies the
        shape, never the values) — so *shape_from* names the RHS and becomes
        the mold.  Without it the array case declined, the statement lowered
        to an EMPTY block (``if (!allocated(left)) { }``), and the expansion's
        element loop was bounded by ``size(left)`` — ZERO — so nothing was
        assigned and the following test read freed storage (measured:
        gap_dg_defined_assignment_9's array block, SIGSEGV).
        """
        from src.hir.nodes import (HirAllocate, HirAllocation,
                                   HirFunctionCall, HirUnaryOp, HirVariable)
        gs = self._ctx.global_symbols
        sym = gs.lookup_current(name.lower()) if gs else None
        if sym is None or not getattr(sym, 'is_allocatable', False):
            return None
        alloc = HirAllocate(allocations=[HirAllocation(name=name.lower())])
        if getattr(sym, 'is_array', False):
            if not shape_from:
                return None
            alloc.mold = HirVariable(name=shape_from.lower())
        return HirIf(
            condition=HirUnaryOp(op=".NOT.", operand=HirFunctionCall(
                name='allocated',
                args=[HirCallArg(expr=HirVariable(name=name.lower()))],
                is_intrinsic=True)),
            then_body=[alloc])

    def _mint_value_temp(self, value: Any) -> Tuple[Any, str]:
        """Declare a synthetic local holding an assignment's evaluated RHS.

        The declaration is the shape the AST→HIR bridge mints for an
        ASSOCIATE expression selector (``ASSOCIATE_TEMP``): a meta
        declaration whose type ExprTypeResolutionPass takes from the
        initializer, so the lowering emits an ordinary typed local for it.
        Registered in the CURRENT unit's scope — this pass runs after the
        symbol collector, and a name no scope holds would not resolve.

        ``value_temp`` marks it as a VALUE, not an association: F2018
        10.2.1.3 states the statement over ``expr``'s value, so the temp must
        not alias the variable being defined.  A ``ptr_array`` temp assigned
        from a pointer-valued function aliased it, and the component-wise
        expansion then read back the element it had just overwritten
        (measured: gap_dg_defined_assignment_12's ``j = j_ptr()``).
        """
        from src.hir.nodes import HirDeclaration, HirSymbol
        self._comp_temp_counter += 1
        name = f"_f2c_da_{self._comp_temp_counter}"
        sym = HirSymbol(name=name, cpp_name=name, init_value=value)
        self._ctx.global_symbols.declare_current(name, sym)
        return HirDeclaration(var_type="ASSOCIATE_TEMP",
                              variables=[sym], is_meta=True,
                              value_temp=True), name

    def _defined_component_calls(self, tgt: Any, val: Any,
                                 type_name: str, depth: int = 0
                                 ) -> Optional[List[Any]]:
        """The defined-assignment calls an intrinsic assignment of *type_name*
        performs, recursively — or ``None`` when one cannot be planned.

        F2018 10.2.1.3 makes the expansion RECURSIVE: a component is assigned
        "using ... intrinsic assignment", which for a derived type is this
        same component-wise rule.  A nested type whose own component declares
        an ``assignment(=)`` binding therefore needs its call too, at any
        depth (measured: gap_dg_defined_assignment_11's ``type(p2)`` holds a
        ``type(parent)`` whose ``component`` component has the binding — a
        one-level fold saw no binding and copied the whole thing).

        An EXTENDS parent is walked as a component: the emitter spells it as
        a member named after the parent type (F2018 7.5.1 — a child object
        CONTAINS the parent component), so the parent's own components are
        reached through it by this same recursion.

        Intrinsic components produce NO statement: the whole-object intrinsic
        assignment the caller emits first already performs them, and the
        standard's component-by-component description is about the EFFECT,
        not about the statements a processor must emit.
        """
        members = self._struct_components().get(type_name)
        if not members or depth > 16:
            return None
        plan: List[Any] = []
        for mname, mtype, is_array, is_parent in members:
            ltgt = HirMemberAccess(target=tgt, member=mname)
            lval = HirMemberAccess(target=val, member=mname)
            nested_key = _member_type_key(mtype)
            own = {nested_key: self._struct_bindings[nested_key]} \
                if nested_key in self._struct_bindings else {}
            # The binding must be the COMPONENT'S OWN.  Inheritance needs no
            # help from here: F2018 7.5.7.2(2) makes an extended type hold a
            # parent COMPONENT of the parent type, and the recursion below
            # reaches it as a component in its own right — so a binding
            # declared by ``component`` applies to ``comp2``'s parent part by
            # the ordinary per-component rule, not by asking the child's
            # table (which holds nothing: measured, ``struct_bindings`` is
            # keyed 'component' only for gap_dg_defined_assignment_8).
            spec = (select_type_bound_generic(
                        ASSIGNMENT_GENERIC, [mtype, mtype],
                        own, self._ctx.callee_signatures)
                    if self._assignment_bound else None)
            if spec is not None:
                if is_array:
                    # F2018 10.2.1.3 assigns an ARRAY component element by
                    # element, and the binding takes a SCALAR element — so
                    # only an ELEMENTAL specific can be spoken that way: the
                    # elemental call lowering expands an array actual into
                    # the per-element loop (``f2c::ido``), which IS the
                    # standard's rule.  A non-elemental specific has no such
                    # expansion this fold can type, so the statement is left
                    # untouched rather than half-expanded (measured:
                    # gap_dg_defined_assignment_3's ``infant0 = child([...])``
                    # with ``impure elemental subroutine assign0`` bound to
                    # the array component ``foo(2)``).
                    _sig = (self._ctx.callee_signatures or {}).get(spec) or {}
                    if not _sig.get('is_elemental', False):
                        return None
                plan.append(HirCall(
                    name=spec,
                    args=[HirCallArg(expr=ltgt), HirCallArg(expr=lval)]))
                continue
            # A component that is an ARRAY and declares no binding of its own
            # is assigned by the ordinary intrinsic array assignment
            # (F2018 10.2.1.3) — ``l = rhs%l`` over the whole component IS
            # that statement, element by element — PROVIDED nothing below its
            # ELEMENT type declares a binding.  When one does, the assignment
            # becomes element-by-element with component calls this fold cannot
            # spell over the whole array, and leaving the statement untouched
            # is honest where a HALF expansion silently changes the program.
            #
            # Refusing EVERY unbound array component was the earlier rule, and
            # it dropped the whole expansion for a type that merely HAS one:
            # gap_dg_defined_assignment_2's ``child`` holds an unbound
            # ``integer, allocatable :: l(:)`` beside the bound ``component``
            # components, so the pair of defined assignments its second
            # ``infant0 = new_child()`` must perform was never planned and
            # the statement became a plain struct copy (STOP 7).
            if is_array:
                if nested_key and self._struct_components().get(nested_key):
                    inner = self._defined_component_calls(
                        ltgt, lval, nested_key, depth + 1)
                    if inner is None or any(
                            isinstance(n, HirCall) for n in inner):
                        return None
                plan.append(HirAssignment(target=ltgt, value=lval))
                continue
            if nested_key and self._struct_components().get(nested_key):
                inner = self._defined_component_calls(ltgt, lval, nested_key,
                                                      depth + 1)
                if inner is None:
                    return None
                if inner:
                    plan.extend(inner)
                    continue
            # No binding anywhere below this component: it takes the ordinary
            # intrinsic assignment every component of a derived type takes
            # (F2018 10.2.1.3).  It is emitted HERE rather than left to a
            # whole-object copy because the whole-object copy would also
            # assign the BOUND components intrinsically first, and a defined
            # assignment that reads its left-hand object's previous value
            # then sees the copied one instead of the object's own
            # (measured: gap_dg_defined_assignment_2's second assignment,
            # where ``lhs%i`` must still hold 20 for the doubling branch).
            plan.append(HirAssignment(target=ltgt, value=lval))
        return plan

    def _struct_components(self) -> Dict[str, List[Any]]:
        """``{struct: [(member, CppType, is_array), ...]}``, declaration order.

        Read from ``ctx.struct_defs`` / ``ctx.external_struct_defs`` — the
        same authority ``build_struct_bindings`` reads the bindings from, so a
        component and its binding can never come from different declarations.
        An EXTENDS parent (F2018 7.5.1) is listed FIRST, as the component it
        is: the emitter spells it as a member named after the parent type, so
        the parent's own components are reached through it by the same
        recursion that reaches any nested derived-type component.
        """
        cache = getattr(self, '_components_memo', None)
        if cache is not None:
            return cache
        result: Dict[str, List[Any]] = {}
        for source in (getattr(self._ctx, 'struct_defs', None) or {},
                       getattr(self._ctx, 'external_struct_defs', None) or {}):
            for file_defs in source.values():
                for sd in file_defs:
                    members: List[Any] = []
                    if getattr(sd, 'extends', ''):
                        members.append((sd.extends.lower(),
                                        CppNamedType(name=sd.extends.lower()),
                                        False, True))
                    members.extend(
                        (m.name, m.type, _is_array_member(m), False)
                        for m in sd.members)
                    result[sd.name] = members
        self._components_memo = result
        return result

    def _resolve_binary_op(self, expr: HirBinaryOp,
                           interface_map: Dict[str, List[str]],
                           contained_index: Dict[str, HirUnit],
                           typer: ExprTypeResolutionPass,
                           int_width: int, real_width: int
                           ) -> Optional[HirFunctionCall]:
        op_iface = operator_name(expr.op)
        if not op_iface:
            return None

        specific_procs = interface_map.get(op_iface)
        # A defined operator may also be a DERIVED TYPE's binding (R450),
        # which no module-level interface declares.  The binding table is
        # consulted for an INTRINSIC spelling too: Fortran lets a type bind
        # ``operator(+)`` (R450's generic-spec is any intrinsic-operator),
        # so the question is whether some type BINDS this spelling — read
        # once per run from the same table the lookup reads — not whether the
        # spelling is "defined".
        type_bound = (not specific_procs
                      and op_iface in self._bound_operator_names)
        if not specific_procs and not type_bound:
            return None

        left_type = self._get_expr_cpp_type(expr.left, typer,
                                            int_width, real_width)
        right_type = self._get_expr_cpp_type(expr.right, typer,
                                             int_width, real_width)
        if left_type is None or right_type is None:
            return None

        if specific_procs:
            # A module-level ``INTERFACE OPERATOR(.myop.)`` in scope.  Its
            # candidates are compared on type IDENTITY (``_match_procedure``
            # identifies the dummy itself).
            left_ident = association_identity(left_type)
            right_ident = association_identity(right_type)
            if left_ident is None or right_ident is None:
                # An operand whose identity is unknown cannot select a
                # specific — the same rule the type-bound path below
                # documents (find_type_bound_operator: "an operand of
                # unknown type proves nothing").
                return None
            matched = self._match_procedure(
                specific_procs, [left_ident, right_ident], contained_index)
        else:
            # The operator is a DERIVED TYPE's binding (R450).  ``a .in. b``
            # and ``a%in(b)`` are the same reference to the same binding, so
            # the operands are the actuals and their TYPES pick the specific
            # — by the rule for a reference that writes its object as an
            # operand, which is the one ``select_type_bound_operator``
            # documents (Fortran places such an object positionally, and
            # rejects the spellings where it would not).
            matched = select_type_bound_operator(
                expr.op, [left_type, right_type],
                self._struct_bindings,
                self._ctx.callee_signatures, extends=self._struct_extends)
        if matched is None:
            return None

        return HirFunctionCall(
            name=matched,
            args=[
                HirCallArg(expr=expr.left),
                HirCallArg(expr=expr.right),
            ],
            is_intrinsic=False,
            module_owner=((self._iface_owners or {}).get(op_iface)
                          or {}).get(matched, ""),
        )

    def _resolve_unary_op(self, expr: HirUnaryOp,
                          interface_map: Dict[str, List[str]],
                          contained_index: Dict[str, HirUnit],
                          typer: ExprTypeResolutionPass,
                          int_width: int, real_width: int
                          ) -> Optional[HirFunctionCall]:
        """Rewrite a DEFINED UNARY operator (F2018 R1002) to its specific.

        ``.twice. a`` designates a one-argument procedure, declared
        ``INTERFACE OPERATOR(.twice.)`` — the same generic mechanism the infix
        form uses, distinguished by the arity of the specific.  The intrinsic
        unary operators (``-``, ``+``, ``.NOT.``) are not overloadable this
        way and their names are not defined-operator spellings, so
        ``operator_name`` answers empty for them and the node is left alone.

        A type may bind the spelling instead of a module-level interface
        (``generic :: operator(.tr.) => trace``, R450) — the same two
        producers the infix form has, and the operand is the single actual
        (gap_dg_typebound_operator_15's ``.tr. this%base``).
        """
        op_iface = operator_name(expr.op)
        if not op_iface:
            return None

        specific_procs = interface_map.get(op_iface)
        if not specific_procs:
            if op_iface not in self._bound_operator_names:
                return None
            operand_cpp = self._get_expr_cpp_type(expr.operand, typer,
                                                  int_width, real_width)
            if operand_cpp is None:
                return None
            matched = select_type_bound_operator(
                expr.op, [operand_cpp], self._struct_bindings,
                self._ctx.callee_signatures, extends=self._struct_extends)
            if matched is None:
                return None
            return HirFunctionCall(
                name=matched,
                args=[HirCallArg(expr=expr.operand)],
                is_intrinsic=False,
            )

        operand_type = self._get_expr_type(expr.operand, typer,
                                           int_width, real_width)
        if not operand_type:
            return None

        matched = self._match_procedure(specific_procs, [operand_type],
                                        contained_index)
        if matched is None:
            return None

        return HirFunctionCall(
            name=matched,
            args=[HirCallArg(expr=expr.operand)],
            is_intrinsic=False,
            module_owner=((self._iface_owners or {}).get(op_iface)
                          or {}).get(matched, ""),
        )

    def _resolve_func_call(self, call: HirFunctionCall,
                           interface_map: Dict[str, List[str]],
                           contained_index: Dict[str, HirUnit],
                           typer: ExprTypeResolutionPass,
                           int_width: int, real_width: int) -> None:
        cname = call.name.lower()
        specific_procs = interface_map.get(cname)
        if not specific_procs:
            return
        arg_types = self._get_arg_types(call, typer, int_width, real_width)
        if not arg_types:
            return
        matched = self._match_procedure(specific_procs, arg_types, contained_index)
        if matched:
            call.name = matched

    @staticmethod
    def _get_expr_cpp_type(expr: Optional[HirExpr],
                           typer: ExprTypeResolutionPass,
                           int_width: int,
                           real_width: int) -> Optional[Any]:
        """The CppType of an actual argument — asked of the authority.

        ``ExprTypeResolutionPass.resolve`` is that authority's own rule, so
        this answer cannot disagree with the type the expression is
        eventually emitted with: it covers a bare name, an ARITHMETIC
        expression (``b + c``) and a resolved call alike.  ``None`` — never a
        guess — for anything it cannot place; that leaves the operator
        unresolved, which the H008 gate rejects LOUDLY, whereas picking a
        specific on a guessed type would be worse than refusing.

        A LITERAL is answered here, from the shared literal authority
        (``hir.type_identity.literal_cpp_type`` — the very rule
        ``ExprTypeResolutionPass`` delegates to), because its C++ type is a
        function of the KIND WIDTHS and those are the caller's inputs: the
        widths are threaded rather than read off the bound typer, so a call
        site that drops them is a signature error instead of a silent default
        (the defect ``tests/unit/test_no_unbound_width_names.py`` guards).

        This is the RAW type, which is what a matcher comparing dummy types
        wants (``select_generic_target`` / ``select_type_bound_operator``
        identify each side themselves).  ``_get_expr_type`` is the identified
        view for ``_match_procedure``, which compares against an identity it
        computes from the dummy.
        """
        if expr is None:
            return None
        if isinstance(expr, HirLiteral):
            return literal_cpp_type(expr, int_width, real_width)
        # A SECTION denotes an ARRAY (F2018 9.5.3.2), while ``resolve``
        # answers a reference's element type — the right answer for ``a(i)``
        # and the wrong one for ``a(lo:hi)``, whose RANK is part of the type a
        # specific is matched on.  An operand that is a section therefore
        # matched no array dummy and the defined operator stayed unresolved
        # (gap_dg_userdef_operator_1: ``t(:,2) .cross. t(:,3)``).
        _arr = typer.array_expr_type(expr)
        if _arr is not None:
            return _arr
        return typer.resolve(expr)

    @staticmethod
    def _get_expr_type(expr: Optional[HirExpr],
                       typer: ExprTypeResolutionPass,
                       int_width: int, real_width: int) -> Optional[str]:
        """Comparable TYPE IDENTITY of an actual argument."""
        # ``association_identity``, not ``cpp_type_identity``: a scalar
        # ALLOCATABLE/POINTER operand is REPRESENTED by a descriptor while
        # its declared type is the pointee's, and the attributes are not part
        # of the type a specific is selected by (F2018 15.5.2.4 p2).  Reading
        # the descriptor's own template name compared it against the dummy's
        # plain type, so a defined operator applied to such an actual stayed
        # unresolved and the intrinsic one was emitted on it (measured:
        # gap_dg_pr114012's ``i = -(neg(i))``, ``neg`` returning
        # ``class(custom_int), allocatable``).
        return association_identity(
            OperatorOverloadResolvePass._get_expr_cpp_type(
                expr, typer, int_width, real_width))

    @staticmethod
    def _get_arg_types(call: HirFunctionCall,
                       typer: ExprTypeResolutionPass,
                       int_width: int, real_width: int) -> Optional[List[str]]:
        arg_types: List[str] = []
        for a in call.args:
            expr = a.expr if isinstance(a, HirCallArg) else a
            if expr is None:
                arg_types.append("void")
                continue
            ident = OperatorOverloadResolvePass._get_expr_type(
                expr, typer, int_width, real_width)
            if ident is None:
                # An actual whose type cannot be named makes the argument
                # list unresolvable, exactly like an untypable expression;
                # dropping the actual instead would shift every later
                # argument's position.
                return None
            arg_types.append(ident)
        return arg_types

    @staticmethod
    def _match_procedure(specific_procs: List[str], arg_types: List[str],
                         contained_index: Dict[str, HirUnit],
                         extends: Optional[Dict[str, str]] = None
                         ) -> Optional[str]:
        for sp in specific_procs:
            child = contained_index.get(sp)
            if not child:
                continue
            params = child.params
            if len(params) != len(arg_types):
                continue
            # An ELEMENTAL specific's scalar dummies accept an actual of any
            # rank (F2018 12.5.2.2), so the comparison is made on the actual's
            # ELEMENT identity — see ``elemental_actual_identity``.
            elemental = bool(getattr(child, 'is_elemental', False))
            match = True
            for hp, atype in zip(params, arg_types):
                # A POLYMORPHIC dummy admits an actual of its declared type
                # OR of any EXTENSION of it (F2018 15.5.2.4: the declared
                # types must be type compatible, and CLASS(t) is compatible
                # with type(t) and with every type extending it).  Identity
                # equality is the NONPOLYMORPHIC rule and rejects exactly the
                # case a defined assignment exists for: ``i = 1`` against
                # ``class(*), intent(in) :: val`` matched nothing, so the
                # statement stayed an intrinsic assignment of an INTEGER to a
                # derived type and did not compile (gap_dg_pr114012).
                if elemental:
                    atype = elemental_actual_identity(atype) or atype
                if dummy_is_unlimited_polymorphic(hp):
                    # ``CLASS(*)`` declares NO type, so it is compatible with
                    # an actual of any type (F2018 15.5.2.4 p1) — asking it
                    # for an identity compares the descriptor's own name
                    # against the actual's and can only ever answer "no".  A
                    # defined assignment whose second dummy is ``class(*)``
                    # (the shape an assignment that dispatches on its source's
                    # dynamic type has) therefore selected no specific at all
                    # and the statement stayed an intrinsic one
                    # (gap_dg_pr114012's ``i = 1`` on ``type(custom_int)``).
                    continue
                dummy_ident = association_identity(hp.cpp_type)
                if atype is None or dummy_ident is None:
                    match = False
                    break
                if dummy_ident == atype:
                    continue
                # The EXTENSION half of the same rule, read from the type
                # definitions' own chain: ``class(shape_type)`` bound to a
                # ``type(circle_type)`` actual is a legal association, so a
                # module-level defined ASSIGNMENT declared on the parent
                # applies to every extension of it.  Without this the
                # extension actual selected no specific and the statement
                # stayed an intrinsic assignment — which for a ``class(t),
                # allocatable`` target then stored a base copy and lost the
                # extension's parts (measured: gap_dg_finalize_14's
                # ``p(2)%shape_v = circle_type(...)``).
                if is_polymorphic_descriptor(hp.cpp_type) \
                        and _extends_ancestor(atype, dummy_ident, extends):
                    continue
                match = False
                break
            if match:
                return sp
        return None
