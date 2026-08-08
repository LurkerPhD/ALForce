"""
HIR utility functions shared across passes.

Pure functions for traversing and collecting information
from HIR trees.  No Pass state dependencies.
"""

from typing import Set, List


def collect_hir_var_names(body: list, include_call_args: bool = True) -> Set[str]:
    """Collect all variable names referenced in an HIR statement body.

    Returns names of variables used as DATA targets, HirVariable refs,
    HirArrayRef names, assignment targets, and call argument names —
    i.e. any name that is referenced as a *variable* (not as a function).
    This is used to detect variable names that shadow function/subroutine
    names in the same file.

    When ``include_call_args`` is False, names appearing only as call
    arguments are excluded — those are ambiguous (they may be procedure
    names passed as dummy arguments).  The remaining set is the names
    used as variables in a definitive variable context.
    """
    from src.hir.nodes import (HirDataStmt, HirVariable, HirArrayRef,
                                HirSubstringRef, HirAssignment, HirCall,
                                HirCallArg, HirFunctionCall, HirIoStmt,
                                HirDoLoop, HirIf, HirElseIf, HirArithmeticIf,
                                HirGoto, HirSelectCase, HirWhere, HirElsewhere,
                                HirForall, HirPointerAssignment, HirAllocate)

    names: Set[str] = set()

    def _visit_stmt(stmt):
        # DATA statement target names
        if isinstance(stmt, HirDataStmt):
            for pair in getattr(stmt, 'pairs', []):
                tgt = getattr(pair, 'target', None)
                if isinstance(tgt, str) and tgt:
                    names.add(tgt.lower())

        # HirCall argument names (variable references passed as args)
        if isinstance(stmt, HirCall) and include_call_args:
            for arg in getattr(stmt, 'args', []):
                if isinstance(arg, HirCallArg):
                    _visit_expr(arg.expr)

        # HirFunctionCall — these are function calls, not variable refs
        # (skip — they go in call_targets, not variable names)

        # HirAssignment — the target may be a variable name
        if isinstance(stmt, HirAssignment):
            _visit_expr(stmt.target)
            _visit_expr(stmt.value)

        # HirIoStmt — io_list contains variable names; fmt/rec/file
        # specifier expressions are variable uses too
        if isinstance(stmt, HirIoStmt):
            for item in getattr(stmt, 'io_list', []):
                if isinstance(item, str):
                    names.add(item.lower())
                elif hasattr(item, 'name') and item.name:
                    names.add(item.name.lower())
            _visit_expr(stmt.fmt_expr)
            _visit_expr(stmt.rec)
            _visit_expr(stmt.file_expr)

        # HirDoLoop — the loop variable is a variable reference (e.g.
        # DO 100 IF = 1, N → 'if' must be collected so it gets the same
        # cpp_name (safe_ident) as the references inside the body); the
        # start/end/step expressions may reference PARAMETERs (e.g.
        # DO 100 I = 1, MAXFCB → 'maxfcb' must be collected so a consumer
        # unit emits its extern declaration).  A DO WHILE condition is a
        # variable use just like any other expression.
        if isinstance(stmt, HirDoLoop):
            if stmt.var_name:
                names.add(stmt.var_name.lower())
            for _e in (stmt.start, stmt.end, stmt.step):
                _visit_expr(_e)
            _visit_expr(stmt.while_condition)

        # Condition / selector expressions — a variable referenced ONLY in a
        # condition (IF / ELSE IF / arithmetic IF / DO WHILE / SELECT CASE /
        # WHERE mask / computed GOTO / FORALL mask / pointer target) is still
        # a variable use: its declaration must survive even when the name
        # collides with a project-wide procedure name (used_as_variable
        # annotation drives the lowering declaration guard).
        if isinstance(stmt, HirIf):
            _visit_expr(stmt.condition)
        elif isinstance(stmt, HirElseIf):
            _visit_expr(stmt.condition)
        elif isinstance(stmt, HirArithmeticIf):
            _visit_expr(stmt.condition)
        elif isinstance(stmt, HirGoto):
            _visit_expr(stmt.computed_expr)
        elif isinstance(stmt, HirSelectCase):
            _visit_expr(stmt.expression)
            for _c in getattr(stmt, 'cases', []) or []:
                for _sel in getattr(_c, 'selectors', []) or []:
                    _visit_expr(_sel.low)
                    _visit_expr(_sel.high)
        elif isinstance(stmt, HirWhere):
            _visit_expr(stmt.mask)
        elif isinstance(stmt, HirElsewhere):
            _visit_expr(stmt.mask)
        elif isinstance(stmt, HirForall):
            for _idx in getattr(stmt, 'indices', []) or []:
                _visit_expr(_idx.start)
                _visit_expr(_idx.end)
                _visit_expr(_idx.step)
            _visit_expr(stmt.mask)
        elif isinstance(stmt, HirPointerAssignment):
            _visit_expr(stmt.target)
            for _b in getattr(stmt, 'array_bounds', []) or []:
                _visit_expr(_b)
        elif isinstance(stmt, HirAllocate):
            for _al in getattr(stmt, 'allocations', []) or []:
                for _sh in getattr(_al, 'shape', []) or []:
                    _visit_expr(_sh)

        # Recursion into sub-blocks (including ELSE IF chains, CASE bodies,
        # WHERE/ELSEWHERE bodies and SELECT CASE default blocks)
        for attr in ('body', 'then_body', 'else_body', 'else_if_blocks',
                     'cases', 'default_body', 'elsewhere',
                     'elseif_bodies', 'elsewhere_body', 'where_body'):
            block = getattr(stmt, attr, None)
            if isinstance(block, list):
                for s in block:
                    _visit_stmt(s)

    def _visit_expr(expr):
        if expr is None:
            return
        if isinstance(expr, HirVariable):
            name = expr.name.lower()
            if name:
                names.add(name)
        elif isinstance(expr, HirArrayRef):
            name = expr.name.lower()
            if name:
                names.add(name)
            for idx in getattr(expr, 'indices', []):
                _visit_expr(idx)
        elif isinstance(expr, HirSubstringRef):
            name = expr.name.lower()
            if name:
                names.add(name)
            _visit_expr(expr.start)
            _visit_expr(expr.end)
        # Skip HirFunctionCall — those are function calls, not variable refs
        elif hasattr(expr, 'left') and hasattr(expr, 'right'):
            _visit_expr(expr.left)
            _visit_expr(expr.right)
        elif hasattr(expr, 'operand'):
            _visit_expr(expr.operand)
        elif hasattr(expr, 'target'):
            _visit_expr(expr.target)
        elif hasattr(expr, 'base'):
            _visit_expr(expr.base)
            for idx in getattr(expr, 'indices', []):
                _visit_expr(idx)
        # MemberAccess — target object
        if hasattr(expr, 'member') and hasattr(expr, 'target'):
            _visit_expr(expr.target)
        # ImpliedDo
        if hasattr(expr, 'var') and isinstance(getattr(expr, 'var'), str):
            names.add(expr.var.lower())
        if hasattr(expr, 'body') and isinstance(expr.body, list):
            for e in expr.body:
                _visit_expr(e)

    for stmt in body:
        _visit_stmt(stmt)

    return names


def collect_func_calls(node, result: Set[str],
                       include_names: Set[str] = None,
                       call_stmt_result: Set[str] = None):
    """Recursively collect HirFunctionCall and HirCall names from HIR nodes.

    Traverses HirAssignment, HirIf, HirDoLoop, and generic
    body/target/value/args attributes to find all function/subroutine
    calls in an expression tree.

    Args:
        node: A HIR statement or expression node.
        result: Mutable set to accumulate function/subroutine names (lowercased).
        include_names: Names that must NOT be filtered out by the intrinsic
            check.  An ``EXTERNAL`` declaration shadows the intrinsic of the
            same name, so a call to it is a user procedure call that still
            needs a forward declaration.
        call_stmt_result: Optional set to accumulate CALL-statement targets
            only (subroutine calls).  Unlike ``result``, it is NOT filtered
            by INTRINSIC_NAMES — a CALL target is always a subroutine, never
            an intrinsic I/O statement.
    """
    from src.hir.nodes import HirFunctionCall, HirCall, HirAssignment, HirIf, HirDoLoop, HirIoStmt
    from src.ast_nodes import INTRINSIC_NAMES

    if isinstance(node, HirCall):
        if node.name.upper() not in INTRINSIC_NAMES or (include_names and node.name.lower() in include_names):
            result.add(node.name.lower())
        if call_stmt_result is not None:
            call_stmt_result.add(node.name.lower())
    if isinstance(node, HirFunctionCall):
        if (not node.is_intrinsic and node.name.upper() not in INTRINSIC_NAMES) or (include_names and node.name.lower() in include_names):
            result.add(node.name.lower())
    if isinstance(node, HirAssignment):
        collect_func_calls(node.target, result, include_names, call_stmt_result)
        collect_func_calls(node.value, result, include_names, call_stmt_result)
    if isinstance(node, HirIf):
        collect_func_calls(node.condition, result, include_names, call_stmt_result)
        for s in node.then_body:
            collect_func_calls(s, result, include_names, call_stmt_result)
        for s in node.else_body:
            collect_func_calls(s, result, include_names, call_stmt_result)
    if isinstance(node, HirDoLoop):
        collect_func_calls(node.start, result, include_names, call_stmt_result)
        collect_func_calls(node.end, result, include_names, call_stmt_result)
        for s in node.body:
            collect_func_calls(s, result, include_names, call_stmt_result)
    if isinstance(node, HirIoStmt):
        for item in getattr(node, 'io_list', []):
            collect_func_calls(item, result, include_names, call_stmt_result)
    if hasattr(node, 'body') and isinstance(node.body, list):
        for s in node.body:
            collect_func_calls(s, result, include_names, call_stmt_result)
    if hasattr(node, 'target'):
        collect_func_calls(node.target, result, include_names, call_stmt_result)
    if hasattr(node, 'value'):
        collect_func_calls(node.value, result, include_names, call_stmt_result)
    if hasattr(node, 'args'):
        for a in node.args:
            collect_func_calls(a.expr if hasattr(a, 'expr') else a,
                               result, include_names, call_stmt_result)
