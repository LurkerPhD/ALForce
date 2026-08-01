"""
Flow control analysis pass.

Analyses Fortran flow-control structures (DO loops with labels, shared
terminal statements, GOTO exit/re-entry, computed/assigned GOTO) and
writes the results into ``ctx.flow_info`` so lowering can consume them.

Run AFTER HirUnits are built and BEFORE lowering.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import (
    HirUnit, HirStmt, HirDoLoop, HirGoto, HirContinue,
    HirArithmeticIf, HirReturn, HirIf, HirSelectCase,
    HirAssignment, HirLiteral,
)


# ═══════════════════════════════════════════════════════════════════
# Flow info data structures
# ═══════════════════════════════════════════════════════════════════

@dataclass
class DoLoopFlowInfo:
    """Pre-analysed DO loop info for lowering."""
    stmt_index: int = 0          # position in hu.body
    var_name: str = ""           # loop variable
    terminal_label: int = 0      # label of terminal statement (0 = no label)
    terminal_stmt_index: int = -1  # index of CONTINUE/last-stmt bearing terminal_label
    body_first: int = 0          # first stmt index of loop body
    body_last: int = 0           # last stmt index of loop body (inclusive)
    is_shared_terminal: bool = False  # multiple DOs share the same terminal label
    exit_gotos: List[int] = field(default_factory=list)  # GOTO targets outside this loop
    is_infinite: bool = False    # DO with no loop variable


@dataclass
class FlowUnitInfo:
    """Flow-control analysis for one HirUnit."""
    unit_name: str = ""
    # Label → statement index
    label_to_stmt: Dict[int, int] = field(default_factory=dict)
    # DO loops found (in body order)
    do_loops: List[DoLoopFlowInfo] = field(default_factory=list)
    # ASSIGN target_label → set of possible label values
    assigned_targets: Dict[str, Set[int]] = field(default_factory=dict)
    # label → 1-based code in order of first appearance in an ASSIGN stmt
    # (matches the internal representation ifort -i8 stores in the variable)
    assign_label_codes: Dict[int, int] = field(default_factory=dict)
    # Computed GOTO: index in body → (expr_str, label_list)
    computed_gotos: List[dict] = field(default_factory=list)
    # Alternate returns: index in body → (label_list)
    alt_returns: List[dict] = field(default_factory=list)
    # Stmt index → enclosing DO loop index (for exit detection)
    stmt_to_do: Dict[int, int] = field(default_factory=dict)


# ═══════════════════════════════════════════════════════════════════
# Pass
# ═══════════════════════════════════════════════════════════════════

class FlowAnalysisPass(Pass):
    """Analyse Fortran flow-control: DO labels, GOTO, computed/assigned GOTO.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: ctx.flow_info populated)
    """

    name = "flow-analysis"
    description = "Analyse DO labels, GOTOs, shared terminals"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"flow_info"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        h_units: List[HirUnit] = ctx.hir_units or []
        flow_info: Dict[str, FlowUnitInfo] = {}

        for hu in h_units:
            uname = hu.name.lower() if hu.name else "_program_"
            info = self._analyse_unit(hu)
            flow_info[uname] = info

        ctx.flow_info = flow_info
        return PassResult.success(input_data)

    # ── Unit-level analysis ──────────────────────────────────────

    def _analyse_unit(self, hu: HirUnit) -> FlowUnitInfo:
        info = FlowUnitInfo(unit_name=hu.name)

        # Pass 1: build label map
        for i, stmt in enumerate(hu.body):
            lbl = getattr(stmt, 'label', 0) or 0
            if lbl:
                info.label_to_stmt[lbl] = i

        # Pass 2: find all DO loops and build nesting info
        do_stack: List[int] = []          # stack of DO loop indices (into info.do_loops)
        do_by_label: Dict[int, int] = {}  # terminal_label → do_loop index

        for i, stmt in enumerate(hu.body):
            # Track which DO we're inside
            info.stmt_to_do[i] = do_stack[-1] if do_stack else -1

            if isinstance(stmt, HirDoLoop):
                dl = DoLoopFlowInfo(
                    stmt_index=i,
                    var_name=stmt.var_name.lower() if stmt.var_name else "",
                    terminal_label=stmt.terminal_label,
                    body_first=i + 1,
                    body_last=i + len(stmt.body),
                    is_infinite=not stmt.var_name,
                )
                do_idx = len(info.do_loops)
                info.do_loops.append(dl)
                do_stack.append(do_idx)

                if stmt.terminal_label:
                    # Detect shared terminal: if another DO already uses this label
                    existing = do_by_label.get(stmt.terminal_label)
                    if existing is not None:
                        dl.is_shared_terminal = True
                        info.do_loops[existing].is_shared_terminal = True
                    do_by_label[stmt.terminal_label] = do_idx

                # Find terminal statement for this DO
                tl = stmt.terminal_label
                if tl:
                    ts_idx = info.label_to_stmt.get(tl, -1)
                    dl.terminal_stmt_index = ts_idx

                # Recurse into DO body to mark stmt_to_do
                self._mark_do_body(info, stmt.body, do_idx, i + 1)

            # Pop DO stack after processing the DO's body range
            # (HirDoLoop.body contains its children; the DO itself is one stmt)
            # The stack pops when we move past the DO's terminal statement
            # We handle this in pass 3

        # Pass 3: set body_last to the terminal statement index
        for dl in info.do_loops:
            if dl.terminal_label and dl.terminal_stmt_index >= 0:
                dl.body_last = dl.terminal_stmt_index

        # Pass 4: collect GOTO targets and detect exit/return gotos
        for i, stmt in enumerate(hu.body):
            if isinstance(stmt, HirGoto):
                target = stmt.target_label
                if target:
                    # Find enclosing DO
                    enclosing_do = self._enclosing_do(info, i)
                    if enclosing_do >= 0:
                        dl = info.do_loops[enclosing_do]
                        target_idx = info.label_to_stmt.get(target, -1)
                        if target_idx < dl.body_first or target_idx > dl.body_last:
                            # GOTO exits the loop
                            if target not in dl.exit_gotos:
                                dl.exit_gotos.append(target)

                # Assigned GOTO — initialise (if not already populated by ASSIGN)
                if stmt.is_assigned and stmt.label_variable:
                    info.assigned_targets.setdefault(stmt.label_variable.lower(), set())

                # Computed GOTO
                if stmt.is_computed:
                    expr_str = str(stmt.computed_expr) if stmt.computed_expr else ""
                    info.computed_gotos.append({
                        "index": i,
                        "expr": expr_str,
                        "labels": list(stmt.computed_labels),
                    })

            # ASSIGN label TO var → record label value
            # (separate if, not elif — compound stmts may also be HirGoto etc.)
            if isinstance(stmt, HirAssignment) and stmt.is_assign_stmt:
                var_name = ""
                if hasattr(stmt.target, 'name'):
                    var_name = stmt.target.name.lower()
                # Extract the label integer from HirLiteral value
                if var_name and isinstance(stmt.value, HirLiteral):
                    label_val = stmt.value.value
                    if isinstance(label_val, int):
                        info.assigned_targets.setdefault(var_name, set()).add(label_val)

            elif isinstance(stmt, HirArithmeticIf):
                enclosing_do = self._enclosing_do(info, i)
                if enclosing_do >= 0:
                    dl = info.do_loops[enclosing_do]
                    for lbl in (stmt.neg_label, stmt.zero_label, stmt.pos_label):
                        if lbl:
                            target_idx = info.label_to_stmt.get(lbl, -1)
                            if target_idx < dl.body_first or target_idx > dl.body_last:
                                if lbl not in dl.exit_gotos:
                                    dl.exit_gotos.append(lbl)

            elif isinstance(stmt, HirReturn):
                if stmt.alternate_index or stmt.alternate_var:
                    info.alt_returns.append({
                        "index": i,
                        "alt_index": stmt.alternate_index,
                        "alt_var": stmt.alternate_var,
                    })

        # Pass 5: recursively scan compound bodies for nested ASSIGN stmts
        self._collect_assign_targets(hu.body, info)

        return info

    @staticmethod
    def _collect_assign_targets(body: List[HirStmt], info: FlowUnitInfo):
        """Recursively scan *body* for ASSIGN-label statements inside
        compound constructs (IF/ELSE blocks, DO loops, etc.)."""
        for stmt in body:
            if isinstance(stmt, HirAssignment) and stmt.is_assign_stmt:
                var_name = ""
                if hasattr(stmt.target, 'name'):
                    var_name = stmt.target.name.lower()
                if var_name and isinstance(stmt.value, HirLiteral):
                    label_val = stmt.value.value
                    if isinstance(label_val, int):
                        info.assigned_targets.setdefault(var_name, set()).add(label_val)
                        # Order of first appearance → 1-based code (ifort -i8 style)
                        if label_val not in info.assign_label_codes:
                            info.assign_label_codes[label_val] = len(info.assign_label_codes) + 1
            # Recurse into compound bodies
            for attr in ('body', 'then_body', 'else_body'):
                nested = getattr(stmt, attr, None)
                if isinstance(nested, list):
                    FlowAnalysisPass._collect_assign_targets(nested, info)
            # HirIf.else_if_blocks is a list of HirElseIf objects
            elif_blocks = getattr(stmt, 'else_if_blocks', None)
            if isinstance(elif_blocks, list):
                for eif in elif_blocks:
                    eif_body = getattr(eif, 'body', None)
                    if isinstance(eif_body, list):
                        FlowAnalysisPass._collect_assign_targets(eif_body, info)

    def _mark_do_body(self, info: FlowUnitInfo, body: List[HirStmt],
                      do_idx: int, start_offset: int):
        """Mark stmt_to_do for statements inside a DO body (1 level)."""
        for j, s in enumerate(body):
            info.stmt_to_do[start_offset + j] = do_idx

    @staticmethod
    def _enclosing_do(info: FlowUnitInfo, stmt_index: int) -> int:
        """Return the index into info.do_loops of the innermost DO
        enclosing stmt_index, or -1 if none."""
        return info.stmt_to_do.get(stmt_index, -1)
