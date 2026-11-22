"""WP2.6 Pass 1: solve PARAMETER SCCs, guarded types, and reference bindings."""

from __future__ import annotations

import math

from src.abi.names import default_int_type_name, default_real_type_name
from src.hir.bound_program import BoundEntity
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CellKey,
    CollectedDeclArm,
    SemanticBuilder,
    SolvedExprFact,
    StageToken,
    make_guarded_value,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_plans import BoundDeclaration, Initializer, NoInitializer, NoShape, NoStorage, StorageBinding
from src.hir.semantic_values import (
    BoundReference,
    CoverageEvidenceKind,
    DefaultCharacterLength,
    DefaultKind,
    EntityID,
    EntityKind,
    ExplicitCharacterLength,
    ExplicitKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
    NoPlan,
    NodeID,
    OperationID,
    OperationKind,
    OriginID,
    PlanFamily,
    PlanID,
    ReferenceID,
    Role,
    ScopeID,
    StorageID,
    StorageKind,
    TypeExpr,
)
from src.hir.source_model import (
    ActualKeywordToken,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceLiteralKindForm,
    SourceLiteralKindSite,
    SourceLiteralKindSyntax,
    SourceMappingValue,
    SourceNameSyntax,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
    SourceUnitBodyPhase,
)
from src.intrinsics import intrinsic_module_kind
from src.kind_defaults import (
    KIND_CHARACTER,
    KIND_DOUBLE,
    select_char_kind,
    select_kind_from_precision,
)
from src.param_expr import _MODEL_BY_TYPE
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from src.passes.scope_collect import iter_unit_body_nodes
from src.type_mapping import character_literal_payload

_ALLOWED_KINDS: dict[IntrinsicCategory, frozenset[int]] = {
    IntrinsicCategory.INTEGER: frozenset({1, 2, 4, 8}),
    IntrinsicCategory.REAL: frozenset({4, 8}),
    IntrinsicCategory.LOGICAL: frozenset({1, 2, 4, 8}),
    IntrinsicCategory.COMPLEX: frozenset({4, 8}),
    IntrinsicCategory.CHARACTER: frozenset({KIND_CHARACTER, 4}),
}

_CONST_VALUE = int | float | bool | str | complex


def _collect_node_ref_names(
    builder: SemanticBuilder,
    node_id: NodeID,
    out: set[str],
    seen: set[NodeID] | None = None,
) -> None:
    if seen is None:
        seen = set()
    if node_id in seen or not builder.has_source_node(node_id):
        return
    seen.add(node_id)
    node = builder.source_node(node_id)
    if node.kind is SourceNodeKind.DESIGNATOR:
        name = source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        if name:
            out.add(name.strip().lower())
        return

    def visit_val(val: object) -> None:
        if isinstance(val, SourceChild):
            _collect_node_ref_names(builder, val.node_id, out, seen)
        elif isinstance(val, SourceActual):
            visit_val(val.value)
        elif hasattr(val, "expression_node") and isinstance(getattr(val, "expression_node"), NodeID):
            _collect_node_ref_names(builder, getattr(val, "expression_node"), out, seen)
        elif isinstance(val, SourceLiteralKindSyntax):
            if (
                val.form is SourceLiteralKindForm.NAMED
                and isinstance(val.name, SourceNameSyntax)
            ):
                out.add(val.name.spelling.strip().lower())
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for sub in alt.items:
                    visit_val(sub)
        elif isinstance(val, SourceFieldValueChoice):
            for val_alt in val.alternatives:
                visit_val(val_alt.value)
        elif hasattr(val, "entries") and isinstance(getattr(val, "entries"), tuple):
            for entry in getattr(val, "entries"):
                if hasattr(entry, "value"):
                    visit_val(getattr(entry, "value"))
        elif hasattr(val, "items") and isinstance(getattr(val, "items"), tuple):
            for sub in getattr(val, "items"):
                visit_val(sub)
        elif hasattr(val, "expression"):
            visit_val(getattr(val, "expression"))

    for fld in node.fields:
        for item in fld.items:
            visit_val(item)


def _eval_literal_value(node: SourceNode) -> tuple[_CONST_VALUE | None, str]:
    val_item = source_single_field(node, "value")
    lit_type = source_scalar_str(node, "lit_type").strip().upper()
    if not isinstance(val_item, SourceScalarValue):
        return None, lit_type
    raw = val_item.value
    if lit_type == "LOGICAL":
        return bool(raw), lit_type
    if lit_type in ("DOUBLE", "DOUBLE PRECISION", "REAL"):
        if isinstance(raw, str):
            norm = raw.replace("d", "e").replace("D", "E")
            return float(norm), lit_type
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return float(raw), lit_type
        return None, lit_type
    if lit_type in ("CHARACTER", "STRING"):
        if isinstance(raw, str):
            payload = character_literal_payload(raw)
            return (payload if payload is not None else raw), lit_type
        return str(raw), lit_type
    if lit_type == "INTEGER":
        if isinstance(raw, int) and not isinstance(raw, bool):
            return raw, lit_type
        if isinstance(raw, str):
            return int(raw), lit_type
    return None, lit_type


def _intrinsic_category(var_type: str) -> IntrinsicCategory:
    vt = var_type.strip().upper()
    if vt == "INTEGER":
        return IntrinsicCategory.INTEGER
    if vt in ("REAL", "DOUBLE PRECISION", "DOUBLE"):
        return IntrinsicCategory.REAL
    if vt in ("COMPLEX", "DOUBLE COMPLEX", "DOUBLE_COMPLEX"):
        return IntrinsicCategory.COMPLEX
    if vt in ("CHARACTER", "STRING"):
        return IntrinsicCategory.CHARACTER
    return IntrinsicCategory.LOGICAL


def _make_intrinsic_type(
    category: IntrinsicCategory,
    kind_val: int | None,
    char_len_val: int | None = None,
) -> IntrinsicTypeExpr:
    selector = (
        ExplicitKind(IntegerLiteral(kind_val, DefaultKind()))
        if kind_val is not None and kind_val > 0
        else DefaultKind()
    )
    if category is IntrinsicCategory.CHARACTER:
        if char_len_val is not None and char_len_val >= 0:
            char_len: DefaultCharacterLength | ExplicitCharacterLength | NoCharacterLength = (
                ExplicitCharacterLength(IntegerLiteral(char_len_val, DefaultKind()))
            )
        else:
            char_len = DefaultCharacterLength()
    else:
        char_len = NoCharacterLength()
    return IntrinsicTypeExpr(category=category, kind=selector, character_length=char_len)


def _is_numeric(cat: IntrinsicCategory) -> bool:
    return cat in (
        IntrinsicCategory.INTEGER,
        IntrinsicCategory.REAL,
        IntrinsicCategory.COMPLEX,
    )


def _char_len_value(texpr: IntrinsicTypeExpr) -> int | None:
    if (
        isinstance(texpr.character_length, ExplicitCharacterLength)
        and isinstance(texpr.character_length.expression, IntegerLiteral)
    ):
        return texpr.character_length.expression.value
    return None


def _effective_width(texpr: IntrinsicTypeExpr, int_w: int, real_w: int) -> int:
    if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral):
        return texpr.kind.expression.value
    if texpr.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
        return real_w
    if texpr.category is IntrinsicCategory.CHARACTER:
        return KIND_CHARACTER
    return int_w


def _promote_numeric(
    left: IntrinsicTypeExpr, right: IntrinsicTypeExpr, int_w: int, real_w: int
) -> IntrinsicTypeExpr | None:
    if not _is_numeric(left.category) or not _is_numeric(right.category):
        return None
    lw = _effective_width(left, int_w, real_w)
    rw = _effective_width(right, int_w, real_w)
    if left.category is IntrinsicCategory.COMPLEX or right.category is IntrinsicCategory.COMPLEX:
        if left.category is IntrinsicCategory.COMPLEX and right.category is IntrinsicCategory.COMPLEX:
            if isinstance(left.kind, DefaultKind) and isinstance(right.kind, DefaultKind):
                return _make_intrinsic_type(IntrinsicCategory.COMPLEX, None)
            return _make_intrinsic_type(IntrinsicCategory.COMPLEX, max(lw, rw))
        if left.category is IntrinsicCategory.COMPLEX:
            c_side, o_side, cw, ow = left, right, lw, rw
        else:
            c_side, o_side, cw, ow = right, left, rw, lw
        if o_side.category is IntrinsicCategory.INTEGER:
            return c_side
        if isinstance(c_side.kind, DefaultKind) and isinstance(o_side.kind, DefaultKind):
            return _make_intrinsic_type(IntrinsicCategory.COMPLEX, None)
        return _make_intrinsic_type(IntrinsicCategory.COMPLEX, max(cw, ow))
    if left.category is IntrinsicCategory.REAL or right.category is IntrinsicCategory.REAL:
        res_w = max(lw if left.category is IntrinsicCategory.REAL else real_w,
                    rw if right.category is IntrinsicCategory.REAL else real_w)
        if left.category is IntrinsicCategory.REAL and isinstance(left.kind, DefaultKind) and right.category is IntrinsicCategory.INTEGER:
            return left
        if right.category is IntrinsicCategory.REAL and isinstance(right.kind, DefaultKind) and left.category is IntrinsicCategory.INTEGER:
            return right
        return _make_intrinsic_type(IntrinsicCategory.REAL, res_w)
    if isinstance(left.kind, DefaultKind) and isinstance(right.kind, DefaultKind):
        return _make_intrinsic_type(IntrinsicCategory.INTEGER, None)
    return _make_intrinsic_type(IntrinsicCategory.INTEGER, max(lw, rw))


def _apply_unary_const(op: str, val: _CONST_VALUE) -> _CONST_VALUE | None:
    if op == "+":
        return +val if isinstance(val, (int, float, complex)) and not isinstance(val, bool) else None
    if op == "-":
        return -val if isinstance(val, (int, float, complex)) and not isinstance(val, bool) else None
    if op == ".NOT.":
        return (not val) if isinstance(val, bool) else None
    return None


def _apply_binary_const(op: str, lv: _CONST_VALUE, rv: _CONST_VALUE) -> _CONST_VALUE | None:
    if op == "//":
        if isinstance(lv, str) and isinstance(rv, str):
            return lv + rv
        return None
    if isinstance(lv, str) or isinstance(rv, str):
        if not (isinstance(lv, str) and isinstance(rv, str)):
            return None
        width = max(len(lv), len(rv))
        lp = lv.ljust(width)
        rp = rv.ljust(width)
        if op in ("==", ".EQ."):
            return lp == rp
        if op in ("/=", ".NE."):
            return lp != rp
        if op in ("<", ".LT."):
            return lp < rp
        if op in ("<=", ".LE."):
            return lp <= rp
        if op in (">", ".GT."):
            return lp > rp
        if op in (">=", ".GE."):
            return lp >= rp
        return None
    if op in (".AND.", ".OR.", ".EQV.", ".NEQV."):
        if not (isinstance(lv, bool) and isinstance(rv, bool)):
            return None
        if op == ".AND.":
            return lv and rv
        if op == ".OR.":
            return lv or rv
        if op == ".EQV.":
            return lv == rv
        return lv != rv
    if isinstance(lv, bool) or isinstance(rv, bool):
        return None
    if isinstance(lv, complex) or isinstance(rv, complex):
        clv = complex(lv)
        crv = complex(rv)
        try:
            if op == "+":
                return clv + crv
            if op == "-":
                return clv - crv
            if op == "*":
                return clv * crv
            if op == "/":
                return (clv / crv) if crv != 0 else None
            if op == "**":
                return clv ** crv
            if op in ("==", ".EQ."):
                return clv == crv
            if op in ("/=", ".NE."):
                return clv != crv
        except (ZeroDivisionError, OverflowError, ValueError):
            return None
        return None
    try:
        if op == "+":
            return lv + rv
        if op == "-":
            return lv - rv
        if op == "*":
            return lv * rv
        if op == "/":
            if rv == 0:
                return None
            if isinstance(lv, int) and isinstance(rv, int):
                quotient = abs(lv) // abs(rv)
                return -quotient if (lv < 0) != (rv < 0) else quotient
            return lv / rv
        if op == "**":
            return lv ** rv
    except (ZeroDivisionError, OverflowError, ValueError):
        return None
    if op in ("==", ".EQ."):
        return lv == rv
    if op in ("/=", ".NE."):
        return lv != rv
    if op in ("<", ".LT."):
        return lv < rv
    if op in ("<=", ".LE."):
        return lv <= rv
    if op in (">", ".GT."):
        return lv > rv
    if op in (">=", ".GE."):
        return lv >= rv
    return None


def _extract_call_actuals(node: SourceNode) -> list[tuple[str | None, NodeID]]:
    actuals: list[tuple[str | None, NodeID]] = []

    def collect(item: object) -> None:
        if isinstance(item, SourceActual):
            kw = (
                item.keyword.spelling.strip().lower()
                if isinstance(item.keyword, ActualKeywordToken)
                else None
            )
            val = item.value
            if hasattr(val, "expression_node") and isinstance(getattr(val, "expression_node"), NodeID):
                actuals.append((kw, getattr(val, "expression_node")))
        elif isinstance(item, SourceSequenceValue):
            for sub in item.items:
                collect(sub)
        elif isinstance(item, SourceChild):
            actuals.append((None, item.node_id))

    for fld_item in source_field(node, "actuals"):
        collect(fld_item)
    return actuals


def _bind_intrinsic_args(
    actuals: list[tuple[str | None, NodeID]],
    param_names: tuple[str, ...],
) -> tuple[dict[str, NodeID], list[NodeID]]:
    bound: dict[str, NodeID] = {}
    extra: list[NodeID] = []
    pos = 0
    for kw, nid in actuals:
        if kw is not None:
            bound[kw] = nid
        else:
            while pos < len(param_names) and param_names[pos] in bound:
                pos += 1
            if pos < len(param_names):
                bound[param_names[pos]] = nid
                pos += 1
            else:
                extra.append(nid)
    return bound, extra


def _unique_const_if_covered(
    arena: GuardArena,
    domain: GuardID,
    cases: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]],
) -> _CONST_VALUE | None:
    if not cases:
        return None
    covered = arena.or_(*(g for g, _v, _p in cases))
    if arena.implies(domain, covered) is not Proof.YES:
        return None
    first = cases[0][1]
    if all(type(val) is type(first) and val == first for _g, val, _p in cases):
        return first
    return None


class SemanticSolvePass(Pass):
    """Solve parameter constants, guarded types, expression facts, and BoundReferences."""

    name = "semantic-solve"
    description = "Solve SCC-ordered parameters, guarded scalar types, and reference bindings"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "collection_ready"}
    produces = {"solved_program"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "semantic-solve missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        if builder.unsupported_constructs():
            for err in builder.unsupported_constructs():
                dc.error("E_UNSUP", str(err))
            ctx.solved_program = StageToken("semantic-solve", self.name, ())
            return PassResult.failure(dc, partial_output=input_data)
        for ub in builder.unbound_references():
            dc.error("E_UNBOUND", str(ub))

        arena: GuardArena = builder.guard_arena()
        int_w = int(ctx.int_width)
        real_w = int(ctx.real_width)

        decls_by_key = builder.scope_decls_by_key()
        arms_by_entity: dict[EntityID, list[CollectedDeclArm]] = {}
        param_entities_by_key: dict[tuple[ScopeID, str], EntityID] = {}
        for (scope_id, name), arms in decls_by_key.items():
            eid = arms[0].entity_id
            arms_by_entity[eid] = list(arms)
            if any(arm.is_parameter for arm in arms):
                param_entities_by_key[(scope_id, name)] = eid
                builder.get_or_create_cell(CellKey(eid, "R2", "param_value"))

        def _expand_dep_names(scope_id: ScopeID, names: set[str]) -> set[str]:
            visited_names: set[str] = set()
            pending = list(names)
            while pending:
                dname = pending.pop()
                if dname in visited_names:
                    continue
                visited_names.add(dname)
                if (scope_id, dname) in decls_by_key and (scope_id, dname) not in param_entities_by_key:
                    for d_arm in decls_by_key[(scope_id, dname)]:
                        if d_arm.kind_selector_node is not None:
                            sub_refs: set[str] = set()
                            _collect_node_ref_names(builder, d_arm.kind_selector_node, sub_refs)
                            pending.extend(sub_refs)
                        if d_arm.kind_name:
                            pending.append(d_arm.kind_name)
                        if d_arm.char_len_name:
                            pending.append(d_arm.char_len_name)
                        if d_arm.char_len_expr_node is not None:
                            sub_refs2: set[str] = set()
                            _collect_node_ref_names(builder, d_arm.char_len_expr_node, sub_refs2)
                            pending.extend(sub_refs2)
            return visited_names

        for (scope_id, _name), eid in param_entities_by_key.items():
            raw_deps: set[str] = set()
            for arm in arms_by_entity[eid]:
                if arm.initializer_node is not None:
                    _collect_node_ref_names(builder, arm.initializer_node, raw_deps)
                if arm.kind_selector_node is not None:
                    _collect_node_ref_names(builder, arm.kind_selector_node, raw_deps)
                if arm.kind_name:
                    raw_deps.add(arm.kind_name)
                if arm.char_len_name:
                    raw_deps.add(arm.char_len_name)
                if arm.char_len_expr_node is not None:
                    _collect_node_ref_names(builder, arm.char_len_expr_node, raw_deps)
            for dep_name in _expand_dep_names(scope_id, raw_deps):
                dep_eid = param_entities_by_key.get((scope_id, dep_name))
                if dep_eid is not None:
                    builder.add_dependency(
                        CellKey(eid, "R2", "param_value"),
                        CellKey(dep_eid, "R2", "param_value"),
                    )

        def _named_kind_cases(
            kname: str, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
            low = kname.strip().lower()
            dep_eid = param_entities_by_key.get((scope_id, low))
            if dep_eid is not None:
                pv = builder.param_value(dep_eid)
                if pv is None:
                    return []
                out_nk: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
                for case in pv.cases:
                    inter = arena.and_(active_guard, case.guard)
                    if (
                        arena.satisfiable(inter) is not Proof.NO
                        and isinstance(case.value, int)
                        and not isinstance(case.value, bool)
                    ):
                        out_nk.append((inter, case.value, case.provenance))
                return out_nk
            mod_k = intrinsic_module_kind(low)
            if mod_k is not None:
                return [(active_guard, mod_k, ())]
            return []

        def _literal_kind_cases(
            node: SourceNode, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, int | None, tuple[OriginID, ...]]]:
            lit_type = source_scalar_str(node, "lit_type").strip().upper()
            kind_syn = source_single_field(node, "kind_syntax")
            if (
                not isinstance(kind_syn, SourceLiteralKindSyntax)
                or kind_syn.form is SourceLiteralKindForm.NONE
            ) and lit_type in ("CHARACTER", "STRING"):
                kind_syn = source_single_field(node, "character_kind_prefix")
            if isinstance(kind_syn, SourceLiteralKindSyntax):
                if kind_syn.form is SourceLiteralKindForm.NUMERIC:
                    digits = (
                        kind_syn.spelling[1:]
                        if kind_syn.site is SourceLiteralKindSite.SUFFIX
                        else kind_syn.spelling[:-1]
                    )
                    if digits.isdigit():
                        return [(active_guard, int(digits), (node.origin,))]
                elif (
                    kind_syn.form is SourceLiteralKindForm.NAMED
                    and isinstance(kind_syn.name, SourceNameSyntax)
                ):
                    nk = _named_kind_cases(kind_syn.name.spelling, scope_id, active_guard)
                    return [(g, v, (*p, node.origin)) for g, v, p in nk]
            if lit_type in ("DOUBLE", "DOUBLE PRECISION", "DOUBLE_COMPLEX"):
                return [(active_guard, KIND_DOUBLE, (node.origin,))]
            if lit_type == "COMPLEX":
                comp_nodes = [
                    it.node_id for it in source_field(node, "value") if isinstance(it, SourceChild)
                ]
                if len(comp_nodes) == 2:
                    t0 = _infer_expr_type_under_guard(comp_nodes[0], scope_id, active_guard)
                    t1 = _infer_expr_type_under_guard(comp_nodes[1], scope_id, active_guard)
                    out_c: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
                    for g0, ty0, p0 in t0:
                        for g1, ty1, p1 in t1:
                            inter = arena.and_(g0, g1)
                            if arena.satisfiable(inter) is Proof.NO:
                                continue
                            w0 = (
                                _effective_width(ty0, int_w, real_w)
                                if ty0.category is IntrinsicCategory.REAL
                                else real_w
                            )
                            w1 = (
                                _effective_width(ty1, int_w, real_w)
                                if ty1.category is IntrinsicCategory.REAL
                                else real_w
                            )
                            is_def = (
                                (ty0.category is IntrinsicCategory.INTEGER or isinstance(ty0.kind, DefaultKind))
                                and (ty1.category is IntrinsicCategory.INTEGER or isinstance(ty1.kind, DefaultKind))
                            )
                            out_c.append((inter, None if is_def else max(w0, w1), (*p0, *p1, node.origin)))
                    return out_c
            return [(active_guard, None, (node.origin,))]

        def _resolve_arm_kind_cases(
            arm: CollectedDeclArm, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, int | None, tuple[OriginID, ...]]]:
            inter = arena.and_(active_guard, arm.guard)
            if arena.satisfiable(inter) is Proof.NO:
                return []
            if arm.var_type in ("DOUBLE PRECISION", "DOUBLE COMPLEX"):
                return [(inter, KIND_DOUBLE, (arm.origin,))]
            if arm.kind_selector_node is not None:
                kvals = eval_const_under_guard(arm.kind_selector_node, scope_id, inter)
                out_ak: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
                for kg, kv, kprov in kvals:
                    if isinstance(kv, int) and not isinstance(kv, bool):
                        out_ak.append((kg, kv, (*kprov, arm.origin)))
                return out_ak
            if arm.kind_name:
                nk = _named_kind_cases(arm.kind_name, scope_id, inter)
                return [(kg, kv, (*kprov, arm.origin)) for kg, kv, kprov in nk]
            if arm.kind_selector_token.isdigit():
                return [(inter, int(arm.kind_selector_token), (arm.origin,))]
            if arm.kind_value > 0:
                return [(inter, arm.kind_value, (arm.origin,))]
            return [(inter, None, (arm.origin,))]

        def _resolve_arm_char_len_cases(
            arm: CollectedDeclArm, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
            inter = arena.and_(active_guard, arm.guard)
            if arena.satisfiable(inter) is Proof.NO:
                return []
            if arm.char_len_is_assumed:
                pv = builder.param_value(arm.entity_id)
                if pv is None:
                    return []
                out_al: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
                for pc in pv.cases:
                    ig = arena.and_(inter, pc.guard)
                    if arena.satisfiable(ig) is not Proof.NO and isinstance(pc.value, str):
                        out_al.append((ig, len(pc.value), (*pc.provenance, arm.origin)))
                return out_al
            if arm.char_len_expr_node is not None:
                lvals = eval_const_under_guard(arm.char_len_expr_node, scope_id, inter)
                out_el: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
                for lg, lv, lprov in lvals:
                    if isinstance(lv, int) and not isinstance(lv, bool):
                        out_el.append((lg, max(0, lv), (*lprov, arm.origin)))
                return out_el
            if arm.char_len_name:
                if arm.char_len_inquiry:
                    t_arms = decls_by_key.get((scope_id, arm.char_len_name), ())
                    out_il: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
                    for ta in t_arms:
                        for tg, tl, tprov in _resolve_arm_char_len_cases(ta, scope_id, inter):
                            out_il.append((tg, tl, (*tprov, arm.origin)))
                    return out_il
                dep_eid = param_entities_by_key.get((scope_id, arm.char_len_name))
                if dep_eid is not None:
                    pv = builder.param_value(dep_eid)
                    if pv is not None:
                        out_nl: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
                        for pc in pv.cases:
                            ig = arena.and_(inter, pc.guard)
                            if (
                                arena.satisfiable(ig) is not Proof.NO
                                and isinstance(pc.value, int)
                                and not isinstance(pc.value, bool)
                            ):
                                out_nl.append((ig, max(0, pc.value), (*pc.provenance, arm.origin)))
                        return out_nl
                return []
            if arm.char_len_value > 0:
                return [(inter, arm.char_len_value, (arm.origin,))]
            return [(inter, 1, (arm.origin,))]

        def _infer_expr_type_under_guard(
            node_id: NodeID, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
            if arena.satisfiable(active_guard) is Proof.NO or not builder.has_source_node(node_id):
                return []
            node = builder.source_node(node_id)
            st = node.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Literal":
                lit_type = source_scalar_str(node, "lit_type").strip().upper()
                cat = _intrinsic_category(lit_type)
                clen: int | None = None
                if cat is IntrinsicCategory.CHARACTER:
                    lval, _ = _eval_literal_value(node)
                    clen = len(lval) if isinstance(lval, str) else None
                return [
                    (kg, _make_intrinsic_type(cat, kw, clen), kprov)
                    for kg, kw, kprov in _literal_kind_cases(node, scope_id, active_guard)
                ]
            if tag == "Identifier":
                raw = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
                arms = decls_by_key.get((scope_id, raw), ())
                out_id: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for arm in arms:
                    cat = _intrinsic_category(arm.var_type)
                    kcases = _resolve_arm_kind_cases(arm, scope_id, active_guard)
                    if cat is IntrinsicCategory.CHARACTER:
                        lcases = _resolve_arm_char_len_cases(arm, scope_id, active_guard)
                        for kg, kw, kp in kcases:
                            for lg, lw, lp in lcases:
                                ig = arena.and_(kg, lg)
                                if arena.satisfiable(ig) is not Proof.NO:
                                    out_id.append((ig, _make_intrinsic_type(cat, kw, lw), (*kp, *lp, node.origin)))
                    else:
                        for kg, kw, kp in kcases:
                            out_id.append((kg, _make_intrinsic_type(cat, kw), (*kp, node.origin)))
                return out_id
            if tag == "UnaryOp":
                op_child = source_single_field(node, "operand")
                if isinstance(op_child, SourceChild):
                    return _infer_expr_type_under_guard(op_child.node_id, scope_id, active_guard)
                return []
            if tag == "BinaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                lc = source_single_field(node, "left")
                rc = source_single_field(node, "right")
                if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                    return []
                lts = _infer_expr_type_under_guard(lc.node_id, scope_id, active_guard)
                rts = _infer_expr_type_under_guard(rc.node_id, scope_id, active_guard)
                out_bt: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for lg, lt, lp in lts:
                    for rg, rt, rp in rts:
                        ig = arena.and_(lg, rg)
                        if arena.satisfiable(ig) is Proof.NO:
                            continue
                        res_t: IntrinsicTypeExpr | None = None
                        if op == "//":
                            if lt.category is IntrinsicCategory.CHARACTER and rt.category is IntrinsicCategory.CHARACTER:
                                ll = _char_len_value(lt)
                                rl = _char_len_value(rt)
                                res_t = _make_intrinsic_type(
                                    IntrinsicCategory.CHARACTER,
                                    None,
                                    (ll + rl) if (ll is not None and rl is not None) else None,
                                )
                        elif op in ("+", "-", "*", "/", "**"):
                            res_t = _promote_numeric(lt, rt, int_w, real_w)
                        else:
                            res_t = _make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                        if res_t is not None:
                            out_bt.append((ig, res_t, (*lp, *rp, node.origin)))
                return out_bt
            if tag == "FunctionCall":
                solved = builder.solved_expr(node_id)
                if solved is not None:
                    return [(active_guard, solved.type_expr, (node.origin,))]
                fn_name = (
                    source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
                ).strip().upper()
                actuals = _extract_call_actuals(node)
                return _infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
            return []

        def _infer_call_type_cases(
            fn_name: str,
            actuals: list[tuple[str | None, NodeID]],
            scope_id: ScopeID,
            active_guard: GuardID,
            origin: OriginID,
        ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
            if fn_name in (
                "KIND",
                "SELECTED_INT_KIND",
                "SELECTED_REAL_KIND",
                "SELECTED_CHAR_KIND",
                "INDEX",
                "SCAN",
                "VERIFY",
                "BIT_SIZE",
                "DIGITS",
                "PRECISION",
                "RANGE",
                "RADIX",
                "MINEXPONENT",
                "MAXEXPONENT",
                "IFIX",
                "IDINT",
            ):
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
            if fn_name in ("LEN", "LEN_TRIM", "ICHAR", "IACHAR", "INT", "FLOOR", "CEILING", "NINT"):
                bound, _ = _bind_intrinsic_args(actuals, ("x", "kind"))
                if "kind" in bound:
                    kvals = eval_const_under_guard(bound["kind"], scope_id, active_guard)
                    return [
                        (kg, _make_intrinsic_type(IntrinsicCategory.INTEGER, kv), (*kp, origin))
                        for kg, kv, kp in kvals
                        if isinstance(kv, int) and not isinstance(kv, bool)
                    ]
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
            if fn_name in ("CHAR", "ACHAR", "NEW_LINE"):
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.CHARACTER, None, 1), (origin,))]
            if fn_name in ("TRIM", "ADJUSTL", "ADJUSTR", "REPEAT"):
                bound, _ = _bind_intrinsic_args(actuals, ("string", "ncopies"))
                if fn_name == "REPEAT" and "string" in bound and "ncopies" in bound:
                    sc = eval_const_under_guard(bound["string"], scope_id, active_guard)
                    nc = eval_const_under_guard(bound["ncopies"], scope_id, active_guard)
                    if sc and nc:
                        out_rep: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                        for sg, sv, sp in sc:
                            for ng, nv, np in nc:
                                ig = arena.and_(sg, ng)
                                if (
                                    arena.satisfiable(ig) is not Proof.NO
                                    and isinstance(sv, str)
                                    and isinstance(nv, int)
                                    and not isinstance(nv, bool)
                                ):
                                    out_rep.append((
                                        ig,
                                        _make_intrinsic_type(IntrinsicCategory.CHARACTER, None, len(sv) * max(0, nv)),
                                        (*sp, *np, origin),
                                    ))
                        if out_rep:
                            return out_rep
                if "string" in bound:
                    return _infer_expr_type_under_guard(bound["string"], scope_id, active_guard)
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.CHARACTER, None), (origin,))]
            if fn_name == "DBLE" or fn_name == "DPROD":
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.REAL, KIND_DOUBLE), (origin,))]
            if fn_name == "SNGL":
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.REAL, 4), (origin,))]
            if fn_name in ("REAL", "FLOAT"):
                bound, _ = _bind_intrinsic_args(actuals, ("a", "kind"))
                if "kind" in bound:
                    kvals = eval_const_under_guard(bound["kind"], scope_id, active_guard)
                    return [
                        (kg, _make_intrinsic_type(IntrinsicCategory.REAL, kv), (*kp, origin))
                        for kg, kv, kp in kvals
                        if isinstance(kv, int) and not isinstance(kv, bool)
                    ]
                if "a" in bound and fn_name == "REAL":
                    acases = _infer_expr_type_under_guard(bound["a"], scope_id, active_guard)
                    out_rl: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                    for ag, at, ap in acases:
                        if at.category is IntrinsicCategory.COMPLEX:
                            kw = _effective_width(at, int_w, real_w)
                            is_def = isinstance(at.kind, DefaultKind)
                            out_rl.append((ag, _make_intrinsic_type(IntrinsicCategory.REAL, None if is_def else kw), (*ap, origin)))
                        else:
                            out_rl.append((ag, _make_intrinsic_type(IntrinsicCategory.REAL, None), (*ap, origin)))
                    if out_rl:
                        return out_rl
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
            if fn_name == "DCMPLX":
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.COMPLEX, KIND_DOUBLE), (origin,))]
            if fn_name == "CMPLX":
                bound, _ = _bind_intrinsic_args(actuals, ("x", "y", "kind"))
                if "kind" in bound:
                    kvals = eval_const_under_guard(bound["kind"], scope_id, active_guard)
                    return [
                        (kg, _make_intrinsic_type(IntrinsicCategory.COMPLEX, kv), (*kp, origin))
                        for kg, kv, kp in kvals
                        if isinstance(kv, int) and not isinstance(kv, bool)
                    ]
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
            if fn_name in ("AIMAG", "DIMAG"):
                if actuals:
                    acases = _infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                    return [
                        (
                            ag,
                            _make_intrinsic_type(
                                IntrinsicCategory.REAL,
                                KIND_DOUBLE if fn_name == "DIMAG" else (None if isinstance(at.kind, DefaultKind) else _effective_width(at, int_w, real_w)),
                            ),
                            (*ap, origin),
                        )
                        for ag, at, ap in acases
                    ]
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
            if fn_name in ("CONJG", "DCONJG"):
                if fn_name == "DCONJG":
                    return [(active_guard, _make_intrinsic_type(IntrinsicCategory.COMPLEX, KIND_DOUBLE), (origin,))]
                if actuals:
                    return _infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
            if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS"):
                if fn_name == "IABS":
                    return [(active_guard, _make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
                if fn_name in ("DABS", "CDABS"):
                    return [(active_guard, _make_intrinsic_type(IntrinsicCategory.REAL, KIND_DOUBLE), (origin,))]
                if fn_name == "CABS":
                    return [(active_guard, _make_intrinsic_type(IntrinsicCategory.REAL, 4), (origin,))]
                if actuals:
                    acases = _infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                    return [
                        (
                            ag,
                            (
                                _make_intrinsic_type(
                                    IntrinsicCategory.REAL,
                                    None if isinstance(at.kind, DefaultKind) else _effective_width(at, int_w, real_w),
                                )
                                if at.category is IntrinsicCategory.COMPLEX
                                else at
                            ),
                            (*ap, origin),
                        )
                        for ag, at, ap in acases
                    ]
                return []
            if fn_name == "BTEST":
                return [(active_guard, _make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (origin,))]
            if fn_name in ("MIN", "MAX", "MOD", "MODULO", "SIGN", "DIM", "MERGE"):
                arg_nodes = [
                    a[1] for a in (actuals[:2] if fn_name == "MERGE" else actuals)
                ]
                if not arg_nodes:
                    return []
                cur = _infer_expr_type_under_guard(arg_nodes[0], scope_id, active_guard)
                for nxt in arg_nodes[1:]:
                    next_types = _infer_expr_type_under_guard(nxt, scope_id, active_guard)
                    merged: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                    for cur_g, cur_t, cur_p in cur:
                        for nxt_g, nxt_t, nxt_p in next_types:
                            ig = arena.and_(cur_g, nxt_g)
                            if arena.satisfiable(ig) is Proof.NO:
                                continue
                            if cur_t.category is IntrinsicCategory.CHARACTER and nxt_t.category is IntrinsicCategory.CHARACTER:
                                ll = _char_len_value(cur_t)
                                rl = _char_len_value(nxt_t)
                                merged.append((
                                    ig,
                                    _make_intrinsic_type(
                                        IntrinsicCategory.CHARACTER,
                                        None,
                                        max(ll, rl) if (ll is not None and rl is not None) else None,
                                    ),
                                    (*cur_p, *nxt_p, origin),
                                ))
                            elif cur_t.category is IntrinsicCategory.LOGICAL and nxt_t.category is IntrinsicCategory.LOGICAL and fn_name == "MERGE":
                                merged.append((ig, cur_t, (*cur_p, *nxt_p, origin)))
                            else:
                                pt = _promote_numeric(cur_t, nxt_t, int_w, real_w)
                                if pt is not None:
                                    merged.append((ig, pt, (*cur_p, *nxt_p, origin)))
                    cur = merged
                return cur
            if actuals:
                return _infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
            return []

        def _cross_eval(
            nodes: tuple[NodeID, ...],
            scope_id: ScopeID,
            active_guard: GuardID,
        ) -> list[tuple[GuardID, tuple[_CONST_VALUE, ...], tuple[OriginID, ...]]]:
            combos: list[tuple[GuardID, tuple[_CONST_VALUE, ...], tuple[OriginID, ...]]] = [
                (active_guard, (), ())
            ]
            for nid in nodes:
                vcases = eval_const_under_guard(nid, scope_id, active_guard)
                nxt: list[tuple[GuardID, tuple[_CONST_VALUE, ...], tuple[OriginID, ...]]] = []
                for cg, cvals, cprov in combos:
                    for vg, vval, vprov in vcases:
                        ig = arena.and_(cg, vg)
                        if arena.satisfiable(ig) is not Proof.NO:
                            nxt.append((ig, (*cvals, vval), (*cprov, *vprov)))
                combos = nxt
                if not combos:
                    break
            return combos

        def _eval_intrinsic_call(
            node: SourceNode,
            scope_id: ScopeID,
            active_guard: GuardID,
        ) -> list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]]:
            fn_name = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip().upper()
            actuals = _extract_call_actuals(node)
            if fn_name == "KIND":
                if len(actuals) != 1:
                    return []
                tcases = _infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                return [
                    (tg, _effective_width(tt, int_w, real_w), (*tp, node.origin))
                    for tg, tt, tp in tcases
                ]
            if fn_name == "BIT_SIZE":
                if len(actuals) != 1:
                    return []
                tcases = _infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                return [
                    (tg, _effective_width(tt, int_w, real_w) * 8, (*tp, node.origin))
                    for tg, tt, tp in tcases
                    if tt.category is IntrinsicCategory.INTEGER
                ]
            if fn_name in (
                "HUGE",
                "TINY",
                "EPSILON",
                "DIGITS",
                "PRECISION",
                "RANGE",
                "RADIX",
                "MINEXPONENT",
                "MAXEXPONENT",
            ):
                if len(actuals) != 1:
                    return []
                tcases = _infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                out_m: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for tg, tt, tp in tcases:
                    w = _effective_width(tt, int_w, real_w)
                    mkey = (
                        default_int_type_name(w)
                        if tt.category is IntrinsicCategory.INTEGER
                        else default_real_type_name(w)
                        if tt.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX)
                        and (tt.category is IntrinsicCategory.REAL or fn_name in ("PRECISION", "RANGE", "RADIX"))
                        else ""
                    )
                    model = _MODEL_BY_TYPE.get(mkey)
                    if model is not None and fn_name in model:
                        out_m.append((tg, model[fn_name], (*tp, node.origin)))
                return out_m
            if fn_name == "SELECTED_INT_KIND":
                bound, _ = _bind_intrinsic_args(actuals, ("r",))
                if "r" not in bound:
                    return []
                out_si: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (rv,), cp in _cross_eval((bound["r"],), scope_id, active_guard):
                    if isinstance(rv, int) and not isinstance(rv, bool):
                        res = select_kind_from_precision("SELECTED_INT_KIND", rv)
                        if res is not None:
                            out_si.append((cg, res, (*cp, node.origin)))
                return out_si
            if fn_name == "SELECTED_REAL_KIND":
                bound, _ = _bind_intrinsic_args(actuals, ("p", "r", "radix"))
                if not any(k in bound for k in ("p", "r", "radix")):
                    return []
                ordered_keys = [k for k in ("p", "r", "radix") if k in bound]
                nodes = tuple(bound[k] for k in ordered_keys)
                out_sr: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, vals, cp in _cross_eval(nodes, scope_id, active_guard):
                    int_kw: dict[str, int] = {}
                    bad_sr = False
                    for key_k, val_v in zip(ordered_keys, vals):
                        if not isinstance(val_v, int) or isinstance(val_v, bool):
                            bad_sr = True
                            break
                        int_kw[key_k] = val_v
                    if bad_sr:
                        continue
                    rad = int_kw.get("radix")
                    if rad is not None and rad != 2:
                        out_sr.append((cg, -5, (*cp, node.origin)))
                        continue
                    p_arg = int_kw.get("p", 0)
                    r_arg = int_kw.get("r")
                    res = select_kind_from_precision("SELECTED_REAL_KIND", p_arg, r_arg)
                    if res is not None:
                        out_sr.append((cg, res, (*cp, node.origin)))
                return out_sr
            if fn_name == "SELECTED_CHAR_KIND":
                bound, _ = _bind_intrinsic_args(actuals, ("name",))
                if "name" not in bound:
                    return []
                out_sc: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (nv,), cp in _cross_eval((bound["name"],), scope_id, active_guard):
                    if isinstance(nv, str):
                        res = select_char_kind(nv)
                        if res is not None:
                            out_sc.append((cg, res, (*cp, node.origin)))
                return out_sc
            if fn_name == "LEN":
                bound, _ = _bind_intrinsic_args(actuals, ("string", "kind"))
                if "string" not in bound:
                    return []
                s_id = bound["string"]
                tcases = _infer_expr_type_under_guard(s_id, scope_id, active_guard)
                out_len: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for tg, tt, tp in tcases:
                    if tt.category is IntrinsicCategory.CHARACTER:
                        clen_v = _char_len_value(tt)
                        if clen_v is not None:
                            out_len.append((tg, clen_v, (*tp, node.origin)))
                if out_len:
                    return out_len
                for cg, (sv,), cp in _cross_eval((s_id,), scope_id, active_guard):
                    if isinstance(sv, str):
                        out_len.append((cg, len(sv), (*cp, node.origin)))
                return out_len
            if fn_name in ("LEN_TRIM", "TRIM"):
                bound, _ = _bind_intrinsic_args(actuals, ("string", "kind"))
                if "string" not in bound:
                    return []
                out_tr: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (sv,), cp in _cross_eval((bound["string"],), scope_id, active_guard):
                    if isinstance(sv, str):
                        trimmed = sv.rstrip(" ")
                        out_tr.append((
                            cg,
                            len(trimmed) if fn_name == "LEN_TRIM" else trimmed,
                            (*cp, node.origin),
                        ))
                return out_tr
            if fn_name == "REPEAT":
                bound, _ = _bind_intrinsic_args(actuals, ("string", "ncopies"))
                if "string" not in bound or "ncopies" not in bound:
                    return []
                out_rp: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (sv, nv), cp in _cross_eval(
                    (bound["string"], bound["ncopies"]), scope_id, active_guard
                ):
                    if isinstance(sv, str) and isinstance(nv, int) and not isinstance(nv, bool) and nv >= 0:
                        out_rp.append((cg, sv * nv, (*cp, node.origin)))
                return out_rp
            if fn_name in ("CHAR", "ACHAR"):
                bound, _ = _bind_intrinsic_args(actuals, ("i", "kind"))
                if "i" not in bound:
                    return []
                out_ch: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (iv,), cp in _cross_eval((bound["i"],), scope_id, active_guard):
                    if isinstance(iv, int) and not isinstance(iv, bool) and 0 <= iv <= 255:
                        out_ch.append((cg, chr(iv), (*cp, node.origin)))
                return out_ch
            if fn_name in ("ICHAR", "IACHAR"):
                bound, _ = _bind_intrinsic_args(actuals, ("c", "kind"))
                if "c" not in bound:
                    return []
                out_ic: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (cv,), cp in _cross_eval((bound["c"],), scope_id, active_guard):
                    if isinstance(cv, str) and cv:
                        out_ic.append((cg, ord(cv[0]), (*cp, node.origin)))
                return out_ic
            if fn_name == "NEW_LINE":
                return [(active_guard, "\n", (node.origin,))]
            if fn_name in ("INT", "IFIX", "IDINT", "REAL", "DBLE", "SNGL", "FLOAT"):
                bound, _ = _bind_intrinsic_args(actuals, ("a", "kind"))
                if "a" not in bound:
                    return []
                out_cv: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (av,), cp in _cross_eval((bound["a"],), scope_id, active_guard):
                    if isinstance(av, bool) or not isinstance(av, (int, float, complex)):
                        continue
                    scalar_real = av.real if isinstance(av, complex) else av
                    res_v: _CONST_VALUE = (
                        int(scalar_real) if fn_name in ("INT", "IFIX", "IDINT") else float(scalar_real)
                    )
                    out_cv.append((cg, res_v, (*cp, node.origin)))
                return out_cv
            if fn_name in ("CMPLX", "DCMPLX"):
                bound, _ = _bind_intrinsic_args(actuals, ("x", "y", "kind"))
                if "x" not in bound:
                    return []
                nodes = (bound["x"], bound["y"]) if "y" in bound else (bound["x"],)
                out_cx: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, vals, cp in _cross_eval(nodes, scope_id, active_guard):
                    xv = vals[0]
                    if isinstance(xv, bool) or not isinstance(xv, (int, float, complex)):
                        continue
                    if len(vals) == 2:
                        yv = vals[1]
                        if isinstance(yv, bool) or not isinstance(yv, (int, float)):
                            continue
                        if isinstance(xv, complex):
                            continue
                        out_cx.append((cg, complex(float(xv), float(yv)), (*cp, node.origin)))
                    else:
                        out_cx.append((cg, complex(xv), (*cp, node.origin)))
                return out_cx
            if fn_name in ("AIMAG", "DIMAG", "CONJG", "DCONJG"):
                if len(actuals) != 1:
                    return []
                out_ci: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (zv,), cp in _cross_eval((actuals[0][1],), scope_id, active_guard):
                    if isinstance(zv, complex):
                        res_z: _CONST_VALUE = (
                            float(zv.imag)
                            if fn_name in ("AIMAG", "DIMAG")
                            else complex(zv.real, -zv.imag)
                        )
                        out_ci.append((cg, res_z, (*cp, node.origin)))
                return out_ci
            if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS"):
                if len(actuals) != 1:
                    return []
                out_ab: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (av,), cp in _cross_eval((actuals[0][1],), scope_id, active_guard):
                    if isinstance(av, bool) or not isinstance(av, (int, float, complex)):
                        continue
                    out_ab.append((cg, abs(av), (*cp, node.origin)))
                return out_ab
            if fn_name in ("FLOOR", "CEILING", "NINT", "ANINT", "DNINT"):
                if not actuals:
                    return []
                out_rn: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (av,), cp in _cross_eval((actuals[0][1],), scope_id, active_guard):
                    if isinstance(av, bool) or not isinstance(av, (int, float)):
                        continue
                    x = float(av)
                    if fn_name == "FLOOR":
                        out_rn.append((cg, math.floor(x), (*cp, node.origin)))
                    elif fn_name == "CEILING":
                        out_rn.append((cg, math.ceil(x), (*cp, node.origin)))
                    else:
                        n = int(x + 0.5) if x >= 0 else int(x - 0.5)
                        out_rn.append((
                            cg,
                            float(n) if fn_name in ("ANINT", "DNINT") else n,
                            (*cp, node.origin),
                        ))
                return out_rn
            if fn_name in ("MOD", "MODULO", "SIGN", "DIM", "DPROD"):
                if len(actuals) != 2:
                    return []
                out_b2: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (lv, rv), cp in _cross_eval((actuals[0][1], actuals[1][1]), scope_id, active_guard):
                    if isinstance(lv, bool) or isinstance(rv, bool):
                        continue
                    if not (isinstance(lv, (int, float)) and isinstance(rv, (int, float))):
                        continue
                    if fn_name == "MOD":
                        if rv == 0:
                            continue
                        if isinstance(lv, int) and isinstance(rv, int):
                            q = abs(lv) // abs(rv)
                            t = -q if (lv < 0) != (rv < 0) else q
                            out_b2.append((cg, lv - t * rv, (*cp, node.origin)))
                        else:
                            out_b2.append((cg, math.fmod(float(lv), float(rv)), (*cp, node.origin)))
                    elif fn_name == "MODULO":
                        if rv == 0:
                            continue
                        if isinstance(lv, int) and isinstance(rv, int):
                            out_b2.append((cg, lv % rv, (*cp, node.origin)))
                        else:
                            fx, fy = float(lv), float(rv)
                            out_b2.append((cg, fx - math.floor(fx / fy) * fy, (*cp, node.origin)))
                    elif fn_name == "SIGN":
                        mag = abs(lv)
                        out_b2.append((cg, -mag if rv < 0 else mag, (*cp, node.origin)))
                    elif fn_name == "DIM":
                        diff = lv - rv
                        out_b2.append((cg, diff if diff > 0 else (0 if isinstance(diff, int) else 0.0), (*cp, node.origin)))
                    else:
                        out_b2.append((cg, float(lv) * float(rv), (*cp, node.origin)))
                return out_b2
            if fn_name in ("MIN", "MAX", "MIN0", "MAX0", "AMIN1", "AMAX1", "DMIN1", "DMAX1"):
                if len(actuals) < 2:
                    return []
                nodes = tuple(n for _k, n in actuals)
                out_mm: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, vals, cp in _cross_eval(nodes, scope_id, active_guard):
                    if all(isinstance(v, str) for v in vals) and fn_name in ("MIN", "MAX"):
                        svals = [str(v) for v in vals]
                        width = max(len(s) for s in svals)
                        best = (
                            min(svals, key=lambda s: s.ljust(width))
                            if fn_name == "MIN"
                            else max(svals, key=lambda s: s.ljust(width))
                        )
                        out_mm.append((cg, best.ljust(width), (*cp, node.origin)))
                    elif all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
                        nvals = [v for v in vals if isinstance(v, (int, float))]
                        has_flt = any(isinstance(v, float) for v in nvals)
                        picked = min(nvals) if "MIN" in fn_name else max(nvals)
                        out_mm.append((cg, float(picked) if has_flt else picked, (*cp, node.origin)))
                return out_mm
            if fn_name in ("IAND", "IOR", "IEOR", "ISHFT", "NOT"):
                nodes = tuple(n for _k, n in actuals)
                if not nodes:
                    return []
                tcases = _infer_expr_type_under_guard(nodes[0], scope_id, active_guard)
                bit_combos: list[tuple[GuardID, tuple[_CONST_VALUE, ...], int, tuple[OriginID, ...]]] = []
                for cg, vals, cp in _cross_eval(nodes, scope_id, active_guard):
                    for tg, tt, tp in tcases:
                        ig = arena.and_(cg, tg)
                        if arena.satisfiable(ig) is not Proof.NO:
                            bit_combos.append((
                                ig,
                                vals,
                                _effective_width(tt, int_w, real_w) * 8,
                                (*cp, *tp),
                            ))
                out_bit: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for ig, vals, bits, prov in bit_combos:
                    bit_ints = [
                        v for v in vals if isinstance(v, int) and not isinstance(v, bool)
                    ]
                    if len(bit_ints) != len(vals):
                        continue
                    mask = (1 << bits) - 1
                    sign_bit = 1 << (bits - 1)

                    def _to_signed(u: int) -> int:
                        u &= mask
                        return u - (1 << bits) if (u & sign_bit) else u

                    if fn_name == "NOT" and len(bit_ints) == 1:
                        out_bit.append((ig, _to_signed(~bit_ints[0]), (*prov, node.origin)))
                    elif len(bit_ints) == 2:
                        a, b = bit_ints[0], bit_ints[1]
                        if fn_name == "IAND":
                            out_bit.append((ig, _to_signed(a & b), (*prov, node.origin)))
                        elif fn_name == "IOR":
                            out_bit.append((ig, _to_signed(a | b), (*prov, node.origin)))
                        elif fn_name == "IEOR":
                            out_bit.append((ig, _to_signed(a ^ b), (*prov, node.origin)))
                        elif fn_name == "ISHFT":
                            ua = a & mask
                            shifted = ((ua << b) & mask) if b >= 0 else (ua >> (-b))
                            out_bit.append((ig, _to_signed(shifted), (*prov, node.origin)))
                return out_bit
            if fn_name == "MERGE":
                bound, _ = _bind_intrinsic_args(actuals, ("tsource", "fsource", "mask"))
                if not all(k in bound for k in ("tsource", "fsource", "mask")):
                    return []
                out_mg: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (tv, fv, mv), cp in _cross_eval(
                    (bound["tsource"], bound["fsource"], bound["mask"]), scope_id, active_guard
                ):
                    if isinstance(mv, bool):
                        out_mg.append((cg, tv if mv else fv, (*cp, node.origin)))
                return out_mg
            return []

        def eval_const_under_guard(
            node_id: NodeID, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]]:
            if arena.satisfiable(active_guard) is Proof.NO:
                return []
            node = builder.source_node(node_id)
            st = node.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Literal":
                lit_type = source_scalar_str(node, "lit_type").strip().upper()
                if lit_type in ("COMPLEX", "DOUBLE_COMPLEX"):
                    comp_nodes = [
                        it.node_id for it in source_field(node, "value") if isinstance(it, SourceChild)
                    ]
                    if len(comp_nodes) != 2:
                        return []
                    rcases = eval_const_under_guard(comp_nodes[0], scope_id, active_guard)
                    icases = eval_const_under_guard(comp_nodes[1], scope_id, active_guard)
                    out_cx: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                    for rg, rv, rp in rcases:
                        for ig, iv, ip in icases:
                            inter = arena.and_(rg, ig)
                            if (
                                arena.satisfiable(inter) is not Proof.NO
                                and isinstance(rv, (int, float))
                                and not isinstance(rv, bool)
                                and isinstance(iv, (int, float))
                                and not isinstance(iv, bool)
                            ):
                                out_cx.append((inter, complex(float(rv), float(iv)), (*rp, *ip, node.origin)))
                    return out_cx
                val, _lt = _eval_literal_value(node)
                if val is None:
                    return []
                return [(active_guard, val, (node.origin,))]
            if tag == "Identifier":
                raw = source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
                dep_eid = param_entities_by_key.get((scope_id, raw.strip().lower()))
                if dep_eid is None:
                    return []
                pv = builder.param_value(dep_eid)
                if pv is None:
                    return []
                out: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for case in pv.cases:
                    inter = arena.and_(active_guard, case.guard)
                    if arena.satisfiable(inter) is not Proof.NO:
                        out.append((inter, case.value, (*case.provenance, node.origin)))
                return out
            if tag == "UnaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                op_child = source_single_field(node, "operand")
                if not isinstance(op_child, SourceChild):
                    return []
                inner = eval_const_under_guard(op_child.node_id, scope_id, active_guard)
                out_u: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for g, v, prov in inner:
                    res = _apply_unary_const(op, v)
                    if res is not None:
                        out_u.append((g, res, (*prov, node.origin)))
                return out_u
            if tag == "BinaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                lc = source_single_field(node, "left")
                rc = source_single_field(node, "right")
                if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                    return []
                lcases = eval_const_under_guard(lc.node_id, scope_id, active_guard)
                rcases = eval_const_under_guard(rc.node_id, scope_id, active_guard)
                out_b: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for lg, lv, lprov in lcases:
                    for rg, rv, rprov in rcases:
                        inter = arena.and_(lg, rg)
                        if arena.satisfiable(inter) is Proof.NO:
                            continue
                        res = _apply_binary_const(op, lv, rv)
                        if res is not None:
                            out_b.append((inter, res, (*lprov, *rprov, node.origin)))
                return out_b
            if tag == "FunctionCall":
                return _eval_intrinsic_call(node, scope_id, active_guard)
            return []

        def _emit_unsup(
            key: CellKey, family: str, message: str, node_id: NodeID | None = None
        ) -> None:
            cell = builder.mark_unsupported(key, family, message, node_id)
            if cell.error is not None:
                dc.error("E_UNSUP", str(cell.error))

        def _emit_conf(
            key: CellKey,
            code: str,
            message: str,
            *,
            subject: object = None,
            guard: GuardID | None = None,
            node_id: NodeID | None = None,
        ) -> None:
            cell = builder.mark_conflict(
                key, message, subject=subject, guard=guard, node_id=node_id
            )
            if cell.error is not None:
                dc.error(code, str(cell.error))

        def evaluate_param_scc(scc_group: tuple[CellKey, ...]) -> None:
            if len(scc_group) > 1:
                for key in scc_group:
                    _emit_conf(
                        key,
                        "E_CONFLICT",
                        "cyclic PARAMETER dependency is not allowed",
                        subject=key.subject,
                    )
                return
            key = scc_group[0]
            eid = key.subject
            if not isinstance(eid, EntityID):
                return
            arms = arms_by_entity[eid]
            cases: list[GuardedCase[_CONST_VALUE]] = []
            for arm in arms:
                if not arm.is_parameter or arm.initializer_node is None:
                    continue
                folded = eval_const_under_guard(arm.initializer_node, arm.scope_id, arm.guard)
                covered_arm = arena.or_(*(g for g, _v, _p in folded)) if folded else arena.false()
                if arena.implies(arm.guard, covered_arm) is not Proof.YES:
                    _emit_unsup(
                        key,
                        "R2",
                        f"PARAMETER '{arm.var_name}' initializer is not constant across its guard",
                        arm.decl_node_id,
                    )
                    return
                if arm.var_type == "CHARACTER" and not arm.char_len_is_assumed:
                    for fg, fval, fprov in folded:
                        if not isinstance(fval, str):
                            _emit_conf(
                                key,
                                "E_TYPE",
                                f"CHARACTER PARAMETER '{arm.var_name}' requires character initializer",
                                subject=eid,
                                guard=fg,
                                node_id=arm.decl_node_id,
                            )
                            return
                        lcases = _resolve_arm_char_len_cases(arm, arm.scope_id, fg)
                        for lg, clen, lprov in lcases:
                            cases.append(GuardedCase(guard=lg, value=fval.ljust(clen)[:clen], provenance=(*fprov, *lprov)))
                else:
                    for fg, fval, fprov in folded:
                        cases.append(GuardedCase(guard=fg, value=fval, provenance=fprov))
            domain = arena.or_(*(c.guard for c in cases)) if cases else arena.false()
            gv = make_guarded_value(
                arena,
                domain,
                tuple(cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(eid,),
            )
            if gv.conflict != arena.false():
                _emit_conf(
                    key,
                    "E_CONFLICT",
                    f"conflicting PARAMETER values for '{arms[0].var_name}' across overlapping guards",
                    subject=eid,
                    guard=gv.conflict,
                )
                return
            builder.set_param_value(eid, gv)
            builder.solve_cell(key, gv, domain="values")

        builder.solve_sccs(evaluate_param_scc)

        entity_type_gvs: dict[EntityID, GuardedValue[TypeExpr]] = {}

        for (scope_id, var_name), arms in decls_by_key.items():
            eid = arms[0].entity_id
            type_cases: list[GuardedCase[TypeExpr]] = []
            role_cases: list[GuardedCase[Role]] = []
            init_cases: list[GuardedCase[Initializer | NoInitializer]] = []
            storage_cases: list[GuardedCase[StorageBinding]] = []
            arm_guards: list[GuardID] = []

            for arm in arms:
                arm_guards.append(arm.guard)
                cat = _intrinsic_category(arm.var_type)
                role = Role(
                    entity_kind=EntityKind.DATA,
                    parameter=arm.is_parameter,
                    statement_function=False,
                    dummy=False,
                    result=False,
                    component=False,
                    optional=False,
                    value=False,
                    intent=IntentMode.UNSPECIFIED,
                    allocatable=False,
                    pointer=False,
                    target=False,
                    polymorphic=False,
                    save=False,
                    external=False,
                    intrinsic=False,
                    contiguous=False,
                    volatile=False,
                    asynchronous=False,
                )
                role_cases.append(GuardedCase(arm.guard, role, (arm.origin,)))
                init_val: Initializer | NoInitializer = (
                    Initializer((arm.initializer_node,))
                    if arm.initializer_node is not None
                    else NoInitializer()
                )
                init_cases.append(GuardedCase(arm.guard, init_val, (arm.origin,)))
                storage_val: StorageBinding = (
                    NoStorage()
                    if arm.is_parameter
                    else StorageID(scope_id, StorageKind.LOCAL, eid.declaration_node)
                )
                storage_cases.append(GuardedCase(arm.guard, storage_val, (arm.origin,)))

                kind_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
                if arm.var_type == "DOUBLE PRECISION":
                    kind_cases.append((arm.guard, KIND_DOUBLE, (arm.origin,)))
                elif arm.var_type == "DOUBLE COMPLEX":
                    kind_cases.append((arm.guard, KIND_DOUBLE, (arm.origin,)))
                elif arm.kind_selector_node is not None:
                    kvals = eval_const_under_guard(arm.kind_selector_node, scope_id, arm.guard)
                    covered_k = arena.or_(*(kg for kg, _kv, _kp in kvals)) if kvals else arena.false()
                    if arena.implies(arm.guard, covered_k) is not Proof.YES:
                        msg = f"kind selector for '{var_name}' is not covered/constant across guard"
                        builder.record_unbound_reference(
                            ReferenceID(scope_id, arm.kind_selector_node, ("kind_selector",)),
                            arm.guard,
                            msg,
                            node_id=arm.kind_selector_node,
                        )
                        dc.error("E_UNBOUND", msg)
                        continue
                    bad_k = False
                    for kg, kv, kprov in kvals:
                        if not isinstance(kv, int) or isinstance(kv, bool) or kv not in _ALLOWED_KINDS[cat]:
                            _emit_unsup(
                                CellKey(arm.kind_selector_node, "R2", "kind"),
                                "R2",
                                f"unsupported kind selector value {kv!r} for {cat.name}",
                                arm.kind_selector_node,
                            )
                            bad_k = True
                            continue
                        kind_cases.append((kg, kv, (*kprov, arm.origin)))
                    if bad_k and not kind_cases:
                        continue
                elif arm.kind_name:
                    nk_cases = _named_kind_cases(arm.kind_name, scope_id, arm.guard)
                    covered_k = arena.or_(*(kg for kg, _kv, _kp in nk_cases)) if nk_cases else arena.false()
                    if arena.implies(arm.guard, covered_k) is not Proof.YES:
                        msg = f"kind selector '{arm.kind_name}' for '{var_name}' is unbound or non-constant"
                        builder.record_unbound_reference(
                            ReferenceID(scope_id, arm.decl_node_id, ("kind_name",)),
                            arm.guard,
                            msg,
                            node_id=arm.decl_node_id,
                        )
                        dc.error("E_UNBOUND", msg)
                        continue
                    for kg, kv, kprov in nk_cases:
                        if kv not in _ALLOWED_KINDS[cat]:
                            _emit_unsup(
                                CellKey(arm.decl_node_id, "R2", "kind"),
                                "R2",
                                f"unsupported kind value {kv!r} for {cat.name}",
                                arm.decl_node_id,
                            )
                            continue
                        kind_cases.append((kg, kv, (*kprov, arm.origin)))
                elif arm.kind_selector_token.isdigit():
                    kw = int(arm.kind_selector_token)
                    if kw not in _ALLOWED_KINDS[cat]:
                        _emit_unsup(
                            CellKey(arm.decl_node_id, "R2", "kind"),
                            "R2",
                            f"unsupported kind selector {kw} for {cat.name}",
                            arm.decl_node_id,
                        )
                        continue
                    kind_cases.append((arm.guard, kw, (arm.origin,)))
                elif arm.kind_value > 0:
                    if arm.kind_value not in _ALLOWED_KINDS[cat]:
                        _emit_unsup(
                            CellKey(arm.decl_node_id, "R2", "kind"),
                            "R2",
                            f"unsupported kind value {arm.kind_value} for {cat.name}",
                            arm.decl_node_id,
                        )
                        continue
                    kind_cases.append((arm.guard, arm.kind_value, (arm.origin,)))
                else:
                    kind_cases.append((arm.guard, None, (arm.origin,)))

                if cat is IntrinsicCategory.CHARACTER:
                    len_cases = _resolve_arm_char_len_cases(arm, scope_id, arm.guard)
                    covered_l = arena.or_(*(lg for lg, _lv, _lp in len_cases)) if len_cases else arena.false()
                    if arena.implies(arm.guard, covered_l) is not Proof.YES:
                        msg = f"CHARACTER length for '{var_name}' is unbound or non-constant"
                        builder.record_unbound_reference(
                            ReferenceID(scope_id, arm.char_len_expr_node or arm.decl_node_id, ("char_len",)),
                            arm.guard,
                            msg,
                            node_id=arm.char_len_expr_node or arm.decl_node_id,
                        )
                        dc.error("E_UNBOUND", msg)
                        continue
                    for kg, k_val, kp in kind_cases:
                        for lg, clen, lp in len_cases:
                            ig = arena.and_(kg, lg)
                            if arena.satisfiable(ig) is not Proof.NO:
                                type_cases.append(
                                    GuardedCase(ig, _make_intrinsic_type(cat, k_val, clen), (*kp, *lp))
                                )
                else:
                    for kg, k_val, kp in kind_cases:
                        type_cases.append(GuardedCase(kg, _make_intrinsic_type(cat, k_val), kp))

            domain = arena.or_(*arm_guards)
            type_gv = make_guarded_value(
                arena, domain, tuple(type_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )
            role_gv = make_guarded_value(
                arena, domain, tuple(role_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )
            shape_gv = make_guarded_value(
                arena, domain, (GuardedCase(domain, NoShape(), (arms[0].origin,)),),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )
            init_gv = make_guarded_value(
                arena, domain, tuple(init_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )
            storage_gv = make_guarded_value(
                arena, domain, tuple(storage_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )

            for label, gv in (("type", type_gv), ("role", role_gv), ("init", init_gv)):
                if gv.conflict != arena.false():
                    _emit_conf(
                        CellKey(eid, "R2", label),
                        "E_CONFLICT",
                        f"conflicting {label} declarations for '{var_name}' across overlapping guards",
                        subject=eid,
                        guard=gv.conflict,
                        node_id=eid.declaration_node,
                    )

            entity_type_gvs[eid] = type_gv
            bdecl = BoundDeclaration(
                entity=eid,
                guard=domain,
                type=type_gv,
                shape=shape_gv,
                role=role_gv,
                owner=scope_id,
                initializer=init_gv,
                storage=storage_gv,
                name_plan_id=PlanID(eid, PlanFamily.NAME),
            )
            builder.add_bound_declaration(eid, bdecl)
            builder.add_entity(
                BoundEntity(entity_id=eid, declarations=builder.bound_declarations(eid))
            )
            builder.solve_cell(CellKey(eid, "R2", "type"), type_gv, domain="types")

        for ref in builder.ref_records():
            arms = decls_by_key.get((ref.scope_id, ref.name), ())
            if not arms:
                continue
            eid = arms[0].entity_id
            type_gv = entity_type_gvs[eid]
            if ref.is_write and any(arm.is_parameter for arm in arms):
                inter_p = arena.and_(
                    ref.guard,
                    arena.or_(*(arm.guard for arm in arms if arm.is_parameter)),
                )
                if arena.satisfiable(inter_p) is not Proof.NO:
                    _emit_conf(
                        CellKey(ref.node_id, "R2", "param_write"),
                        "E_CONFLICT",
                        f"cannot assign to PARAMETER '{ref.name}'",
                        subject=eid,
                        guard=inter_p,
                        node_id=ref.node_id,
                    )

            target_gv = make_guarded_value(
                arena,
                ref.guard,
                (GuardedCase(ref.guard, eid, (ref.origin,)),),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(ref.reference_id, eid),
            )
            ref_type_cases = tuple(
                GuardedCase(
                    arena.and_(ref.guard, c.guard),
                    c.value,
                    c.provenance,
                )
                for c in type_gv.cases
                if arena.satisfiable(arena.and_(ref.guard, c.guard)) is not Proof.NO
            )
            val_type_gv = make_guarded_value(
                arena,
                ref.guard,
                ref_type_cases,
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(ref.reference_id, eid),
            )
            access_plan_id = PlanID(
                OperationID(ref.node_id, OperationKind.EXPRESSION, 0),
                PlanFamily.ACCESS,
            )
            builder.add_reference(
                ref.reference_id,
                BoundReference(
                    reference_id=ref.reference_id,
                    source_domain=ref.guard,
                    targets=target_gv,
                    association_path=(),
                    access_plan_id=access_plan_id if ref.node_id else NoPlan(PlanFamily.ACCESS),
                    value_type=val_type_gv,
                    object_type=val_type_gv,
                ),
            )
            builder.associate_node_record(ref.node_id, access_plan_id)
            first_type = ref_type_cases[0].value if ref_type_cases else None
            if isinstance(first_type, IntrinsicTypeExpr):
                builder.set_solved_expr(
                    SolvedExprFact(ref.node_id, ref.guard, first_type)
                )

        def _solve_call_expr(
            node: SourceNode,
            node_id: NodeID,
            scope_id: ScopeID,
            guard: GuardID,
        ) -> IntrinsicTypeExpr | None:
            fn_name = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip().upper()
            actuals = _extract_call_actuals(node)
            arg_types: list[tuple[str | None, NodeID, IntrinsicTypeExpr]] = []
            for kw, aid in actuals:
                at = solve_expr_type(aid, scope_id)
                if at is None:
                    return None
                arg_types.append((kw, aid, at))

            val_types = [(aid, at) for kw, aid, at in arg_types if kw != "kind"]
            if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS", "INT", "IFIX", "IDINT", "REAL", "DBLE", "SNGL", "FLOAT", "AIMAG", "DIMAG", "CONJG", "DCONJG", "CMPLX", "DCMPLX", "FLOOR", "CEILING", "NINT", "ANINT", "DNINT"):
                if not val_types or not all(_is_numeric(at.category) for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires numeric operand",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("AIMAG", "DIMAG", "CONJG", "DCONJG"):
                if val_types[0][1].category is not IntrinsicCategory.COMPLEX:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires COMPLEX operand",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("MOD", "MODULO", "SIGN", "DIM", "DPROD"):
                if len(val_types) != 2 or any(at.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL) for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires two INTEGER or REAL operands",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("MIN", "MAX"):
                if len(val_types) < 2 or any(at.category in (IntrinsicCategory.COMPLEX, IntrinsicCategory.LOGICAL) for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' does not accept COMPLEX or LOGICAL operands",
                        node_id=node_id,
                    )
                    return None
                cats = {at.category for _id, at in val_types}
                if IntrinsicCategory.CHARACTER in cats and len(cats) > 1:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' cannot mix CHARACTER and numeric operands",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("IAND", "IOR", "IEOR", "ISHFT", "NOT"):
                if any(at.category is not IntrinsicCategory.INTEGER for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"bitwise intrinsic '{fn_name}' requires INTEGER operands",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("LEN", "LEN_TRIM", "TRIM", "ICHAR", "IACHAR", "REPEAT"):
                if not val_types or val_types[0][1].category is not IntrinsicCategory.CHARACTER:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires CHARACTER operand",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("CHAR", "ACHAR", "SELECTED_INT_KIND", "SELECTED_REAL_KIND"):
                if not val_types or any(at.category is not IntrinsicCategory.INTEGER for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires INTEGER operand",
                        node_id=node_id,
                    )
                    return None
            elif fn_name == "SELECTED_CHAR_KIND":
                if len(val_types) != 1 or val_types[0][1].category is not IntrinsicCategory.CHARACTER:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        "SELECTED_CHAR_KIND requires CHARACTER operand",
                        node_id=node_id,
                    )
                    return None

            kind_param_node: NodeID | None = None
            bound_k, _ = _bind_intrinsic_args(
                actuals,
                ("x", "y", "kind")
                if fn_name in ("CMPLX",)
                else ("a", "kind"),
            )
            if "kind" in bound_k and fn_name in (
                "INT",
                "REAL",
                "CMPLX",
                "LEN",
                "LEN_TRIM",
                "ICHAR",
                "IACHAR",
                "CHAR",
                "ACHAR",
                "FLOOR",
                "CEILING",
                "NINT",
            ):
                kind_param_node = bound_k["kind"]

            tcases = _infer_call_type_cases(fn_name, actuals, scope_id, guard, node.origin)
            res_t = tcases[0][1] if tcases else None
            if res_t is None:
                _emit_unsup(
                    CellKey(node_id, "R5", "call_type"),
                    "R5",
                    f"unable to resolve return type for intrinsic '{fn_name}'",
                    node_id,
                )
                return None

            if kind_param_node is not None and isinstance(res_t.kind, ExplicitKind) and isinstance(res_t.kind.expression, IntegerLiteral):
                kw_val = res_t.kind.expression.value
                if kw_val not in _ALLOWED_KINDS[res_t.category]:
                    _emit_unsup(
                        CellKey(node_id, "R2", "call_kind"),
                        "R2",
                        f"unsupported kind {kw_val} for intrinsic '{fn_name}'",
                        node_id,
                    )
                    return None

            const_cases = eval_const_under_guard(node_id, scope_id, guard)
            const_val = _unique_const_if_covered(arena, guard, const_cases)
            if (
                res_t.category is IntrinsicCategory.CHARACTER
                and isinstance(const_val, str)
                and not isinstance(res_t.character_length, ExplicitCharacterLength)
            ):
                res_t = _make_intrinsic_type(
                    IntrinsicCategory.CHARACTER,
                    res_t.kind.expression.value if isinstance(res_t.kind, ExplicitKind) and isinstance(res_t.kind.expression, IntegerLiteral) else None,
                    len(const_val),
                )
            builder.set_solved_expr(SolvedExprFact(node_id, guard, res_t, const_val))
            return res_t

        def solve_expr_type(node_id: NodeID, scope_id: ScopeID) -> IntrinsicTypeExpr | None:
            existing_fact = builder.solved_expr(node_id)
            if existing_fact is not None:
                return existing_fact.type_expr
            node = builder.source_node(node_id)
            guard = builder.node_guard(node_id)
            st = node.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Literal":
                lit_type = source_scalar_str(node, "lit_type").strip().upper()
                cat = _intrinsic_category(lit_type)
                kw: int | None = None
                kind_syn = source_single_field(node, "kind_syntax")
                if (
                    not isinstance(kind_syn, SourceLiteralKindSyntax)
                    or kind_syn.form is SourceLiteralKindForm.NONE
                ) and lit_type in ("CHARACTER", "STRING"):
                    kind_syn = source_single_field(node, "character_kind_prefix")
                if isinstance(kind_syn, SourceLiteralKindSyntax) and kind_syn.form is not SourceLiteralKindForm.NONE:
                    if kind_syn.form is SourceLiteralKindForm.NUMERIC:
                        digits = (
                            kind_syn.spelling[1:]
                            if kind_syn.site is SourceLiteralKindSite.SUFFIX
                            else kind_syn.spelling[:-1]
                        )
                        kw = int(digits)
                    elif (
                        kind_syn.form is SourceLiteralKindForm.NAMED
                        and isinstance(kind_syn.name, SourceNameSyntax)
                    ):
                        nk_cases = _named_kind_cases(kind_syn.name.spelling, scope_id, guard)
                        covered_nk = (
                            arena.or_(*(kg for kg, _kv, _kp in nk_cases))
                            if nk_cases
                            else arena.false()
                        )
                        if arena.implies(guard, covered_nk) is not Proof.YES:
                            msg = f"named literal kind '{kind_syn.name.spelling}' is unbound or non-constant"
                            builder.record_unbound_reference(
                                ReferenceID(scope_id, node_id, ("literal_kind",)),
                                guard,
                                msg,
                                node_id=node_id,
                            )
                            dc.error("E_UNBOUND", msg)
                            return None
                        kw = nk_cases[0][1]
                    if kw is not None and kw not in _ALLOWED_KINDS[cat]:
                        _emit_unsup(
                            CellKey(node_id, "R2", "literal_kind"),
                            "R2",
                            f"unsupported kind {kw} for {cat.name} literal",
                            node_id,
                        )
                        return None

                if lit_type in ("COMPLEX", "DOUBLE_COMPLEX"):
                    comp_nodes = [
                        it.node_id for it in source_field(node, "value") if isinstance(it, SourceChild)
                    ]
                    if len(comp_nodes) != 2:
                        return None
                    ct0 = solve_expr_type(comp_nodes[0], scope_id)
                    ct1 = solve_expr_type(comp_nodes[1], scope_id)
                    if ct0 is None or ct1 is None:
                        return None
                    if ct0.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL) or ct1.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL):
                        _emit_conf(
                            CellKey(node_id, "R2", "complex_literal_component"),
                            "E_TYPE",
                            "COMPLEX literal parts must be INTEGER or REAL",
                            node_id=node_id,
                        )
                        return None
                    if kw is None:
                        if lit_type == "DOUBLE_COMPLEX":
                            kw = KIND_DOUBLE
                        else:
                            w0 = _effective_width(ct0, int_w, real_w) if ct0.category is IntrinsicCategory.REAL else real_w
                            w1 = _effective_width(ct1, int_w, real_w) if ct1.category is IntrinsicCategory.REAL else real_w
                            both_def = (
                                (ct0.category is IntrinsicCategory.INTEGER or isinstance(ct0.kind, DefaultKind))
                                and (ct1.category is IntrinsicCategory.INTEGER or isinstance(ct1.kind, DefaultKind))
                            )
                            kw = None if both_def else max(w0, w1)
                    texpr = _make_intrinsic_type(IntrinsicCategory.COMPLEX, kw)
                    ccases = eval_const_under_guard(node_id, scope_id, guard)
                    cval = _unique_const_if_covered(arena, guard, ccases)
                    builder.set_solved_expr(SolvedExprFact(node_id, guard, texpr, cval))
                    return texpr

                val, _lt = _eval_literal_value(node)
                if lit_type == "LOGICAL":
                    texpr = _make_intrinsic_type(IntrinsicCategory.LOGICAL, kw)
                elif lit_type in ("DOUBLE", "DOUBLE PRECISION"):
                    texpr = _make_intrinsic_type(IntrinsicCategory.REAL, kw or KIND_DOUBLE)
                elif lit_type == "REAL":
                    texpr = _make_intrinsic_type(IntrinsicCategory.REAL, kw)
                elif lit_type in ("CHARACTER", "STRING"):
                    clen = len(val) if isinstance(val, str) else None
                    texpr = _make_intrinsic_type(IntrinsicCategory.CHARACTER, kw, clen)
                else:
                    texpr = _make_intrinsic_type(IntrinsicCategory.INTEGER, kw)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, texpr, val))
                return texpr
            if tag == "UnaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                op_child = source_single_field(node, "operand")
                if not isinstance(op_child, SourceChild):
                    return None
                inner = solve_expr_type(op_child.node_id, scope_id)
                if inner is None:
                    return None
                if op == ".NOT." and inner.category is not IntrinsicCategory.LOGICAL:
                    _emit_conf(
                        CellKey(node_id, "R2", "unary_type"),
                        "E_TYPE",
                        ".NOT. requires LOGICAL operand",
                        node_id=node_id,
                    )
                    return None
                if op in ("+", "-") and not _is_numeric(inner.category):
                    _emit_conf(
                        CellKey(node_id, "R2", "unary_type"),
                        "E_TYPE",
                        f"unary '{op}' requires numeric operand",
                        node_id=node_id,
                    )
                    return None
                u_cases = eval_const_under_guard(node_id, scope_id, guard)
                u_val = _unique_const_if_covered(arena, guard, u_cases)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, inner, u_val))
                return inner
            if tag == "BinaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                lc = source_single_field(node, "left")
                rc = source_single_field(node, "right")
                if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                    return None
                lt = solve_expr_type(lc.node_id, scope_id)
                rt = solve_expr_type(rc.node_id, scope_id)
                if lt is None or rt is None:
                    return None
                res_t: IntrinsicTypeExpr | None = None
                if op == "//":
                    if lt.category is IntrinsicCategory.CHARACTER and rt.category is IntrinsicCategory.CHARACTER:
                        ll = _char_len_value(lt)
                        rl = _char_len_value(rt)
                        res_t = _make_intrinsic_type(
                            IntrinsicCategory.CHARACTER,
                            None,
                            (ll + rl) if (ll is not None and rl is not None) else None,
                        )
                elif op in ("+", "-", "*", "/", "**"):
                    res_t = _promote_numeric(lt, rt, int_w, real_w)
                elif op in ("==", "/=", ".EQ.", ".NE."):
                    if (
                        lt.category is IntrinsicCategory.CHARACTER
                        and rt.category is IntrinsicCategory.CHARACTER
                    ) or (_is_numeric(lt.category) and _is_numeric(rt.category)):
                        res_t = _make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                elif op in ("<", "<=", ">", ">=", ".LT.", ".LE.", ".GT.", ".GE."):
                    if (
                        lt.category is IntrinsicCategory.CHARACTER
                        and rt.category is IntrinsicCategory.CHARACTER
                    ) or (
                        _is_numeric(lt.category)
                        and _is_numeric(rt.category)
                        and lt.category is not IntrinsicCategory.COMPLEX
                        and rt.category is not IntrinsicCategory.COMPLEX
                    ):
                        res_t = _make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                elif op in (".AND.", ".OR.", ".EQV.", ".NEQV."):
                    if lt.category is IntrinsicCategory.LOGICAL and rt.category is IntrinsicCategory.LOGICAL:
                        res_t = _make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                if res_t is None:
                    _emit_conf(
                        CellKey(node_id, "R2", "bin_type"),
                        "E_TYPE",
                        f"incompatible operand types for operator '{op}'",
                        node_id=node_id,
                    )
                    return None
                b_cases = eval_const_under_guard(node_id, scope_id, guard)
                b_val = _unique_const_if_covered(arena, guard, b_cases)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, res_t, b_val))
                return res_t
            if tag == "FunctionCall":
                return _solve_call_expr(node, node_id, scope_id, guard)
            return None

        def solve_select_case_item(
            scope_id: ScopeID,
            case_item: object,
            sel_t: IntrinsicTypeExpr | None,
            seen_stmts: set[NodeID],
        ) -> None:
            if isinstance(case_item, SourceChoice):
                for alt in case_item.alternatives:
                    for sub in alt.items:
                        solve_select_case_item(scope_id, sub, sel_t, seen_stmts)
                return
            if isinstance(case_item, SourceFieldValueChoice):
                for val_alt in case_item.alternatives:
                    solve_select_case_item(scope_id, val_alt.value, sel_t, seen_stmts)
                return
            if not isinstance(case_item, SourceSequenceValue) or len(case_item.items) < 2:
                return
            selectors_val, body_val = case_item.items[0], case_item.items[1]
            sel_items = selectors_val.items if isinstance(selectors_val, SourceSequenceValue) else (selectors_val,)
            seen_bounds: set[NodeID] = set()
            for sel_mapping in sel_items:
                if not isinstance(sel_mapping, SourceMappingValue):
                    continue
                for entry in sel_mapping.entries:
                    if entry.key in ("low", "high") and isinstance(entry.value, SourceChild):
                        bid = entry.value.node_id
                        if bid in seen_bounds:
                            continue
                        seen_bounds.add(bid)
                        bt = solve_expr_type(bid, scope_id)
                        if sel_t is not None and bt is not None and sel_t.category is not bt.category:
                            _emit_conf(
                                CellKey(bid, "R2", "select_case_bound_type"),
                                "E_TYPE",
                                f"SELECT CASE bound type {bt.category.value} does not match selector type {sel_t.category.value}",
                                node_id=bid,
                            )
            solve_stmt_field_value(scope_id, body_val, seen_stmts)

        def solve_stmt_field_value(
            scope_id: ScopeID,
            val: object,
            seen_stmts: set[NodeID],
        ) -> None:
            if isinstance(val, SourceChild):
                solve_stmt_node(scope_id, val.node_id, seen_stmts)
            elif isinstance(val, SourceChoice):
                for alt in val.alternatives:
                    for sub in alt.items:
                        solve_stmt_field_value(scope_id, sub, seen_stmts)
            elif isinstance(val, SourceFieldValueChoice):
                for val_alt in val.alternatives:
                    solve_stmt_field_value(scope_id, val_alt.value, seen_stmts)
            elif isinstance(val, SourceSequenceValue):
                for seq_sub in val.items:
                    solve_stmt_field_value(scope_id, seq_sub, seen_stmts)

        def solve_stmt_node(
            scope_id: ScopeID,
            child_id: NodeID,
            seen_stmts: set[NodeID],
        ) -> None:
            if child_id in seen_stmts or not builder.has_source_node(child_id):
                return
            seen_stmts.add(child_id)
            stmt = builder.source_node(child_id)
            st = stmt.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Assignment":
                tgt = source_single_field(stmt, "target")
                val = source_single_field(stmt, "value")
                if isinstance(tgt, SourceChild) and isinstance(val, SourceChild):
                    lt = solve_expr_type(tgt.node_id, scope_id)
                    rt = solve_expr_type(val.node_id, scope_id)
                    if lt is not None and rt is not None:
                        ok_log = (
                            (lt.category is IntrinsicCategory.LOGICAL)
                            == (rt.category is IntrinsicCategory.LOGICAL)
                        )
                        ok_chr = (
                            (lt.category is IntrinsicCategory.CHARACTER)
                            == (rt.category is IntrinsicCategory.CHARACTER)
                        )
                        if not (ok_log and ok_chr):
                            _emit_conf(
                                CellKey(child_id, "R2", "assign_type"),
                                "E_TYPE",
                                f"incompatible assignment types {lt.category.value} = {rt.category.value}",
                                node_id=child_id,
                            )
            elif tag == "IoStatement":
                for item in source_field(stmt, "io_list"):
                    if isinstance(item, SourceChild):
                        solve_expr_type(item.node_id, scope_id)
            elif tag == "IfBlock":
                cond = source_single_field(stmt, "condition")
                if isinstance(cond, SourceChild):
                    ct = solve_expr_type(cond.node_id, scope_id)
                    if ct is not None and ct.category is not IntrinsicCategory.LOGICAL:
                        _emit_conf(
                            CellKey(child_id, "R2", "if_cond_type"),
                            "E_TYPE",
                            "IF condition must have LOGICAL type",
                            node_id=child_id,
                        )
                for fld_name in ("then_body", "else_if_blocks", "else_body"):
                    for item in source_field(stmt, fld_name):
                        solve_stmt_field_value(scope_id, item, seen_stmts)
            elif tag == "DoLoop":
                if source_scalar_bool(stmt, "is_do_while", False):
                    wcond = source_single_field(stmt, "while_condition")
                    if isinstance(wcond, SourceChild):
                        wt = solve_expr_type(wcond.node_id, scope_id)
                        if wt is not None and wt.category is not IntrinsicCategory.LOGICAL:
                            _emit_conf(
                                CellKey(child_id, "R2", "do_while_cond"),
                                "E_TYPE",
                                "DO WHILE condition must have LOGICAL type",
                                node_id=child_id,
                            )
                else:
                    loop_var = source_scalar_str(stmt, "var_name").strip().lower()
                    if loop_var:
                        arms = decls_by_key.get((scope_id, loop_var), ())
                        if arms:
                            type_gv = entity_type_gvs[arms[0].entity_id]
                            if any(
                                isinstance(c.value, IntrinsicTypeExpr)
                                and c.value.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL)
                                for c in type_gv.cases
                            ):
                                _emit_conf(
                                    CellKey(child_id, "R2", "do_var_type"),
                                    "E_TYPE",
                                    f"DO loop variable '{loop_var}' must be INTEGER or REAL",
                                    node_id=child_id,
                                )
                    for bfld_name in ("start", "end", "step"):
                        bfld = source_single_field(stmt, bfld_name)
                        if isinstance(bfld, SourceChild):
                            bt = solve_expr_type(bfld.node_id, scope_id)
                            if bt is not None and (
                                bt.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL)
                            ):
                                _emit_conf(
                                    CellKey(child_id, "R2", f"do_{bfld_name}_type"),
                                    "E_TYPE",
                                    f"DO loop {bfld_name} must be INTEGER or REAL",
                                    node_id=child_id,
                                )
                for item in source_field(stmt, "body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts)
            elif tag == "SelectCase":
                expr_f = source_single_field(stmt, "expression")
                sel_t = solve_expr_type(expr_f.node_id, scope_id) if isinstance(expr_f, SourceChild) else None
                if sel_t is not None and sel_t.category not in (
                    IntrinsicCategory.INTEGER,
                    IntrinsicCategory.LOGICAL,
                    IntrinsicCategory.CHARACTER,
                ):
                    _emit_conf(
                        CellKey(child_id, "R3", "select_case_type"),
                        "E_TYPE",
                        f"SELECT CASE expression cannot have type {sel_t.category.value}",
                        node_id=child_id,
                    )
                for case_item in source_field(stmt, "cases"):
                    solve_select_case_item(scope_id, case_item, sel_t, seen_stmts)
                for item in source_field(stmt, "default_body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts)
            elif tag == "ComputedGoto":
                expr_f = source_single_field(stmt, "expression")
                if isinstance(expr_f, SourceChild):
                    et = solve_expr_type(expr_f.node_id, scope_id)
                    if et is not None and et.category is not IntrinsicCategory.INTEGER:
                        _emit_conf(
                            CellKey(child_id, "R2", "computed_goto_type"),
                            "E_TYPE",
                            "computed GOTO index must have INTEGER type",
                            node_id=child_id,
                        )
            elif tag == "ArithmeticIf":
                expr_f = source_single_field(stmt, "expression")
                if isinstance(expr_f, SourceChild):
                    et = solve_expr_type(expr_f.node_id, scope_id)
                    if et is not None and et.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL):
                        _emit_conf(
                            CellKey(child_id, "R2", "arith_if_type"),
                            "E_TYPE",
                            "arithmetic IF expression must be INTEGER or REAL",
                            node_id=child_id,
                        )

        for unit in builder.units():
            unit_node = builder.source_node(unit.unit_node_id)
            seen_stmts: set[NodeID] = set()
            for phase, child_id in iter_unit_body_nodes(builder, unit_node):
                if phase not in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                    continue
                solve_stmt_node(unit.unit_scope, child_id, seen_stmts)

        for domain_name in ("entities", "references", "types", "values"):
            builder.freeze_domain(domain_name, stage_name="semantic-solve", completed_pass=self.name)
        ctx.solved_program = StageToken(
            "semantic-solve", self.name, ("entities", "references", "types", "values")
        )
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
