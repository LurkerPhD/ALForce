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
                            HIR_IO_CHAR_EXPR_ATTRS, CONSTRUCT_BODY_ATTRS,
                            hir_expr_positions)

# Statement attributes that hold nested construct bodies (IF/ELSEIF/ELSE
# chains, DO/WHERE/FORALL bodies, SELECT CASE cases + default block,
# ELSEWHERE branches).  DEFINED in src/hir/nodes.py beside the dataclasses it
# describes and re-exported here (imported above): the HIR layer owns the node
# shape, so a walker in src/passes must not be where "which fields are
# bodies" is decided.
#
# This used to be defined here with three names no node has
# ('elseif_bodies', 'elsewhere_body', 'where_body'), and only two passes
# read it while eight others hand-wrote their own four-name version.  See
# the note at the definition in src/hir/nodes.py for what that cost.

# The flat HIR_EXPR_CHILD_ATTRS / HIR_EXPR_ITEM_ATTRS tuples still live in
# src/hir/nodes.py, but nothing in src/passes reads them any more: the
# walkers here and the ABI classifier now descend through
# ``hir_expr_positions``, the CLASS-keyed authority that asks about a node's
# own class instead of probing every name in the flat tuple (and that reaches
# the wrapper positions the flat list drops).  tests/unit/
# test_hir_child_attr_completeness.py still holds the tuples to the dataclass
# fields, so they stay correct for any consumer that returns.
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

    def __init__(self, include_call_args: bool = True,
                 gs: Any = None) -> None:
        self.names: Set[str] = set()
        self.include_call_args = include_call_args
        # Optional symbol table: the only authority for "is the object on the
        # left of ``=>`` a PROCEDURE pointer?" (see the pointer-assignment
        # branch of ``_visit_condition_exprs``).
        self._gs = gs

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
            # The RHS of a PROCEDURE-pointer assignment is a procedure
            # DESIGNATOR (F2018 10.2.4), never a data reference: ``p => abs``
            # associates p with the intrinsic procedure ABS, and counting
            # ``abs`` as a variable use made the implicit resolver mint
            # ``f2c_r4 abs_ = {0}`` and the association take the address of
            # that phantom local (gap_dg_proc_ptr_6 called junk).
            #
            # BOTH spellings of the pointer object are asked.  The statement
            # has two forms (F2018 R1033): a bare name (``p => abs``, which
            # is ``pointer_name``) and a data-ref component
            # (``obj%comp => abs``, which is ``pointer_target``, and for
            # which ``pointer_name`` is empty).  Reading only the name left
            # a procedure-pointer COMPONENT's assignment unguarded, so
            # ``template%obs1_int => cos`` counted ``cos`` as a variable use,
            # the implicit resolver declared ``f2c_r4 cos_ = {0}``, and the
            # component was associated with ``&cos_`` — the ADDRESS OF THAT
            # LOCAL, a stack slot called as if it were the procedure
            # (measured: gap_dg_proc_ptr_comp_45, SIGSEGV at a stack address).
            from src.hir.type_identity import is_procedure_cpp_type
            _pointee_is_proc = bool(self._gs is not None and (
                getattr(self._gs.lookup(
                    (getattr(stmt, 'pointer_name', '') or '').lower()),
                    'is_proc_pointer', False)
                or is_procedure_cpp_type(
                    getattr(getattr(stmt, 'pointer_target', None),
                            'cpp_type', None))))
            if not _pointee_is_proc:
                self._visit_expr(stmt.target)
            for _b in getattr(stmt, 'array_bounds', []) or []:
                self._visit_expr(_b)
        elif isinstance(stmt, HirAllocate):
            for _al in getattr(stmt, 'allocations', []) or []:
                for _sh in getattr(_al, 'shape', []) or []:
                    self._visit_expr(_sh)
            # R928 SOURCE=/MOLD= are statement-level, so the ``allocations``
            # loop above never reaches them; a name used ONLY there still needs
            # its declaration kept (``allocate(a, source=b)`` with ``b`` also
            # spelled as a procedure elsewhere emitted ``f2c::resize_like(a, b)``
            # against no declaration at all).
            self._visit_expr(getattr(stmt, 'source', None))
            self._visit_expr(getattr(stmt, 'mold', None))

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

def collect_hir_var_names(body: List[HirStmt], include_call_args: bool = True,
                          gs: Any = None) -> Set[str]:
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
    return _HirVarCollector(include_call_args, gs).collect(body)

def reached_call_name(node: Any) -> str:
    """The procedure a CALL node reaches, lowercased — ``""`` when none.

    A type-bound call's ``name`` is the BINDING spelling (``o%bump``), which
    names no procedure in the generated code: the reachable one is the
    designator's ``bound_target`` (``n_bump``), recorded by
    ExprTypeResolutionPass and the answer the lowering emits from.  Every
    consumer that must name the callee — the call-target scan, the
    passed-object count — asks this rather than reading ``node.name``, so the
    two cannot disagree and neither declares a symbol (the binding) that no
    translation unit defines.  An ordinary call answers with its own name.
    """
    via = getattr(node, 'called_via', None)
    if via is not None:
        return (getattr(via, 'bound_target', '') or '').lower()
    return (getattr(node, 'name', '') or '').lower()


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
        # A TYPE-BOUND call's ``name`` is the BINDING spelling (``o%bump``),
        # which is not a procedure at all — the reachable procedure is
        # ``reached_call_name``'s answer (the designator's ``bound_target``).
        # Recording the binding would declare a linker symbol nothing defines.
        if getattr(node, 'called_via', None) is not None:
            _bound = reached_call_name(node)
            if _bound:
                result.add(_bound)
                if call_stmt_result is not None:
                    call_stmt_result.add(_bound)
        else:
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
    # A TYPE-BOUND reference ``o%b`` / ``o%b(a)`` calls the procedure the
    # binding names, which is NOT the member spelling in general (a binding
    # may be renamed, NOPASS, or generic — the specific the actuals selected).
    # ``bound_target`` (src/hir/bindings.py) is that answer, recorded on the
    # designator by ExprTypeResolutionPass — the one authority for it, and the
    # same one the lowering emits from.  Without it the reference is invisible
    # to this scan (the member name is not a call target) and a consumer that
    # declares one per call target emitted nothing for it: an expression-form
    # call ``x = o%f(a)`` reached the linker undeclared.
    _bound = getattr(node, 'bound_target', '') or ''
    if _bound:
        result.add(_bound.lower())


def _collect_func_calls_walk(node: Any, result: Set[str],
                             include_names: Optional[Set[str]],
                             call_stmt_result: Optional[Set[str]],
                             gs: Optional[ScopedSymbolTable]) -> None:
    """Collect HirFunctionCall/HirCall names from one HIR tree.

    ``include_names`` are kept even when they shadow intrinsics (EXTERNAL);
    ``call_stmt_result`` collects CALL targets without intrinsic filtering.
    *gs* (optional) is passed to ``_record_call_name`` for array-vs-call
    disambiguation.

    Every node is visited EXACTLY ONCE.  The previous version descended into
    each sub-block TWICE -- once through an explicit ``then_body`` /
    ``else_body`` / ``cases`` loop and again through ``CONSTRUCT_BODY_ATTRS``,
    which lists those very attributes -- so the visit count grew as roughly
    4**depth: measured on synthetic nesting, a 5-statement chain at depth 5
    recorded 5802 calls.  LAPACK's deeply nested kernels turned that into
    187s of a 462s conversion for a function whose whole output is a set of
    call names.  The rule is now: bodies through the shared authority ONCE,
    expressions through ``hir_expr_positions`` ONCE, and nothing hand-written
    that either of those already covers.
    """
    _record_call_name(node, result, include_names, call_stmt_result, gs)

    # -- Nested statement bodies, through the shared authority --
    # CONSTRUCT_BODY_ATTRS is the authority for "which attributes hold a
    # nested body" and already lists body/then_body/else_body/
    # else_if_blocks/cases/default_body/elsewhere, so no construct needs a
    # body loop of its own.
    for _ba in CONSTRUCT_BODY_ATTRS:
        _block = getattr(node, _ba, None)
        if isinstance(_block, list):
            for s in _block:
                _collect_func_calls_walk(s, result, include_names,
                                         call_stmt_result, gs)

    # -- CALL argument expressions --
    # Not an expression position: a call's arguments are HirCallArg wrappers
    # the shared table does not model, and an argument that is itself a call
    # (``CALL A(F(X))``) is a real target.
    if isinstance(node, HirCall):
        for a in getattr(node, 'args', []) or []:
            _collect_func_calls_walk(a.expr if hasattr(a, 'expr') else a,
                                     result, include_names, call_stmt_result, gs)

    # -- Expression children, through the class-keyed authority --
    # Covers condition/start/end/step/while_condition/expression/io_list and
    # binary/unary operands, subscripts, substring bounds, member targets.  A
    # call nested in an expression (``Y = 2.0D0*F('S')``) is a real call
    # target: without it the generated header lacks the declaration the call
    # site needs.  (Rounds 20-24 kept completing a FLAT, name-keyed tuple
    # here and never converged: a name in that tuple means "some node has
    # this field", so wrapper fields and bare range-pair lists were
    # unreachable.  The class-keyed table is the authority now.)
    for _child in hir_expr_positions(node):
        _collect_func_calls_walk(_child, result, include_names,
                                 call_stmt_result, gs)


def collect_func_calls(node: Any, result: Set[str],
                       include_names: Optional[Set[str]] = None,
                       call_stmt_result: Optional[Set[str]] = None,
                       gs: Optional[ScopedSymbolTable] = None) -> None:
    """Collect call names from *node*'s tree (see the walker for details)."""
    _collect_func_calls_walk(node, result, include_names, call_stmt_result, gs)
