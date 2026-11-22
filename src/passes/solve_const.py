"""Constant, inquiry, intrinsic, and guarded type evaluation helpers for SemanticSolvePass."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math

from src.abi.names import default_int_type_name, default_real_type_name
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CollectedDeclArm,
    SemanticBuilder,
    source_field,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from src.hir.semantic_values import (
    DefaultCharacterLength,
    DefaultKind,
    EntityID,
    ExplicitCharacterLength,
    ExplicitKind,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
    NodeID,
    OriginID,
    ScopeID,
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
    SourceNameSyntax,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
)
from src.intrinsics import intrinsic_module_kind
from src.kind_defaults import (
    KIND_CHARACTER,
    KIND_DOUBLE,
    select_char_kind,
    select_kind_from_precision,
)
from src.param_expr import _MODEL_BY_TYPE
from src.type_mapping import character_literal_payload

ALLOWED_KINDS: dict[IntrinsicCategory, frozenset[int]] = {
    IntrinsicCategory.INTEGER: frozenset({1, 2, 4, 8}),
    IntrinsicCategory.REAL: frozenset({4, 8}),
    IntrinsicCategory.LOGICAL: frozenset({1, 2, 4, 8}),
    IntrinsicCategory.COMPLEX: frozenset({4, 8}),
    IntrinsicCategory.CHARACTER: frozenset({KIND_CHARACTER, 4}),
}

CONST_VALUE = int | float | bool | str | complex


def collect_node_ref_names(
    builder: SemanticBuilder,
    node_id: NodeID,
    out: set[str],
    seen: set[NodeID] | None = None,
) -> None:
    """Collect all identifier and named-kind names referenced under *node_id*."""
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

    def visit_val(val: object) -> None:
        if isinstance(val, SourceChild):
            collect_node_ref_names(builder, val.node_id, out, seen)
        elif isinstance(val, SourceActual):
            visit_val(val.value)
        elif hasattr(val, "expression_node") and isinstance(getattr(val, "expression_node"), NodeID):
            collect_node_ref_names(builder, getattr(val, "expression_node"), out, seen)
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


def eval_literal_value(node: SourceNode) -> tuple[CONST_VALUE | None, str]:
    """Decode a scalar literal AST node into its Python constant value and raw lit_type."""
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


def intrinsic_category(var_type: str) -> IntrinsicCategory:
    """Map a Fortran intrinsic type keyword spelling to IntrinsicCategory."""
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


def make_intrinsic_type(
    category: IntrinsicCategory,
    kind_val: int | None,
    char_len_val: int | None = None,
) -> IntrinsicTypeExpr:
    """Construct an IntrinsicTypeExpr satisfying CHARACTER length invariants."""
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


def is_numeric(cat: IntrinsicCategory) -> bool:
    """True for INTEGER, REAL, and COMPLEX."""
    return cat in (
        IntrinsicCategory.INTEGER,
        IntrinsicCategory.REAL,
        IntrinsicCategory.COMPLEX,
    )


def char_len_value(texpr: IntrinsicTypeExpr) -> int | None:
    """Return constant INTEGER length of a CHARACTER type, or None if not explicit."""
    if (
        isinstance(texpr.character_length, ExplicitCharacterLength)
        and isinstance(texpr.character_length.expression, IntegerLiteral)
    ):
        return texpr.character_length.expression.value
    return None


def effective_width(texpr: IntrinsicTypeExpr, int_w: int, real_w: int) -> int:
    """Return the effective Fortran kind number (or byte width) of *texpr*."""
    if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral):
        return texpr.kind.expression.value
    if texpr.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
        return real_w
    if texpr.category is IntrinsicCategory.CHARACTER:
        return KIND_CHARACTER
    return int_w


def promote_numeric(
    left: IntrinsicTypeExpr, right: IntrinsicTypeExpr, int_w: int, real_w: int
) -> IntrinsicTypeExpr | None:
    """Apply Fortran binary numeric promotion rules across INTEGER/REAL/COMPLEX."""
    if not is_numeric(left.category) or not is_numeric(right.category):
        return None
    lw = effective_width(left, int_w, real_w)
    rw = effective_width(right, int_w, real_w)
    if left.category is IntrinsicCategory.COMPLEX or right.category is IntrinsicCategory.COMPLEX:
        if left.category is IntrinsicCategory.COMPLEX and right.category is IntrinsicCategory.COMPLEX:
            if isinstance(left.kind, DefaultKind) and isinstance(right.kind, DefaultKind):
                return make_intrinsic_type(IntrinsicCategory.COMPLEX, None)
            return make_intrinsic_type(IntrinsicCategory.COMPLEX, max(lw, rw))
        if left.category is IntrinsicCategory.COMPLEX:
            c_side, o_side, cw, ow = left, right, lw, rw
        else:
            c_side, o_side, cw, ow = right, left, rw, lw
        if o_side.category is IntrinsicCategory.INTEGER:
            return c_side
        if isinstance(c_side.kind, DefaultKind) and isinstance(o_side.kind, DefaultKind):
            return make_intrinsic_type(IntrinsicCategory.COMPLEX, None)
        return make_intrinsic_type(IntrinsicCategory.COMPLEX, max(cw, ow))
    if left.category is IntrinsicCategory.REAL or right.category is IntrinsicCategory.REAL:
        res_w = max(
            lw if left.category is IntrinsicCategory.REAL else real_w,
            rw if right.category is IntrinsicCategory.REAL else real_w,
        )
        if (
            left.category is IntrinsicCategory.REAL
            and isinstance(left.kind, DefaultKind)
            and right.category is IntrinsicCategory.INTEGER
        ):
            return left
        if (
            right.category is IntrinsicCategory.REAL
            and isinstance(right.kind, DefaultKind)
            and left.category is IntrinsicCategory.INTEGER
        ):
            return right
        return make_intrinsic_type(IntrinsicCategory.REAL, res_w)
    if isinstance(left.kind, DefaultKind) and isinstance(right.kind, DefaultKind):
        return make_intrinsic_type(IntrinsicCategory.INTEGER, None)
    return make_intrinsic_type(IntrinsicCategory.INTEGER, max(lw, rw))


def apply_unary_const(op: str, val: CONST_VALUE) -> CONST_VALUE | None:
    """Evaluate a unary constant operator."""
    if op == "+":
        return +val if isinstance(val, (int, float, complex)) and not isinstance(val, bool) else None
    if op == "-":
        return -val if isinstance(val, (int, float, complex)) and not isinstance(val, bool) else None
    if op == ".NOT.":
        return (not val) if isinstance(val, bool) else None
    return None


def apply_binary_const(op: str, lv: CONST_VALUE, rv: CONST_VALUE) -> CONST_VALUE | None:
    """Evaluate a binary constant operator including Fortran integer division and string ops."""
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


def extract_call_actuals(node: SourceNode) -> list[tuple[str | None, NodeID]]:
    """Unwrap FunctionCall actual argument nodes along with optional lowercased keywords."""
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


def bind_intrinsic_args(
    actuals: list[tuple[str | None, NodeID]],
    param_names: tuple[str, ...],
) -> tuple[dict[str, NodeID], list[NodeID]]:
    """Bind positional and keyword actual arguments to formal parameter names."""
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


def unique_const_if_covered(
    arena: GuardArena,
    domain: GuardID,
    cases: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]],
) -> CONST_VALUE | None:
    """Return the scalar constant iff *cases* cover *domain* with a single unique value."""
    if not cases:
        return None
    covered = arena.or_(*(g for g, _v, _p in cases))
    if arena.implies(domain, covered) is not Proof.YES:
        return None
    first = cases[0][1]
    if all(type(val) is type(first) and val == first for _g, val, _p in cases):
        return first
    return None


@dataclass(frozen=True, slots=True)
class GuardConstEvaluator:
    """Read-only guard-aware constant, inquiry, and intrinsic type evaluator."""

    builder: SemanticBuilder
    arena: GuardArena
    decls_by_key: Mapping[tuple[ScopeID, str], Sequence[CollectedDeclArm]]
    param_entities_by_key: Mapping[tuple[ScopeID, str], EntityID]
    int_w: int
    real_w: int

    def named_kind_cases(
        self, kname: str, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
        low = kname.strip().lower()
        dep_eid = self.param_entities_by_key.get((scope_id, low))
        if dep_eid is not None:
            pv = self.builder.param_value(dep_eid)
            if pv is None:
                return []
            out_nk: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
            for case in pv.cases:
                inter = self.arena.and_(active_guard, case.guard)
                if (
                    self.arena.satisfiable(inter) is not Proof.NO
                    and isinstance(case.value, int)
                    and not isinstance(case.value, bool)
                ):
                    out_nk.append((inter, case.value, case.provenance))
            return out_nk
        mod_k = intrinsic_module_kind(low)
        if mod_k is not None:
            return [(active_guard, mod_k, ())]
        return []

    def literal_kind_cases(
        self, node: SourceNode, scope_id: ScopeID, active_guard: GuardID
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
                nk = self.named_kind_cases(kind_syn.name.spelling, scope_id, active_guard)
                return [(g, v, (*p, node.origin)) for g, v, p in nk]
        if lit_type in ("DOUBLE", "DOUBLE PRECISION", "DOUBLE_COMPLEX"):
            return [(active_guard, KIND_DOUBLE, (node.origin,))]
        if lit_type == "COMPLEX":
            comp_nodes = [
                it.node_id for it in source_field(node, "value") if isinstance(it, SourceChild)
            ]
            if len(comp_nodes) == 2:
                t0 = self.infer_expr_type_under_guard(comp_nodes[0], scope_id, active_guard)
                t1 = self.infer_expr_type_under_guard(comp_nodes[1], scope_id, active_guard)
                out_c: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
                for g0, ty0, p0 in t0:
                    for g1, ty1, p1 in t1:
                        inter = self.arena.and_(g0, g1)
                        if self.arena.satisfiable(inter) is Proof.NO:
                            continue
                        w0 = (
                            effective_width(ty0, self.int_w, self.real_w)
                            if ty0.category is IntrinsicCategory.REAL
                            else self.real_w
                        )
                        w1 = (
                            effective_width(ty1, self.int_w, self.real_w)
                            if ty1.category is IntrinsicCategory.REAL
                            else self.real_w
                        )
                        is_def = (
                            (ty0.category is IntrinsicCategory.INTEGER or isinstance(ty0.kind, DefaultKind))
                            and (ty1.category is IntrinsicCategory.INTEGER or isinstance(ty1.kind, DefaultKind))
                        )
                        out_c.append((inter, None if is_def else max(w0, w1), (*p0, *p1, node.origin)))
                return out_c
        return [(active_guard, None, (node.origin,))]

    def resolve_arm_kind_cases(
        self, arm: CollectedDeclArm, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, int | None, tuple[OriginID, ...]]]:
        inter = self.arena.and_(active_guard, arm.guard)
        if self.arena.satisfiable(inter) is Proof.NO:
            return []
        if arm.var_type in ("DOUBLE PRECISION", "DOUBLE COMPLEX"):
            return [(inter, KIND_DOUBLE, (arm.origin,))]
        if arm.kind_selector_node is not None:
            kvals = self.eval_const_under_guard(arm.kind_selector_node, scope_id, inter)
            out_ak: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
            for kg, kv, kprov in kvals:
                if isinstance(kv, int) and not isinstance(kv, bool):
                    out_ak.append((kg, kv, (*kprov, arm.origin)))
            return out_ak
        if arm.kind_name:
            nk = self.named_kind_cases(arm.kind_name, scope_id, inter)
            return [(kg, kv, (*kprov, arm.origin)) for kg, kv, kprov in nk]
        if arm.kind_selector_token.isdigit():
            return [(inter, int(arm.kind_selector_token), (arm.origin,))]
        if arm.kind_value > 0:
            return [(inter, arm.kind_value, (arm.origin,))]
        return [(inter, None, (arm.origin,))]

    def resolve_arm_char_len_cases(
        self, arm: CollectedDeclArm, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
        inter = self.arena.and_(active_guard, arm.guard)
        if self.arena.satisfiable(inter) is Proof.NO:
            return []
        if arm.char_len_is_assumed:
            pv = self.builder.param_value(arm.entity_id)
            if pv is None:
                return []
            out_al: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
            for pc in pv.cases:
                ig = self.arena.and_(inter, pc.guard)
                if self.arena.satisfiable(ig) is not Proof.NO and isinstance(pc.value, str):
                    out_al.append((ig, len(pc.value), (*pc.provenance, arm.origin)))
            return out_al
        if arm.char_len_expr_node is not None:
            lvals = self.eval_const_under_guard(arm.char_len_expr_node, scope_id, inter)
            out_el: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
            for lg, lv, lprov in lvals:
                if isinstance(lv, int) and not isinstance(lv, bool):
                    out_el.append((lg, max(0, lv), (*lprov, arm.origin)))
            return out_el
        if arm.char_len_name:
            if arm.char_len_inquiry:
                t_arms = self.decls_by_key.get((scope_id, arm.char_len_name), ())
                out_il: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
                for ta in t_arms:
                    for tg, tl, tprov in self.resolve_arm_char_len_cases(ta, scope_id, inter):
                        out_il.append((tg, tl, (*tprov, arm.origin)))
                return out_il
            dep_eid = self.param_entities_by_key.get((scope_id, arm.char_len_name))
            if dep_eid is not None:
                pv = self.builder.param_value(dep_eid)
                if pv is not None:
                    out_nl: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
                    for pc in pv.cases:
                        ig = self.arena.and_(inter, pc.guard)
                        if (
                            self.arena.satisfiable(ig) is not Proof.NO
                            and isinstance(pc.value, int)
                            and not isinstance(pc.value, bool)
                        ):
                            out_nl.append((ig, max(0, pc.value), (*pc.provenance, arm.origin)))
                    return out_nl
            return []
        if arm.char_len_value > 0:
            return [(inter, arm.char_len_value, (arm.origin,))]
        return [(inter, 1, (arm.origin,))]

    def infer_expr_type_under_guard(
        self, node_id: NodeID, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        if self.arena.satisfiable(active_guard) is Proof.NO or not self.builder.has_source_node(node_id):
            return []
        node = self.builder.source_node(node_id)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag == "Literal":
            lit_type = source_scalar_str(node, "lit_type").strip().upper()
            cat = intrinsic_category(lit_type)
            clen: int | None = None
            if cat is IntrinsicCategory.CHARACTER:
                lval, _ = eval_literal_value(node)
                clen = len(lval) if isinstance(lval, str) else None
            return [
                (kg, make_intrinsic_type(cat, kw, clen), kprov)
                for kg, kw, kprov in self.literal_kind_cases(node, scope_id, active_guard)
            ]
        if tag == "Identifier":
            raw = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
            arms = self.decls_by_key.get((scope_id, raw), ())
            out_id: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            for arm in arms:
                cat = intrinsic_category(arm.var_type)
                kcases = self.resolve_arm_kind_cases(arm, scope_id, active_guard)
                if cat is IntrinsicCategory.CHARACTER:
                    lcases = self.resolve_arm_char_len_cases(arm, scope_id, active_guard)
                    for kg, kw, kp in kcases:
                        for lg, lw, lp in lcases:
                            ig = self.arena.and_(kg, lg)
                            if self.arena.satisfiable(ig) is not Proof.NO:
                                out_id.append((ig, make_intrinsic_type(cat, kw, lw), (*kp, *lp, node.origin)))
                else:
                    for kg, kw, kp in kcases:
                        out_id.append((kg, make_intrinsic_type(cat, kw), (*kp, node.origin)))
            return out_id
        if tag == "UnaryOp":
            op_child = source_single_field(node, "operand")
            if isinstance(op_child, SourceChild):
                return self.infer_expr_type_under_guard(op_child.node_id, scope_id, active_guard)
            return []
        if tag == "BinaryOp":
            op = source_scalar_str(node, "op").strip().upper()
            lc = source_single_field(node, "left")
            rc = source_single_field(node, "right")
            if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                return []
            lts = self.infer_expr_type_under_guard(lc.node_id, scope_id, active_guard)
            rts = self.infer_expr_type_under_guard(rc.node_id, scope_id, active_guard)
            out_bt: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            for lg, lt, lp in lts:
                for rg, rt, rp in rts:
                    ig = self.arena.and_(lg, rg)
                    if self.arena.satisfiable(ig) is Proof.NO:
                        continue
                    res_t: IntrinsicTypeExpr | None = None
                    if op == "//":
                        if lt.category is IntrinsicCategory.CHARACTER and rt.category is IntrinsicCategory.CHARACTER:
                            ll = char_len_value(lt)
                            rl = char_len_value(rt)
                            res_t = make_intrinsic_type(
                                IntrinsicCategory.CHARACTER,
                                None,
                                (ll + rl) if (ll is not None and rl is not None) else None,
                            )
                    elif op in ("+", "-", "*", "/", "**"):
                        res_t = promote_numeric(lt, rt, self.int_w, self.real_w)
                    else:
                        res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                    if res_t is not None:
                        out_bt.append((ig, res_t, (*lp, *rp, node.origin)))
            return out_bt
        sub_parts = source_substring_parts(node)
        if sub_parts is not None:
            base_name, base_target_id, lo_id, hi_id = sub_parts
            base_cases: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            if base_name is not None:
                arms = self.decls_by_key.get((scope_id, base_name.lower()), ())
                for arm in arms:
                    cat = intrinsic_category(arm.var_type)
                    kcases = self.resolve_arm_kind_cases(arm, scope_id, active_guard)
                    if cat is IntrinsicCategory.CHARACTER:
                        lcases = self.resolve_arm_char_len_cases(arm, scope_id, active_guard)
                        for kg, kw, kp in kcases:
                            for lg, lw, lp in lcases:
                                ig = self.arena.and_(kg, lg)
                                if self.arena.satisfiable(ig) is not Proof.NO:
                                    base_cases.append((ig, make_intrinsic_type(cat, kw, lw), (*kp, *lp, node.origin)))
                    else:
                        for kg, kw, kp in kcases:
                            base_cases.append((kg, make_intrinsic_type(cat, kw), (*kp, node.origin)))
            elif base_target_id is not None:
                base_cases = self.infer_expr_type_under_guard(base_target_id, scope_id, active_guard)
            out_sub: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            for bg, bt, bprov in base_cases:
                if bt.category is not IntrinsicCategory.CHARACTER:
                    continue
                kw_sub = (
                    bt.kind.expression.value
                    if isinstance(bt.kind, ExplicitKind) and isinstance(bt.kind.expression, IntegerLiteral)
                    else None
                )
                lo_cases = (
                    self.eval_const_under_guard(lo_id, scope_id, bg)
                    if lo_id is not None
                    else [(bg, 1, (node.origin,))]
                )
                parent_clen = char_len_value(bt)
                hi_cases = (
                    self.eval_const_under_guard(hi_id, scope_id, bg)
                    if hi_id is not None
                    else ([(bg, parent_clen, bprov)] if parent_clen is not None else [])
                )
                static_covered = self.arena.false()
                if lo_cases and hi_cases:
                    for lg, lv, lp in lo_cases:
                        if not isinstance(lv, int) or isinstance(lv, bool):
                            continue
                        for hg, hv, hp in hi_cases:
                            if not isinstance(hv, int) or isinstance(hv, bool):
                                continue
                            ig = self.arena.and_(lg, hg)
                            if self.arena.satisfiable(ig) is not Proof.NO:
                                static_covered = self.arena.or_(static_covered, ig)
                                out_sub.append((
                                    ig,
                                    make_intrinsic_type(IntrinsicCategory.CHARACTER, kw_sub, max(0, hv - lv + 1)),
                                    (*bprov, *lp, *hp, node.origin),
                                ))
                rem_bg = self.arena.and_(bg, self.arena.not_(static_covered))
                if self.arena.satisfiable(rem_bg) is not Proof.NO:
                    out_sub.append((
                        rem_bg,
                        make_intrinsic_type(IntrinsicCategory.CHARACTER, kw_sub, None),
                        (*bprov, node.origin),
                    ))
            return out_sub
        if tag == "FunctionCall":
            solved = self.builder.solved_expr(node_id)
            if solved is not None:
                return [(active_guard, solved.type_expr, (node.origin,))]
            fn_name = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip().upper()
            actuals = extract_call_actuals(node)
            return self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
        return []

    def infer_call_type_cases(
        self,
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
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("INDEX", "SCAN", "VERIFY"):
            sec_key = "substring" if fn_name == "INDEX" else "set"
            bound, _ = bind_intrinsic_args(actuals, ("string", sec_key, "back", "kind"))
            if "kind" in bound:
                kvals = self.eval_const_under_guard(bound["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.INTEGER, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("LEN", "LEN_TRIM", "ICHAR", "IACHAR", "INT", "FLOOR", "CEILING", "NINT"):
            bound, _ = bind_intrinsic_args(actuals, ("x", "kind"))
            if "kind" in bound:
                kvals = self.eval_const_under_guard(bound["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.INTEGER, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("CHAR", "ACHAR", "NEW_LINE"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.CHARACTER, None, 1), (origin,))]
        if fn_name in ("TRIM", "ADJUSTL", "ADJUSTR", "REPEAT"):
            bound, _ = bind_intrinsic_args(actuals, ("string", "ncopies"))
            if fn_name == "REPEAT" and "string" in bound and "ncopies" in bound:
                sc = self.eval_const_under_guard(bound["string"], scope_id, active_guard)
                nc = self.eval_const_under_guard(bound["ncopies"], scope_id, active_guard)
                if sc and nc:
                    out_rep: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                    for sg, sv, sp in sc:
                        for ng, nv, np in nc:
                            ig = self.arena.and_(sg, ng)
                            if (
                                self.arena.satisfiable(ig) is not Proof.NO
                                and isinstance(sv, str)
                                and isinstance(nv, int)
                                and not isinstance(nv, bool)
                            ):
                                out_rep.append((
                                    ig,
                                    make_intrinsic_type(IntrinsicCategory.CHARACTER, None, len(sv) * max(0, nv)),
                                    (*sp, *np, origin),
                                ))
                    if out_rep:
                        return out_rep
            if "string" in bound:
                return self.infer_expr_type_under_guard(bound["string"], scope_id, active_guard)
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.CHARACTER, None), (origin,))]
        if fn_name in ("DBLE", "DPROD"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, KIND_DOUBLE), (origin,))]
        if fn_name == "SNGL":
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, 4), (origin,))]
        if fn_name in ("REAL", "FLOAT"):
            bound, _ = bind_intrinsic_args(actuals, ("a", "kind"))
            if "kind" in bound:
                kvals = self.eval_const_under_guard(bound["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.REAL, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            if "a" in bound and fn_name == "REAL":
                acases = self.infer_expr_type_under_guard(bound["a"], scope_id, active_guard)
                out_rl: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for ag, at, ap in acases:
                    if at.category is IntrinsicCategory.COMPLEX:
                        kw = effective_width(at, self.int_w, self.real_w)
                        is_def = isinstance(at.kind, DefaultKind)
                        out_rl.append((
                            ag,
                            make_intrinsic_type(IntrinsicCategory.REAL, None if is_def else kw),
                            (*ap, origin),
                        ))
                    else:
                        out_rl.append((ag, make_intrinsic_type(IntrinsicCategory.REAL, None), (*ap, origin)))
                if out_rl:
                    return out_rl
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
        if fn_name == "DCMPLX":
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, KIND_DOUBLE), (origin,))]
        if fn_name == "CMPLX":
            bound, _ = bind_intrinsic_args(actuals, ("x", "y", "kind"))
            if "kind" in bound:
                kvals = self.eval_const_under_guard(bound["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.COMPLEX, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
        if fn_name in ("AIMAG", "DIMAG"):
            if actuals:
                acases = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                return [
                    (
                        ag,
                        make_intrinsic_type(
                            IntrinsicCategory.REAL,
                            KIND_DOUBLE
                            if fn_name == "DIMAG"
                            else (
                                None
                                if isinstance(at.kind, DefaultKind)
                                else effective_width(at, self.int_w, self.real_w)
                            ),
                        ),
                        (*ap, origin),
                    )
                    for ag, at, ap in acases
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
        if fn_name in ("CONJG", "DCONJG"):
            if fn_name == "DCONJG":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, KIND_DOUBLE), (origin,))]
            if actuals:
                return self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
        if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS"):
            if fn_name == "IABS":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
            if fn_name in ("DABS", "CDABS"):
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, KIND_DOUBLE), (origin,))]
            if fn_name == "CABS":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, 4), (origin,))]
            if actuals:
                acases = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                return [
                    (
                        ag,
                        (
                            make_intrinsic_type(
                                IntrinsicCategory.REAL,
                                None
                                if isinstance(at.kind, DefaultKind)
                                else effective_width(at, self.int_w, self.real_w),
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
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (origin,))]
        if fn_name in ("MIN", "MAX", "MOD", "MODULO", "SIGN", "DIM", "MERGE"):
            arg_nodes = [a[1] for a in (actuals[:2] if fn_name == "MERGE" else actuals)]
            if not arg_nodes:
                return []
            cur = self.infer_expr_type_under_guard(arg_nodes[0], scope_id, active_guard)
            for nxt in arg_nodes[1:]:
                next_types = self.infer_expr_type_under_guard(nxt, scope_id, active_guard)
                merged: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for cur_g, cur_t, cur_p in cur:
                    for nxt_g, nxt_t, nxt_p in next_types:
                        ig = self.arena.and_(cur_g, nxt_g)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if cur_t.category is IntrinsicCategory.CHARACTER and nxt_t.category is IntrinsicCategory.CHARACTER:
                            ll = char_len_value(cur_t)
                            rl = char_len_value(nxt_t)
                            merged.append((
                                ig,
                                make_intrinsic_type(
                                    IntrinsicCategory.CHARACTER,
                                    None,
                                    max(ll, rl) if (ll is not None and rl is not None) else None,
                                ),
                                (*cur_p, *nxt_p, origin),
                            ))
                        elif (
                            cur_t.category is IntrinsicCategory.LOGICAL
                            and nxt_t.category is IntrinsicCategory.LOGICAL
                            and fn_name == "MERGE"
                        ):
                            merged.append((ig, cur_t, (*cur_p, *nxt_p, origin)))
                        else:
                            pt = promote_numeric(cur_t, nxt_t, self.int_w, self.real_w)
                            if pt is not None:
                                merged.append((ig, pt, (*cur_p, *nxt_p, origin)))
                cur = merged
            return cur
        if actuals:
            return self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
        return []

    def _cross_eval(
        self,
        nodes: tuple[NodeID, ...],
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> list[tuple[GuardID, tuple[CONST_VALUE, ...], tuple[OriginID, ...]]]:
        combos: list[tuple[GuardID, tuple[CONST_VALUE, ...], tuple[OriginID, ...]]] = [
            (active_guard, (), ())
        ]
        for nid in nodes:
            vcases = self.eval_const_under_guard(nid, scope_id, active_guard)
            nxt: list[tuple[GuardID, tuple[CONST_VALUE, ...], tuple[OriginID, ...]]] = []
            for cg, cvals, cprov in combos:
                for vg, vval, vprov in vcases:
                    ig = self.arena.and_(cg, vg)
                    if self.arena.satisfiable(ig) is not Proof.NO:
                        nxt.append((ig, (*cvals, vval), (*cprov, *vprov)))
            combos = nxt
            if not combos:
                break
        return combos

    def _eval_intrinsic_call(
        self,
        node: SourceNode,
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        fn_name = (
            source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        ).strip().upper()
        actuals = extract_call_actuals(node)
        if fn_name == "KIND":
            if len(actuals) != 1:
                return []
            tcases = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
            return [
                (tg, effective_width(tt, self.int_w, self.real_w), (*tp, node.origin))
                for tg, tt, tp in tcases
            ]
        if fn_name == "BIT_SIZE":
            if len(actuals) != 1:
                return []
            tcases = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
            return [
                (tg, effective_width(tt, self.int_w, self.real_w) * 8, (*tp, node.origin))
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
            tcases = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
            out_m: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for tg, tt, tp in tcases:
                w = effective_width(tt, self.int_w, self.real_w)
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
            bound, _ = bind_intrinsic_args(actuals, ("r",))
            if "r" not in bound:
                return []
            out_si: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (rv,), cp in self._cross_eval((bound["r"],), scope_id, active_guard):
                if isinstance(rv, int) and not isinstance(rv, bool):
                    res = select_kind_from_precision("SELECTED_INT_KIND", rv)
                    if res is not None:
                        out_si.append((cg, res, (*cp, node.origin)))
            return out_si
        if fn_name == "SELECTED_REAL_KIND":
            bound, _ = bind_intrinsic_args(actuals, ("p", "r", "radix"))
            if not any(k in bound for k in ("p", "r", "radix")):
                return []
            ordered_keys = [k for k in ("p", "r", "radix") if k in bound]
            nodes = tuple(bound[k] for k in ordered_keys)
            out_sr: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(nodes, scope_id, active_guard):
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
            bound, _ = bind_intrinsic_args(actuals, ("name",))
            if "name" not in bound:
                return []
            out_sc: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (nv,), cp in self._cross_eval((bound["name"],), scope_id, active_guard):
                if isinstance(nv, str):
                    res = select_char_kind(nv)
                    if res is not None:
                        out_sc.append((cg, res, (*cp, node.origin)))
            return out_sc
        if fn_name == "LEN":
            bound, _ = bind_intrinsic_args(actuals, ("string", "kind"))
            if "string" not in bound:
                return []
            s_id = bound["string"]
            tcases = self.infer_expr_type_under_guard(s_id, scope_id, active_guard)
            out_len: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for tg, tt, tp in tcases:
                if tt.category is IntrinsicCategory.CHARACTER:
                    clen_v = char_len_value(tt)
                    if clen_v is not None:
                        out_len.append((tg, clen_v, (*tp, node.origin)))
            if out_len:
                return out_len
            for cg, (sv,), cp in self._cross_eval((s_id,), scope_id, active_guard):
                if isinstance(sv, str):
                    out_len.append((cg, len(sv), (*cp, node.origin)))
            return out_len
        if fn_name in ("LEN_TRIM", "TRIM"):
            bound, _ = bind_intrinsic_args(actuals, ("string", "kind"))
            if "string" not in bound:
                return []
            out_tr: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (sv,), cp in self._cross_eval((bound["string"],), scope_id, active_guard):
                if isinstance(sv, str):
                    trimmed = sv.rstrip(" ")
                    out_tr.append((
                        cg,
                        len(trimmed) if fn_name == "LEN_TRIM" else trimmed,
                        (*cp, node.origin),
                    ))
            return out_tr
        if fn_name == "REPEAT":
            bound, _ = bind_intrinsic_args(actuals, ("string", "ncopies"))
            if "string" not in bound or "ncopies" not in bound:
                return []
            out_rp: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (sv, nv), cp in self._cross_eval(
                (bound["string"], bound["ncopies"]), scope_id, active_guard
            ):
                if isinstance(sv, str) and isinstance(nv, int) and not isinstance(nv, bool) and nv >= 0:
                    out_rp.append((cg, sv * nv, (*cp, node.origin)))
            return out_rp
        if fn_name in ("CHAR", "ACHAR"):
            bound, _ = bind_intrinsic_args(actuals, ("i", "kind"))
            if "i" not in bound:
                return []
            out_ch: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (iv,), cp in self._cross_eval((bound["i"],), scope_id, active_guard):
                if isinstance(iv, int) and not isinstance(iv, bool) and 0 <= iv <= 255:
                    out_ch.append((cg, chr(iv), (*cp, node.origin)))
            return out_ch
        if fn_name in ("ICHAR", "IACHAR"):
            bound, _ = bind_intrinsic_args(actuals, ("c", "kind"))
            if "c" not in bound:
                return []
            out_ic: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (cv,), cp in self._cross_eval((bound["c"],), scope_id, active_guard):
                if isinstance(cv, str) and cv:
                    out_ic.append((cg, ord(cv[0]), (*cp, node.origin)))
            return out_ic
        if fn_name == "NEW_LINE":
            return [(active_guard, "\n", (node.origin,))]
        if fn_name in ("INT", "IFIX", "IDINT", "REAL", "DBLE", "SNGL", "FLOAT"):
            bound, _ = bind_intrinsic_args(actuals, ("a", "kind"))
            if "a" not in bound:
                return []
            out_cv: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (av,), cp in self._cross_eval((bound["a"],), scope_id, active_guard):
                if isinstance(av, bool) or not isinstance(av, (int, float, complex)):
                    continue
                scalar_real = av.real if isinstance(av, complex) else av
                res_v: CONST_VALUE = (
                    int(scalar_real) if fn_name in ("INT", "IFIX", "IDINT") else float(scalar_real)
                )
                out_cv.append((cg, res_v, (*cp, node.origin)))
            return out_cv
        if fn_name in ("CMPLX", "DCMPLX"):
            bound, _ = bind_intrinsic_args(actuals, ("x", "y", "kind"))
            if "x" not in bound:
                return []
            nodes = (bound["x"], bound["y"]) if "y" in bound else (bound["x"],)
            out_cx: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(nodes, scope_id, active_guard):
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
            out_ci: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (zv,), cp in self._cross_eval((actuals[0][1],), scope_id, active_guard):
                if isinstance(zv, complex):
                    res_z: CONST_VALUE = (
                        float(zv.imag)
                        if fn_name in ("AIMAG", "DIMAG")
                        else complex(zv.real, -zv.imag)
                    )
                    out_ci.append((cg, res_z, (*cp, node.origin)))
            return out_ci
        if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS"):
            if len(actuals) != 1:
                return []
            out_ab: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (av,), cp in self._cross_eval((actuals[0][1],), scope_id, active_guard):
                if isinstance(av, bool) or not isinstance(av, (int, float, complex)):
                    continue
                out_ab.append((cg, abs(av), (*cp, node.origin)))
            return out_ab
        if fn_name in ("FLOOR", "CEILING", "NINT", "ANINT", "DNINT"):
            if not actuals:
                return []
            out_rn: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (av,), cp in self._cross_eval((actuals[0][1],), scope_id, active_guard):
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
            out_b2: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (lv, rv), cp in self._cross_eval((actuals[0][1], actuals[1][1]), scope_id, active_guard):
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
                    out_b2.append((
                        cg,
                        diff if diff > 0 else (0 if isinstance(diff, int) else 0.0),
                        (*cp, node.origin),
                    ))
                else:
                    out_b2.append((cg, float(lv) * float(rv), (*cp, node.origin)))
            return out_b2
        if fn_name in ("MIN", "MAX", "MIN0", "MAX0", "AMIN1", "AMAX1", "DMIN1", "DMAX1"):
            if len(actuals) < 2:
                return []
            nodes = tuple(n for _k, n in actuals)
            out_mm: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(nodes, scope_id, active_guard):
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
            tcases = self.infer_expr_type_under_guard(nodes[0], scope_id, active_guard)
            bit_combos: list[tuple[GuardID, tuple[CONST_VALUE, ...], int, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(nodes, scope_id, active_guard):
                for tg, tt, tp in tcases:
                    ig = self.arena.and_(cg, tg)
                    if self.arena.satisfiable(ig) is not Proof.NO:
                        bit_combos.append((
                            ig,
                            vals,
                            effective_width(tt, self.int_w, self.real_w) * 8,
                            (*cp, *tp),
                        ))
            out_bit: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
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
            bound, _ = bind_intrinsic_args(actuals, ("tsource", "fsource", "mask"))
            if not all(k in bound for k in ("tsource", "fsource", "mask")):
                return []
            out_mg: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (tv, fv, mv), cp in self._cross_eval(
                (bound["tsource"], bound["fsource"], bound["mask"]), scope_id, active_guard
            ):
                if isinstance(mv, bool):
                    out_mg.append((cg, tv if mv else fv, (*cp, node.origin)))
            return out_mg
        if fn_name in ("ADJUSTL", "ADJUSTR"):
            bound, _ = bind_intrinsic_args(actuals, ("string",))
            if "string" not in bound:
                return []
            out_adj: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (sv,), cp in self._cross_eval((bound["string"],), scope_id, active_guard):
                if isinstance(sv, str):
                    res_adj = (
                        sv.lstrip(" ").ljust(len(sv), " ")
                        if fn_name == "ADJUSTL"
                        else sv.rstrip(" ").rjust(len(sv), " ")
                    )
                    out_adj.append((cg, res_adj, (*cp, node.origin)))
            return out_adj
        if fn_name in ("INDEX", "SCAN", "VERIFY"):
            sec_key = "substring" if fn_name == "INDEX" else "set"
            bound, _ = bind_intrinsic_args(actuals, ("string", sec_key, "back", "kind"))
            if "string" not in bound or sec_key not in bound:
                return []
            eval_nodes: tuple[NodeID, ...] = (
                (bound["string"], bound[sec_key], bound["back"])
                if "back" in bound
                else (bound["string"], bound[sec_key])
            )
            out_isv: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(eval_nodes, scope_id, active_guard):
                sv, pv = vals[0], vals[1]
                if not isinstance(sv, str) or not isinstance(pv, str):
                    continue
                back_flag = False
                if len(vals) >= 3:
                    if not isinstance(vals[2], bool):
                        continue
                    back_flag = vals[2]
                if fn_name == "INDEX":
                    if pv == "":
                        res_pos = len(sv) + 1 if back_flag else 1
                    else:
                        pos0 = sv.rfind(pv) if back_flag else sv.find(pv)
                        res_pos = pos0 + 1 if pos0 >= 0 else 0
                elif fn_name == "SCAN":
                    indices = [i + 1 for i, ch in enumerate(sv) if ch in pv]
                    res_pos = (indices[-1] if back_flag else indices[0]) if indices else 0
                else:
                    indices = [i + 1 for i, ch in enumerate(sv) if ch not in pv]
                    res_pos = (indices[-1] if back_flag else indices[0]) if indices else 0
                out_isv.append((cg, res_pos, (*cp, node.origin)))
            return out_isv
        return []

    def eval_const_under_guard(
        self, node_id: NodeID, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        """Evaluate *node_id* to guarded compile-time constant cases under *active_guard*."""
        if self.arena.satisfiable(active_guard) is Proof.NO:
            return []
        node = self.builder.source_node(node_id)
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
                rcases = self.eval_const_under_guard(comp_nodes[0], scope_id, active_guard)
                icases = self.eval_const_under_guard(comp_nodes[1], scope_id, active_guard)
                out_cx: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
                for rg, rv, rp in rcases:
                    for ig, iv, ip in icases:
                        inter = self.arena.and_(rg, ig)
                        if (
                            self.arena.satisfiable(inter) is not Proof.NO
                            and isinstance(rv, (int, float))
                            and not isinstance(rv, bool)
                            and isinstance(iv, (int, float))
                            and not isinstance(iv, bool)
                        ):
                            out_cx.append((inter, complex(float(rv), float(iv)), (*rp, *ip, node.origin)))
                return out_cx
            val, _lt = eval_literal_value(node)
            if val is None:
                return []
            return [(active_guard, val, (node.origin,))]
        sub_parts = source_substring_parts(node)
        if sub_parts is not None:
            base_name, base_target_id, lo_id, hi_id = sub_parts
            str_cases: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            if base_name is not None:
                dep_eid = self.param_entities_by_key.get((scope_id, base_name.lower()))
                pv = self.builder.param_value(dep_eid) if dep_eid is not None else None
                if pv is not None:
                    for case in pv.cases:
                        inter = self.arena.and_(active_guard, case.guard)
                        if self.arena.satisfiable(inter) is not Proof.NO:
                            str_cases.append((inter, case.value, (*case.provenance, node.origin)))
            elif base_target_id is not None:
                str_cases = self.eval_const_under_guard(base_target_id, scope_id, active_guard)
            out_sub_c: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for sg, sv, sprov in str_cases:
                if not isinstance(sv, str):
                    continue
                lcases = (
                    self.eval_const_under_guard(lo_id, scope_id, sg)
                    if lo_id is not None
                    else [(sg, 1, (node.origin,))]
                )
                hcases = (
                    self.eval_const_under_guard(hi_id, scope_id, sg)
                    if hi_id is not None
                    else [(sg, len(sv), sprov)]
                )
                for lg, lv, lp in lcases:
                    if not isinstance(lv, int) or isinstance(lv, bool):
                        continue
                    for hg, hv, hp in hcases:
                        if not isinstance(hv, int) or isinstance(hv, bool):
                            continue
                        ig = self.arena.and_(lg, hg)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if lv > hv:
                            sub_val = ""
                        elif 1 <= lv and hv <= len(sv):
                            sub_val = sv[lv - 1 : hv]
                        else:
                            continue
                        out_sub_c.append((ig, sub_val, (*sprov, *lp, *hp, node.origin)))
            return out_sub_c
        if tag == "Identifier":
            raw = source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            dep_eid = self.param_entities_by_key.get((scope_id, raw.strip().lower()))
            if dep_eid is None:
                return []
            pv = self.builder.param_value(dep_eid)
            if pv is None:
                return []
            out: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for case in pv.cases:
                inter = self.arena.and_(active_guard, case.guard)
                if self.arena.satisfiable(inter) is not Proof.NO:
                    out.append((inter, case.value, (*case.provenance, node.origin)))
            return out
        if tag == "UnaryOp":
            op = source_scalar_str(node, "op").strip().upper()
            op_child = source_single_field(node, "operand")
            if not isinstance(op_child, SourceChild):
                return []
            inner = self.eval_const_under_guard(op_child.node_id, scope_id, active_guard)
            out_u: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for g, v, prov in inner:
                res = apply_unary_const(op, v)
                if res is not None:
                    out_u.append((g, res, (*prov, node.origin)))
            return out_u
        if tag == "BinaryOp":
            op = source_scalar_str(node, "op").strip().upper()
            lc = source_single_field(node, "left")
            rc = source_single_field(node, "right")
            if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                return []
            lcases = self.eval_const_under_guard(lc.node_id, scope_id, active_guard)
            rcases = self.eval_const_under_guard(rc.node_id, scope_id, active_guard)
            out_b: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for lg, lv, lprov in lcases:
                for rg, rv, rprov in rcases:
                    inter = self.arena.and_(lg, rg)
                    if self.arena.satisfiable(inter) is Proof.NO:
                        continue
                    res = apply_binary_const(op, lv, rv)
                    if res is not None:
                        out_b.append((inter, res, (*lprov, *rprov, node.origin)))
            return out_b
        if tag == "FunctionCall":
            return self._eval_intrinsic_call(node, scope_id, active_guard)
        return []
