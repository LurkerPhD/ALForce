"""
HIR utility functions shared across passes.

Pure functions for traversing and collecting information
from HIR trees.  No Pass state dependencies.
"""

from typing import Any, List, Optional, Set

from src.symbol_table import ScopedSymbolTable

from src.hir.nodes import (HirDataStmt, HirVariable, HirArrayRef,
                            HirSubstringRef, HirAssignment, HirCall,
                            HirCallArg, HirIoStmt, HirStmt, HirExpr,
                            HirDoLoop, HirIf, HirElseIf, HirArithmeticIf,
                            HirGoto, HirSelectCase, HirWhere, HirElsewhere,
                            HirForall, HirPointerAssignment, HirAllocate,
                            HIR_IO_CHAR_EXPR_ATTRS, HIR_EXPR_CHILD_ATTRS,
                            HIR_EXPR_ITEM_ATTRS, CONSTRUCT_BODY_ATTRS)

# Statement attributes that hold nested construct bodies (IF/ELSEIF/ELSE
# chains, DO/WHERE/FORALL bodies, SELECT CASE cases + default block,
# ELSEWHERE branches).  DEFINED in src/hir/nodes.py beside the dataclasses it
# describes and re-exported here (imported above), exactly like
# HIR_EXPR_CHILD_ATTRS / HIR_EXPR_ITEM_ATTRS: the HIR layer owns the node
# shape, so a walker in src/passes must not be where "which fields are
# bodies" is decided.
#
# This used to be defined here with three names no node has
# ('elseif_bodies', 'elsewhere_body', 'where_body'), and only two passes
# read it while eight others hand-wrote their own four-name version.  See
# the note at the definition in src/hir/nodes.py for what that cost.

# HIR statement/expression attributes that hold a SUB-EXPRESSION (as opposed
# to a body), and their list-valued counterparts.  Both are DEFINED in
# src/hir/nodes.py, beside the dataclasses whose shape they describe, and
# re-exported here (imported above) because this module is where the HIR
# walkers that share them live: call scanning here, plus the rewriting
# walkers in generic_interface_resolve / operator_overload_resolve and the
# ABI classifier / call counter.
#
# The tuples used to be defined here, and each walker kept its own copy.
# Copies drifted: a fix completed the list here and left the siblings behind
# (round-20 audit, group C finding 6), and ``io_list``/``fmt_expr``/
# ``file_expr`` were missing from two of them outright (finding 2 — measured:
# ``PRINT *, FF(C)`` emitted one ABI slot where ``X = FF(C)`` emitted two,
# so the generated file did not compile against its own header).  Moving the
# definition into the layer that owns the node shape, plus the reflection
# test tests/unit/test_hir_child_attr_completeness.py, is what stops the next
# field from being added in one place only.
#
# Callers must guard on the value's type rather than assume an attribute name
# implies a node — an I/O list item may be a plain string and ``rec`` is
# normally an int — and must not assume the attribute is present on every
# node: a walker sees nodes of every class.

class _HirVarCollector:
    """Collect variable names referenced in HIR statement bodies.

    Walks statements and expressions recursively, recording every name that
    is referenced as a *variable* (DATA targets, HirVariable refs,
    HirArrayRef names, assignment targets, call-argument names) but not as
    a function call.
    """

    def __init__(self, include_call_args: bool = True) -> None:
        self.names: Set[str] = set()
        self.include_call_args = include_call_args

    def collect(self, body: List[HirStmt]) -> Set[str]:
        """Walk the statement body and return the collected variable names."""
        for stmt in body:
            self._visit_stmt(stmt)
        return self.names

    def _visit_stmt(self, stmt: HirStmt) -> None:
        """Dispatch one statement to its variable-name collectors."""
        if isinstance(stmt, HirDataStmt):
            self._visit_data_stmt(stmt)
        if isinstance(stmt, HirCall) and self.include_call_args:
            for arg in getattr(stmt, 'args', []):
                if isinstance(arg, HirCallArg):
                    self._visit_expr(arg.expr)
        if isinstance(stmt, HirAssignment):
            self._visit_expr(stmt.target)
            self._visit_expr(stmt.value)
        if isinstance(stmt, HirIoStmt):
            self._visit_io_stmt(stmt)
        if isinstance(stmt, HirDoLoop):
            self._visit_do_loop(stmt)
        if isinstance(stmt, (HirIf, HirElseIf, HirArithmeticIf, HirGoto,
                             HirSelectCase, HirWhere, HirElsewhere,
                             HirForall, HirPointerAssignment, HirAllocate)):
            self._visit_condition_exprs(stmt)
        # Recursion into sub-blocks (including ELSE IF chains, CASE bodies,
        # WHERE/ELSEWHERE bodies and SELECT CASE default blocks)
        for attr in CONSTRUCT_BODY_ATTRS:
            block = getattr(stmt, attr, None)
            if isinstance(block, list):
                for s in block:
                    self._visit_stmt(s)

    def _visit_data_stmt(self, stmt: HirStmt) -> None:
        """Collect DATA statement target names."""
        for pair in getattr(stmt, 'pairs', []):
            tgt = getattr(pair, 'target', None)
            if isinstance(tgt, str) and tgt:
                self.names.add(tgt.lower())

    def _visit_io_stmt(self, stmt: HirIoStmt) -> None:
        """Collect I/O list and specifier-expression variable names."""
        for item in getattr(stmt, 'io_list', []):
            if isinstance(item, str):
                self.names.add(item.lower())
            elif hasattr(item, 'name') and item.name:
                self.names.add(item.name.lower())
        self._visit_expr(stmt.fmt_expr)
        self._visit_expr(stmt.rec)
        self._visit_expr(stmt.file_expr)
        for attr in HIR_IO_CHAR_EXPR_ATTRS:
            self._visit_expr(getattr(stmt, attr, None))

    def _visit_do_loop(self, stmt: HirDoLoop) -> None:
        """Collect the DO loop variable and bound/step/condition expressions.

        The loop variable must be collected so it gets the same cpp_name
        (safe_ident) as references inside the body; bound expressions may
        reference PARAMETERs whose extern declaration a consumer unit must
        emit.
        """
        if stmt.var_name:
            self.names.add(stmt.var_name.lower())
        for _e in (stmt.start, stmt.end, stmt.step):
            self._visit_expr(_e)
        self._visit_expr(stmt.while_condition)

    def _visit_condition_exprs(self, stmt: HirStmt) -> None:
        """Collect variable references inside condition/selector expressions.

        A variable referenced ONLY in a condition (IF / arithmetic IF /
        DO WHILE / SELECT CASE / WHERE mask / computed GOTO / FORALL mask /
        pointer target) is still a variable use: its declaration must survive
        even when the name collides with a project-wide procedure name.
        """
        if isinstance(stmt, (HirIf, HirElseIf, HirArithmeticIf)):
            self._visit_expr(stmt.condition)
        elif isinstance(stmt, HirGoto):
            self._visit_expr(stmt.computed_expr)
        elif isinstance(stmt, HirSelectCase):
            self._visit_expr(stmt.expression)
            for _c in getattr(stmt, 'cases', []) or []:
                for _sel in getattr(_c, 'selectors', []) or []:
                    self._visit_expr(_sel.low)
                    self._visit_expr(_sel.high)
        elif isinstance(stmt, (HirWhere, HirElsewhere)):
            self._visit_expr(stmt.mask)
        elif isinstance(stmt, HirForall):
            for _idx in getattr(stmt, 'indices', []) or []:
                self._visit_expr(_idx.start)
                self._visit_expr(_idx.end)
                self._visit_expr(_idx.step)
            self._visit_expr(stmt.mask)
        elif isinstance(stmt, HirPointerAssignment):
            self._visit_expr(stmt.target)
            for _b in getattr(stmt, 'array_bounds', []) or []:
                self._visit_expr(_b)
        elif isinstance(stmt, HirAllocate):
            for _al in getattr(stmt, 'allocations', []) or []:
                for _sh in getattr(_al, 'shape', []) or []:
                    self._visit_expr(_sh)

    def _visit_expr(self, expr: Any) -> None:
        """Recursively collect variable names from an HIR expression."""
        if expr is None:
            return
        if isinstance(expr, HirVariable):
            name = expr.name.lower()
            if name:
                self.names.add(name)
        elif isinstance(expr, HirArrayRef):
            name = expr.name.lower()
            if name:
                self.names.add(name)
            for idx in getattr(expr, 'indices', []):
                self._visit_expr(idx)
        elif isinstance(expr, HirSubstringRef):
            name = expr.name.lower()
            if name:
                self.names.add(name)
            self._visit_expr(expr.start)
            self._visit_expr(expr.end)
        # Skip HirFunctionCall — those are function calls, not variable refs
        elif hasattr(expr, 'left') and hasattr(expr, 'right'):
            self._visit_expr(expr.left)
            self._visit_expr(expr.right)
        elif hasattr(expr, 'operand'):
            self._visit_expr(expr.operand)
        elif hasattr(expr, 'target'):
            self._visit_expr(expr.target)
        # Subscripts on ANY node that carries them.  This branch used to test
        # ``hasattr(expr, 'base')`` — a field no HIR node defines — so the
        # whole branch, INCLUDING the indices walk nested inside it, was
        # dead: a variable used only as a derived-type subscript (``a%b(k)``)
        # or in a substring-ref's ``indices`` was never collected, while the
        # same variable as an array-ref subscript was (round-22 audit).
        # ``HirArrayRef`` is handled by name above; this covers the rest.
        for _idx in getattr(expr, 'indices', []) or []:
            if _idx is not None:
                self._visit_expr(_idx)
        # MemberAccess — target object
        if hasattr(expr, 'member') and hasattr(expr, 'target'):
            self._visit_expr(expr.target)
        # ImpliedDo
        if hasattr(expr, 'var') and isinstance(getattr(expr, 'var'), str):
            self.names.add(expr.var.lower())
        if hasattr(expr, 'body') and isinstance(expr.body, list):
            for e in expr.body:
                self._visit_expr(e)

def collect_hir_var_names(body: List[HirStmt], include_call_args: bool = True) -> Set[str]:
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
    return _HirVarCollector(include_call_args).collect(body)

def _record_call_name(node: Any, result: Set[str], include_names: Optional[Set[str]],
                      call_stmt_result: Optional[Set[str]], gs: Optional[ScopedSymbolTable] = None) -> None:
    """Record one call name, subject to intrinsic-name filtering.

    *gs* (optional) enables array disambiguation: a ``name(expr)`` HIR node is
    a HirFunctionCall even when *name* is an array (Fortran's syntax
    ambiguity — the same ambiguity ``_lower_function_call`` resolves via
    ``sym.is_array``).  When the symbol table says the name is an array, it
    is an array-element reference, not a procedure call — call-scanning
    consumers (fallback fwd decls, per-unit usage annotation) must not treat
    it as a call target.
    """
    from src.hir.nodes import HirFunctionCall, HirCall
    from src.intrinsics import INTRINSIC_NAMES

    if isinstance(node, HirCall):
        if node.name.upper() not in INTRINSIC_NAMES or (include_names and node.name.lower() in include_names):
            result.add(node.name.lower())
        if call_stmt_result is not None:
            call_stmt_result.add(node.name.lower())
    if isinstance(node, HirFunctionCall):
        if gs is not None:
            sym = gs.get(node.name.lower())
            if sym is not None and sym.is_array:
                # Array element disguised as a call (e.g. ``EIG_PARAMS(1)``):
                # not a procedure call — skip.
                return
        if (not node.is_intrinsic and node.name.upper() not in INTRINSIC_NAMES) or (include_names and node.name.lower() in include_names):
            result.add(node.name.lower())


def collect_func_calls(node: Any, result: Set[str],
                       include_names: Optional[Set[str]] = None,
                       call_stmt_result: Optional[Set[str]] = None,
                       gs: Optional[ScopedSymbolTable] = None) -> None:
    """Recursively collect HirFunctionCall/HirCall names from a HIR tree.

    Traverses assignment targets/values, IF/DO children, I/O lists, and
    generic body/target/value/args attributes.  ``include_names`` are kept
    even when they shadow intrinsics (EXTERNAL); ``call_stmt_result``
    collects CALL targets without intrinsic filtering.  *gs* (optional) is
    passed through to ``_record_call_name`` for array-vs-call disambiguation.
    """
    from src.hir.nodes import HirAssignment, HirIf, HirDoLoop, HirIoStmt
    _record_call_name(node, result, include_names, call_stmt_result, gs)
    if isinstance(node, HirAssignment):
        collect_func_calls(node.target, result, include_names, call_stmt_result, gs)
        collect_func_calls(node.value, result, include_names, call_stmt_result, gs)
    if isinstance(node, HirIf):
        collect_func_calls(node.condition, result, include_names, call_stmt_result, gs)
        for s in node.then_body:
            collect_func_calls(s, result, include_names, call_stmt_result, gs)
        for eb in node.else_if_blocks:
            collect_func_calls(eb, result, include_names, call_stmt_result, gs)
        for s in node.else_body:
            collect_func_calls(s, result, include_names, call_stmt_result, gs)
    if isinstance(node, HirElseIf):
        # ELSE IF branch: same traversal as HirIf (condition + body)
        collect_func_calls(node.condition, result, include_names, call_stmt_result, gs)
        for s in node.body:
            collect_func_calls(s, result, include_names, call_stmt_result, gs)
    if isinstance(node, HirDoLoop):
        collect_func_calls(node.start, result, include_names, call_stmt_result, gs)
        collect_func_calls(node.end, result, include_names, call_stmt_result, gs)
        # A DO WHILE's condition is an ordinary expression position and can
        # hold a call (``DO WHILE (f(i) < n)``); omitting it dropped the
        # call's fallback forward declaration (round-20 audit, group C).
        collect_func_calls(node.while_condition, result, include_names,
                           call_stmt_result, gs)
        for s in node.body:
            collect_func_calls(s, result, include_names, call_stmt_result, gs)
    if isinstance(node, HirSelectCase):
        # The selector expression AND every CASE branch body.  The selector is
        # the case the audit reproduced: a call there produced no extern
        # declaration and the generated .cpp did not compile.  ``HirCase`` has
        # no ``body`` handling of its own beyond the generic ``hasattr`` walk
        # below, so it is traversed explicitly here to keep selector handling
        # and branch handling together.
        collect_func_calls(node.expression, result, include_names,
                           call_stmt_result, gs)
        for _case in getattr(node, 'cases', []) or []:
            collect_func_calls(_case, result, include_names, call_stmt_result, gs)
        for s in getattr(node, 'default_body', []) or []:
            collect_func_calls(s, result, include_names, call_stmt_result, gs)
    if isinstance(node, HirIoStmt):
        for item in getattr(node, 'io_list', []):
            collect_func_calls(item, result, include_names, call_stmt_result, gs)
    # Nested bodies through the shared authority.  This used to be a bare
    # ``hasattr(node, 'body')`` plus an explicit HirSelectCase case — which
    # covered IF/DO bodies and CASE branches but NOT ``HirWhere.elsewhere``,
    # so a call in an ELSEWHERE branch produced no fallback forward
    # declaration at all and the generated .cpp did not compile
    # (round-21 audit, H-2 — the third walker with this gap).
    for _ba in CONSTRUCT_BODY_ATTRS:
        _block = getattr(node, _ba, None)
        if isinstance(_block, list):
            for s in _block:
                collect_func_calls(s, result, include_names,
                                   call_stmt_result, gs)
    if hasattr(node, 'target'):
        collect_func_calls(node.target, result, include_names, call_stmt_result, gs)
    if hasattr(node, 'value'):
        collect_func_calls(node.value, result, include_names, call_stmt_result, gs)
    if hasattr(node, 'args'):
        for a in node.args:
            collect_func_calls(a.expr if hasattr(a, 'expr') else a,
                               result, include_names, call_stmt_result, gs)
    # Expression children (HirBinaryOp.left/right, HirUnaryOp.operand,
    # subscripts, substring bounds, member target, implied-DO) — a call
    # nested inside an expression (e.g. `Y = 2.0D0*F('S')`) is a real call
    # target: the fallback fwd decl must be emitted for it (same root cause
    # as call_abi_classifier._classify_stmt / max_call_arg_counts (src/hir/call_counts)
    # expression recursion — an incomplete HIR expression walk silently
    # drops calls, leaving the generated header without the declaration the
    # call site needs).
    # Expression children — see HIR_EXPR_CHILD_ATTRS / HIR_EXPR_ITEM_ATTRS.
    # The list moved to module level (round-20 audit, group C) so that the two
    # WALKERS here and the HIR consumer walkers in generic_interface_resolve /
    # operator_overload_resolve share one spelling of "which field holds a
    # sub-expression".  Duplicating it is exactly how a call reached only
    # through one field got dropped: the round-20 fix completed this copy and
    # left the sibling passes with the old, partial one.
    for attr in HIR_EXPR_CHILD_ATTRS:
        _child = getattr(node, attr, None)
        if isinstance(_child, list):
            for _el in _child:
                collect_func_calls(_el, result, include_names,
                                   call_stmt_result, gs)
        elif _child is not None:
            collect_func_calls(_child, result, include_names,
                               call_stmt_result, gs)
    for attr in HIR_EXPR_ITEM_ATTRS:
        _items = getattr(node, attr, None)
        if _items:
            for _it in _items:
                collect_func_calls(_it, result, include_names, call_stmt_result, gs)
