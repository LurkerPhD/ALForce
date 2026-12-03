"""Constant, inquiry, intrinsic, and guarded type evaluation helpers for SemanticSolvePass."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import product
import math
import struct

from src.abi.names import default_int_type_name, default_real_type_name
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CollectedDeclArm,
    CollectedDerivedTypeRecord,
    CollectedTypeMemberRecord,
    SemanticBuilder,
    normalize_derived_type_spelling,
    source_array_subscripts,
    source_field,
    source_implied_do_all_parts,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from src.hir.semantic_plans import NoShape, ShapeForm, ShapeSpec
from src.hir.semantic_values import (
    AssumedCharacterLength,
    ConstArrayValue,
    DefaultCharacterLength,
    DefaultKind,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    ExplicitCharacterLength,
    ExplicitKind,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
    NodeID,
    OriginID,
    ScalarConstValue,
    ScopeID,
    SemanticConstValue,
)
from src.hir.source_model import (
    ActualKeywordToken,
    NoSourceValue,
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
    SourceTypeSelectorSyntax,
)
from src.intrinsics import (
    ARRAY_TRANSFORM_DUMMY_NAMES,
    ELEMENTAL_INTRINSICS,
    KEYWORD_DUMMY_ORDER,
    intrinsic_module_kind,
)
from src.kind_defaults import (
    _MODEL_BY_TYPE,
    KIND_CHARACTER,
    KIND_DOUBLE,
    select_char_kind,
    select_kind_from_precision,
)
from src.passes.solve_array_const import (
    MAX_CONST_ARRAY_ELEMENTS,
    _col_major_strides,
    _elem_byte_size,
    _pack_scalar_bytes,
    _prod,
    _unpack_scalar_bytes,
    apply_binary_semantic_const,
    apply_unary_semantic_const,
    coerce_const_for_decl,
    coerce_scalar_to_type,
    default_scalar_for_type,
    eval_const_array_subscript,
    eval_cshift_const,
    eval_dot_product_const,
    eval_eoshift_const,
    eval_findloc_const,
    eval_matmul_const,
    eval_merge_const,
    eval_minmaxloc_const,
    eval_pack_const,
    eval_reduction_const,
    eval_reshape_const,
    eval_spread_const,
    eval_transfer_bytes_for_const,
    eval_transfer_const,
    eval_transpose_const,
    eval_unpack_const,
)
from src.type_mapping import character_literal_payload

ALLOWED_KINDS: dict[IntrinsicCategory, frozenset[int]] = {
    IntrinsicCategory.INTEGER: frozenset({1, 2, 4, 8}),
    IntrinsicCategory.REAL: frozenset({4, 8, 16}),
    IntrinsicCategory.LOGICAL: frozenset({1, 2, 4, 8}),
    IntrinsicCategory.COMPLEX: frozenset({4, 8, 16}),
    IntrinsicCategory.CHARACTER: frozenset({KIND_CHARACTER, 4}),
}

CONST_VALUE = SemanticConstValue
SCALAR_VALUE = ScalarConstValue


@dataclass(frozen=True, slots=True)
class _ConstStruct:
    type_rec: CollectedDerivedTypeRecord
    fields: dict[str, CONST_VALUE | "_ConstStruct" | "_ConstStructArray"]


@dataclass(frozen=True, slots=True)
class _ConstStructArray:
    shape: tuple[int, ...]
    lower_bounds: tuple[int, ...]
    elements: tuple[_ConstStruct, ...]


def collect_node_ref_names(
    builder: SemanticBuilder,
    node_id: NodeID,
    out: set[str],
    seen: set[NodeID] | None = None,
    *,
    local_vars: frozenset[str] = frozenset(),
    in_array_ctor: bool = False,
) -> None:
    """Collect all identifier and named-kind names referenced under *node_id*."""
    if seen is None:
        seen = set()
    if (not local_vars and not in_array_ctor and node_id in seen) or not builder.has_source_node(node_id):
        return
    if not local_vars and not in_array_ctor:
        seen.add(node_id)
    node = builder.source_node(node_id)
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""

    if tag == "ArrayConstructor":
        for fld in node.fields:
            for item in fld.items:
                if isinstance(item, SourceChild):
                    collect_node_ref_names(
                        builder, item.node_id, out, seen, local_vars=local_vars, in_array_ctor=True
                    )
                elif isinstance(item, SourceSequenceValue):
                    for sub in item.items:
                        if isinstance(sub, SourceChild):
                            collect_node_ref_names(
                                builder, sub.node_id, out, seen, local_vars=local_vars, in_array_ctor=True
                            )
        return

    if tag == "ImpliedDo":
        ido_all = source_implied_do_all_parts(node)
        if ido_all is not None:
            var_name, body_ids, start_id, end_id, step_id = ido_all
            for cid in (start_id, end_id, step_id):
                if cid is not None:
                    collect_node_ref_names(
                        builder, cid, out, seen, local_vars=local_vars, in_array_ctor=False
                    )
            next_locals = (local_vars | {var_name.lower()}) if in_array_ctor else local_vars
            for body_id in body_ids:
                collect_node_ref_names(
                    builder, body_id, out, seen, local_vars=next_locals, in_array_ctor=in_array_ctor
                )
            return

    if node.kind is SourceNodeKind.DESIGNATOR:
        raw_desig = source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        low_desig = raw_desig.strip().lower()
        if low_desig and low_desig not in local_vars:
            out.add(low_desig)
    elif tag == "FunctionCall":
        raw_fn = source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        low_fn = raw_fn.strip().lower()
        if low_fn and low_fn not in local_vars:
            out.add(low_fn)

    stack: list[object] = []
    for fld in node.fields:
        stack.extend(fld.items)
    while stack:
        val = stack.pop()
        if isinstance(val, SourceChild):
            collect_node_ref_names(
                builder, val.node_id, out, seen, local_vars=local_vars, in_array_ctor=False
            )
        elif isinstance(val, SourceActual):
            stack.append(val.value)
        elif hasattr(val, "choice") and isinstance(getattr(val, "choice"), SourceChoice):
            stack.append(getattr(val, "choice"))
        elif hasattr(val, "expression_node") and isinstance(getattr(val, "expression_node"), NodeID):
            collect_node_ref_names(
                builder, getattr(val, "expression_node"), out, seen,
                local_vars=local_vars, in_array_ctor=False,
            )
        elif isinstance(val, SourceLiteralKindSyntax):
            if (
                val.form is SourceLiteralKindForm.NAMED
                and isinstance(val.name, SourceNameSyntax)
            ):
                klow = val.name.spelling.strip().lower()
                if klow not in local_vars:
                    out.add(klow)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                stack.extend(alt.items)
        elif isinstance(val, SourceFieldValueChoice):
            for val_alt in val.alternatives:
                stack.append(val_alt.value)
        elif hasattr(val, "entries") and isinstance(getattr(val, "entries"), tuple):
            for entry in getattr(val, "entries"):
                if hasattr(entry, "value"):
                    stack.append(getattr(entry, "value"))
        elif hasattr(val, "items") and isinstance(getattr(val, "items"), tuple):
            stack.extend(getattr(val, "items"))
        elif hasattr(val, "expression"):
            stack.append(getattr(val, "expression"))


def eval_literal_value(node: SourceNode) -> tuple[SCALAR_VALUE | None, str]:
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
            norm = raw.split("_", 1)[0].replace("d", "e").replace("D", "E")
            return float(norm), lit_type
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return float(raw), lit_type
        return None, lit_type
    if lit_type in ("CHARACTER", "STRING"):
        if isinstance(raw, str):
            payload = character_literal_payload(raw)
            return (payload if payload is not None else raw), lit_type
        return str(raw), lit_type
    if lit_type == "HOLLERITH":
        from src.type_mapping import hollerith_chars
        s = str(raw)
        hc = hollerith_chars(s)
        return (hc if hc is not None else s), lit_type
    if lit_type == "INTEGER":
        if isinstance(raw, int) and not isinstance(raw, bool):
            return raw, lit_type
        if isinstance(raw, str):
            return int(raw.split("_", 1)[0]), lit_type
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
    if vt in ("CHARACTER", "STRING", "HOLLERITH"):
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


def apply_unary_const(op: str, val: SCALAR_VALUE) -> SCALAR_VALUE | None:
    """Evaluate a unary constant operator."""
    if op == "+":
        return +val if isinstance(val, (int, float, complex)) and not isinstance(val, bool) else None
    if op == "-":
        return -val if isinstance(val, (int, float, complex)) and not isinstance(val, bool) else None
    if op == ".NOT.":
        return (not val) if isinstance(val, bool) else None
    return None


def apply_binary_const(op: str, lv: SCALAR_VALUE, rv: SCALAR_VALUE) -> SCALAR_VALUE | None:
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
    pending: list[object] = list(reversed(source_field(node, "actuals")))
    while pending:
        item = pending.pop()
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
            pending.extend(reversed(item.items))
        elif isinstance(item, SourceChild):
            actuals.append((None, item.node_id))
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
    cases: Sequence[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]],
) -> CONST_VALUE | None:
    """Return the constant iff *cases* cover *domain* with a single unique value."""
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
    entity_shapes: dict[EntityID, GuardedValue[ShapeSpec | NoShape]] = field(
        default_factory=dict
    )
    _active_ext_type_keys: set[tuple[ScopeID, str]] = field(
        default_factory=set, init=False, repr=False
    )
    _derived_const_cache: dict[
        tuple[EntityID, GuardID, ScopeID],
        list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]],
    ] = field(default_factory=dict, init=False, repr=False)

    def _scope_widths(self, scope_id: ScopeID) -> tuple[int, int]:
        opts = self.builder.file_compile_options(scope_id.file_id)
        return opts.int_width, opts.real_width

    def _resolve_param_eids(
        self, scope_id: ScopeID, low: str, active_guard: GuardID
    ) -> list[tuple[GuardID, EntityID]]:
        dep_eid = self.param_entities_by_key.get((scope_id, low))
        if dep_eid is not None:
            return [(active_guard, dep_eid)]
        resolved = self.builder.resolve_name_in_scope(scope_id, low, active_guard)
        return [(c.guard, c.entity_id) for c in resolved.cases]

    def named_kind_cases(
        self, kname: str, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
        low = kname.strip().lower()
        out_nk: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
        for c_guard, dep_eid in self._resolve_param_eids(scope_id, low, active_guard):
            spec = self.builder.intrinsic_module_entity(dep_eid)
            if spec is not None and spec.is_width_only and isinstance(spec.const_value, int) and not isinstance(spec.const_value, bool):
                out_nk.append((c_guard, spec.const_value, ()))
                continue
            pv = self.builder.param_value(dep_eid)
            if pv is not None:
                for case in pv.cases:
                    inter = self.arena.and_(c_guard, case.guard)
                    if (
                        self.arena.satisfiable(inter) is not Proof.NO
                        and isinstance(case.value, int)
                        and not isinstance(case.value, bool)
                    ):
                        out_nk.append((inter, case.value, case.provenance))
                continue
            spec = self.builder.intrinsic_module_entity(dep_eid)
            if spec is not None and spec.kind_category == "kind_param" and isinstance(spec.const_value, int) and not isinstance(spec.const_value, bool):
                out_nk.append((c_guard, spec.const_value, ()))
        if out_nk:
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
                eff_iw, eff_rw = self._scope_widths(scope_id)
                t0 = self.infer_expr_type_under_guard(comp_nodes[0], scope_id, active_guard)
                t1 = self.infer_expr_type_under_guard(comp_nodes[1], scope_id, active_guard)
                out_c: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
                for g0, ty0, p0 in t0:
                    for g1, ty1, p1 in t1:
                        inter = self.arena.and_(g0, g1)
                        if self.arena.satisfiable(inter) is Proof.NO:
                            continue
                        w0 = (
                            effective_width(ty0, eff_iw, eff_rw)
                            if ty0.category is IntrinsicCategory.REAL
                            else eff_rw
                        )
                        w1 = (
                            effective_width(ty1, eff_iw, eff_rw)
                            if ty1.category is IntrinsicCategory.REAL
                            else eff_rw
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
        self,
        arm: CollectedDeclArm,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
        inter = self.arena.and_(active_guard, arm.guard)
        if self.arena.satisfiable(inter) is Proof.NO:
            return []
        if arm.char_len_deferred:
            return []
        if arm.char_len_is_assumed:
            pv = self.builder.param_value(arm.entity_id)
            if pv is None:
                return []
            out_al: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
            for pc in pv.cases:
                ig = self.arena.and_(inter, pc.guard)
                if self.arena.satisfiable(ig) is Proof.NO:
                    continue
                if isinstance(pc.value, str):
                    out_al.append((ig, len(pc.value), (*pc.provenance, arm.origin)))
                elif isinstance(pc.value, ConstArrayValue):
                    if pc.value.elements and isinstance(pc.value.elements[0], str):
                        out_al.append((ig, len(pc.value.elements[0]), (*pc.provenance, arm.origin)))
                    elif arm.initializer_node is not None:
                        inits = self.infer_expr_type_under_guard(
                            arm.initializer_node, scope_id, ig, local_types=local_types
                        )
                        clen_i = next(
                            (char_len_value(it) for _g, it, _p in inits if it.category is IntrinsicCategory.CHARACTER),
                            None,
                        )
                        out_al.append((ig, max(0, clen_i) if clen_i is not None else 0, (*pc.provenance, arm.origin)))
            return out_al
        if arm.char_len_expr_node is not None:
            lvals = self.eval_const_under_guard(
                arm.char_len_expr_node, scope_id, inter, local_types=local_types
            )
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
                    for tg, tl, tprov in self.resolve_arm_char_len_cases(
                        ta, scope_id, inter, local_types=local_types
                    ):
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

    def resolve_type_spec_under_guard(
        self, type_spec_id: NodeID, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        if not self.builder.has_source_node(type_spec_id):
            return []
        ts_node = self.builder.source_node(type_spec_id)
        vt = (
            source_scalar_str(ts_node, "var_type")
            or source_scalar_str(ts_node, "category")
        ).strip().upper()
        if not vt or source_scalar_str(ts_node, "derived_name").strip() or vt not in (
            "INTEGER",
            "REAL",
            "DOUBLE PRECISION",
            "DOUBLE",
            "COMPLEX",
            "DOUBLE COMPLEX",
            "DOUBLE_COMPLEX",
            "CHARACTER",
            "STRING",
            "HOLLERITH",
            "LOGICAL",
        ):
            return []
        cat = intrinsic_category(vt)
        k_val = source_scalar_int(ts_node, "kind", 0) or source_scalar_int(ts_node, "kind_value", 0)
        k_name = source_scalar_str(ts_node, "kind_name").strip().lower()
        k_sel = source_single_field(ts_node, "kind_selector")
        k_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]]
        if vt in ("DOUBLE PRECISION", "DOUBLE COMPLEX"):
            k_cases = [(active_guard, KIND_DOUBLE, (ts_node.origin,))]
        elif isinstance(k_sel, SourceTypeSelectorSyntax) and isinstance(k_sel.expression, SourceChild):
            kvals = self.eval_const_under_guard(k_sel.expression.node_id, scope_id, active_guard)
            k_cases = [
                (kg, kv, (*kp, ts_node.origin))
                for kg, kv, kp in kvals
                if isinstance(kv, int) and not isinstance(kv, bool)
            ]
        elif k_name:
            k_cases = [
                (kg, kv, (*kp, ts_node.origin))
                for kg, kv, kp in self.named_kind_cases(k_name, scope_id, active_guard)
            ]
        elif k_val > 0:
            k_cases = [(active_guard, k_val, (ts_node.origin,))]
        else:
            k_cases = [(active_guard, None, (ts_node.origin,))]

        if cat is not IntrinsicCategory.CHARACTER:
            return [(kg, make_intrinsic_type(cat, kw), kp) for kg, kw, kp in k_cases]

        ls_field = source_single_field(ts_node, "length_selector")
        if isinstance(ls_field, SourceTypeSelectorSyntax):
            ls_expr = ls_field.expression
            len_part = (
                ls_expr.items[0]
                if isinstance(ls_expr, SourceSequenceValue) and ls_expr.items
                else ls_expr
            )
            if isinstance(len_part, SourceChild):
                lvals = self.eval_const_under_guard(len_part.node_id, scope_id, active_guard)
                out_ch: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for kg, kw, kp in k_cases:
                    for lg, lv, lp in lvals:
                        if isinstance(lv, int) and not isinstance(lv, bool):
                            ig = self.arena.and_(kg, lg)
                            if self.arena.satisfiable(ig) is not Proof.NO:
                                out_ch.append((
                                    ig,
                                    make_intrinsic_type(cat, kw, max(0, lv)),
                                    (*kp, *lp),
                                ))
                if out_ch:
                    return out_ch
                from src.hir.semantic_values import SpecificationCharacterLength

                return [
                    (
                        kg,
                        IntrinsicTypeExpr(
                            category=cat,
                            kind=ExplicitKind(IntegerLiteral(kw, DefaultKind()))
                            if kw is not None and kw > 0
                            else DefaultKind(),
                            character_length=SpecificationCharacterLength(len_part.node_id),
                        ),
                        (*kp, ts_node.origin),
                    )
                    for kg, kw, kp in k_cases
                ]
        l_static = source_scalar_int(ts_node, "length", 0)
        return [
            (kg, make_intrinsic_type(cat, kw, l_static if l_static > 0 else None), kp)
            for kg, kw, kp in k_cases
        ]

    def _entity_is_array(self, scope_id: ScopeID, low_name: str, guard: GuardID) -> bool:
        arms = self.decls_by_key.get((scope_id, low_name), ())
        if arms:
            eid = arms[0].entity_id
            shp = self.entity_shapes.get(eid)
            if shp is not None:
                return any(
                    isinstance(c.value, ShapeSpec)
                    and self.arena.satisfiable(self.arena.and_(guard, c.guard)) is not Proof.NO
                    for c in shp.cases
                )
            return any(bool(a.dim_specs) for a in arms)
        resolved = self.builder.resolve_name_in_scope(scope_id, low_name, guard)
        for rc in resolved.cases:
            ig = self.arena.and_(guard, rc.guard)
            if self.arena.satisfiable(ig) is Proof.NO:
                continue
            shp = self.entity_shapes.get(rc.entity_id)
            if shp is not None and any(
                isinstance(c.value, ShapeSpec)
                and self.arena.satisfiable(self.arena.and_(ig, c.guard)) is not Proof.NO
                for c in shp.cases
            ):
                return True
            for bd in self.builder.bound_declarations(rc.entity_id):
                if any(
                    isinstance(sc.value, ShapeSpec)
                    and self.arena.satisfiable(self.arena.and_(ig, sc.guard)) is not Proof.NO
                    for sc in bd.shape.cases
                ):
                    return True
            ext_arms = self.decls_by_key.get(
                (rc.entity_id.scope, self.builder.entity_name(rc.entity_id).lower()), ()
            )
            if any(bool(a.dim_specs) for a in ext_arms):
                return True
        return False

    def _resolve_entity_intrinsic_types(
        self,
        scope_id: ScopeID,
        raw_low: str,
        active_guard: GuardID,
        origin: OriginID,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        """Resolve local or cross-scope (USE/host-associated) intrinsic types for a named entity."""
        arms = self.decls_by_key.get((scope_id, raw_low), ())
        if not arms:
            resolved = self.builder.resolve_name_in_scope(scope_id, raw_low, active_guard)
            out_ext: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            for case in resolved.cases:
                bds = self.builder.bound_declarations(case.entity_id)
                if bds:
                    for bd in bds:
                        for tc in bd.type.cases:
                            if isinstance(tc.value, IntrinsicTypeExpr):
                                g_hit = self.arena.and_(active_guard, case.guard, tc.guard)
                                if self.arena.satisfiable(g_hit) is not Proof.NO:
                                    out_ext.append((g_hit, tc.value, (origin,)))
                else:
                    im_spec = self.builder.intrinsic_module_entity(case.entity_id)
                    if im_spec is not None and isinstance(im_spec.fortran_type, IntrinsicTypeExpr):
                        g_im = self.arena.and_(active_guard, case.guard)
                        if self.arena.satisfiable(g_im) is not Proof.NO:
                            out_ext.append((g_im, im_spec.fortran_type, (origin,)))
                        continue
                    ext_scope = case.entity_id.scope
                    ext_name = self.builder.entity_name(case.entity_id).lower()
                    ext_key = (ext_scope, ext_name)
                    if ext_key not in self._active_ext_type_keys:
                        self._active_ext_type_keys.add(ext_key)
                        try:
                            ext_arms = self.decls_by_key.get(ext_key, ())
                            g_ext = self.arena.and_(active_guard, case.guard)
                            if ext_arms and self.arena.satisfiable(g_ext) is not Proof.NO:
                                out_ext.extend(
                                    self._resolve_arm_intrinsic_types(ext_arms, ext_scope, g_ext, origin)
                                )
                        finally:
                            self._active_ext_type_keys.discard(ext_key)
            if out_ext:
                return out_ext
        return self._resolve_arm_intrinsic_types(arms, scope_id, active_guard, origin)

    def _resolve_arm_intrinsic_types(
        self,
        arms: Sequence[CollectedDeclArm],
        scope_id: ScopeID,
        active_guard: GuardID,
        origin: OriginID,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        """Resolve intrinsic types for collected declaration *arms* under *active_guard*."""
        out_id: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
        for arm in arms:
            if arm.is_attr_only or arm.var_type in ("PARAMETER", "DIMENSION"):
                continue
            if arm.var_type.upper().startswith(("TYPE(", "CLASS(", "RECORD")):
                continue
            cat = intrinsic_category(arm.var_type)
            kcases = self.resolve_arm_kind_cases(arm, scope_id, active_guard)
            if cat is IntrinsicCategory.CHARACTER:
                is_param_any = any(a.is_parameter for a in arms)
                if (arm.char_len_is_assumed or arm.char_len_deferred) and not is_param_any:
                    clen_obj = DeferredCharacterLength() if arm.char_len_deferred else AssumedCharacterLength()
                    for kg, kw, kp in kcases:
                        k_sel = (
                            ExplicitKind(IntegerLiteral(kw, DefaultKind()))
                            if kw is not None and kw > 0
                            else DefaultKind()
                        )
                        out_id.append(
                            (
                                kg,
                                IntrinsicTypeExpr(
                                    category=cat,
                                    kind=k_sel,
                                    character_length=clen_obj,
                                ),
                                (*kp, arm.origin, origin),
                            )
                        )
                    continue
                lcases = self.resolve_arm_char_len_cases(arm, scope_id, active_guard)
                for kg, kw, kp in kcases:
                    for lg, lw, lp in lcases:
                        ig = self.arena.and_(kg, lg)
                        if self.arena.satisfiable(ig) is not Proof.NO:
                            out_id.append((ig, make_intrinsic_type(cat, kw, lw), (*kp, *lp, origin)))
            else:
                for kg, kw, kp in kcases:
                    out_id.append((kg, make_intrinsic_type(cat, kw), (*kp, origin)))
        return out_id

    def infer_expr_type_under_guard(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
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
            if local_types is not None and raw in local_types:
                return [(active_guard, local_types[raw], (node.origin,))]
            return self._resolve_entity_intrinsic_types(scope_id, raw, active_guard, node.origin)
        if tag == "ArrayConstructor":
            ts = source_single_field(node, "type_spec")
            if isinstance(ts, SourceChild):
                ts_types = self.resolve_type_spec_under_guard(ts.node_id, scope_id, active_guard)
                if ts_types:
                    return ts_types
            for val_item in source_field(node, "values"):
                if isinstance(val_item, SourceChild):
                    t_elem = self.infer_expr_type_under_guard(
                        val_item.node_id, scope_id, active_guard, local_types=local_types
                    )
                    if t_elem:
                        return t_elem
            return []
        if tag == "ImpliedDo":
            ido_all = source_implied_do_all_parts(node)
            if ido_all is not None:
                var_name, body_ids, _s, _e, _st = ido_all
                merged_locals = dict(local_types) if local_types else {}
                ido_var_t = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
                for _ig_id, _it_id, _ in self._resolve_entity_intrinsic_types(
                    scope_id, var_name.lower(), active_guard, node.origin
                ):
                    if _it_id.category is IntrinsicCategory.INTEGER:
                        ido_var_t = _it_id
                        break
                merged_locals[var_name.lower()] = ido_var_t
                return self.infer_expr_type_under_guard(
                    body_ids[0], scope_id, active_guard, local_types=merged_locals
                )
            return []
        if tag == "UnaryOp":
            solved_u = self.builder.solved_expr(node_id)
            if solved_u is not None and solved_u.guarded_type is not None:
                return [
                    (self.arena.and_(active_guard, case.guard), case.value, case.provenance)
                    for case in solved_u.guarded_type.cases
                    if isinstance(case.value, IntrinsicTypeExpr)
                    and self.arena.satisfiable(self.arena.and_(active_guard, case.guard)) is not Proof.NO
                ]
            if solved_u is not None and isinstance(solved_u.type_expr, IntrinsicTypeExpr):
                return [(active_guard, solved_u.type_expr, (node.origin,))]
            op_child = source_single_field(node, "operand")
            if isinstance(op_child, SourceChild):
                return self.infer_expr_type_under_guard(
                    op_child.node_id, scope_id, active_guard, local_types=local_types
                )
            return []
        if tag in ("MemberAccess", "MemberArrayRef"):
            solved_m = self.builder.solved_expr(node_id)
            if solved_m is not None and isinstance(solved_m.type_expr, IntrinsicTypeExpr):
                return [(active_guard, solved_m.type_expr, (node.origin,))]
            tgt_m = source_single_field(node, "target")
            mem_m = source_scalar_str(node, "member").strip().lower()
            if isinstance(tgt_m, SourceChild) and mem_m:
                dt_pair = self._resolve_expr_derived_type(tgt_m.node_id, scope_id, active_guard)
                if dt_pair is not None:
                    dt_rec_m, _dt_scope_m = dt_pair
                    resolved_mem = self._resolve_member_in_dt(dt_rec_m, mem_m, active_guard)
                    if resolved_mem is not None:
                        comp_dt_owner, comp_m = resolved_mem
                        it_m = self._member_intrinsic_type(comp_m, comp_dt_owner.scope_id, active_guard)
                        if it_m is not None:
                            return [(active_guard, it_m, (comp_m.origin or dt_rec_m.origin, node.origin))]
            return []
        if tag == "BinaryOp":
            solved_b = self.builder.solved_expr(node_id)
            if solved_b is not None and solved_b.guarded_type is not None:
                return [
                    (self.arena.and_(active_guard, case.guard), case.value, case.provenance)
                    for case in solved_b.guarded_type.cases
                    if isinstance(case.value, IntrinsicTypeExpr)
                    and self.arena.satisfiable(self.arena.and_(active_guard, case.guard)) is not Proof.NO
                ]
            if solved_b is not None and isinstance(solved_b.type_expr, IntrinsicTypeExpr):
                return [(active_guard, solved_b.type_expr, (node.origin,))]
            op = source_scalar_str(node, "op").strip().upper()
            lc = source_single_field(node, "left")
            rc = source_single_field(node, "right")
            if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                return []
            lts = self.infer_expr_type_under_guard(lc.node_id, scope_id, active_guard, local_types=local_types)
            rts = self.infer_expr_type_under_guard(rc.node_id, scope_id, active_guard, local_types=local_types)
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
                        eff_iw, eff_rw = self._scope_widths(scope_id)
                        res_t = promote_numeric(lt, rt, eff_iw, eff_rw)
                    else:
                        res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                    if res_t is not None:
                        out_bt.append((ig, res_t, (*lp, *rp, node.origin)))
            return out_bt
        if tag == "ArrayRef":
            arr_parts = source_array_subscripts(node)
            if arr_parts is not None and arr_parts[0] is not None:
                bname = arr_parts[0].lower()
                if self._entity_is_array(scope_id, bname, active_guard):
                    return self._resolve_entity_intrinsic_types(
                        scope_id, bname, active_guard, node.origin
                    )
        sub_parts = source_substring_parts(node)
        if sub_parts is not None:
            base_name, base_target_id, lo_id, hi_id = sub_parts
            base_cases: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            if base_name is not None:
                base_cases = self._resolve_entity_intrinsic_types(
                    scope_id, base_name.lower(), active_guard, node.origin
                )
            elif base_target_id is not None:
                base_cases = self.infer_expr_type_under_guard(
                    base_target_id, scope_id, active_guard, local_types=local_types
                )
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
            if solved is not None and solved.guarded_type is not None:
                return [(self.arena.and_(active_guard, case.guard), case.value, case.provenance)
                        for case in solved.guarded_type.cases
                        if isinstance(case.value, IntrinsicTypeExpr)
                        and self.arena.satisfiable(self.arena.and_(active_guard, case.guard)) is not Proof.NO]
            if solved is not None and solved.type_expr is not None:
                return [(active_guard, solved.type_expr, (node.origin,))]
            raw_fn = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip()
            low_fn = raw_fn.lower()
            if (scope_id, low_fn) in self.decls_by_key:
                out_fa: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for arm in self.decls_by_key[(scope_id, low_fn)]:
                    if arm.is_attr_only or not arm.var_type or arm.var_type in ("PARAMETER", "DIMENSION"):
                        continue
                    cat = intrinsic_category(arm.var_type)
                    for kg, kw, kp in self.resolve_arm_kind_cases(arm, scope_id, active_guard):
                        if cat is IntrinsicCategory.CHARACTER:
                            for lg, lw, lp in self.resolve_arm_char_len_cases(arm, scope_id, kg):
                                out_fa.append((lg, make_intrinsic_type(cat, kw, lw), (*kp, *lp, node.origin)))
                        else:
                            out_fa.append((kg, make_intrinsic_type(cat, kw), (*kp, node.origin)))
                if out_fa:
                    return out_fa
            actuals = extract_call_actuals(node)
            return self.infer_call_type_cases(
                raw_fn.upper(), actuals, scope_id, active_guard, node.origin, local_types=local_types
            )
        return []

    def infer_call_type_cases(
        self,
        fn_name: str,
        actuals: list[tuple[str | None, NodeID]],
        scope_id: ScopeID,
        active_guard: GuardID,
        origin: OriginID,
        *,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        eff_iw, eff_rw = self._scope_widths(scope_id)
        if fn_name in (
            "PRESENT",
            "ISNAN",
            "C_ASSOCIATED",
            "IEEE_IS_NAN",
            "IEEE_IS_FINITE",
            "IEEE_SUPPORT_INF",
            "IEEE_SUPPORT_NAN",
            "IEEE_IS_NORMAL",
            "IEEE_SUPPORT_DATATYPE",
            "BGE",
            "BGT",
            "BLE",
            "BLT",
            "LGE",
            "LGT",
            "LLE",
            "LLT",
            "IS_CONTIGUOUS",
            "IS_IOSTAT_END",
            "IS_IOSTAT_EOR",
            "PARITY",
        ):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (origin,))]
        if fn_name in ("ETIME", "SECOND", "RAND", "AMOD", "AMAX0", "AMIN0", "ALGAMA"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, 4), (origin,))]
        if fn_name in (
            "DSECND",
            "DFLOAT",
            "DREAL",
            "DDIM",
            "DSIGN",
            "DINT",
            "DNINT",
            "DACOS",
            "DASIN",
            "DATAN",
            "DATAN2",
            "DCOSH",
            "DSINH",
            "DTANH",
            "DACOSH",
            "DASINH",
            "DATANH",
            "DGAMMA",
            "DLGAMA",
            "DMOD",
            "ZABS",
            "DIMAG",
        ):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, 8), (origin,))]
        if fn_name in ("CDCOS", "CDEXP", "CDLOG", "CDSIN", "CDSQRT", "ZCOS", "ZEXP", "ZLOG", "ZSIN", "ZSQRT"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, 8), (origin,))]
        if fn_name == "INT1":
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, 1), (origin,))]
        if fn_name in ("INT2", "FGETC", "FPUTC", "FTELL", "UNLINK", "FSEEK", "SLEEP", "SYSTEM"):
            if fn_name == "INT2":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, 2), (origin,))]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name == "INT4":
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, 4), (origin,))]
        if fn_name in ("C_SIZEOF", "SIZEOF", "LOC", "INT8", "MCLOCK8"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, 8), (origin,))]
        if fn_name in (
            "STORAGE_SIZE",
            "COMMAND_ARGUMENT_COUNT",
            "IARGC",
            "MCLOCK",
            "IDIM",
            "ISIGN",
            "IDNINT",
            "LNBLNK",
            "EXPONENT",
            "MAX1",
            "MIN1",
            "IRAND",
            "TIME",
        ):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("MASKL", "MASKR", "POPCNT", "POPPAR", "LEADZ", "TRAILZ"):
            bound_mk, _ = bind_intrinsic_args(actuals, ("i", "kind"))
            if "kind" in bound_mk:
                kvals = self.eval_const_under_guard(bound_mk["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.INTEGER, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in (
            "HYPOT",
            "ERFC_SCALED",
            "BESSEL_J0",
            "BESSEL_J1",
            "BESSEL_Y0",
            "BESSEL_Y1",
            "BESJ0",
            "BESJ1",
            "BESY0",
            "BESY1",
        ):
            if actuals:
                return self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
            return []
        if fn_name in ("BESSEL_JN", "BESSEL_YN", "BESJN", "BESYN"):
            x_idx = 2 if len(actuals) >= 3 and fn_name in ("BESSEL_JN", "BESSEL_YN") else (1 if len(actuals) >= 2 else 0)
            if actuals:
                return self.infer_expr_type_under_guard(
                    actuals[x_idx][1], scope_id, active_guard, local_types=local_types
                )
            return []
        if fn_name == "NORM2":
            if actuals:
                acases = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
                return [
                    (
                        ag,
                        make_intrinsic_type(
                            IntrinsicCategory.REAL,
                            None
                            if isinstance(at.kind, DefaultKind)
                            else effective_width(at, eff_iw, eff_rw),
                        )
                        if at.category is IntrinsicCategory.COMPLEX
                        else at,
                        (*ap, origin),
                    )
                    for ag, at, ap in acases
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
        if fn_name in ("AND", "OR", "XOR", "IAND", "IOR", "IEOR"):
            if len(actuals) >= 2:
                t0s = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard, local_types=local_types)
                t1s = self.infer_expr_type_under_guard(actuals[1][1], scope_id, active_guard, local_types=local_types)
                out_bit: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for g0, ty0, p0 in t0s:
                    for g1, ty1, p1 in t1s:
                        ig = self.arena.and_(g0, g1)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if fn_name in ("AND", "OR", "XOR") and ty0.category is IntrinsicCategory.LOGICAL and ty1.category is IntrinsicCategory.LOGICAL:
                            w_l = (
                                None
                                if isinstance(ty0.kind, DefaultKind) and isinstance(ty1.kind, DefaultKind)
                                else max(effective_width(ty0, eff_iw, eff_rw), effective_width(ty1, eff_iw, eff_rw))
                            )
                            out_bit.append((ig, make_intrinsic_type(IntrinsicCategory.LOGICAL, w_l), (*p0, *p1, origin)))
                            continue
                        pt = promote_numeric(ty0, ty1, eff_iw, eff_rw)
                        out_bit.append((
                            ig,
                            pt if pt is not None else make_intrinsic_type(IntrinsicCategory.INTEGER, None),
                            (*p0, *p1, origin),
                        ))
                if out_bit:
                    return out_bit
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name == "TRANSFER":
            if len(actuals) >= 2:
                return self.infer_expr_type_under_guard(
                    actuals[1][1], scope_id, active_guard, local_types=local_types
                )
            return []
        if fn_name in ("SIZE", "SHAPE", "LBOUND", "UBOUND", "COUNT", "MAXLOC", "MINLOC", "FINDLOC", "RANK"):
            if fn_name in ("SIZE", "LBOUND", "UBOUND", "COUNT", "SHAPE", "MAXLOC", "MINLOC", "FINDLOC"):
                pnames = (
                    ("array", "dim", "kind")
                    if fn_name in ("SIZE", "LBOUND", "UBOUND")
                    else ("mask", "dim", "kind")
                    if fn_name == "COUNT"
                    else ("array", "value", "dim", "mask", "kind", "back")
                    if fn_name == "FINDLOC"
                    else ("array", "dim", "mask", "kind", "back")
                    if fn_name in ("MAXLOC", "MINLOC")
                    else ("source", "kind")
                )
                bound_i, _ = bind_intrinsic_args(actuals, pnames)
                if "kind" in bound_i:
                    kvals = self.eval_const_under_guard(bound_i["kind"], scope_id, active_guard)
                    return [
                        (kg, make_intrinsic_type(IntrinsicCategory.INTEGER, kv), (*kp, origin))
                        for kg, kv, kp in kvals
                        if isinstance(kv, int) and not isinstance(kv, bool)
                    ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("ANY", "ALL"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (origin,))]
        if fn_name in ("DOT_PRODUCT", "MATMUL"):
            if len(actuals) >= 2:
                t0s = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
                t1s = self.infer_expr_type_under_guard(
                    actuals[1][1], scope_id, active_guard, local_types=local_types
                )
                out_dm: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for g0, ty0, p0 in t0s:
                    for g1, ty1, p1 in t1s:
                        ig = self.arena.and_(g0, g1)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if ty0.category is IntrinsicCategory.LOGICAL and ty1.category is IntrinsicCategory.LOGICAL:
                            out_dm.append((ig, make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (*p0, *p1, origin)))
                        else:
                            pt = promote_numeric(ty0, ty1, eff_iw, eff_rw)
                            if pt is not None:
                                out_dm.append((ig, pt, (*p0, *p1, origin)))
                return out_dm
            return []
        if fn_name in (
            "SUM",
            "PRODUCT",
            "MINVAL",
            "MAXVAL",
            "IALL",
            "IANY",
            "IPARITY",
            "RESHAPE",
            "TRANSPOSE",
            "PACK",
            "UNPACK",
            "CSHIFT",
            "EOSHIFT",
            "SPREAD",
        ):
            dnames = ARRAY_TRANSFORM_DUMMY_NAMES.get(fn_name, ("array",))
            bound_at, _ = bind_intrinsic_args(actuals, tuple(d.lower() for d in dnames))
            key_arg = (
                "vector"
                if fn_name == "UNPACK"
                else "matrix"
                if fn_name == "TRANSPOSE"
                else "source"
                if fn_name in ("RESHAPE", "SPREAD")
                else "array"
            )
            src_node = bound_at.get(key_arg) or (actuals[0][1] if actuals else None)
            if src_node is not None:
                return self.infer_expr_type_under_guard(
                    src_node, scope_id, active_guard, local_types=local_types
                )
            return []
        if fn_name in ("AINT", "ANINT"):
            bound_an, _ = bind_intrinsic_args(actuals, ("a", "kind"))
            if "kind" in bound_an:
                kvals = self.eval_const_under_guard(bound_an["kind"], scope_id, active_guard)
                if kvals:
                    return [
                        (kg, make_intrinsic_type(IntrinsicCategory.REAL, kv), (*kp, origin))
                        for kg, kv, kp in kvals
                        if isinstance(kv, int) and not isinstance(kv, bool)
                    ]
            if actuals:
                return self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
        if fn_name in (
            "SQRT", "DSQRT", "CSQRT", "EXP", "DEXP", "CEXP", "LOG", "ALOG", "DLOG", "CLOG",
            "LOG10", "ALOG10", "DLOG10", "SIN", "DSIN", "CSIN", "COS", "DCOS", "CCOS",
            "TAN", "DTAN", "ASIN", "ACOS", "ATAN", "ATAN2", "SINH", "COSH", "TANH",
            "ASINH", "ACOSH", "ATANH", "SIND", "COSD", "TAND", "ATAND", "ATAN2D",
            "ERF", "ERFC", "GAMMA", "LGAMMA", "LOG_GAMMA",
            "FRACTION", "NEAREST", "RRSPACING", "SCALE", "SET_EXPONENT", "SPACING",
        ):
            if actuals:
                acases = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
                return [
                    (
                        ag,
                        at if at.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX)
                        else make_intrinsic_type(IntrinsicCategory.REAL, None),
                        (*ap, origin),
                    )
                    for ag, at, ap in acases
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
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
        if fn_name == "TRIM":
            bound_tm, _ = bind_intrinsic_args(actuals, ("string",))
            if "string" in bound_tm:
                sc = self.eval_const_under_guard(bound_tm["string"], scope_id, active_guard)
                out_tm: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for sg, sv, sp in sc:
                    if isinstance(sv, str):
                        out_tm.append((
                            sg,
                            make_intrinsic_type(IntrinsicCategory.CHARACTER, None, len(sv.rstrip(" "))),
                            (*sp, origin),
                        ))
                if out_tm:
                    return out_tm
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.CHARACTER, None, None), (origin,))]
        if fn_name in ("ADJUSTL", "ADJUSTR", "REPEAT"):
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
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.CHARACTER, None), (origin,))]
            if "string" in bound:
                t_adj = self.infer_expr_type_under_guard(
                    bound["string"], scope_id, active_guard, local_types=local_types
                )
                if t_adj:
                    return t_adj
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
                        kw = effective_width(at, eff_iw, eff_rw)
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
        if fn_name in ("CMPLX", "DCMPLX", "COMPLEX"):
            if fn_name == "DCMPLX":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, KIND_DOUBLE), (origin,))]
            if fn_name == "COMPLEX" and actuals:
                t0s = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard, local_types=local_types)
                t1s = (
                    self.infer_expr_type_under_guard(actuals[1][1], scope_id, active_guard, local_types=local_types)
                    if len(actuals) >= 2
                    else t0s
                )
                out_cx_t: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for g0, ty0, p0 in t0s:
                    for g1, ty1, p1 in t1s:
                        ig = self.arena.and_(g0, g1)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        pt = promote_numeric(ty0, ty1, eff_iw, eff_rw)
                        kw_c = (
                            None
                            if pt is None or isinstance(pt.kind, DefaultKind)
                            else effective_width(pt, eff_iw, eff_rw)
                        )
                        out_cx_t.append((ig, make_intrinsic_type(IntrinsicCategory.COMPLEX, kw_c), (*p0, *p1, origin)))
                if out_cx_t:
                    return out_cx_t
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
            bound, _ = bind_intrinsic_args(actuals, ("x", "y", "kind"))
            if "kind" in bound:
                kvals = self.eval_const_under_guard(bound["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.COMPLEX, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
        if fn_name in ("AIMAG", "DIMAG", "IMAG"):
            if actuals:
                acases = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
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
                                else effective_width(at, eff_iw, eff_rw)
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
                return self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
        if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS"):
            if fn_name == "IABS":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
            if fn_name in ("DABS", "CDABS"):
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, KIND_DOUBLE), (origin,))]
            if fn_name == "CABS":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, 4), (origin,))]
            if actuals:
                acases = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
                return [
                    (
                        ag,
                        (
                            make_intrinsic_type(
                                IntrinsicCategory.REAL,
                                None
                                if isinstance(at.kind, DefaultKind)
                                else effective_width(at, eff_iw, eff_rw),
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
            cur = self.infer_expr_type_under_guard(
                arg_nodes[0], scope_id, active_guard, local_types=local_types
            )
            for nxt in arg_nodes[1:]:
                next_types = self.infer_expr_type_under_guard(
                    nxt, scope_id, active_guard, local_types=local_types
                )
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
                            pt = promote_numeric(cur_t, nxt_t, eff_iw, eff_rw)
                            if pt is not None:
                                merged.append((ig, pt, (*cur_p, *nxt_p, origin)))
                cur = merged
            return cur
        if actuals:
            return self.infer_expr_type_under_guard(
                actuals[0][1], scope_id, active_guard, local_types=local_types
            )
        return []

    def _cross_eval(
        self,
        nodes: tuple[NodeID, ...],
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, tuple[CONST_VALUE, ...], tuple[OriginID, ...]]]:
        combos: list[tuple[GuardID, tuple[CONST_VALUE, ...], tuple[OriginID, ...]]] = [
            (active_guard, (), ())
        ]
        for nid in nodes:
            vcases = self.eval_const_under_guard(
                nid, scope_id, active_guard, local_env=local_env, local_types=local_types
            )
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

    def _eval_entity_shape_cases(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        require_const_bounds: bool = True,
    ) -> list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]]:
        """Return (guard, shape_extents, lower_bounds, provenance) for an inquiry operand."""
        node = self.builder.source_node(node_id)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        is_paren_shape = source_scalar_bool(node, "parenthesized", False)
        if tag == "Identifier":
            raw = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
            arms = self.decls_by_key.get((scope_id, raw), ())
            if not arms:
                res_im_s = self.builder.resolve_name_in_scope(scope_id, raw, active_guard)
                out_ims: list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]] = []
                for rc_s in res_im_s.cases:
                    im_sp = self.builder.intrinsic_module_entity(rc_s.entity_id)
                    if im_sp is not None and isinstance(im_sp.const_value, ConstArrayValue):
                        g_im_s = self.arena.and_(active_guard, rc_s.guard)
                        if self.arena.satisfiable(g_im_s) is not Proof.NO:
                            out_ims.append((
                                g_im_s,
                                im_sp.const_value.shape,
                                (1,) * len(im_sp.const_value.shape) if is_paren_shape else im_sp.const_value.lower_bounds,
                                (node.origin,),
                            ))
                if out_ims:
                    return out_ims
            if arms:
                eid = arms[0].entity_id
                shp = self.entity_shapes.get(eid)
                if shp is not None:
                    out_es: list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]] = []
                    for case in shp.cases:
                        ig = self.arena.and_(active_guard, case.guard)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if isinstance(case.value, NoShape):
                            out_es.append((ig, (), (), (*case.provenance, node.origin)))
                        elif isinstance(case.value, ShapeSpec):
                            if any(
                                fc.value is ShapeForm.ASSUMED_RANK
                                for fc in case.value.form.cases
                                if self.arena.satisfiable(self.arena.and_(ig, fc.guard)) is not Proof.NO
                            ):
                                continue
                            if not require_const_bounds:
                                rnk = len(case.value.dimensions)
                                out_es.append((ig, (0,) * rnk, (1,) * rnk, (*case.provenance, node.origin)))
                                continue
                            if any(
                                fc.value is not ShapeForm.EXPLICIT_SHAPE
                                for fc in case.value.form.cases
                                if self.arena.satisfiable(self.arena.and_(ig, fc.guard)) is not Proof.NO
                            ) or any(
                                not dim.lower_value.cases or not dim.upper_value.cases
                                for dim in case.value.dimensions
                            ):
                                continue
                            lbs = tuple(
                                next(
                                    (
                                        c.value for c in dim.lower_value.cases
                                        if self.arena.satisfiable(self.arena.and_(ig, c.guard)) is not Proof.NO
                                    ),
                                    1,
                                )
                                for dim in case.value.dimensions
                            )
                            exts = tuple(
                                max(
                                    0,
                                    next(
                                        (
                                            c.value for c in dim.upper_value.cases
                                            if self.arena.satisfiable(self.arena.and_(ig, c.guard)) is not Proof.NO
                                        ),
                                        0,
                                    )
                                    - lb_v
                                    + 1,
                                )
                                for dim, lb_v in zip(case.value.dimensions, lbs)
                            )
                            eff_lbs = (
                                (1,) * len(exts)
                                if is_paren_shape
                                else tuple(1 if ex == 0 else lb for ex, lb in zip(exts, lbs))
                            )
                            out_es.append((ig, exts, eff_lbs, (*case.provenance, node.origin)))
                    if out_es:
                        return out_es
                else:
                    out_decl_s: list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]] = []
                    for d_arm in arms:
                        ig = self.arena.and_(active_guard, d_arm.guard)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if not d_arm.dim_specs:
                            out_decl_s.append((ig, (), (), (d_arm.origin, node.origin)))
                            continue
                        if any(
                            ds.form_hint in ("assumed_shape", "deferred", "assumed_size", "assumed_rank")
                            and not d_arm.is_parameter
                            for ds in d_arm.dim_specs
                        ):
                            continue
                        exts_l: list[int] = []
                        lbs_l: list[int] = []
                        ok_dims = True
                        for ds in d_arm.dim_specs:
                            lb_v = 1
                            if ds.lower_node is not None:
                                lc = self.eval_const_under_guard(ds.lower_node, scope_id, ig)
                                if not lc or not isinstance(lc[0][1], int) or isinstance(lc[0][1], bool):
                                    ok_dims = False
                                    break
                                lb_v = lc[0][1]
                            elif isinstance(ds.lower_scalar, int) and not isinstance(ds.lower_scalar, bool):
                                lb_v = ds.lower_scalar
                            if ds.upper_node is not None:
                                uc = self.eval_const_under_guard(ds.upper_node, scope_id, ig)
                                if not uc or not isinstance(uc[0][1], int) or isinstance(uc[0][1], bool):
                                    ok_dims = False
                                    break
                                ub_v = uc[0][1]
                            elif isinstance(ds.upper_scalar, int) and not isinstance(ds.upper_scalar, bool):
                                ub_v = ds.upper_scalar
                            else:
                                ok_dims = False
                                break
                            ex_v = max(0, ub_v - lb_v + 1)
                            exts_l.append(ex_v)
                            lbs_l.append(1 if (ex_v == 0 or is_paren_shape) else lb_v)
                        if ok_dims:
                            out_decl_s.append((ig, tuple(exts_l), tuple(lbs_l), (d_arm.origin, node.origin)))
                    if out_decl_s:
                        return out_decl_s
        folded = self.eval_const_under_guard(node_id, scope_id, active_guard)
        out_f: list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]] = []
        for fg, fv, fp in folded:
            if isinstance(fv, ConstArrayValue):
                lbs_f = (1,) * len(fv.shape) if is_paren_shape else fv.lower_bounds
                out_f.append((fg, fv.shape, lbs_f, (*fp, node.origin)))
            else:
                out_f.append((fg, (), (), (*fp, node.origin)))
        if out_f:
            return out_f
        dfolded = self._eval_derived_const_under_guard(node_id, scope_id, active_guard)
        for dg, dv, dp in dfolded:
            if isinstance(dv, _ConstStructArray):
                lbs_d = (1,) * len(dv.shape) if is_paren_shape else dv.lower_bounds
                out_f.append((dg, dv.shape, lbs_d, (*dp, node.origin)))
            else:
                out_f.append((dg, (), (), (*dp, node.origin)))
        return out_f

    def _eval_elemental_call(
        self,
        fn_name: str,
        node: SourceNode,
        actuals: list[tuple[str | None, NodeID]],
        scope_id: ScopeID,
        active_guard: GuardID,
        local_env: Mapping[str, ScalarConstValue] | None,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        """Lift a scalar intrinsic call element-wise when any operand is a ConstArrayValue."""
        if fn_name in ("INDEX", "SCAN", "VERIFY"):
            sec_key = "substring" if fn_name == "INDEX" else "set"
            bound_isv, _ = bind_intrinsic_args(actuals, ("string", sec_key, "back", "kind"))
            if "string" not in bound_isv or sec_key not in bound_isv:
                return []
            arg_nodes: tuple[NodeID, ...] = (
                (bound_isv["string"], bound_isv[sec_key], bound_isv["back"])
                if "back" in bound_isv
                else (bound_isv["string"], bound_isv[sec_key])
            )
        else:
            arg_nodes = tuple(nid for _kw, nid in actuals)
        if not arg_nodes:
            return []
        combos = self._cross_eval(arg_nodes, scope_id, active_guard, local_env=local_env)
        if not any(isinstance(v, ConstArrayValue) for _g, vals, _p in combos for v in vals):
            return []
        out_el: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
        for cg, vals, cp in combos:
            arrays = [v for v in vals if isinstance(v, ConstArrayValue)]
            if not arrays:
                continue
            ref_shape = arrays[0].shape
            if any(a.shape != ref_shape for a in arrays):
                continue
            total = len(arrays[0].elements)
            res_elems: list[ScalarConstValue] = []
            failed = False
            for elem_i in range(total):
                s_vals = tuple(
                    v.elements[elem_i] if isinstance(v, ConstArrayValue) else v
                    for v in vals
                )
                s_res = self._eval_scalar_intrinsic_vals(
                    fn_name, s_vals, node, actuals, scope_id, cg
                )
                if s_res is None:
                    failed = True
                    break
                res_elems.append(s_res)
            if not failed:
                out_el.append((
                    cg,
                    ConstArrayValue(
                        shape=ref_shape,
                        elements=tuple(res_elems),
                        lower_bounds=(1,) * len(ref_shape),
                    ),
                    (*cp, node.origin),
                ))
        return out_el

    def _eval_scalar_intrinsic_vals(
        self,
        fn_name: str,
        vals: tuple[ScalarConstValue, ...],
        node: SourceNode,
        actuals: list[tuple[str | None, NodeID]],
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> ScalarConstValue | None:
        eff_iw, eff_rw = self._scope_widths(scope_id)
        if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS") and len(vals) == 1:
            v0 = vals[0]
            return abs(v0) if not isinstance(v0, bool) and isinstance(v0, (int, float, complex)) else None
        if fn_name in ("INT", "IFIX", "IDINT", "REAL", "DBLE", "SNGL", "FLOAT") and vals:
            v0 = vals[0]
            if isinstance(v0, bool) or not isinstance(v0, (int, float, complex)):
                return None
            sr = v0.real if isinstance(v0, complex) else v0
            return int(sr) if fn_name in ("INT", "IFIX", "IDINT") else float(sr)
        if fn_name in ("SQRT", "DSQRT") and len(vals) == 1:
            v0 = vals[0]
            if not isinstance(v0, bool) and isinstance(v0, (int, float)) and float(v0) >= 0.0:
                return math.sqrt(float(v0))
            return None
        if fn_name in ("EXP", "DEXP") and len(vals) == 1:
            v0 = vals[0]
            if not isinstance(v0, bool) and isinstance(v0, (int, float)):
                return math.exp(float(v0))
            return None
        if fn_name in ("LOG", "ALOG", "DLOG") and len(vals) == 1:
            v0 = vals[0]
            if not isinstance(v0, bool) and isinstance(v0, (int, float)) and float(v0) > 0.0:
                return math.log(float(v0))
            return None
        if fn_name in ("LOG10", "ALOG10", "DLOG10") and len(vals) == 1:
            v0 = vals[0]
            if not isinstance(v0, bool) and isinstance(v0, (int, float)) and float(v0) > 0.0:
                return math.log10(float(v0))
            return None
        if fn_name in ("SIN", "DSIN", "COS", "DCOS", "TAN", "DTAN", "ASIN", "DASIN", "ACOS", "DACOS", "ATAN", "DATAN", "SINH", "DSINH", "COSH", "DCOSH", "TANH", "DTANH") and len(vals) == 1:
            v0 = vals[0]
            if not isinstance(v0, bool) and isinstance(v0, (int, float)):
                fx = float(v0)
                if fn_name in ("SIN", "DSIN"):
                    return math.sin(fx)
                if fn_name in ("COS", "DCOS"):
                    return math.cos(fx)
                if fn_name in ("TAN", "DTAN"):
                    return math.tan(fx)
                if fn_name in ("ASIN", "DASIN") and -1.0 <= fx <= 1.0:
                    return math.asin(fx)
                if fn_name in ("ACOS", "DACOS") and -1.0 <= fx <= 1.0:
                    return math.acos(fx)
                if fn_name in ("ATAN", "DATAN"):
                    return math.atan(fx)
                if fn_name in ("SINH", "DSINH"):
                    return math.sinh(fx)
                if fn_name in ("COSH", "DCOSH"):
                    return math.cosh(fx)
                if fn_name in ("TANH", "DTANH"):
                    return math.tanh(fx)
            return None
        if fn_name in ("ATAN2", "DATAN2") or (fn_name == "ATAN" and len(vals) == 2):
            if len(vals) == 2:
                v0, v1 = vals[0], vals[1]
                if not isinstance(v0, bool) and not isinstance(v1, bool) and isinstance(v0, (int, float)) and isinstance(v1, (int, float)):
                    return math.atan2(float(v0), float(v1))
            return None
        if fn_name in ("SIND", "COSD", "TAND", "ATAND") and len(vals) == 1:
            v0 = vals[0]
            if not isinstance(v0, bool) and isinstance(v0, (int, float)):
                fx = float(v0)
                if fn_name == "ATAND":
                    return math.degrees(math.atan(fx))
                rad = math.radians(fx)
                if fn_name == "SIND":
                    return math.sin(rad)
                if fn_name == "COSD":
                    return math.cos(rad)
                return math.tan(rad)
            return None
        if fn_name in ("MASKL", "MASKR", "POPCNT", "POPPAR", "LEADZ", "TRAILZ") and vals:
            v0 = vals[0]
            if isinstance(v0, int) and not isinstance(v0, bool):
                tcases_m = (
                    self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
                    if fn_name in ("MASKL", "MASKR")
                    else (
                        self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                        if actuals
                        else []
                    )
                )
                bits = (
                    effective_width(tcases_m[0][1], eff_iw, eff_rw) * 8
                    if tcases_m
                    else eff_iw * 8
                )
                mask = (1 << bits) - 1
                sign_bit = 1 << (bits - 1)
                def _to_s(u: int) -> int:
                    u &= mask
                    return u - (1 << bits) if (u & sign_bit) else u
                if fn_name == "MASKL":
                    if 0 <= v0 <= bits:
                        return _to_s(0 if v0 == 0 else ((mask << (bits - v0)) & mask))
                elif fn_name == "MASKR":
                    if 0 <= v0 <= bits:
                        return _to_s((1 << v0) - 1)
                elif fn_name == "POPCNT":
                    return (v0 & mask).bit_count()
                elif fn_name == "POPPAR":
                    return (v0 & mask).bit_count() & 1
                elif fn_name == "LEADZ":
                    u = v0 & mask
                    return bits if u == 0 else (bits - u.bit_length())
                elif fn_name == "TRAILZ":
                    u = v0 & mask
                    return bits if u == 0 else (u & -u).bit_length() - 1
            return None
        if fn_name in ("ADJUSTL", "ADJUSTR") and len(vals) == 1:
            v0 = vals[0]
            if isinstance(v0, str):
                return (
                    v0.lstrip(" ").ljust(len(v0), " ")
                    if fn_name == "ADJUSTL"
                    else v0.rstrip(" ").rjust(len(v0), " ")
                )
            return None
        if fn_name in ("LEN_TRIM", "TRIM") and vals:
            v0 = vals[0]
            if isinstance(v0, str):
                trimmed = v0.rstrip(" ")
                return len(trimmed) if fn_name == "LEN_TRIM" else trimmed
            return None
        if fn_name == "REPEAT" and len(vals) == 2:
            sv, nv = vals[0], vals[1]
            if isinstance(sv, str) and isinstance(nv, int) and not isinstance(nv, bool) and nv >= 0:
                return sv * nv
            return None
        if fn_name in ("CHAR", "ACHAR") and vals:
            v0 = vals[0]
            if isinstance(v0, int) and not isinstance(v0, bool) and 0 <= v0 <= 255:
                return chr(v0)
            return None
        if fn_name in ("ICHAR", "IACHAR") and vals:
            v0 = vals[0]
            if isinstance(v0, str) and v0:
                return ord(v0[0])
            return None
        if fn_name in ("FLOOR", "CEILING", "NINT", "ANINT", "DNINT") and vals:
            v0 = vals[0]
            if isinstance(v0, bool) or not isinstance(v0, (int, float)):
                return None
            x = float(v0)
            if fn_name == "FLOOR":
                return math.floor(x)
            if fn_name == "CEILING":
                return math.ceil(x)
            n = int(x + 0.5) if x >= 0 else int(x - 0.5)
            return float(n) if fn_name in ("ANINT", "DNINT") else n
        if fn_name == "MOD" and len(vals) == 2:
            lv, rv = vals[0], vals[1]
            if isinstance(lv, bool) or isinstance(rv, bool) or rv == 0:
                return None
            if isinstance(lv, int) and isinstance(rv, int):
                q = abs(lv) // abs(rv)
                t = -q if (lv < 0) != (rv < 0) else q
                return lv - t * rv
            if isinstance(lv, (int, float)) and isinstance(rv, (int, float)):
                return math.fmod(float(lv), float(rv))
        if fn_name in ("INDEX", "SCAN", "VERIFY") and len(vals) in (2, 3):
            sv, pv = vals[0], vals[1]
            if isinstance(sv, str) and isinstance(pv, str):
                back_flag = False
                if len(vals) == 3:
                    if not isinstance(vals[2], bool):
                        return None
                    back_flag = vals[2]
                if fn_name == "INDEX":
                    if pv == "":
                        return len(sv) + 1 if back_flag else 1
                    pos0 = sv.rfind(pv) if back_flag else sv.find(pv)
                    return pos0 + 1 if pos0 >= 0 else 0
                if fn_name == "SCAN":
                    idxs = [i + 1 for i, ch in enumerate(sv) if ch in pv]
                    return (idxs[-1] if back_flag else idxs[0]) if idxs else 0
                idxs = [i + 1 for i, ch in enumerate(sv) if ch not in pv]
                return (idxs[-1] if back_flag else idxs[0]) if idxs else 0
        if fn_name in ("MIN", "MAX", "MIN0", "MAX0", "AMIN1", "AMAX1", "DMIN1", "DMAX1") and len(vals) >= 2:
            if all(isinstance(v, str) for v in vals) and fn_name in ("MIN", "MAX"):
                svals = [str(v) for v in vals]
                width_mm = max(len(s) for s in svals)
                best = (
                    min(svals, key=lambda s: s.ljust(width_mm))
                    if fn_name == "MIN"
                    else max(svals, key=lambda s: s.ljust(width_mm))
                )
                return best.ljust(width_mm)
            if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
                nvals = [v for v in vals if isinstance(v, (int, float))]
                has_flt = any(isinstance(v, float) for v in nvals)
                picked = min(nvals) if "MIN" in fn_name else max(nvals)
                return float(picked) if has_flt else picked
            return None
        if fn_name in ("ISHFT", "ISHFTC") and len(vals) in (2, 3):
            ivals = [v for v in vals if isinstance(v, int) and not isinstance(v, bool)]
            if len(ivals) != len(vals):
                return None
            iv0 = ivals[0]
            sh0 = ivals[1]
            tcases_s = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard) if actuals else []
            bits = effective_width(tcases_s[0][1], eff_iw, eff_rw) * 8 if tcases_s else eff_iw * 8
            mask = (1 << bits) - 1
            sign_bit = 1 << (bits - 1)
            ua = iv0 & mask
            if fn_name == "ISHFT":
                if abs(sh0) >= bits:
                    res_u = 0
                elif sh0 >= 0:
                    res_u = (ua << sh0) & mask
                else:
                    res_u = ua >> (-sh0)
            else:
                sz = ivals[2] if len(ivals) == 3 else bits
                if sz <= 0 or sz > bits:
                    return None
                sub_mask = (1 << sz) - 1
                low_bits = ua & sub_mask
                high_bits = ua & ~sub_mask & mask
                s_rot = sh0 % sz
                rot_bits = ((low_bits << s_rot) | (low_bits >> (sz - s_rot))) & sub_mask if s_rot else low_bits
                res_u = (high_bits | rot_bits) & mask
            return res_u - (1 << bits) if (res_u & sign_bit) else res_u
        _ = (node, actuals, scope_id, active_guard)
        return None

    def _eval_intrinsic_call(
        self,
        node: SourceNode,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        eff_iw, eff_rw = self._scope_widths(scope_id)
        fn_name = (
            source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        ).strip().upper()
        if fn_name:
            res_sc = self.builder.resolve_name_in_scope(scope_id, fn_name.lower(), active_guard)
            for rc_sc in res_sc.cases:
                eid_sc = rc_sc.entity_id
                ename_sc = self.builder.entity_name(eid_sc).strip().lower()
                earms_sc = self.decls_by_key.get((eid_sc.scope, ename_sc), ())
                if (
                    earms_sc
                    and any(a.is_intrinsic for a in earms_sc)
                    and not any(a.is_external or a.dim_specs for a in earms_sc)
                ):
                    fn_name = ename_sc.upper()
                    break
        actuals = extract_call_actuals(node)
        if fn_name in ("STORAGE_SIZE", "SIZEOF", "C_SIZEOF"):
            bname_sz = "a" if fn_name == "STORAGE_SIZE" else "x"
            sz_pnames = ("a", "kind") if fn_name == "STORAGE_SIZE" else ("x",)
            bound_sz, _ = bind_intrinsic_args(actuals, sz_pnames)
            if bname_sz not in bound_sz and actuals:
                bound_sz[bname_sz] = actuals[0][1]
            if bname_sz not in bound_sz:
                return []
            target_nid = bound_sz[bname_sz]
            eb_cases = self._eval_operand_byte_size(target_nid, scope_id, active_guard)
            if not eb_cases:
                return []
            if fn_name == "STORAGE_SIZE":
                return [(eg, ebytes * 8, (*eprov, node.origin)) for eg, ebytes, eprov in eb_cases]
            scases_sz = self._eval_entity_shape_cases(target_nid, scope_id, active_guard)
            if not scases_sz:
                return [(eg, ebytes, (*eprov, node.origin)) for eg, ebytes, eprov in eb_cases]
            out_sz: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for eg, ebytes, eprov in eb_cases:
                for sg, sext, _slbs, sprov in scases_sz:
                    ig = self.arena.and_(eg, sg)
                    if self.arena.satisfiable(ig) is not Proof.NO:
                        cnt_sz = _prod(sext) if sext else 1
                        out_sz.append((ig, ebytes * cnt_sz, (*eprov, *sprov, node.origin)))
            return out_sz
        if fn_name in ("SIZE", "SHAPE", "LBOUND", "UBOUND", "RANK"):
            if fn_name == "RANK":
                bound_rk, _ = bind_intrinsic_args(actuals, ("array",))
                if "array" not in bound_rk:
                    return []
                scases = self._eval_entity_shape_cases(
                    bound_rk["array"], scope_id, active_guard, require_const_bounds=False
                )
                return [(sg, len(ext), (*sp, node.origin)) for sg, ext, _lb, sp in scases]
            if fn_name == "SHAPE":
                bound_sh, _ = bind_intrinsic_args(actuals, ("source", "kind"))
                if "source" not in bound_sh:
                    return []
                scases = self._eval_entity_shape_cases(bound_sh["source"], scope_id, active_guard)
                return [
                    (
                        sg,
                        ConstArrayValue(shape=(len(ext),), elements=ext, lower_bounds=(1,)),
                        (*sp, node.origin),
                    )
                    for sg, ext, _lb, sp in scases
                ]
            bound_iq, _ = bind_intrinsic_args(actuals, ("array", "dim", "kind"))
            if "array" not in bound_iq:
                return []
            scases = self._eval_entity_shape_cases(bound_iq["array"], scope_id, active_guard)
            out_iq: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            if "dim" in bound_iq:
                dcases = self.eval_const_under_guard(
                    bound_iq["dim"], scope_id, active_guard, local_env=local_env
                )
                for sg, ext, lbs, sp in scases:
                    for dg, dv, dp in dcases:
                        if not isinstance(dv, int) or isinstance(dv, bool):
                            continue
                        ig = self.arena.and_(sg, dg)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if not (1 <= dv <= len(ext)):
                            continue
                        di = dv - 1
                        if fn_name == "SIZE":
                            out_iq.append((ig, ext[di], (*sp, *dp, node.origin)))
                        elif fn_name == "LBOUND":
                            out_iq.append((ig, lbs[di], (*sp, *dp, node.origin)))
                        else:
                            ub_v = 0 if ext[di] == 0 else (lbs[di] + ext[di] - 1)
                            out_iq.append((ig, ub_v, (*sp, *dp, node.origin)))
                return out_iq
            for sg, ext, lbs, sp in scases:
                if fn_name == "SIZE":
                    tot = 1
                    for d in ext:
                        tot *= d
                    out_iq.append((sg, tot, (*sp, node.origin)))
                elif fn_name == "LBOUND":
                    out_iq.append((
                        sg,
                        ConstArrayValue(shape=(len(ext),), elements=lbs, lower_bounds=(1,)),
                        (*sp, node.origin),
                    ))
                else:
                    ubs = tuple(0 if e == 0 else (lb + e - 1) for e, lb in zip(ext, lbs))
                    out_iq.append((
                        sg,
                        ConstArrayValue(shape=(len(ext),), elements=ubs, lower_bounds=(1,)),
                        (*sp, node.origin),
                    ))
            return out_iq
        if fn_name == "RESHAPE":
            bound_r, _ = bind_intrinsic_args(actuals, ("source", "shape", "pad", "order"))
            if "source" not in bound_r or "shape" not in bound_r:
                return []
            order_keys = [k for k in ("source", "shape", "pad", "order") if k in bound_r]
            out_rs: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(
                tuple(bound_r[k] for k in order_keys), scope_id, active_guard, local_env=local_env
            ):
                kmap = dict(zip(order_keys, vals))
                sv, shv = kmap["source"], kmap["shape"]
                pv = kmap.get("pad")
                ov = kmap.get("order")
                if not isinstance(sv, ConstArrayValue) or not isinstance(shv, ConstArrayValue):
                    continue
                if pv is not None and not isinstance(pv, ConstArrayValue):
                    continue
                if ov is not None and not isinstance(ov, ConstArrayValue):
                    continue
                rval = eval_reshape_const(sv, shv, pv, ov)
                if rval is not None:
                    out_rs.append((cg, rval, (*cp, node.origin)))
            return out_rs
        if fn_name == "TRANSPOSE":
            bound_tr, _ = bind_intrinsic_args(actuals, ("matrix",))
            if "matrix" not in bound_tr:
                return []
            return [
                (cg, res_tr, (*cp, node.origin))
                for cg, (mv,), cp in self._cross_eval((bound_tr["matrix"],), scope_id, active_guard, local_env=local_env)
                if isinstance(mv, ConstArrayValue) and (res_tr := eval_transpose_const(mv)) is not None
            ]
        if fn_name in (
            "SUM", "PRODUCT", "MINVAL", "MAXVAL", "ANY", "ALL", "COUNT",
            "IALL", "IANY", "IPARITY", "PARITY", "NORM2",
        ):
            rd_names = (
                ("mask", "dim")
                if fn_name == "PARITY"
                else ("array", "dim")
                if fn_name == "NORM2"
                else KEYWORD_DUMMY_ORDER[fn_name][0]
            )
            bound_red, _ = bind_intrinsic_args(actuals, rd_names)
            arr_k = "mask" if fn_name in ("ANY", "ALL", "COUNT", "PARITY") else "array"
            if arr_k not in bound_red:
                return []
            if (
                fn_name in ("SUM", "PRODUCT", "MINVAL", "MAXVAL", "IALL", "IANY", "IPARITY")
                and "dim" in bound_red
                and "mask" not in bound_red
                and not any(kw == "dim" for kw, _ in actuals)
                and len(actuals) > 1
                and actuals[1][0] is None
            ):
                d_types = self.infer_expr_type_under_guard(bound_red["dim"], scope_id, active_guard)
                if d_types and d_types[0][1].category is IntrinsicCategory.LOGICAL:
                    bound_red["mask"] = bound_red["dim"]
                    del bound_red["dim"]
            eval_keys: list[str] = [arr_k]
            if "dim" in bound_red:
                eval_keys.append("dim")
            if arr_k != "mask" and "mask" in bound_red:
                eval_keys.append("mask")
            out_red: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(
                tuple(bound_red[k] for k in eval_keys), scope_id, active_guard, local_env=local_env
            ):
                red_map: dict[str, CONST_VALUE] = dict(zip(eval_keys, vals))
                av = red_map[arr_k]
                if not isinstance(av, ConstArrayValue):
                    continue
                dv_raw = red_map.get("dim")
                dim_red_val: int | None = None
                if dv_raw is not None:
                    if not isinstance(dv_raw, int) or isinstance(dv_raw, bool):
                        continue
                    dim_red_val = dv_raw
                mv = red_map.get("mask") if arr_k != "mask" else None
                el_t_cases = self.infer_expr_type_under_guard(bound_red[arr_k], scope_id, cg)
                el_t = el_t_cases[0][1] if el_t_cases else None
                folded_r = eval_reduction_const(
                    fn_name, av, dim_red_val, mv,
                    elem_type=el_t, int_w=eff_iw, real_w=eff_rw,
                )
                if folded_r is not None:
                    out_red.append((cg, folded_r, (*cp, node.origin)))
            return out_red
        if fn_name in ("MINLOC", "MAXLOC", "FINDLOC"):
            rd_loc = KEYWORD_DUMMY_ORDER[fn_name][0]
            bound_loc, _ = bind_intrinsic_args(actuals, rd_loc)
            if "array" not in bound_loc or (fn_name == "FINDLOC" and "value" not in bound_loc):
                return []
            dim_pos = 2 if fn_name == "FINDLOC" else 1
            if (
                "dim" in bound_loc
                and "mask" not in bound_loc
                and not any(kw == "dim" for kw, _ in actuals)
                and len(actuals) > dim_pos
                and actuals[dim_pos][0] is None
            ):
                d_types = self.infer_expr_type_under_guard(bound_loc["dim"], scope_id, active_guard)
                if d_types and d_types[0][1].category is IntrinsicCategory.LOGICAL:
                    bound_loc["mask"] = bound_loc["dim"]
                    del bound_loc["dim"]
            loc_keys = [k for k in ("array", "value", "dim", "mask", "back") if k in bound_loc]
            out_loc: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(
                tuple(bound_loc[k] for k in loc_keys), scope_id, active_guard, local_env=local_env
            ):
                lmap: dict[str, CONST_VALUE] = dict(zip(loc_keys, vals))
                av = lmap["array"]
                if not isinstance(av, ConstArrayValue):
                    continue
                dv_raw = lmap.get("dim")
                dim_lv: int | None = None
                if dv_raw is not None:
                    if not isinstance(dv_raw, int) or isinstance(dv_raw, bool):
                        continue
                    dim_lv = dv_raw
                bk_raw = lmap.get("back")
                back_flag = bool(bk_raw) if isinstance(bk_raw, bool) else False
                if bk_raw is not None and not isinstance(bk_raw, bool):
                    continue
                if fn_name == "FINDLOC":
                    tgt_v = lmap["value"]
                    if isinstance(tgt_v, ConstArrayValue):
                        continue
                    res_loc = eval_findloc_const(av, tgt_v, dim_lv, lmap.get("mask"), back=back_flag)
                else:
                    res_loc = eval_minmaxloc_const(fn_name, av, dim_lv, lmap.get("mask"), back=back_flag)
                if res_loc is not None:
                    out_loc.append((cg, res_loc, (*cp, node.origin)))
            return out_loc
        if fn_name == "TRANSFER":
            bound_trf, _ = bind_intrinsic_args(actuals, ("source", "mold", "size"))
            if "source" not in bound_trf or "mold" not in bound_trf:
                return []
            def _eval_tr_raw_bytes(src_nid: NodeID, cg_in: GuardID) -> list[tuple[GuardID, bytes, tuple[OriginID, ...]]]:
                if self.builder.has_source_node(src_nid):
                    sn_s = self.builder.source_node(src_nid)
                    st_s = sn_s.node_id.structural_path
                    if len(st_s) > 1 and str(st_s[1]) == "FunctionCall":
                        fn_s = (source_scalar_str(sn_s, "name") or source_scalar_str(sn_s, "base_name")).strip().upper()
                        if fn_s == "TRANSFER":
                            in_acts = extract_call_actuals(sn_s)
                            in_trf, _ = bind_intrinsic_args(in_acts, ("source", "mold", "size"))
                            if "source" in in_trf and "mold" in in_trf and "size" not in in_trf:
                                in_mold_tc = self.infer_expr_type_under_guard(in_trf["mold"], scope_id, cg_in)
                                in_mold_sc = self._eval_entity_shape_cases(in_trf["mold"], scope_id, cg_in)
                                if in_mold_tc:
                                    mt_i = in_mold_tc[0][1]
                                    from src.passes.solve_array_const import _elem_byte_size
                                    m_sz = _elem_byte_size(mt_i, eff_iw, eff_rw)
                                    if m_sz is not None:
                                        is_scalar_mold = not in_mold_sc or len(in_mold_sc[0][1]) == 0
                                        if is_scalar_mold:
                                            return [
                                                (ig, rb[:m_sz].ljust(m_sz, b"\x00"), (*ip, sn_s.origin))
                                                for ig, rb, ip in _eval_tr_raw_bytes(in_trf["source"], cg_in)
                                            ]
                                        return [
                                            (
                                                ig,
                                                rb.ljust(max(1, (len(rb) + m_sz - 1) // m_sz) * m_sz, b"\x00"),
                                                (*ip, sn_s.origin),
                                            )
                                            for ig, rb, ip in _eval_tr_raw_bytes(in_trf["source"], cg_in)
                                        ]
                out_rb: list[tuple[GuardID, bytes, tuple[OriginID, ...]]] = []
                for ig, iv, ip in self.eval_const_under_guard(src_nid, scope_id, cg_in, local_env=local_env):
                    s_tc = self.infer_expr_type_under_guard(src_nid, scope_id, ig)
                    packed = eval_transfer_bytes_for_const(iv, s_tc[0][1] if s_tc else None, eff_iw, eff_rw)
                    if packed is not None:
                        out_rb.append((ig, packed, ip))
                if not out_rb:
                    for dg, dval, dprov in self._eval_derived_const_under_guard(
                        src_nid, scope_id, cg_in, local_env=local_env
                    ):
                        packed_dt = self._pack_const_struct_bytes(dval, eff_iw, eff_rw, dg)
                        if packed_dt is not None:
                            out_rb.append((dg, packed_dt, dprov))
                return out_rb

            size_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                [
                    (sg, sv, sp)
                    for sg, sv, sp in self.eval_const_under_guard(bound_trf["size"], scope_id, active_guard, local_env=local_env)
                    if isinstance(sv, int) and not isinstance(sv, bool)
                ]
                if "size" in bound_trf
                else [(active_guard, None, ())]
            )
            out_trf: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for rg, rbytes, rprov in _eval_tr_raw_bytes(bound_trf["source"], active_guard):
                for sg, sz_v, sprov in size_cases:
                    cg = self.arena.and_(rg, sg)
                    if self.arena.satisfiable(cg) is Proof.NO:
                        continue
                    mold_tc = self.infer_expr_type_under_guard(bound_trf["mold"], scope_id, cg)
                    if not mold_tc:
                        continue
                    mold_sc = self._eval_entity_shape_cases(bound_trf["mold"], scope_id, cg)
                    mold_rk = len(mold_sc[0][1]) if mold_sc else 0
                    tr_res = eval_transfer_const(
                        None,
                        mold_tc[0][1],
                        mold_rk,
                        sz_v,
                        int_w=eff_iw,
                        real_w=eff_rw,
                        raw_source_bytes=rbytes,
                    )
                    if tr_res is not None:
                        out_trf.append((cg, tr_res, (*rprov, *sprov, node.origin)))
            return out_trf
        if fn_name in ("DOT_PRODUCT", "MATMUL"):
            dnames = ("vector_a", "vector_b") if fn_name == "DOT_PRODUCT" else ("matrix_a", "matrix_b")
            bound_dm, _ = bind_intrinsic_args(actuals, dnames)
            if dnames[0] not in bound_dm or dnames[1] not in bound_dm:
                return []
            out_dm_c: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (v0, v1), cp in self._cross_eval(
                (bound_dm[dnames[0]], bound_dm[dnames[1]]), scope_id, active_guard, local_env=local_env
            ):
                if isinstance(v0, ConstArrayValue) and isinstance(v1, ConstArrayValue):
                    res_dm = (
                        eval_dot_product_const(v0, v1)
                        if fn_name == "DOT_PRODUCT"
                        else eval_matmul_const(v0, v1)
                    )
                    if res_dm is not None:
                        out_dm_c.append((cg, res_dm, (*cp, node.origin)))
            return out_dm_c
        if fn_name in ("PACK", "UNPACK", "CSHIFT", "EOSHIFT", "SPREAD"):
            pnames = tuple(d.lower() for d in ARRAY_TRANSFORM_DUMMY_NAMES.get(fn_name, ("source", "dim", "ncopies")))
            if fn_name == "SPREAD":
                pnames = ("source", "dim", "ncopies")
            bound_tr2, _ = bind_intrinsic_args(actuals, pnames)
            present_k = [k for k in pnames if k in bound_tr2]
            out_tr2: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(
                tuple(bound_tr2[k] for k in present_k), scope_id, active_guard, local_env=local_env
            ):
                tr_map: dict[str, CONST_VALUE] = dict(zip(present_k, vals))
                res_tr2: CONST_VALUE | None = None
                if fn_name == "PACK" and isinstance(tr_map.get("array"), ConstArrayValue) and "mask" in tr_map:
                    vv = tr_map.get("vector")
                    if vv is None or isinstance(vv, ConstArrayValue):
                        res_tr2 = eval_pack_const(tr_map["array"], tr_map["mask"], vv)  # type: ignore[arg-type]
                elif fn_name == "UNPACK" and isinstance(tr_map.get("vector"), ConstArrayValue) and isinstance(tr_map.get("mask"), ConstArrayValue) and "field" in tr_map:
                    res_tr2 = eval_unpack_const(tr_map["vector"], tr_map["mask"], tr_map["field"])  # type: ignore[arg-type]
                elif fn_name == "CSHIFT" and isinstance(tr_map.get("array"), ConstArrayValue) and "shift" in tr_map:
                    dv_cs = tr_map.get("dim", 1)
                    if isinstance(dv_cs, int) and not isinstance(dv_cs, bool):
                        res_tr2 = eval_cshift_const(tr_map["array"], tr_map["shift"], dv_cs)  # type: ignore[arg-type]
                elif fn_name == "EOSHIFT" and isinstance(tr_map.get("array"), ConstArrayValue) and "shift" in tr_map:
                    arr_eo = tr_map["array"]
                    dv_eo = tr_map.get("dim", 1)
                    if isinstance(dv_eo, int) and not isinstance(dv_eo, bool):
                        tcases_eo = self.infer_expr_type_under_guard(bound_tr2["array"], scope_id, cg)
                        def_el = default_scalar_for_type(tcases_eo[0][1]) if tcases_eo else 0
                        res_tr2 = eval_eoshift_const(
                            arr_eo, tr_map["shift"], tr_map.get("boundary"), dv_eo, def_el  # type: ignore[arg-type]
                        )
                elif fn_name == "SPREAD" and "source" in tr_map and "dim" in tr_map and "ncopies" in tr_map:
                    dm_sp, nc_sp = tr_map["dim"], tr_map["ncopies"]
                    if isinstance(dm_sp, int) and not isinstance(dm_sp, bool) and isinstance(nc_sp, int) and not isinstance(nc_sp, bool):
                        res_tr2 = eval_spread_const(tr_map["source"], dm_sp, nc_sp)
                if res_tr2 is not None:
                    out_tr2.append((cg, res_tr2, (*cp, node.origin)))
            return out_tr2
        if fn_name == "KIND":
            if len(actuals) != 1:
                return []
            tcases = self.infer_expr_type_under_guard(
                actuals[0][1], scope_id, active_guard, local_types=local_types
            )
            return [
                (tg, effective_width(tt, eff_iw, eff_rw), (*tp, node.origin))
                for tg, tt, tp in tcases
            ]
        if fn_name == "BIT_SIZE":
            if len(actuals) != 1:
                return []
            tcases = self.infer_expr_type_under_guard(
                actuals[0][1], scope_id, active_guard, local_types=local_types
            )
            return [
                (tg, effective_width(tt, eff_iw, eff_rw) * 8, (*tp, node.origin))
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
            tcases = self.infer_expr_type_under_guard(
                actuals[0][1], scope_id, active_guard, local_types=local_types
            )
            out_m: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for tg, tt, tp in tcases:
                w = effective_width(tt, eff_iw, eff_rw)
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
            tcases = self.infer_expr_type_under_guard(
                s_id, scope_id, active_guard, local_types=local_types
            )
            out_len: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for tg, tt, tp in tcases:
                if tt.category is IntrinsicCategory.CHARACTER:
                    clen_v = char_len_value(tt)
                    if clen_v is not None:
                        out_len.append((tg, clen_v, (*tp, node.origin)))
            if out_len:
                return out_len
            for cg, (sv,), cp in self._cross_eval(
                (s_id,), scope_id, active_guard, local_env=local_env, local_types=local_types
            ):
                if isinstance(sv, str):
                    out_len.append((cg, len(sv), (*cp, node.origin)))
            return out_len
        if fn_name in ("LEN_TRIM", "TRIM"):
            bound, _ = bind_intrinsic_args(actuals, ("string", "kind"))
            if "string" not in bound:
                return []
            out_tr: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (sv,), cp in self._cross_eval((bound["string"],), scope_id, active_guard, local_env=local_env):
                if isinstance(sv, str):
                    trimmed = sv.rstrip(" ")
                    out_tr.append((
                        cg,
                        len(trimmed) if fn_name == "LEN_TRIM" else trimmed,
                        (*cp, node.origin),
                    ))
                elif isinstance(sv, ConstArrayValue) and fn_name in ("LEN_TRIM", "TRIM"):
                    el_lt = self._eval_elemental_call(fn_name, node, actuals, scope_id, cg, local_env)
                    if el_lt:
                        return el_lt
            return out_tr
        if fn_name == "REPEAT":
            bound, _ = bind_intrinsic_args(actuals, ("string", "ncopies"))
            if "string" not in bound or "ncopies" not in bound:
                return []
            out_rp: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (sv, nv), cp in self._cross_eval(
                (bound["string"], bound["ncopies"]), scope_id, active_guard, local_env=local_env
            ):
                if isinstance(sv, str) and isinstance(nv, int) and not isinstance(nv, bool) and nv >= 0:
                    out_rp.append((cg, sv * nv, (*cp, node.origin)))
            return out_rp
        if fn_name in ("CHAR", "ACHAR"):
            bound, _ = bind_intrinsic_args(actuals, ("i", "kind"))
            if "i" not in bound:
                return []
            out_ch: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (iv,), cp in self._cross_eval((bound["i"],), scope_id, active_guard, local_env=local_env):
                if isinstance(iv, int) and not isinstance(iv, bool) and 0 <= iv <= 255:
                    out_ch.append((cg, chr(iv), (*cp, node.origin)))
            return out_ch
        if fn_name in ("ICHAR", "IACHAR"):
            bound, _ = bind_intrinsic_args(actuals, ("c", "kind"))
            if "c" not in bound:
                return []
            out_ic: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (cv,), cp in self._cross_eval((bound["c"],), scope_id, active_guard, local_env=local_env):
                if isinstance(cv, str) and cv:
                    out_ic.append((cg, ord(cv[0]), (*cp, node.origin)))
            return out_ic
        if fn_name == "NEW_LINE":
            return [(active_guard, "\n", (node.origin,))]
        def _is_boz_arg(nid: NodeID) -> bool:
            if not self.builder.has_source_node(nid):
                return False
            sn = self.builder.source_node(nid)
            sp = sn.node_id.structural_path
            if len(sp) <= 1 or str(sp[1]) != "Literal":
                return False
            rf = source_single_field(sn, "raw")
            return (
                isinstance(rf, SourceScalarValue)
                and isinstance(rf.value, str)
                and rf.value.strip().lower().startswith(("0x", "0b", "0o"))
            )

        if fn_name in ("INT", "IFIX", "IDINT", "INT1", "INT2", "INT4", "INT8", "REAL", "DBLE", "SNGL", "FLOAT"):
            bound, _ = bind_intrinsic_args(actuals, ("a", "kind"))
            if "a" not in bound:
                return []
            a_is_boz = _is_boz_arg(bound["a"])
            t_res_c = self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
            target_w = effective_width(t_res_c[0][1], eff_iw, eff_rw) if t_res_c else (8 if fn_name in ("DBLE", "INT8") else 4)
            out_cv: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (av,), cp in self._cross_eval((bound["a"],), scope_id, active_guard, local_env=local_env):
                if isinstance(av, bool) or not isinstance(av, (int, float, complex)):
                    continue
                if a_is_boz and isinstance(av, int):
                    if fn_name in ("INT", "IFIX", "IDINT", "INT1", "INT2", "INT4", "INT8"):
                        bmask = (1 << (target_w * 8)) - 1
                        uv = av & bmask
                        sbit = 1 << (target_w * 8 - 1)
                        res_v: CONST_VALUE = uv - (1 << (target_w * 8)) if (uv & sbit) else uv
                    else:
                        sz_f = 8 if target_w >= 8 else 4
                        b_raw = (av & ((1 << (sz_f * 8)) - 1)).to_bytes(sz_f, "little", signed=False)
                        res_v = struct.unpack("<d" if sz_f == 8 else "<f", b_raw)[0]
                    out_cv.append((cg, res_v, (*cp, node.origin)))
                    continue
                scalar_real = av.real if isinstance(av, complex) else av
                if fn_name in ("INT", "IFIX", "IDINT", "INT1", "INT2", "INT4", "INT8"):
                    res_v = int(scalar_real)
                else:
                    res_v = float(scalar_real)
                out_cv.append((cg, res_v, (*cp, node.origin)))
            return out_cv
        if fn_name in ("CMPLX", "DCMPLX", "COMPLEX"):
            bound, _ = bind_intrinsic_args(actuals, ("x", "y", "kind"))
            if "x" not in bound:
                return []
            cx_nodes: tuple[NodeID, ...] = (bound["x"], bound["y"]) if "y" in bound else (bound["x"],)
            t_res_cx = self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
            bw_cx = 8 if (fn_name == "DCMPLX" or (t_res_cx and effective_width(t_res_cx[0][1], eff_iw, eff_rw) >= 8)) else 4
            def _boz_flt(nid: NodeID, val: CONST_VALUE) -> float | None:
                if _is_boz_arg(nid) and isinstance(val, int) and not isinstance(val, bool):
                    b_raw = (val & ((1 << (bw_cx * 8)) - 1)).to_bytes(bw_cx, "little", signed=False)
                    return float(struct.unpack("<d" if bw_cx == 8 else "<f", b_raw)[0])
                if not isinstance(val, bool) and isinstance(val, (int, float)):
                    return float(val)
                return None
            out_cx: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(cx_nodes, scope_id, active_guard, local_env=local_env):
                xv = vals[0]
                if "y" in bound and len(vals) >= 2:
                    rx = _boz_flt(bound["x"], xv)
                    ry = _boz_flt(bound["y"], vals[1])
                    if rx is None or ry is None:
                        continue
                    out_cx.append((cg, complex(rx, ry), (*cp, node.origin)))
                else:
                    if isinstance(xv, complex):
                        out_cx.append((cg, xv, (*cp, node.origin)))
                    else:
                        rx = _boz_flt(bound["x"], xv)
                        if rx is not None:
                            out_cx.append((cg, complex(rx, 0.0), (*cp, node.origin)))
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
            def _f32(x: float) -> float:
                return struct.unpack("f", struct.pack("f", x))[0]
            t_b2 = self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
            rw_b2 = effective_width(t_b2[0][1], eff_iw, eff_rw) if t_b2 else eff_rw
            for cg, (lv, rv), cp in self._cross_eval((actuals[0][1], actuals[1][1]), scope_id, active_guard, local_env=local_env):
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
                        fx, fy = (
                            (_f32(float(lv)), _f32(float(rv)))
                            if rw_b2 <= 4
                            else (float(lv), float(rv))
                        )
                        rm = math.fmod(fx, fy)
                        if rm == 0.0:
                            rm = math.copysign(0.0, fx)
                        out_b2.append((cg, _f32(rm) if rw_b2 <= 4 else rm, (*cp, node.origin)))
                elif fn_name == "MODULO":
                    if rv == 0:
                        continue
                    if isinstance(lv, int) and isinstance(rv, int):
                        out_b2.append((cg, lv % rv, (*cp, node.origin)))
                    else:
                        fx, fy = (
                            (_f32(float(lv)), _f32(float(rv)))
                            if rw_b2 <= 4
                            else (float(lv), float(rv))
                        )
                        rm = math.fmod(fx, fy)
                        if rm == 0.0:
                            rm = math.copysign(0.0, fy)
                        elif (rm < 0.0) != (fy < 0.0):
                            rm = rm + fy
                            if rw_b2 <= 4:
                                rm = _f32(rm)
                            if rm == 0.0 or rm == fy:
                                rm = math.copysign(0.0, fy)
                        out_b2.append((cg, _f32(rm) if rw_b2 <= 4 else rm, (*cp, node.origin)))
                elif fn_name == "SIGN":
                    neg_r = (
                        (math.copysign(1.0, rv) < 0.0)
                        if isinstance(rv, float)
                        else (rv < 0)
                    )
                    if isinstance(lv, float) or isinstance(rv, float):
                        sgn_f = math.copysign(abs(float(lv)), -1.0 if neg_r else 1.0)
                        out_b2.append((cg, _f32(sgn_f) if rw_b2 <= 4 else sgn_f, (*cp, node.origin)))
                    else:
                        mag_i = abs(lv)
                        out_b2.append((cg, -mag_i if neg_r else mag_i, (*cp, node.origin)))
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
        if fn_name in ("BGE", "BGT", "BLE", "BLT"):
            if len(actuals) != 2:
                return []
            bits_b = eff_iw * 8
            mask_b = (1 << bits_b) - 1
            out_cmp_b: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (lv, rv), cp in self._cross_eval((actuals[0][1], actuals[1][1]), scope_id, active_guard, local_env=local_env):
                if isinstance(lv, int) and not isinstance(lv, bool) and isinstance(rv, int) and not isinstance(rv, bool):
                    ul, ur = lv & mask_b, rv & mask_b
                    ok_b = (
                        ul >= ur
                        if fn_name == "BGE"
                        else ul > ur
                        if fn_name == "BGT"
                        else ul <= ur
                        if fn_name == "BLE"
                        else ul < ur
                    )
                    out_cmp_b.append((cg, ok_b, (*cp, node.origin)))
            return out_cmp_b
        if fn_name in ELEMENTAL_INTRINSICS or fn_name in ("MIN", "MAX", "MIN0", "MAX0", "AMIN1", "AMAX1", "DMIN1", "DMAX1", "ISHFT", "ISHFTC"):
            el_lift = self._eval_elemental_call(fn_name, node, actuals, scope_id, active_guard, local_env)
            if el_lift:
                return el_lift
        if fn_name in (
            "ATAN2", "DATAN2", "ASIN", "DASIN", "ACOS", "DACOS", "ATAN", "DATAN",
            "SINH", "DSINH", "COSH", "DCOSH", "TANH", "DTANH", "SIND", "COSD", "TAND", "ATAND",
            "MASKL", "MASKR", "POPCNT", "POPPAR", "LEADZ", "TRAILZ",
        ):
            v_nodes = tuple(nid for kw, nid in actuals if kw != "kind")
            if fn_name in ("MASKL", "MASKR", "POPCNT", "POPPAR", "LEADZ", "TRAILZ"):
                v_nodes = (actuals[0][1],) if actuals else ()
            out_sfn: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(v_nodes, scope_id, active_guard, local_env=local_env):
                if not any(isinstance(v, ConstArrayValue) for v in vals):
                    res_s = self._eval_scalar_intrinsic_vals(
                        fn_name,
                        tuple(v for v in vals if not isinstance(v, ConstArrayValue)),
                        node,
                        actuals,
                        scope_id,
                        cg,
                    )
                    if res_s is not None:
                        out_sfn.append((cg, res_s, (*cp, node.origin)))
            return out_sfn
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
                            effective_width(tt, eff_iw, eff_rw) * 8,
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
                (bound["tsource"], bound["fsource"], bound["mask"]),
                scope_id,
                active_guard,
                local_env=local_env,
            ):
                res_mg = eval_merge_const(tv, fv, mv)
                if res_mg is not None:
                    out_mg.append((cg, res_mg, (*cp, node.origin)))
            return out_mg
        if fn_name in ("SQRT", "DSQRT", "EXP", "DEXP", "LOG", "ALOG", "DLOG", "LOG10", "ALOG10", "DLOG10", "SIN", "DSIN", "COS", "DCOS", "TAN", "DTAN"):
            el_m = self._eval_elemental_call(fn_name, node, actuals, scope_id, active_guard, local_env)
            if el_m:
                return el_m
            if len(actuals) == 1:
                out_mth: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (v0,), cp in self._cross_eval((actuals[0][1],), scope_id, active_guard, local_env=local_env):
                    if not isinstance(v0, ConstArrayValue):
                        r_mth = self._eval_scalar_intrinsic_vals(fn_name, (v0,), node, actuals, scope_id, cg)
                        if r_mth is not None:
                            out_mth.append((cg, r_mth, (*cp, node.origin)))
                return out_mth
            return []
        if fn_name in ("ADJUSTL", "ADJUSTR"):
            bound, _ = bind_intrinsic_args(actuals, ("string",))
            if "string" not in bound:
                return []
            out_adj: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (sv,), cp in self._cross_eval(
                (bound["string"],), scope_id, active_guard, local_env=local_env
            ):
                if isinstance(sv, str):
                    res_adj = (
                        sv.lstrip(" ").ljust(len(sv), " ")
                        if fn_name == "ADJUSTL"
                        else sv.rstrip(" ").rjust(len(sv), " ")
                    )
                    out_adj.append((cg, res_adj, (*cp, node.origin)))
            return out_adj
        if fn_name in ("INDEX", "SCAN", "VERIFY"):
            el_isv = self._eval_elemental_call(fn_name, node, actuals, scope_id, active_guard, local_env)
            if el_isv:
                return el_isv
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
            for cg, vals, cp in self._cross_eval(
                eval_nodes, scope_id, active_guard, local_env=local_env
            ):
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

    def _expand_ctor_item(
        self,
        item_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        local_env: Mapping[str, ScalarConstValue] | None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]]:
        if not self.builder.has_source_node(item_id):
            return []
        item_node = self.builder.source_node(item_id)
        ist = item_node.node_id.structural_path
        itag = str(ist[1]) if len(ist) > 1 else ""
        if itag == "ImpliedDo":
            ido_all = source_implied_do_all_parts(item_node)
            if ido_all is None:
                return []
            var_name, body_ids, start_id, end_id, step_id = ido_all
            b_nodes: tuple[NodeID, ...] = (
                (start_id, end_id, step_id) if step_id is not None else (start_id, end_id)
            )
            out_ido: list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]] = []
            for cg, bvals, cp in self._cross_eval(
                b_nodes, scope_id, active_guard, local_env=local_env, local_types=local_types
            ):
                sv, ev = bvals[0], bvals[1]
                stv: CONST_VALUE = bvals[2] if len(bvals) == 3 else 1
                if (
                    isinstance(sv, bool)
                    or isinstance(ev, bool)
                    or isinstance(stv, bool)
                    or not (isinstance(sv, int) and isinstance(ev, int) and isinstance(stv, int))
                    or stv == 0
                ):
                    continue
                loop_combos: list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]] = [
                    (cg, (), (*cp, item_node.origin))
                ]
                cur_idx = sv
                low_v = var_name.lower()
                base_env = dict(local_env) if local_env else {}
                total_steps = 0
                while (stv > 0 and cur_idx <= ev) or (stv < 0 and cur_idx >= ev):
                    total_steps += 1
                    if total_steps > MAX_CONST_ARRAY_ELEMENTS:
                        loop_combos = []
                        break
                    step_env = {**base_env, low_v: cur_idx}
                    for body_id in body_ids:
                        nxt_loop: list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]] = []
                        for lg, l_elems, lp in loop_combos:
                            for bg, b_elems, bp in self._expand_ctor_item(
                                body_id, scope_id, lg, step_env, local_types=local_types
                            ):
                                if len(l_elems) + len(b_elems) > MAX_CONST_ARRAY_ELEMENTS:
                                    continue
                                ig = self.arena.and_(lg, bg)
                                if self.arena.satisfiable(ig) is not Proof.NO:
                                    nxt_loop.append((ig, (*l_elems, *b_elems), (*lp, *bp)))
                        loop_combos = nxt_loop
                        if not loop_combos:
                            break
                    if not loop_combos:
                        break
                    cur_idx += stv
                out_ido.extend(loop_combos)
            return out_ido
        v_cases = self.eval_const_under_guard(
            item_id, scope_id, active_guard, local_env=local_env, local_types=local_types
        )
        out_v: list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]] = []
        for vg, vv, vp in v_cases:
            if isinstance(vv, ConstArrayValue):
                out_v.append((vg, vv.elements, vp))
            else:
                out_v.append((vg, (vv,), vp))
        return out_v

    def _eval_array_element_or_section_const(
        self,
        base_name: str,
        raw_specs: tuple[
            tuple[bool, NodeID | None, NodeID | None, NodeID | None, NodeID | None], ...
        ],
        node_origin: OriginID,
        scope_id: ScopeID,
        active_guard: GuardID,
        local_env: Mapping[str, ScalarConstValue] | None,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        resolved_eids = self._resolve_param_eids(scope_id, base_name.lower(), active_guard)
        if not resolved_eids:
            return []
        arr_cases: list[tuple[GuardID, ConstArrayValue, tuple[OriginID, ...]]] = []
        for dep_g, dep_eid in resolved_eids:
            pv = self.builder.param_value(dep_eid)
            if pv is not None:
                for case in pv.cases:
                    ig = self.arena.and_(active_guard, dep_g, case.guard)
                    if self.arena.satisfiable(ig) is not Proof.NO and isinstance(case.value, ConstArrayValue):
                        arr_cases.append((ig, case.value, case.provenance))
                continue
            spec = self.builder.intrinsic_module_entity(dep_eid)
            if spec is not None and isinstance(spec.const_value, ConstArrayValue):
                ig = self.arena.and_(active_guard, dep_g)
                if self.arena.satisfiable(ig) is not Proof.NO:
                    arr_cases.append((ig, spec.const_value, ()))
        if not arr_cases:
            return []
        out_as: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
        for ig, arr, arr_prov in arr_cases:
            combo_specs: list[
                tuple[
                    GuardID,
                    tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
                    tuple[OriginID, ...],
                ]
            ] = [(ig, (), (*arr_prov, node_origin))]
            for is_rng, expr_id, lo_id, hi_id, step_id in raw_specs:
                if not is_rng:
                    if expr_id is None:
                        combo_specs = []
                        break
                    s_cases = self.eval_const_under_guard(
                        expr_id, scope_id, ig, local_env=local_env
                    )
                    nxt: list[
                        tuple[
                            GuardID,
                            tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
                            tuple[OriginID, ...],
                        ]
                    ] = []
                    for cg, specs_t, cp in combo_specs:
                        for sg, sv, sp in s_cases:
                            if isinstance(sv, ConstArrayValue) or (isinstance(sv, int) and not isinstance(sv, bool)):
                                mg = self.arena.and_(cg, sg)
                                if self.arena.satisfiable(mg) is not Proof.NO:
                                    nxt.append((mg, (*specs_t, sv), (*cp, *sp)))
                    combo_specs = nxt
                else:
                    lo_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                        [
                            (g, v, p)
                            for g, v, p in self.eval_const_under_guard(lo_id, scope_id, ig, local_env=local_env)
                            if isinstance(v, int) and not isinstance(v, bool)
                        ]
                        if lo_id is not None
                        else [(ig, None, (node_origin,))]
                    )
                    hi_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                        [
                            (g, v, p)
                            for g, v, p in self.eval_const_under_guard(hi_id, scope_id, ig, local_env=local_env)
                            if isinstance(v, int) and not isinstance(v, bool)
                        ]
                        if hi_id is not None
                        else [(ig, None, (node_origin,))]
                    )
                    st_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                        [
                            (g, v, p)
                            for g, v, p in self.eval_const_under_guard(step_id, scope_id, ig, local_env=local_env)
                            if isinstance(v, int) and not isinstance(v, bool)
                        ]
                        if step_id is not None
                        else [(ig, None, (node_origin,))]
                    )
                    nxt_r: list[
                        tuple[
                            GuardID,
                            tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
                            tuple[OriginID, ...],
                        ]
                    ] = []
                    for cg, specs_t, cp in combo_specs:
                        for lg, lv, lp in lo_cases:
                            for hg, hv, hp in hi_cases:
                                for stg, stv, stp in st_cases:
                                    mg = self.arena.and_(cg, lg, hg, stg)
                                    if self.arena.satisfiable(mg) is not Proof.NO:
                                        nxt_r.append((mg, (*specs_t, (lv, hv, stv)), (*cp, *lp, *hp, *stp)))
                    combo_specs = nxt_r
                if not combo_specs:
                    break
            for cg, resolved_specs, cp in combo_specs:
                sub_res = eval_const_array_subscript(arr, resolved_specs)
                if sub_res is not None:
                    out_as.append((cg, sub_res, cp))
        return out_as

    def eval_const_under_guard(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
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
                rcases = self.eval_const_under_guard(
                    comp_nodes[0], scope_id, active_guard, local_env=local_env, local_types=local_types
                )
                icases = self.eval_const_under_guard(
                    comp_nodes[1], scope_id, active_guard, local_env=local_env, local_types=local_types
                )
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
        if tag == "ArrayConstructor":
            ts = source_single_field(node, "type_spec")
            ts_cases: list[tuple[GuardID, IntrinsicTypeExpr | None, tuple[OriginID, ...]]] = (
                [
                    (tg, tt, tp)
                    for tg, tt, tp in self.resolve_type_spec_under_guard(ts.node_id, scope_id, active_guard)
                ]
                if isinstance(ts, SourceChild)
                else [(active_guard, None, (node.origin,))]
            )
            combos_ac: list[tuple[GuardID, list[ScalarConstValue], tuple[OriginID, ...]]] = [
                (active_guard, [], (node.origin,))
            ]
            for val_item in source_field(node, "values"):
                if not isinstance(val_item, SourceChild):
                    continue
                nxt_ac: list[tuple[GuardID, list[ScalarConstValue], tuple[OriginID, ...]]] = []
                for cg, elems, cp in combos_ac:
                    for ig, i_elems, ip in self._expand_ctor_item(
                        val_item.node_id, scope_id, cg, local_env, local_types=local_types
                    ):
                        mg = self.arena.and_(cg, ig)
                        if self.arena.satisfiable(mg) is not Proof.NO:
                            if len(elems) + len(i_elems) <= MAX_CONST_ARRAY_ELEMENTS:
                                nxt_ac.append((mg, [*elems, *i_elems], (*cp, *ip)))
                combos_ac = nxt_ac
                if not combos_ac:
                    return []
            out_ac: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, elems, cp in combos_ac:
                for tg, tspec, tp in ts_cases:
                    mg = self.arena.and_(cg, tg)
                    if self.arena.satisfiable(mg) is Proof.NO:
                        continue
                    if tspec is not None:
                        converted: list[ScalarConstValue] = []
                        bad_cv = False
                        for el in elems:
                            c_el = coerce_scalar_to_type(el, tspec)
                            if c_el is None:
                                bad_cv = True
                                break
                            converted.append(c_el)
                        if bad_cv:
                            continue
                        final_els = tuple(converted)
                    else:
                        final_els = tuple(elems)
                    out_ac.append((
                        mg,
                        ConstArrayValue(shape=(len(final_els),), elements=final_els, lower_bounds=(1,)),
                        (*cp, *tp),
                    ))
            return out_ac
        if tag == "ArrayRef":
            arr_parts = source_array_subscripts(node)
            if arr_parts is not None and arr_parts[0] is not None:
                raw_specs = tuple(
                    (s.is_range, s.expr_node, s.lower_node, s.upper_node, s.step_node)
                    for s in arr_parts[1]
                )
                arr_c = self._eval_array_element_or_section_const(
                    arr_parts[0], raw_specs, node.origin, scope_id, active_guard, local_env
                )
                if arr_c:
                    return arr_c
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
                str_cases = self.eval_const_under_guard(
                    base_target_id, scope_id, active_guard, local_env=local_env, local_types=local_types
                )
            out_sub_c: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for sg, sv, sprov in str_cases:
                if isinstance(sv, str):
                    elem_len_s = len(sv)
                elif isinstance(sv, ConstArrayValue) and all(isinstance(el, str) for el in sv.elements):
                    elem_len_s = len(sv.elements[0]) if (sv.elements and isinstance(sv.elements[0], str)) else 0
                else:
                    continue
                lcases = (
                    self.eval_const_under_guard(
                        lo_id, scope_id, sg, local_env=local_env, local_types=local_types
                    )
                    if lo_id is not None
                    else [(sg, 1, (node.origin,))]
                )
                hcases = (
                    self.eval_const_under_guard(
                        hi_id, scope_id, sg, local_env=local_env, local_types=local_types
                    )
                    if hi_id is not None
                    else [(sg, elem_len_s, sprov)]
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
                        if isinstance(sv, str):
                            if lv > hv:
                                sub_val: CONST_VALUE = ""
                            elif 1 <= lv and hv <= len(sv):
                                sub_val = sv[lv - 1 : hv]
                            else:
                                continue
                            out_sub_c.append((ig, sub_val, (*sprov, *lp, *hp, node.origin)))
                        else:
                            if lv > hv:
                                sub_elems = tuple("" for _ in sv.elements)
                            elif 1 <= lv and all(isinstance(el, str) and hv <= len(el) for el in sv.elements):
                                sub_elems = tuple(
                                    el[lv - 1 : hv]
                                    for el in sv.elements
                                    if isinstance(el, str)
                                )
                            else:
                                continue
                            out_sub_c.append((
                                ig,
                                ConstArrayValue(
                                    shape=sv.shape,
                                    elements=sub_elems,
                                    lower_bounds=sv.lower_bounds,
                                ),
                                (*sprov, *lp, *hp, node.origin),
                            ))
            return out_sub_c
        if tag == "Identifier":
            raw = source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            low = raw.strip().lower()
            if local_env is not None and low in local_env:
                return [(active_guard, local_env[low], (node.origin,))]
            out: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for c_guard, dep_eid in self._resolve_param_eids(scope_id, low, active_guard):
                pv = self.builder.param_value(dep_eid)
                if pv is not None:
                    for case in pv.cases:
                        inter = self.arena.and_(c_guard, case.guard)
                        if self.arena.satisfiable(inter) is not Proof.NO:
                            out.append((inter, case.value, (*case.provenance, node.origin)))
                    continue
                spec = self.builder.intrinsic_module_entity(dep_eid)
                if spec is not None and (
                    not spec.is_width_only or spec.entity_name.upper() == "C_LONG_DOUBLE"
                ) and isinstance(
                    spec.const_value, (int, float, bool, str, ConstArrayValue)
                ):
                    im_val = (
                        (16 if self.builder.compiler_for_file(node.origin.file_id).lower() in ("ifort", "ifx") else 10)
                        if spec.entity_name.upper() == "C_LONG_DOUBLE"
                        else spec.const_value
                    )
                    out.append((c_guard, im_val, (node.origin,)))
            return out
        if tag == "UnaryOp":
            op = source_scalar_str(node, "op").strip().upper()
            op_child = source_single_field(node, "operand")
            if not isinstance(op_child, SourceChild):
                return []
            inner = self.eval_const_under_guard(
                op_child.node_id, scope_id, active_guard, local_env=local_env, local_types=local_types
            )
            out_u: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for g, v, prov in inner:
                res = apply_unary_semantic_const(op, v, apply_unary_const)
                if res is not None:
                    out_u.append((g, res, (*prov, node.origin)))
            return out_u
        if tag == "BinaryOp":
            op = source_scalar_str(node, "op").strip().upper()
            lc = source_single_field(node, "left")
            rc = source_single_field(node, "right")
            if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                return []
            lcases = self.eval_const_under_guard(
                lc.node_id, scope_id, active_guard, local_env=local_env, local_types=local_types
            )
            rcases = self.eval_const_under_guard(
                rc.node_id, scope_id, active_guard, local_env=local_env, local_types=local_types
            )
            out_b: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for lg, lv, lprov in lcases:
                for rg, rv, rprov in rcases:
                    inter = self.arena.and_(lg, rg)
                    if self.arena.satisfiable(inter) is Proof.NO:
                        continue
                    res = apply_binary_semantic_const(op, lv, rv, apply_binary_const)
                    if res is not None:
                        out_b.append((inter, res, (*lprov, *rprov, node.origin)))
            return out_b
        if tag == "FunctionCall":
            raw_fn = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip()
            low_fn = raw_fn.lower()
            is_const_arr_fn = (scope_id, low_fn) in self.param_entities_by_key or any(
                isinstance(self.builder.intrinsic_module_entity(de), object)
                and getattr(self.builder.intrinsic_module_entity(de), "kind_category", None) == "kind_array"
                for _, de in self._resolve_param_eids(scope_id, low_fn, active_guard)
            )
            if is_const_arr_fn:
                actuals_f = extract_call_actuals(node)
                raw_specs_f = tuple((False, aid, None, None, None) for _kw, aid in actuals_f)
                return self._eval_array_element_or_section_const(
                    raw_fn, raw_specs_f, node.origin, scope_id, active_guard, local_env
                )
            if (
                not any(a.is_intrinsic for a in self.decls_by_key.get((scope_id, low_fn), ()))
                and self.builder.visible_generics_in_scope(scope_id, low_fn)
            ):
                return []
            return self._eval_intrinsic_call(
                node, scope_id, active_guard, local_env=local_env, local_types=local_types
            )
        if tag in ("MemberAccess", "MemberArrayRef"):
            return self._eval_member_const_under_guard(
                node, tag, scope_id, active_guard, local_env=local_env
            )
        return []

    def _resolve_member_in_dt(
        self,
        dt_rec: CollectedDerivedTypeRecord,
        mem_low: str,
        active_guard: GuardID,
    ) -> tuple[CollectedDerivedTypeRecord, CollectedTypeMemberRecord] | None:
        comp = next((m for m in dt_rec.members if not m.is_procedure and m.name == mem_low), None)
        if comp is not None:
            return dt_rec, comp
        for _ag, anc_dt in self.builder.derived_type_ancestors(dt_rec.type_id, active_guard):
            comp = next((m for m in anc_dt.members if not m.is_procedure and m.name == mem_low), None)
            if comp is not None:
                return anc_dt, comp
        return None

    def _resolve_expr_derived_type(
        self,
        expr_nid: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> tuple[CollectedDerivedTypeRecord, ScopeID] | None:
        if not self.builder.has_source_node(expr_nid):
            return None
        node = self.builder.source_node(expr_nid)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag in ("Identifier", "ArrayRef"):
            raw = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip().lower()
            if not raw and tag == "ArrayRef":
                ap = source_array_subscripts(node)
                if ap is not None and ap[0] is not None:
                    raw = ap[0].lower()
            if not raw:
                return None
            tarms = self.decls_by_key.get((scope_id, raw), ())
            dt_scope = scope_id
            if not tarms:
                res = self.builder.resolve_name_in_scope(scope_id, raw, active_guard)
                for rc in res.cases:
                    if self.arena.satisfiable(self.arena.and_(active_guard, rc.guard)) is not Proof.NO:
                        orig = rc.edge.original_name.lower() if rc.edge is not None else raw
                        tarms = tuple(
                            a
                            for a in self.builder.decl_arms_for_scope(rc.entity_id.scope).get(orig, ())
                            if a.entity_id == rc.entity_id
                        )
                        if tarms:
                            dt_scope = rc.entity_id.scope
                            break
            for arm in tarms:
                vt = normalize_derived_type_spelling(arm.var_type or "").lower()
                if vt.startswith(("type(", "class(")) and vt.endswith(")"):
                    inner = vt[vt.find("(") + 1 : vt.rfind(")")].strip()
                    rec = self.builder.resolve_derived_type_in_scope(dt_scope, inner, active_guard)
                    if rec is None:
                        rec = self.builder.resolve_derived_type_in_scope(scope_id, inner, active_guard)
                    if rec is not None:
                        return rec, dt_scope
            return None
        if tag == "FunctionCall":
            raw_fn = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip().lower()
            if raw_fn:
                dt_ctor = self.builder.resolve_derived_type_in_scope(scope_id, raw_fn, active_guard)
                if dt_ctor is not None:
                    return dt_ctor, scope_id
                if raw_fn == "transfer":
                    acts = extract_call_actuals(node)
                    if len(acts) >= 2:
                        return self._resolve_expr_derived_type(acts[1][1], scope_id, active_guard)
                if raw_fn in ("reshape", "transpose", "pack", "unpack", "cshift", "eoshift", "spread"):
                    acts = extract_call_actuals(node)
                    if acts:
                        return self._resolve_expr_derived_type(acts[0][1], scope_id, active_guard)
                if raw_fn == "merge":
                    acts = extract_call_actuals(node)
                    if acts:
                        return self._resolve_expr_derived_type(acts[0][1], scope_id, active_guard)
                tarms_f = self.decls_by_key.get((scope_id, raw_fn), ())
                for arm in tarms_f:
                    vt = normalize_derived_type_spelling(arm.var_type or "").lower()
                    if vt.startswith(("type(", "class(")) and vt.endswith(")"):
                        inner = vt[vt.find("(") + 1 : vt.rfind(")")].strip()
                        rec = self.builder.resolve_derived_type_in_scope(scope_id, inner, active_guard)
                        if rec is not None:
                            return rec, scope_id
            return None
        if tag in ("MemberAccess", "MemberArrayRef"):
            tgt = source_single_field(node, "target")
            mem = source_scalar_str(node, "member").strip().lower()
            if isinstance(tgt, SourceChild) and mem:
                base_pair = self._resolve_expr_derived_type(tgt.node_id, scope_id, active_guard)
                if base_pair is not None:
                    base_dt, _ = base_pair
                    res_m = self._resolve_member_in_dt(base_dt, mem, active_guard)
                    if res_m is not None:
                        owner_dt, comp = res_m
                        vt = normalize_derived_type_spelling(comp.var_type or "").lower()
                        if vt.startswith(("type(", "class(")) and vt.endswith(")"):
                            inner = vt[vt.find("(") + 1 : vt.rfind(")")].strip()
                            rec = self.builder.resolve_derived_type_in_scope(owner_dt.scope_id, inner, active_guard)
                            if rec is None:
                                rec = self.builder.resolve_derived_type_in_scope(scope_id, inner, active_guard)
                            if rec is not None:
                                return rec, owner_dt.scope_id
            return None
        return None

    def _member_intrinsic_type(
        self,
        comp: CollectedTypeMemberRecord,
        dt_scope: ScopeID,
        active_guard: GuardID,
    ) -> IntrinsicTypeExpr | None:
        cvt = (comp.var_type or "").strip().upper()
        if cvt == "DOUBLE":
            cvt = "DOUBLE PRECISION"
        if cvt not in (
            "INTEGER", "REAL", "DOUBLE PRECISION", "COMPLEX",
            "DOUBLE COMPLEX", "LOGICAL", "CHARACTER",
        ):
            return None
        ccat = intrinsic_category(cvt)
        ckw: int | None = None
        if cvt in ("DOUBLE PRECISION", "DOUBLE COMPLEX"):
            ckw = KIND_DOUBLE
        elif comp.kind_selector_node is not None:
            kvals = self.eval_const_under_guard(comp.kind_selector_node, dt_scope, active_guard)
            for _kg, kv, _kp in kvals:
                if isinstance(kv, int) and not isinstance(kv, bool):
                    ckw = kv
                    break
        elif comp.kind_name:
            nk = self.named_kind_cases(comp.kind_name, dt_scope, active_guard)
            if nk:
                ckw = nk[0][1]
        elif comp.kind_selector_token.isdigit():
            ckw = int(comp.kind_selector_token)
        elif comp.kind_value > 0:
            ckw = comp.kind_value
        if ccat is IntrinsicCategory.CHARACTER:
            clen: int | None = None
            if comp.char_len_deferred or comp.char_len_assumed:
                return None
            if comp.char_len_expr_node is not None:
                lvals = self.eval_const_under_guard(comp.char_len_expr_node, dt_scope, active_guard)
                for _lg, lv, _lp in lvals:
                    if isinstance(lv, int) and not isinstance(lv, bool):
                        clen = max(0, lv)
                        break
            elif comp.char_len_name:
                dep_eid = self.param_entities_by_key.get((dt_scope, comp.char_len_name))
                if dep_eid is not None:
                    pv = self.builder.param_value(dep_eid)
                    if pv is not None and pv.cases:
                        first_pv = next(iter(pv.cases)).value
                        if isinstance(first_pv, int):
                            clen = max(0, first_pv)
            if clen is None:
                clen = max(0, comp.char_len_value) if comp.char_len_value > 0 else 1
            return make_intrinsic_type(ccat, ckw, clen)
        return make_intrinsic_type(ccat, ckw)

    def _dim_specs_const_shape(
        self,
        dim_specs: tuple[object, ...],
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> tuple[tuple[int, ...], tuple[int, ...]] | None:
        if not dim_specs:
            return (), ()
        exts: list[int] = []
        lbs: list[int] = []
        for ds in dim_specs:
            if getattr(ds, "form_hint", "") in ("assumed_shape", "deferred", "assumed_size", "assumed_rank"):
                return None
            lb = 1
            ln = getattr(ds, "lower_node", None)
            ls = getattr(ds, "lower_scalar", None)
            if ln is not None:
                lc = self.eval_const_under_guard(ln, scope_id, active_guard)
                if not lc or not isinstance(lc[0][1], int) or isinstance(lc[0][1], bool):
                    return None
                lb = lc[0][1]
            elif isinstance(ls, int) and not isinstance(ls, bool):
                lb = ls
            un = getattr(ds, "upper_node", None)
            us = getattr(ds, "upper_scalar", None)
            if un is not None:
                uc = self.eval_const_under_guard(un, scope_id, active_guard)
                if not uc or not isinstance(uc[0][1], int) or isinstance(uc[0][1], bool):
                    return None
                ub = uc[0][1]
            elif isinstance(us, int) and not isinstance(us, bool):
                ub = us
            else:
                return None
            ex = max(0, ub - lb + 1)
            exts.append(ex)
            lbs.append(1 if ex == 0 else lb)
        return tuple(exts), tuple(lbs)

    def _dt_static_layout(
        self,
        dt_rec: CollectedDerivedTypeRecord,
        active_guard: GuardID,
    ) -> tuple[
        list[
            tuple[
                CollectedDerivedTypeRecord,
                CollectedTypeMemberRecord,
                int,
                tuple[int, ...],
                tuple[int, ...],
                IntrinsicTypeExpr | CollectedDerivedTypeRecord,
                int,
                int,
            ]
        ],
        int,
        int,
    ] | None:
        eff_iw, eff_rw = self._scope_widths(dt_rec.scope_id)
        chain = [anc for _ag, anc in reversed(self.builder.derived_type_ancestors(dt_rec.type_id, active_guard))]
        chain.append(dt_rec)
        entries: list[
            tuple[
                CollectedDerivedTypeRecord,
                CollectedTypeMemberRecord,
                int,
                tuple[int, ...],
                tuple[int, ...],
                IntrinsicTypeExpr | CollectedDerivedTypeRecord,
                int,
                int,
            ]
        ] = []
        off = 0
        max_al = 1
        for rec in chain:
            for mem in rec.members:
                if mem.is_procedure:
                    continue
                if mem.is_allocatable or mem.is_pointer or mem.is_polymorphic:
                    return None
                m_shp = self._dim_specs_const_shape(mem.dim_specs, rec.scope_id, active_guard)
                if m_shp is None:
                    return None
                exts, lbs = m_shp
                cnt = _prod(exts) if exts else 1
                it = self._member_intrinsic_type(mem, rec.scope_id, active_guard)
                if it is not None:
                    el_sz = _elem_byte_size(it, eff_iw, eff_rw)
                    if el_sz is None:
                        return None
                    if it.category is IntrinsicCategory.CHARACTER:
                        el_al = 1
                    elif it.category is IntrinsicCategory.COMPLEX:
                        el_al = max(1, el_sz // 2)
                    else:
                        el_al = max(1, min(16, el_sz))
                    m_type: IntrinsicTypeExpr | CollectedDerivedTypeRecord = it
                else:
                    vt = normalize_derived_type_spelling(mem.var_type or "").lower()
                    if not (vt.startswith("type(") and vt.endswith(")")):
                        return None
                    sub_name = vt[5:-1].strip()
                    sub_dt = self.builder.resolve_derived_type_in_scope(rec.scope_id, sub_name, active_guard)
                    if sub_dt is None:
                        return None
                    sub_lay = self._dt_static_layout(sub_dt, active_guard)
                    if sub_lay is None:
                        return None
                    _, el_sz, el_al = sub_lay
                    m_type = sub_dt
                m_bytes = el_sz * cnt
                if m_bytes > 0:
                    off = ((off + el_al - 1) // el_al) * el_al
                    entries.append((rec, mem, off, exts, lbs, m_type, el_sz, m_bytes))
                    off += m_bytes
                    max_al = max(max_al, el_al)
                else:
                    entries.append((rec, mem, off, exts, lbs, m_type, el_sz, 0))
        total = 0 if off == 0 else ((off + max_al - 1) // max_al) * max_al
        return entries, total, max_al

    def _eval_operand_byte_size(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
        eff_iw, eff_rw = self._scope_widths(scope_id)
        dt_pair = self._resolve_expr_derived_type(node_id, scope_id, active_guard)
        if dt_pair is not None:
            dt_rec, _ = dt_pair
            lay = self._dt_static_layout(dt_rec, active_guard)
            if lay is not None:
                return [(active_guard, lay[1], (dt_rec.origin,))]
            return []
        tcases = self.infer_expr_type_under_guard(node_id, scope_id, active_guard)
        out_sz: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
        for tg, tt, tp in tcases:
            esz = _elem_byte_size(tt, eff_iw, eff_rw)
            if esz is not None:
                out_sz.append((tg, esz, tp))
        return out_sz

    def _pack_const_struct_bytes(
        self,
        val: _ConstStruct | _ConstStructArray,
        eff_iw: int,
        eff_rw: int,
        active_guard: GuardID,
    ) -> bytes | None:
        if isinstance(val, _ConstStructArray):
            chunks: list[bytes] = []
            for el in val.elements:
                b = self._pack_const_struct_bytes(el, eff_iw, eff_rw, active_guard)
                if b is None:
                    return None
                chunks.append(b)
            return b"".join(chunks)
        lay = self._dt_static_layout(val.type_rec, active_guard)
        if lay is None:
            return None
        entries, total, _ = lay
        buf = bytearray(total)
        for _rec, mem, off, _exts, _lbs, m_type, _el_sz, m_bytes in entries:
            if m_bytes <= 0:
                continue
            fval = val.fields.get(mem.name)
            if fval is None:
                return None
            if isinstance(m_type, IntrinsicTypeExpr):
                if not isinstance(fval, (ConstArrayValue, int, float, complex, bool, str)):
                    return None
                fb = eval_transfer_bytes_for_const(fval, m_type, eff_iw, eff_rw)
            else:
                if not isinstance(fval, (_ConstStruct, _ConstStructArray)):
                    return None
                fb = self._pack_const_struct_bytes(fval, eff_iw, eff_rw, active_guard)
            if fb is None:
                return None
            take = min(m_bytes, len(fb))
            buf[off : off + take] = fb[:take]
        return bytes(buf)

    def _unpack_const_struct_bytes(
        self,
        raw: bytes,
        dt_rec: CollectedDerivedTypeRecord,
        eff_iw: int,
        eff_rw: int,
        active_guard: GuardID,
    ) -> _ConstStruct | None:
        lay = self._dt_static_layout(dt_rec, active_guard)
        if lay is None:
            return None
        entries, total, _ = lay
        padded = raw.ljust(total, b"\x00")
        fields: dict[str, CONST_VALUE | _ConstStruct | _ConstStructArray] = {}
        for _rec, mem, off, exts, lbs, m_type, el_sz, m_bytes in entries:
            seg = padded[off : off + m_bytes]
            if isinstance(m_type, IntrinsicTypeExpr):
                if exts:
                    cnt = _prod(exts)
                    elems: list[ScalarConstValue] = []
                    for idx in range(cnt):
                        uv = _unpack_scalar_bytes(
                            seg[idx * el_sz : (idx + 1) * el_sz], m_type, eff_iw, eff_rw
                        )
                        if uv is None:
                            return None
                        elems.append(uv)
                    fields[mem.name] = ConstArrayValue(
                        shape=exts, elements=tuple(elems), lower_bounds=lbs
                    )
                else:
                    uv = _unpack_scalar_bytes(seg, m_type, eff_iw, eff_rw)
                    if uv is None:
                        return None
                    fields[mem.name] = uv
            else:
                if exts:
                    cnt = _prod(exts)
                    s_elems: list[_ConstStruct] = []
                    for idx in range(cnt):
                        us = self._unpack_const_struct_bytes(
                            seg[idx * el_sz : (idx + 1) * el_sz], m_type, eff_iw, eff_rw, active_guard
                        )
                        if us is None:
                            return None
                        s_elems.append(us)
                    fields[mem.name] = _ConstStructArray(
                        shape=exts, lower_bounds=lbs, elements=tuple(s_elems)
                    )
                else:
                    us = self._unpack_const_struct_bytes(seg, m_type, eff_iw, eff_rw, active_guard)
                    if us is None:
                        return None
                    fields[mem.name] = us
        return _ConstStruct(type_rec=dt_rec, fields=fields)

    def _eval_derived_ctor_item(
        self,
        item_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        local_env: Mapping[str, ScalarConstValue] | None,
        seen_eids: frozenset[EntityID],
    ) -> list[tuple[GuardID, tuple[_ConstStruct, ...], tuple[OriginID, ...]]]:
        dcases = self._eval_derived_const_under_guard(
            item_id, scope_id, active_guard, local_env=local_env, _seen_eids=seen_eids
        )
        out: list[tuple[GuardID, tuple[_ConstStruct, ...], tuple[OriginID, ...]]] = []
        for dg, dv, dp in dcases:
            if isinstance(dv, _ConstStructArray):
                out.append((dg, dv.elements, dp))
            else:
                out.append((dg, (dv,), dp))
        return out

    def _eval_derived_const_under_guard(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
        _seen_eids: frozenset[EntityID] = frozenset(),
    ) -> list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]]:
        if self.arena.satisfiable(active_guard) is Proof.NO or not self.builder.has_source_node(node_id):
            return []
        node = self.builder.source_node(node_id)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag == "Identifier":
            raw = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
            arms = self.decls_by_key.get((scope_id, raw), ())
            if not arms:
                res = self.builder.resolve_name_in_scope(scope_id, raw, active_guard)
                for rc in res.cases:
                    if rc.entity_id not in _seen_eids:
                        ext_n = self.builder.entity_name(rc.entity_id).lower()
                        arms = self.decls_by_key.get((rc.entity_id.scope, ext_n), ())
                        if arms:
                            break
            out_id: list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]] = []
            for arm in arms:
                if not arm.is_parameter or arm.initializer_node is None or arm.entity_id in _seen_eids:
                    continue
                if not normalize_derived_type_spelling(arm.var_type or "").upper().startswith("TYPE("):
                    continue
                ckey = (arm.entity_id, active_guard, arm.scope_id)
                cached = self._derived_const_cache.get(ckey)
                if cached is None:
                    ig = self.arena.and_(active_guard, arm.guard)
                    if self.arena.satisfiable(ig) is Proof.NO:
                        continue
                    inits = self._eval_derived_const_under_guard(
                        arm.initializer_node,
                        arm.scope_id,
                        ig,
                        local_env=local_env,
                        _seen_eids=_seen_eids | {arm.entity_id},
                    )
                    shp_opt = self._dim_specs_const_shape(arm.dim_specs, arm.scope_id, ig)
                    cached_arms: list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]] = []
                    for cg, cval, cp in inits:
                        if not arm.dim_specs:
                            if isinstance(cval, _ConstStruct):
                                cached_arms.append((cg, cval, (*cp, arm.origin)))
                        elif shp_opt is not None:
                            shp_t, lbs_t = shp_opt
                            tot_t = _prod(shp_t)
                            if isinstance(cval, _ConstStruct):
                                cached_arms.append((
                                    cg,
                                    _ConstStructArray(
                                        shape=shp_t,
                                        lower_bounds=lbs_t,
                                        elements=(cval,) * tot_t,
                                    ),
                                    (*cp, arm.origin),
                                ))
                            elif isinstance(cval, _ConstStructArray) and cval.shape == shp_t:
                                cached_arms.append((
                                    cg,
                                    _ConstStructArray(
                                        shape=shp_t,
                                        lower_bounds=lbs_t,
                                        elements=cval.elements,
                                    ),
                                    (*cp, arm.origin),
                                ))
                        elif any(getattr(ds, "form_hint", "") == "assumed_size" for ds in arm.dim_specs):
                            if isinstance(cval, _ConstStructArray):
                                cached_arms.append((cg, cval, (*cp, arm.origin)))
                    self._derived_const_cache[ckey] = cached_arms
                    cached = cached_arms
                for cg, cv, cp in cached:
                    ig2 = self.arena.and_(active_guard, cg)
                    if self.arena.satisfiable(ig2) is not Proof.NO:
                        out_id.append((ig2, cv, (*cp, node.origin)))
            return out_id

        if tag == "ArrayConstructor":
            combos: list[tuple[GuardID, list[_ConstStruct], tuple[OriginID, ...]]] = [
                (active_guard, [], (node.origin,))
            ]
            for val_item in source_field(node, "values"):
                if not isinstance(val_item, SourceChild):
                    continue
                nxt: list[tuple[GuardID, list[_ConstStruct], tuple[OriginID, ...]]] = []
                for cg, elems, cp in combos:
                    for ig, i_elems, ip in self._eval_derived_ctor_item(
                        val_item.node_id, scope_id, cg, local_env, _seen_eids
                    ):
                        mg = self.arena.and_(cg, ig)
                        if self.arena.satisfiable(mg) is not Proof.NO:
                            if len(elems) + len(i_elems) <= MAX_CONST_ARRAY_ELEMENTS:
                                nxt.append((mg, [*elems, *i_elems], (*cp, *ip)))
                combos = nxt
                if not combos:
                    return []
            return [
                (cg, _ConstStructArray(shape=(len(els),), lower_bounds=(1,), elements=tuple(els)), cp)
                for cg, els, cp in combos
            ]

        if tag in ("ArrayRef", "FunctionCall"):
            raw_fn = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip()
            low_fn = raw_fn.lower()
            actuals = extract_call_actuals(node) if tag == "FunctionCall" else []
            if tag == "FunctionCall" and low_fn:
                dt_ctor = self.builder.resolve_derived_type_in_scope(scope_id, low_fn, active_guard)
                if dt_ctor is not None:
                    chain = [
                        anc
                        for _ag, anc in reversed(
                            self.builder.derived_type_ancestors(dt_ctor.type_id, active_guard)
                        )
                    ]
                    chain.append(dt_ctor)
                    flat_mems = [
                        (rec, mem)
                        for rec in chain
                        for mem in rec.members
                        if not mem.is_procedure
                    ]
                    kw_map = {kw: nid for kw, nid in actuals if kw is not None}
                    pos_list = [nid for kw, nid in actuals if kw is None]
                    pos_idx = 0
                    states: list[
                        tuple[
                            GuardID,
                            dict[str, CONST_VALUE | _ConstStruct | _ConstStructArray],
                            tuple[OriginID, ...],
                        ]
                    ] = [(active_guard, {}, (node.origin,))]
                    for owner_rec, mem in flat_mems:
                        arg_nid: NodeID | None = kw_map.get(mem.name)
                        eval_scope = scope_id
                        if arg_nid is None and pos_idx < len(pos_list):
                            arg_nid = pos_list[pos_idx]
                            pos_idx += 1
                        if arg_nid is None and mem.initializer_node is not None:
                            arg_nid = mem.initializer_node
                            eval_scope = owner_rec.scope_id
                        if arg_nid is None:
                            return []
                        m_shp = self._dim_specs_const_shape(mem.dim_specs, owner_rec.scope_id, active_guard)
                        if m_shp is None:
                            return []
                        m_exts, m_lbs = m_shp
                        it = self._member_intrinsic_type(mem, owner_rec.scope_id, active_guard)
                        nxt_states: list[
                            tuple[
                                GuardID,
                                dict[str, CONST_VALUE | _ConstStruct | _ConstStructArray],
                                tuple[OriginID, ...],
                            ]
                        ] = []
                        if it is not None:
                            vcases = self.eval_const_under_guard(
                                arg_nid, eval_scope, active_guard, local_env=local_env
                            )
                            for sg, sfields, sp in states:
                                for vg, vv, vp in vcases:
                                    ig = self.arena.and_(sg, vg)
                                    if self.arena.satisfiable(ig) is Proof.NO:
                                        continue
                                    coerced = coerce_const_for_decl(
                                        vv, it, m_exts if m_exts else None, m_lbs
                                    )
                                    if coerced is None:
                                        continue
                                    nf = dict(sfields)
                                    nf[mem.name] = coerced
                                    nxt_states.append((ig, nf, (*sp, *vp)))
                        else:
                            dcases = self._eval_derived_const_under_guard(
                                arg_nid,
                                eval_scope,
                                active_guard,
                                local_env=local_env,
                                _seen_eids=_seen_eids,
                            )
                            for sg, sfields, sp in states:
                                for vg, d_vv, vp in dcases:
                                    ig = self.arena.and_(sg, vg)
                                    if self.arena.satisfiable(ig) is Proof.NO:
                                        continue
                                    fval: _ConstStruct | _ConstStructArray
                                    if m_exts:
                                        if isinstance(d_vv, _ConstStruct):
                                            fval = _ConstStructArray(
                                                shape=m_exts,
                                                lower_bounds=m_lbs,
                                                elements=(d_vv,) * _prod(m_exts),
                                            )
                                        elif isinstance(d_vv, _ConstStructArray) and d_vv.shape == m_exts:
                                            fval = _ConstStructArray(
                                                shape=m_exts,
                                                lower_bounds=m_lbs,
                                                elements=d_vv.elements,
                                            )
                                        else:
                                            continue
                                    else:
                                        if not isinstance(d_vv, _ConstStruct):
                                            continue
                                        fval = d_vv
                                    nf = dict(sfields)
                                    nf[mem.name] = fval
                                    nxt_states.append((ig, nf, (*sp, *vp)))
                        states = nxt_states
                        if not states:
                            return []
                    return [
                        (sg, _ConstStruct(type_rec=dt_ctor, fields=sfields), sp)
                        for sg, sfields, sp in states
                    ]
                if low_fn == "transfer":
                    eff_iw, eff_rw = self._scope_widths(scope_id)
                    bound_trf, _ = bind_intrinsic_args(actuals, ("source", "mold", "size"))
                    if "source" not in bound_trf or "mold" not in bound_trf:
                        return []
                    mold_pair = self._resolve_expr_derived_type(bound_trf["mold"], scope_id, active_guard)
                    if mold_pair is None:
                        return []
                    mold_dt, _ = mold_pair
                    lay = self._dt_static_layout(mold_dt, active_guard)
                    if lay is None:
                        return []
                    eb_sz = lay[1]
                    src_rb: list[tuple[GuardID, bytes, tuple[OriginID, ...]]] = []
                    for ig, iv, ip in self.eval_const_under_guard(
                        bound_trf["source"], scope_id, active_guard, local_env=local_env
                    ):
                        s_tc = self.infer_expr_type_under_guard(bound_trf["source"], scope_id, ig)
                        packed = eval_transfer_bytes_for_const(iv, s_tc[0][1] if s_tc else None, eff_iw, eff_rw)
                        if packed is not None:
                            src_rb.append((ig, packed, ip))
                    if not src_rb:
                        for dg, dv, dp in self._eval_derived_const_under_guard(
                            bound_trf["source"], scope_id, active_guard, local_env=local_env, _seen_eids=_seen_eids
                        ):
                            packed = self._pack_const_struct_bytes(dv, eff_iw, eff_rw, dg)
                            if packed is not None:
                                src_rb.append((dg, packed, dp))
                    if not src_rb:
                        return []
                    sz_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                        [
                            (sg, sv, sp)
                            for sg, sv, sp in self.eval_const_under_guard(
                                bound_trf["size"], scope_id, active_guard, local_env=local_env
                            )
                            if isinstance(sv, int) and not isinstance(sv, bool)
                        ]
                        if "size" in bound_trf
                        else [(active_guard, None, ())]
                    )
                    mold_sc = self._eval_entity_shape_cases(bound_trf["mold"], scope_id, active_guard)
                    mold_rk = len(mold_sc[0][1]) if mold_sc else 0
                    out_dt_trf: list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]] = []
                    for rg, rbytes, rprov in src_rb:
                        for sg, sz_v, sprov in sz_cases:
                            cg = self.arena.and_(rg, sg)
                            if self.arena.satisfiable(cg) is Proof.NO:
                                continue
                            if sz_v is None and mold_rk == 0:
                                us = self._unpack_const_struct_bytes(
                                    rbytes, mold_dt, eff_iw, eff_rw, cg
                                )
                                if us is not None:
                                    out_dt_trf.append((cg, us, (*rprov, *sprov, node.origin)))
                            elif eb_sz > 0:
                                cnt = (
                                    max(0, sz_v)
                                    if sz_v is not None
                                    else ((len(rbytes) + eb_sz - 1) // eb_sz if rbytes else 0)
                                )
                                if cnt <= MAX_CONST_ARRAY_ELEMENTS:
                                    s_els: list[_ConstStruct] = []
                                    ok_u = True
                                    for idx in range(cnt):
                                        us = self._unpack_const_struct_bytes(
                                            rbytes[idx * eb_sz : (idx + 1) * eb_sz],
                                            mold_dt,
                                            eff_iw,
                                            eff_rw,
                                            cg,
                                        )
                                        if us is None:
                                            ok_u = False
                                            break
                                        s_els.append(us)
                                    if ok_u:
                                        out_dt_trf.append((
                                            cg,
                                            _ConstStructArray(
                                                shape=(cnt,),
                                                lower_bounds=(1,),
                                                elements=tuple(s_els),
                                            ),
                                            (*rprov, *sprov, node.origin),
                                        ))
                    return out_dt_trf
            if tag == "ArrayRef":
                ap = source_array_subscripts(node)
                if ap is None or ap[0] is None:
                    return []
                base_name = ap[0].lower()
                raw_specs = tuple(
                    (s.is_range, s.expr_node, s.lower_node, s.upper_node, s.step_node)
                    for s in ap[1]
                )
            else:
                base_name = low_fn
                raw_specs = tuple((False, aid, None, None, None) for _kw, aid in actuals)
            if not base_name:
                return []
            base_arrs: list[tuple[GuardID, _ConstStructArray, tuple[OriginID, ...]]] = []
            for p_arm in self.decls_by_key.get((scope_id, base_name), ()):
                if not p_arm.is_parameter or p_arm.initializer_node is None or p_arm.entity_id in _seen_eids:
                    continue
                if not normalize_derived_type_spelling(p_arm.var_type or "").upper().startswith("TYPE("):
                    continue
                p_vals = self._eval_derived_const_under_guard(
                    node_id_dummy := p_arm.initializer_node,
                    p_arm.scope_id,
                    self.arena.and_(active_guard, p_arm.guard),
                    local_env=local_env,
                    _seen_eids=_seen_eids | {p_arm.entity_id},
                )
                _ = node_id_dummy
                p_shp_opt = self._dim_specs_const_shape(p_arm.dim_specs, p_arm.scope_id, active_guard)
                for pg, pv, pp in p_vals:
                    if p_shp_opt is not None:
                        p_exts, p_lbs = p_shp_opt
                        if isinstance(pv, _ConstStruct) and p_exts:
                            base_arrs.append((
                                pg,
                                _ConstStructArray(shape=p_exts, lower_bounds=p_lbs, elements=(pv,) * _prod(p_exts)),
                                pp,
                            ))
                        elif isinstance(pv, _ConstStructArray) and pv.shape == p_exts:
                            base_arrs.append((
                                pg,
                                _ConstStructArray(shape=p_exts, lower_bounds=p_lbs, elements=pv.elements),
                                pp,
                            ))
                    elif isinstance(pv, _ConstStructArray):
                        base_arrs.append((pg, pv, pp))
            if not base_arrs:
                return []
            out_dsub: list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]] = []
            for ig, sa, ap_prov in base_arrs:
                rank = len(sa.shape)
                if len(raw_specs) != rank or not all(not sp[0] and sp[1] is not None for sp in raw_specs):
                    continue
                idx_nodes = tuple(sp[1] for sp in raw_specs if sp[1] is not None)
                lbs_s = sa.lower_bounds if len(sa.lower_bounds) == rank else (1,) * rank
                ubs_s = tuple(lb + ex - 1 for lb, ex in zip(lbs_s, sa.shape))
                strides_s = _col_major_strides(sa.shape)
                for cg, idx_vals, cp in self._cross_eval(idx_nodes, scope_id, ig, local_env=local_env):
                    if any(not isinstance(v, int) or isinstance(v, bool) for v in idx_vals):
                        continue
                    flat = 0
                    ok_b = True
                    for d_i, iv in enumerate(idx_vals):
                        assert isinstance(iv, int)
                        if sa.shape[d_i] <= 0 or not (lbs_s[d_i] <= iv <= ubs_s[d_i]):
                            ok_b = False
                            break
                        flat += (iv - lbs_s[d_i]) * strides_s[d_i]
                    if ok_b:
                        out_dsub.append((cg, sa.elements[flat], (*ap_prov, *cp, node.origin)))
            return out_dsub
        return []

    def _eval_member_const_under_guard(
        self,
        node: SourceNode,
        tag: str,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        tgt = source_single_field(node, "target")
        mem = source_scalar_str(node, "member").strip().lower()
        if not isinstance(tgt, SourceChild) or not mem:
            return []
        dcases = self._eval_derived_const_under_guard(
            tgt.node_id, scope_id, active_guard, local_env=local_env
        )
        out_m: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
        for dg, dv, dp in dcases:
            if isinstance(dv, _ConstStruct):
                if mem not in dv.fields:
                    continue
                fv = dv.fields[mem]
                if not isinstance(fv, (ConstArrayValue, int, float, complex, bool, str)):
                    continue
                if tag == "MemberArrayRef" and isinstance(fv, ConstArrayValue):
                    idx_nids = [
                        it.node_id
                        for it in source_field(node, "indices")
                        if isinstance(it, SourceChild)
                    ]
                    if len(idx_nids) != len(fv.shape):
                        continue
                    for cg, ivs, cp in self._cross_eval(tuple(idx_nids), scope_id, dg, local_env=local_env):
                        if any(not isinstance(v, int) or isinstance(v, bool) for v in ivs):
                            continue
                        specs_m = tuple(int(v) for v in ivs if isinstance(v, int))
                        sub_v = eval_const_array_subscript(fv, specs_m)
                        if sub_v is not None:
                            out_m.append((cg, sub_v, (*dp, *cp, node.origin)))
                else:
                    out_m.append((dg, fv, (*dp, node.origin)))
            elif isinstance(dv, _ConstStructArray) and tag == "MemberAccess":
                vals_f: list[ScalarConstValue] = []
                ok_all = True
                for el in dv.elements:
                    f_el = el.fields.get(mem)
                    if not isinstance(f_el, (int, float, complex, bool, str)):
                        ok_all = False
                        break
                    vals_f.append(f_el)
                if ok_all:
                    out_m.append((
                        dg,
                        ConstArrayValue(
                            shape=dv.shape,
                            elements=tuple(vals_f),
                            lower_bounds=dv.lower_bounds,
                        ),
                        (*dp, node.origin),
                    ))
        return out_m
