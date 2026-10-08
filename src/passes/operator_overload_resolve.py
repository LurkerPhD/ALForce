"""Resolve Fortran operator/assignment overloading (``INTERFACE OPERATOR``).

Scans HIR units for binary operations, assignments, and calls whose
operator/call name is overloaded via a generic interface, and rewrites
them to the specific matched procedure based on argument types.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.implicit import default_implicit_type_name
from src.hir.type_identity import cpp_type_identity, literal_cpp_type
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS
from src.abi.names import (F2C_INTEGER_CTOR, F2C_REAL_CTOR, F2C_LOGICAL_CTOR)
from src.hir.nodes import (
    HirUnit, HirCall, HirCallArg,
    HirFunctionCall, HirVariable, HirLiteral,
    HirBinaryOp, HirAssignment, HirExpr, HirStmt,
)

_OP_TO_INTERFACE = {
    "+": "operator(+)",
    "-": "operator(-)",
    "*": "operator(*)",
    "/": "operator(/)",
    ".EQ.": "operator(.EQ.)",
    ".NE.": "operator(.NE.)",
    ".LT.": "operator(.LT.)",
    ".LE.": "operator(.LE.)",
    ".GT.": "operator(.GT.)",
    ".GE.": "operator(.GE.)",
    "//": "operator(//)",
}


class OperatorOverloadResolvePass(Pass):
    """Resolve overloaded Fortran operators/assignment to concrete procedures.

    Reads ``ctx.interface_map`` (generic interface → specific procedures) and
    ``ctx.hir_units``.  For every binary operation, assignment, and function
    call whose operator/name is overloaded, rewrites the HIR node in place to a
    call of the specific procedure whose parameter types match the argument
    types.  Writes ``ctx.hir_units`` in place; no new ctx fields produced.
    """

    name = "operator-overload-resolve"
    description = "Resolve operator/assignment overloading to specific procedures"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"interface_map", "hir_units", "global_symbols"}
    produces: Set[str] = {"hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        interface_map: Dict[str, List[str]] = ctx.interface_map or {}
        if not interface_map:
            return PassResult.success(input_data)

        h_units = ctx.hir_units or []
        gs = ctx.global_symbols

        contained_index: Dict[str, HirUnit] = {}
        for hu in h_units:
            for child in getattr(hu, 'contains', []):
                cname = child.name.lower()
                if cname:
                    contained_index[cname] = child

        # Variable → comparable type identity.  The SAME view the dummy side
        # is matched through (``cpp_type_identity``): a flat ``.name`` view
        # dropped every type whose class carries no name, so a CHARACTER
        # actual was absent here and fell through to the implicit-typing
        # fallback — which cannot match a ``CHARACTER(LEN=*)`` dummy.
        type_cache: Dict[str, str] = {}
        for name, sym in gs.items():
            ident = cpp_type_identity(sym.cpp_type)
            if ident:
                type_cache[name] = ident

        for hu in h_units:
            self._walk_body(hu.body, interface_map, contained_index, type_cache,
                        ctx.int_width, ctx.real_width)
            for child in getattr(hu, 'contains', []):
                self._walk_body(child.body, interface_map, contained_index, type_cache,
                        ctx.int_width, ctx.real_width)

        return PassResult.success(input_data)

    def _walk_body(self, body: list, interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit],
                   type_cache: Dict[str, str], int_width: int,
                   real_width: int) -> None:
        i = 0
        while i < len(body):
            stmt = body[i]
            replaced = self._walk_stmt(stmt, interface_map, contained_index, type_cache, int_width, real_width)
            if replaced is not None:
                body[i] = replaced
            i += 1

    def _walk_stmt(self, stmt: HirStmt, interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit],
                   type_cache: Dict[str, str], int_width: int,
                   real_width: int) -> Optional[HirCall]:
        if isinstance(stmt, HirAssignment):
            result = self._resolve_assignment(stmt, interface_map, contained_index,
                                              type_cache, int_width, real_width)
            if result is not None:
                return result

        # Through the shared authority: a private list left SELECT CASE
        # branches and ELSEWHERE unresolvable (round-21 audit, H-3).
        for attr in CONSTRUCT_BODY_ATTRS:
            children = getattr(stmt, attr, None) or []
            if isinstance(children, list):
                self._walk_body(children, interface_map, contained_index,
                                type_cache, int_width, real_width)

        if isinstance(stmt, HirAssignment):
            if isinstance(stmt.value, HirBinaryOp):
                resolved = self._resolve_binary_op(stmt.value, interface_map, contained_index, type_cache, int_width, real_width)
                if resolved is not None:
                    stmt.value = resolved

        if hasattr(stmt, 'io_list'):
            for i, item in enumerate(stmt.io_list or []):
                if isinstance(item, HirBinaryOp):
                    resolved = self._resolve_binary_op(item, interface_map, contained_index, type_cache, int_width, real_width)
                    if resolved is not None:
                        stmt.io_list[i] = resolved
                elif isinstance(item, HirFunctionCall):
                    self._resolve_func_call(item, interface_map, contained_index, type_cache, int_width, real_width)

        return None

    def _resolve_assignment(self, stmt: HirAssignment,
                            interface_map: Dict[str, List[str]],
                            contained_index: Dict[str, HirUnit],
                            type_cache: Dict[str, str], int_width: int,
                            real_width: int) -> Optional[HirCall]:
        key = "assignment(=)"
        specific_procs = interface_map.get(key)
        if not specific_procs:
            return None

        tgt_type = self._get_expr_type(stmt.target, type_cache, int_width, real_width)
        val_type = self._get_expr_type(stmt.value, type_cache, int_width, real_width)
        if not tgt_type or not val_type:
            return None

        arg_types = [tgt_type, val_type]
        matched = self._match_procedure(specific_procs, arg_types, contained_index)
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
                           type_cache: Dict[str, str], int_width: int,
                           real_width: int) -> Optional[HirFunctionCall]:
        op_iface = _OP_TO_INTERFACE.get(expr.op)
        if not op_iface:
            return None

        specific_procs = interface_map.get(op_iface)
        if not specific_procs:
            return None

        left_type = self._get_expr_type(expr.left, type_cache, int_width, real_width)
        right_type = self._get_expr_type(expr.right, type_cache, int_width, real_width)
        if not left_type or not right_type:
            return None

        arg_types = [left_type, right_type]
        matched = self._match_procedure(specific_procs, arg_types, contained_index)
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

    def _resolve_func_call(self, call: HirFunctionCall,
                           interface_map: Dict[str, List[str]],
                           contained_index: Dict[str, HirUnit],
                           type_cache: Dict[str, str], int_width: int,
                           real_width: int) -> None:
        cname = call.name.lower()
        specific_procs = interface_map.get(cname)
        if not specific_procs:
            return
        arg_types = self._get_arg_types(call, type_cache, int_width, real_width)
        if not arg_types:
            return
        matched = self._match_procedure(specific_procs, arg_types, contained_index)
        if matched:
            call.name = matched

    @staticmethod
    def _get_expr_type(expr: Optional[HirExpr], type_cache: Dict[str, str],
                       int_width: int = 4, real_width: int = 4) -> Optional[str]:
        if expr is None:
            return None
        if isinstance(expr, HirVariable):
            vname = expr.name.lower()
            atype = type_cache.get(vname)
            if atype:
                return atype
            return default_implicit_type_name(vname)
        if isinstance(expr, HirLiteral):
            # The literal's emitted type — ``hir.type_identity`` is the ONE
            # definition of that rule, shared with ``GenericInterfaceResolve``
            # and with ``ExprTypeResolutionPass``.
            ct = literal_cpp_type(expr, int_width, real_width)
            return cpp_type_identity(ct)
        if isinstance(expr, HirFunctionCall):
            return None
        return None

    @staticmethod
    def _get_arg_types(call: HirFunctionCall,
                       type_cache: Dict[str, str],
                       int_width: int = 4, real_width: int = 4) -> Optional[List[str]]:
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
                    arg_types.append(default_implicit_type_name(vname))
            elif isinstance(expr, HirLiteral):
                # Same authority as the expression path above: one rule for
                # what type a literal is emitted as, so a kind-suffixed actual
                # cannot bind a different specific here than it is emitted as.
                ident = cpp_type_identity(
                    literal_cpp_type(expr, int_width, real_width))
                if ident is None:
                    # The literal's type is not modelled — ``literal_cpp_type``
                    # never guesses — so no specific can be PROVEN to match.
                    # An actual whose type cannot be named makes the argument
                    # list unresolvable, exactly as the untypable complex
                    # expression below does; dropping the actual instead would
                    # shift every later argument's position.
                    return None
                arg_types.append(ident)
            else:
                return None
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
