"""Resolve Fortran operator/assignment overloading (``INTERFACE OPERATOR``).

Scans HIR units for binary operations, assignments, and calls whose
operator/call name is overloaded via a generic interface, and rewrites
them to the specific matched procedure based on argument types.
"""

from __future__ import annotations
import dataclasses
from typing import Any, Dict, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.lexer.lexer import is_defined_operator, operator_name as operator_interface_name
from src.hir.bindings import (build_struct_bindings, select_type_bound_generic,
                              select_type_bound_operator)
from src.hir.type_identity import cpp_type_identity, literal_cpp_type
from src.passes.expr_type_resolution import ExprTypeResolutionPass
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS
from src.symbol_table import unit_scope_key
from src.hir.nodes import (
    HirUnit, HirCall, HirCallArg,
    HirFunctionCall, HirLiteral, HirBinaryOp, HirUnaryOp, HirAssignment,
    HirExpr, HirStmt,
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
ASSIGNMENT_GENERIC = "assignment(=)"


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
        if not interface_map and not struct_bindings:
            return PassResult.success(input_data)

        h_units = ctx.hir_units or []

        contained_index: Dict[str, HirUnit] = {}
        for hu in h_units:
            for child in getattr(hu, 'contains', []):
                cname = child.name.lower()
                if cname:
                    contained_index[cname] = child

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
        typer = ExprTypeResolutionPass()
        typer.prepare(ctx)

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
            if replaced is not None:
                body[i] = replaced
            i += 1

    def _walk_stmt(self, stmt: HirStmt, interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit],
                   typer: ExprTypeResolutionPass,
                   int_width: int, real_width: int) -> Optional[HirCall]:
        if isinstance(stmt, HirAssignment):
            result = self._resolve_assignment(stmt, interface_map,
                                              contained_index, typer,
                                              int_width, real_width)
            if result is not None:
                return result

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
                            ) -> Optional[HirCall]:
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
        if specific_procs:
            # A module-level ``INTERFACE ASSIGNMENT(=)`` in scope.  Its
            # candidates are compared on type IDENTITY (``_match_procedure``
            # identifies the dummy itself).
            tgt_type = cpp_type_identity(tgt_cpp)
            val_type = cpp_type_identity(val_cpp)
            if tgt_type and val_type:
                # An operand whose identity is unknown cannot select a
                # specific — the same rule the type-bound path below
                # documents — but it does not stop the OTHER producer from
                # naming one.
                matched = self._match_procedure(specific_procs,
                                                [tgt_type, val_type],
                                                contained_index)
        if matched is None and self._assignment_bound:
            # The assignment is a DERIVED TYPE's binding (R450).  ``str = f3``
            # writes both objects the specific's dummies receive, so the
            # operands are the actuals and their TYPES pick the specific —
            # by the rule for a reference that writes its object as an
            # operand, which is ``select_type_bound_generic``'s.
            matched = select_type_bound_generic(
                key, [tgt_cpp, val_cpp],
                self._struct_bindings,
                self._ctx.callee_signatures)

        if matched is None:
            return None

        return HirCall(
            name=matched,
            args=[
                HirCallArg(expr=stmt.target),
                HirCallArg(expr=stmt.value),
            ],
        )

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
        # which no module-level interface declares.  An INTRINSIC operator
        # (``+``, ``//``, ``.EQ.``) is never one — its meaning is the
        # language's — so only a defined spelling consults the binding table.
        type_bound = not specific_procs and is_defined_operator(expr.op)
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
            left_ident = cpp_type_identity(left_type)
            right_ident = cpp_type_identity(right_type)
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
                self._ctx.callee_signatures)
        if matched is None:
            return None

        return HirFunctionCall(
            name=matched,
            args=[
                HirCallArg(expr=expr.left),
                HirCallArg(expr=expr.right),
            ],
            is_intrinsic=False,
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
        """
        op_iface = operator_name(expr.op)
        if not op_iface:
            return None

        specific_procs = interface_map.get(op_iface)
        if not specific_procs:
            return None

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
        return typer.resolve(expr)

    @staticmethod
    def _get_expr_type(expr: Optional[HirExpr],
                       typer: ExprTypeResolutionPass,
                       int_width: int, real_width: int) -> Optional[str]:
        """Comparable TYPE IDENTITY of an actual argument."""
        return cpp_type_identity(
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
                         contained_index: Dict[str, HirUnit]) -> Optional[str]:
        for sp in specific_procs:
            child = contained_index.get(sp)
            if not child:
                continue
            params = child.params
            if len(params) != len(arg_types):
                continue
            match = True
            for hp, atype in zip(params, arg_types):
                # ``cpp_type_identity`` answers "is this the same Fortran
                # type as that?" for a dummy as well as an actual.
                # ``cpp_type.name`` — the flat view this used to read —
                # answers None for every type whose class carries no name
                # (a CHARACTER dummy), so such a specific could never be
                # matched by anything.
                if atype is None or cpp_type_identity(hp.cpp_type) != atype:
                    match = False
                    break
            if match:
                return sp
        return None
