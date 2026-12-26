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
    scope_id: ScopeID,
    name: str,
    guard: GuardID,
) -> tuple[str, int, int, str, bool, NodeID | None, bool]:
    """Return ``(var_type, kind_value, char_len_value, char_len_name, char_len_inquiry, char_len_expr_node, char_len_is_assumed)`` from IMPLICIT rules."""
    matched = builder.effective_implicit_rules(scope_id, name, guard)
    if matched:
        return matched[0][1].to_decl_type_fields()
    first_ch = name[:1].lower()
    return ("INTEGER" if first_ch in "ijklmn" else "REAL"), 0, 0, "", False, None, False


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
    _invalid_by_scope_len: int = -1
    _invalid_by_scope: dict[ScopeID, list[GuardID]] = field(default_factory=dict)
    _scope_invalid_guard_cache: dict[ScopeID, GuardID] = field(default_factory=dict)

    def scope_invalid_guard(self, sc: ScopeID) -> GuardID:
        """Return the union of invalid-subdomain guards enclosing *sc*."""
        invalid_recs = self.builder.invalid_subdomains()
        n_recs = len(invalid_recs)
        if n_recs == 0:
            return self.arena.false()
        if n_recs != self._invalid_by_scope_len:
            by_sc: dict[ScopeID, list[GuardID]] = {}
            for rec in invalid_recs:
                by_sc.setdefault(rec.scope_id, []).append(rec.guard)
            self._invalid_by_scope = by_sc
            self._invalid_by_scope_len = n_recs
            self._scope_invalid_guard_cache.clear()
        cached = self._scope_invalid_guard_cache.get(sc)
        if cached is not None:
            return cached
        guards_inv: list[GuardID] = []
        cur: ScopeID | None = sc
        by_sc = self._invalid_by_scope
        while cur is not None:
            gs = by_sc.get(cur)
            if gs:
                guards_inv.extend(gs)
            cur = self.builder.parent_scope_of(cur) or cur.parent
        res = self.arena.or_(*guards_inv) if guards_inv else self.arena.false()
        self._scope_invalid_guard_cache[sc] = res
        return res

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

    def narrow_missing_to_valid_domain(
        self,
        gv_type: Any,
        gv_rank: Any,
        guard: GuardID,
        scope_id: ScopeID,
        node_id: NodeID,
        *,
        extra_scopes: tuple[ScopeID, ...] = (),
        extra_nodes: tuple[NodeID, ...] = (),
        reason: str = "expression domain narrowed by SOURCE_INVALID subdomain",
    ) -> tuple[Any, Any, bool]:
        """Narrow missing coverage out of proven invalid subdomains when possible.

        Returns ``(gv_type, gv_rank, covered)``. Never silences conflicts or
        missing coverage outside proven ``SOURCE_INVALID``/``INPUT_MISSING``
        subdomains.
        """
        arena = self.arena
        if (
            arena.satisfiable(gv_type.conflict) is not Proof.NO
            or arena.satisfiable(gv_rank.conflict) is not Proof.NO
        ):
            return gv_type, gv_rank, False
        type_missing = arena.satisfiable(gv_type.missing) is not Proof.NO
        rank_missing = arena.satisfiable(gv_rank.missing) is not Proof.NO
        if not type_missing and not rank_missing:
            return gv_type, gv_rank, True

        inv_parts: list[GuardID] = []
        seen_scopes: set[ScopeID] = set()
        for sc in (scope_id, *extra_scopes):
            if sc in seen_scopes:
                continue
            seen_scopes.add(sc)
            sg = self.scope_invalid_guard(sc)
            if sg != arena.false():
                inv_parts.append(sg)
        for nid in extra_nodes:
            ng = self.builder.invalid_guard_for_node(nid)
            if ng != arena.false():
                inv_parts.append(ng)
            ref_id = self.builder.ref_id_for_node(nid)
            bref = self.resolved_refs.get(ref_id) if ref_id is not None else None
            if bref is not None:
                for tc in bref.targets.cases:
                    t_sc = tc.value.scope
                    if t_sc not in seen_scopes:
                        seen_scopes.add(t_sc)
                        tsg = self.scope_invalid_guard(t_sc)
                        if tsg != arena.false():
                            inv_parts.append(tsg)
        if not inv_parts:
            return gv_type, gv_rank, False

        invalid_g = arena.or_(*inv_parts)
        if type_missing and arena.implies(gv_type.missing, invalid_g) is not Proof.YES:
            return gv_type, gv_rank, False
        if rank_missing and arena.implies(gv_rank.missing, invalid_g) is not Proof.YES:
            return gv_type, gv_rank, False

        valid_domain = arena.and_(guard, arena.not_(invalid_g))
        if arena.satisfiable(valid_domain) is Proof.NO:
            return gv_type, gv_rank, False

        narrowed_t_cases = tuple(
            GuardedCase(arena.and_(c.guard, valid_domain), c.value, c.provenance)
            for c in gv_type.cases
            if arena.satisfiable(arena.and_(c.guard, valid_domain)) is not Proof.NO
        )
        narrowed_r_cases = tuple(
            GuardedCase(arena.and_(c.guard, valid_domain), c.value, c.provenance)
            for c in gv_rank.cases
            if arena.satisfiable(arena.and_(c.guard, valid_domain)) is not Proof.NO
        )
        if not narrowed_t_cases or not narrowed_r_cases:
            return gv_type, gv_rank, False

        narrowed_t = make_guarded_value(arena, valid_domain, narrowed_t_cases, input_ids=(node_id,))
        narrowed_r = make_guarded_value(arena, valid_domain, narrowed_r_cases, input_ids=(node_id,))
        if (
            arena.satisfiable(narrowed_t.missing) is not Proof.NO
            or arena.satisfiable(narrowed_t.conflict) is not Proof.NO
            or arena.satisfiable(narrowed_r.missing) is not Proof.NO
            or arena.satisfiable(narrowed_r.conflict) is not Proof.NO
        ):
            return gv_type, gv_rank, False

        node_invalid = arena.and_(guard, invalid_g)
        if arena.satisfiable(node_invalid) is not Proof.NO:
            self.builder.add_invalid_subdomain(
                InvalidSubdomainRecord(
                    guard=node_invalid,
                    node_id=node_id,
                    scope_id=scope_id,
                    status=ConfigDomainStatus.SOURCE_INVALID,
                    reason=reason,
                    candidate_entities=(),
                )
            )
        return narrowed_t, narrowed_r, True

    def emit_unsup(
        self, key: CellKey, family: str, message: str, node_id: NodeID | None = None
    ) -> None:
        """Record an unsupported construct cell and emit E_UNSUP if fatal."""
        cell = self.builder.mark_unsupported(key, family, message, node_id)
        if cell.error is not None:
            self.dc.error("E_UNSUP", str(cell.error))

    def accept_invalid_guard(
        self,
        scope_id: ScopeID,
        node_id: NodeID,
        guard: GuardID,
        reason: str,
        *,
        candidate_entities: tuple[EntityID, ...] = (),
    ) -> bool:
        """Record *guard* as an invalid configuration subdomain if a sibling exists.

        A guarded construct can be illegal in one build configuration and valid
        in another -- the classic case is a kind selector that resolves through
        a build-supplied macro to a value this processor cannot represent, in
        the arm where only that macro's value activates it.  F2018 conditional
        compilation (and the branch-aware HIR design) keeps every configuration
        arm; the invalid arm is a real, separate configuration, so it becomes an
        ``invalid subdomain`` on the branch rather than a fatal error for the
        whole unit.  The enclosing ``GuardedValue.missing`` then exposes exactly
        this guard, which validation excuses and lowering narrows out of the
        code it emits for the valid configurations.

        Returns ``True`` when the guard was recorded.  A guard with no
        satisfiable complement is the whole configuration domain: there is no
        valid sibling to fall back to, so the caller must keep its fatal
        diagnostic and this returns ``False``.
        """
        arena = self.arena
        if arena.satisfiable(arena.not_(guard)) is Proof.NO:
            return False
        self.builder.add_invalid_subdomain(
            InvalidSubdomainRecord(
                guard=guard,
                node_id=node_id,
                scope_id=scope_id,
                status=ConfigDomainStatus.SOURCE_INVALID,
                reason=reason,
                candidate_entities=candidate_entities,
            )
        )
        return True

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
