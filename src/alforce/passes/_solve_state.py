"""Shared mutable state and helpers for ``SemanticSolvePass`` sub-modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedDeclArm,
    CollectedUnitRecord,
    SemanticBuilder,
    make_guarded_value,
)
from alforce.hir.semantic_plans import ShapeSpec
from alforce.hir.semantic_values import (
    BoundReference,
    ConfigDomainStatus,
    CoverageEvidenceKind,
    EntityID,
    GuardedCase,
    GuardedValue,
    GuardID,
    InvalidSubdomainRecord,
    NodeID,
    ReferenceID,
    ScopeID,
    TypeExpr,
)
from alforce.passes.infrastructure import DiagnosticCollector
from alforce.passes.solve_const import GuardConstEvaluator


def _split_iface_ret_spec(raw_spec: str) -> tuple[str, int, str]:
    """Parse an interface return/entity type string into ``(base_type, kind_value, kind_name)``."""
    raw_u = raw_spec.strip().upper()
    if raw_u == "DOUBLE PRECISION":
        return "REAL", 8, ""
    if raw_u == "DOUBLE COMPLEX":
        return "COMPLEX", 8, ""
    if (raw_u.startswith("TYPE(") or raw_u.startswith("CLASS(")) and raw_u.endswith(")"):
        return raw_u, 0, ""
    if "*" in raw_u:
        p_base, p_k = raw_u.split("*", 1)
        vt = p_base.strip()
        kw = int(p_k.strip()) if p_k.strip().isdigit() else 0
        if vt == "COMPLEX" and kw in (8, 16, 32):
            kw //= 2
        return vt, kw, ""
    if "(" in raw_u and raw_u.endswith(")"):
        vt, inner_rt = raw_u.split("(", 1)
        vt = vt.strip()
        inner_rt = inner_rt[:-1].strip()
        if inner_rt.startswith("KIND="):
            inner_rt = inner_rt[5:].strip()
        if inner_rt.isdigit():
            return vt, int(inner_rt), ""
        if inner_rt and vt != "CHARACTER":
            return vt, 0, inner_rt.lower()
        return vt, 0, ""
    return raw_u, 0, ""


def _implicit_spec_for_name(
    builder: SemanticBuilder,
    arena: GuardArena,
    scope_id: ScopeID,
    name: str,
    guard: GuardID,
) -> tuple[str, int, int, str, bool, NodeID | None]:
    """Return ``(var_type, kind_value, char_len_value, char_len_name, char_len_inquiry, char_len_expr_node)`` from IMPLICIT rules."""
    from alforce.hir.semantic_values import ScopeKind

    first_ch = name[:1].lower()
    cur: ScopeID | None = scope_id
    visited: set[ScopeID] = set()
    while cur is not None and cur not in visited:
        visited.add(cur)
        imp_rule = next(
            (
                r
                for r in reversed(builder.implicit_rules_for_scope(cur))
                if r.letter == first_ch
                and arena.satisfiable(arena.and_(guard, r.guard)) is not Proof.NO
            ),
            None,
        )
        if imp_rule is not None:
            vt = imp_rule.var_type.strip().upper()
            if vt == "CHARACTER":
                has_expr = bool(imp_rule.length_name or imp_rule.length_expr_node is not None)
                clen = imp_rule.kind_or_len if imp_rule.kind_or_len > 0 else (0 if has_expr else 1)
                return vt, 0, clen, imp_rule.length_name, imp_rule.length_inquiry, imp_rule.length_expr_node
            kw = imp_rule.kind_or_len if imp_rule.kind_or_len > 0 else 0
            return vt, kw, 0, "", False, None
        if cur.kind is ScopeKind.INTERFACE:
            break
        cur = builder.parent_scope_of(cur)
    return ("INTEGER" if first_ch in "ijklmn" else "REAL"), 0, 0, "", False, None


@dataclass
class SemanticSolveState:
    """Explicit state shared across the phases of ``SemanticSolvePass.run``."""

    dc: DiagnosticCollector
    builder: SemanticBuilder
    arena: GuardArena
    int_w: int
    real_w: int
    fortran_compiler: str = "gfortran"
    input_missing_by_scope: dict[ScopeID, list[GuardID]] = field(default_factory=dict)
    raw_decls_by_key: Any = None
    decls_by_key: Any = None
    units_by_scope: dict[ScopeID, CollectedUnitRecord] = field(default_factory=dict)
    proc_units_by_eid: dict[EntityID, CollectedUnitRecord] = field(default_factory=dict)
    proc_units_by_parent_name: dict[tuple[ScopeID | None, str], CollectedUnitRecord] = field(default_factory=dict)
    entry_by_name: dict[str, tuple[CollectedUnitRecord, Any]] = field(default_factory=dict)
    calls_by_node_scope: dict[tuple[NodeID, ScopeID], Any] = field(default_factory=dict)
    arms_by_entity: dict[EntityID, list[CollectedDeclArm]] = field(default_factory=dict)
    entity_type_gvs: dict[EntityID, GuardedValue[TypeExpr]] = field(default_factory=dict)
    stmt_func_dummies: set[EntityID] = field(default_factory=set)
    stmt_func_by_scope_name: dict[tuple[ScopeID, str], Any] = field(default_factory=dict)
    stmt_func_dummy_by_scope_name: dict[tuple[ScopeID, str], EntityID] = field(default_factory=dict)
    stmt_func_stmt_nodes: set[NodeID] = field(default_factory=set)
    dynamic_rank_locals: set[str] = field(default_factory=set)
    resolved_refs: dict[ReferenceID, BoundReference] = field(default_factory=dict)
    evaluator: Any = None  # GuardConstEvaluator

    def scope_invalid_guard(self, sc: ScopeID) -> GuardID:
        """Return the union of invalid-subdomain guards enclosing *sc*."""
        guards_inv: list[GuardID] = []
        for rec in self.builder.invalid_subdomains():
            cur: ScopeID | None = sc
            while cur is not None:
                if cur == rec.scope_id:
                    guards_inv.append(rec.guard)
                    break
                cur = self.builder.parent_scope_of(cur) or cur.parent
        return self.arena.or_(*guards_inv) if guards_inv else self.arena.false()

    def guard_in_input_missing_subdomain(self, sc: ScopeID, g: GuardID) -> bool:
        """True if *g* is wholly contained in an INPUT_MISSING subdomain of *sc*."""
        if g == self.arena.true() or not self.input_missing_by_scope:
            return False
        guards_im: list[GuardID] = []
        cur: ScopeID | None = sc
        while cur is not None:
            guards_im.extend(self.input_missing_by_scope.get(cur, ()))
            cur = self.builder.parent_scope_of(cur) or cur.parent
        if not guards_im:
            return False
        return self.arena.implies(g, self.arena.or_(*guards_im)) is Proof.YES

    def narrow_conflict_to_valid_domain(
        self,
        gv: Any,
        domain: GuardID,
        eid: EntityID,
        label: str,
        var_name: str,
    ) -> tuple[Any, bool]:
        """Narrow a conflict guard out of INPUT_MISSING/SOURCE_INVALID subdomains when possible."""
        arena = self.arena
        if gv.conflict == arena.false():
            return gv, True
        if label == "type":
            file_im_guards = [
                g_im
                for sc_im, gs_im in self.input_missing_by_scope.items()
                if sc_im.file_id == eid.scope.file_id
                for g_im in gs_im
            ]
            if not file_im_guards or arena.implies(gv.conflict, arena.or_(*file_im_guards)) is not Proof.YES:
                return gv, False
        valid_domain = arena.and_(domain, arena.not_(gv.conflict))
        if arena.satisfiable(valid_domain) is not Proof.YES:
            return gv, False
        narrowed_cases = []
        for c in gv.cases:
            ng = arena.and_(c.guard, arena.not_(gv.conflict))
            if arena.satisfiable(ng) is not Proof.NO:
                narrowed_cases.append(GuardedCase(ng, c.value, c.provenance))
        if not narrowed_cases:
            return gv, False
        self.builder.add_invalid_subdomain(
            InvalidSubdomainRecord(
                guard=gv.conflict,
                node_id=eid.declaration_node,
                scope_id=eid.scope,
                status=ConfigDomainStatus.SOURCE_INVALID,
                reason=f"conflicting {label} declarations for '{var_name}' across overlapping guards",
                candidate_entities=(eid,),
            )
        )
        narrowed_gv = make_guarded_value(
            arena,
            valid_domain,
            tuple(narrowed_cases),
            kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
            input_ids=(eid,),
        )
        return narrowed_gv, True

    def emit_unsup(
        self, key: CellKey, family: str, message: str, node_id: NodeID | None = None
    ) -> None:
        """Record an unsupported construct cell and emit E_UNSUP if fatal."""
        cell = self.builder.mark_unsupported(key, family, message, node_id)
        if cell.error is not None:
            self.dc.error("E_UNSUP", str(cell.error))

    def emit_conf(
        self,
        key: CellKey,
        code: str,
        message: str,
        *,
        subject: object = None,
        guard: GuardID | None = None,
        node_id: NodeID | None = None,
    ) -> None:
        """Record a conflict cell and emit *code* if fatal."""
        cell = self.builder.mark_conflict(
            key, message, subject=subject, guard=guard, node_id=node_id
        )
        if cell.error is not None:
            self.dc.error(code, str(cell.error))

    def entity_rank_under_guard(self, eid: EntityID, guard: GuardID) -> int:
        """Return solved array rank for *eid* under *guard* (0 if scalar)."""
        ev: GuardConstEvaluator = self.evaluator
        sgv = ev.entity_shapes.get(eid)
        if sgv is None:
            return 0
        for sc in sgv.cases:
            if (
                isinstance(sc.value, ShapeSpec)
                and self.arena.satisfiable(self.arena.and_(guard, sc.guard)) is not Proof.NO
            ):
                return len(sc.value.dimensions)
        return 0
