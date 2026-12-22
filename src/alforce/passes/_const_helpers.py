"""Shared constant-evaluation helpers and dataclasses for GuardConstEvaluator."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from collections.abc import Sequence
from dataclasses import dataclass
import decimal
from decimal import Decimal

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    CollectedDerivedTypeRecord,
    SemanticBuilder,
    source_field,
    source_implied_do_all_parts,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_values import (
    DefaultCharacterLength,
    DefaultKind,
    ExplicitCharacterLength,
    ExplicitKind,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
    NodeID,
    OriginID,
    ScalarConstValue,
    SemanticConstValue,
)
from alforce.hir.source_model import (
    ActualKeywordToken,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceLiteralKindForm,
    SourceLiteralKindSyntax,
    SourceNameSyntax,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
)
from alforce.kind_defaults import (
    EXTENDED_REAL_CTX,
    EXTENDED_REAL_MAX,
    KIND_CHARACTER,
    to_extended_real,
)
from alforce.type_mapping import character_literal_payload

ALLOWED_KINDS: dict[IntrinsicCategory, frozenset[int]] = {
    IntrinsicCategory.INTEGER: frozenset({1, 2, 4, 8, 16}),
    IntrinsicCategory.REAL: frozenset({4, 8, 10, 16}),
    IntrinsicCategory.LOGICAL: frozenset({1, 2, 4, 8}),
    IntrinsicCategory.COMPLEX: frozenset({4, 8, 10, 16}),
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


def eval_literal_value(
    node: SourceNode,
    *,
    extended_real: bool = False,
) -> tuple[SCALAR_VALUE | None, str]:
    """Decode a scalar literal AST node into its Python constant value and raw lit_type."""
    val_item = source_single_field(node, "value")
    lit_type = source_scalar_str(node, "lit_type").strip().upper()
    if not isinstance(val_item, SourceScalarValue):
        return None, lit_type
    raw = val_item.value
    if lit_type == "LOGICAL":
        return bool(raw), lit_type
    if lit_type in ("DOUBLE", "DOUBLE PRECISION", "REAL"):
        if extended_real:
            if isinstance(raw, str):
                norm = raw.split("_", 1)[0].replace("d", "e").replace("D", "E")
                return to_extended_real(norm), lit_type
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                return to_extended_real(raw), lit_type
            return None, lit_type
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
        from alforce.type_mapping import hollerith_chars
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
        if isinstance(val, Decimal):
            return EXTENDED_REAL_CTX.plus(val)
        return +val if isinstance(val, (int, float, complex)) and not isinstance(val, bool) else None
    if op == "-":
        if isinstance(val, Decimal):
            return EXTENDED_REAL_CTX.minus(val)
        return -val if isinstance(val, (int, float, complex)) and not isinstance(val, bool) else None
    if op == ".NOT.":
        return (not val) if isinstance(val, bool) else None
    return None


def _apply_binary_extended_real(
    op: str,
    lv: int | float | Decimal,
    rv: int | float | Decimal,
) -> Decimal | bool | None:
    """Evaluate a binary constant operator in extended-precision Decimal arithmetic."""
    dl = to_extended_real(lv)
    dr = to_extended_real(rv)
    if dl is None or dr is None:
        return None
    if op in ("==", ".EQ."):
        return dl == dr
    if op in ("/=", ".NE."):
        return dl != dr
    if op in ("<", ".LT."):
        return dl < dr
    if op in ("<=", ".LE."):
        return dl <= dr
    if op in (">", ".GT."):
        return dl > dr
    if op in (">=", ".GE."):
        return dl >= dr
    try:
        if op == "+":
            res = EXTENDED_REAL_CTX.add(dl, dr)
        elif op == "-":
            res = EXTENDED_REAL_CTX.subtract(dl, dr)
        elif op == "*":
            res = EXTENDED_REAL_CTX.multiply(dl, dr)
        elif op == "/":
            if dr == 0:
                return None
            res = EXTENDED_REAL_CTX.divide(dl, dr)
        elif op == "**":
            if dl == 0:
                if dr == 0 and isinstance(rv, int) and not isinstance(rv, bool):
                    return Decimal(1)
                if dr > 0:
                    return Decimal(0)
                return None
            if isinstance(rv, int) and not isinstance(rv, bool):
                res = EXTENDED_REAL_CTX.power(dl, Decimal(rv))
            else:
                if dl < 0:
                    return None
                res = EXTENDED_REAL_CTX.power(dl, dr)
        else:
            return None
    except (decimal.DecimalException, OverflowError, ValueError, ZeroDivisionError):
        return None
    if not res.is_finite() or abs(res) > EXTENDED_REAL_MAX:
        return None
    return res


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
    if isinstance(lv, Decimal) or isinstance(rv, Decimal):
        if isinstance(lv, complex) or isinstance(rv, complex):
            try:
                clv = complex(float(lv), 0.0) if isinstance(lv, Decimal) else complex(lv)
                crv = complex(float(rv), 0.0) if isinstance(rv, Decimal) else complex(rv)
            except OverflowError:
                return None
            lv, rv = clv, crv
        elif isinstance(lv, (int, float, Decimal)) and isinstance(rv, (int, float, Decimal)):
            return _apply_binary_extended_real(op, lv, rv)
        else:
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




if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from alforce.hir.guards import GuardArena
    from alforce.hir.semantic_builder import (
        CollectedDeclArm,
        CollectedDerivedTypeRecord,
        CollectedTypeMemberRecord,
        SemanticBuilder,
    )
    from alforce.hir.semantic_plans import NoShape, ShapeSpec
    from alforce.hir.semantic_values import (
        ConstArrayValue,
        EntityID,
        GuardedValue,
        GuardID,
        IntrinsicTypeExpr,
        NodeID,
        OriginID,
        ScalarConstValue,
        ScopeID,
    )
    from alforce.hir.source_model import SourceNode

    class _ConstEvaluatorBase(Protocol):
        builder: SemanticBuilder
        arena: GuardArena
        decls_by_key: Mapping[tuple[ScopeID, str], Sequence[CollectedDeclArm]]
        param_entities_by_key: Mapping[tuple[ScopeID, str], EntityID]
        int_w: int
        real_w: int
        entity_shapes: dict[EntityID, GuardedValue[ShapeSpec | NoShape]]
        _active_ext_type_keys: set[tuple[ScopeID, str]]
        _derived_const_cache: dict[
            tuple[EntityID, GuardID, ScopeID],
            list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]],
        ]

        def _expand_ctor_item(
            self,
            item_id: NodeID,
            scope_id: ScopeID,
            active_guard: GuardID,
            local_env: Mapping[str, ScalarConstValue] | None,
            local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
        ) -> list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]]: ...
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
        ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]: ...
        def eval_const_under_guard(
            self,
            node_id: NodeID,
            scope_id: ScopeID,
            active_guard: GuardID,
            *,
            local_env: Mapping[str, ScalarConstValue] | None = None,
            local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
        ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]: ...
        def _scope_widths(self, scope_id: ScopeID) -> tuple[int, int]: ...
        def _resolve_param_eids(
            self, scope_id: ScopeID, low: str, active_guard: GuardID
        ) -> list[tuple[GuardID, EntityID]]: ...
        def named_kind_cases(
            self, kname: str, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]: ...
        def literal_kind_cases(
            self, node: SourceNode, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, int | None, tuple[OriginID, ...]]]: ...
        def resolve_arm_kind_cases(
            self, arm: CollectedDeclArm, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, int | None, tuple[OriginID, ...]]]: ...
        def resolve_arm_char_len_cases(
            self,
            arm: CollectedDeclArm,
            scope_id: ScopeID,
            active_guard: GuardID,
            *,
            local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
        ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]: ...
        def resolve_type_spec_under_guard(
            self, type_spec_id: NodeID, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]: ...
        def _entity_is_array(self, scope_id: ScopeID, low_name: str, guard: GuardID) -> bool: ...
        def _resolve_entity_intrinsic_types(
            self,
            scope_id: ScopeID,
            raw_low: str,
            active_guard: GuardID,
            origin: OriginID,
        ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]: ...
        def _resolve_arm_intrinsic_types(
            self,
            arms: Sequence[CollectedDeclArm],
            scope_id: ScopeID,
            active_guard: GuardID,
            origin: OriginID,
        ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]: ...
        def infer_expr_type_under_guard(
            self,
            node_id: NodeID,
            scope_id: ScopeID,
            active_guard: GuardID,
            *,
            local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
        ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]: ...
        def infer_call_type_cases(
            self,
            fn_name: str,
            actuals: list[tuple[str | None, NodeID]],
            scope_id: ScopeID,
            active_guard: GuardID,
            origin: OriginID,
            *,
            local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
        ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]: ...
        def _resolve_subscript_specs_under_guard(
            self,
            raw_specs: tuple[tuple[bool, NodeID | None, NodeID | None, NodeID | None, NodeID | None], ...],
            scope_id: ScopeID,
            active_guard: GuardID,
            node_origin: OriginID,
            *,
            local_env: Mapping[str, ScalarConstValue] | None = None,
        ) -> list[
            tuple[
                GuardID,
                tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
                tuple[OriginID, ...],
            ]
        ]: ...
        def _cross_eval(
            self,
            nodes: tuple[NodeID, ...],
            scope_id: ScopeID,
            active_guard: GuardID,
            *,
            local_env: Mapping[str, ScalarConstValue] | None = None,
            local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
        ) -> list[tuple[GuardID, tuple[CONST_VALUE, ...], tuple[OriginID, ...]]]: ...
        def _eval_entity_shape_cases(
            self,
            node_id: NodeID,
            scope_id: ScopeID,
            active_guard: GuardID,
            *,
            require_const_bounds: bool = True,
        ) -> list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]]: ...
        def _eval_elemental_call(
            self,
            fn_name: str,
            node: SourceNode,
            actuals: list[tuple[str | None, NodeID]],
            scope_id: ScopeID,
            active_guard: GuardID,
            local_env: Mapping[str, ScalarConstValue] | None,
        ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]: ...
        def _eval_scalar_intrinsic_vals(
            self,
            fn_name: str,
            vals: tuple[ScalarConstValue, ...],
            node: SourceNode,
            actuals: list[tuple[str | None, NodeID]],
            scope_id: ScopeID,
            active_guard: GuardID,
        ) -> ScalarConstValue | None: ...
        def resolve_intrinsic_call_name(
            self, node: SourceNode, scope_id: ScopeID, active_guard: GuardID
        ) -> str: ...
        def _eval_intrinsic_call(
            self,
            node: SourceNode,
            scope_id: ScopeID,
            active_guard: GuardID,
            *,
            local_env: Mapping[str, ScalarConstValue] | None = None,
            local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
        ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]: ...
        def _resolve_member_in_dt(
            self,
            dt_rec: CollectedDerivedTypeRecord,
            mem_low: str,
            active_guard: GuardID,
        ) -> tuple[CollectedDerivedTypeRecord, CollectedTypeMemberRecord] | None: ...
        def _resolve_expr_derived_type(
            self,
            expr_nid: NodeID,
            scope_id: ScopeID,
            active_guard: GuardID,
        ) -> tuple[CollectedDerivedTypeRecord, ScopeID] | None: ...
        def _member_intrinsic_type(
            self,
            comp: CollectedTypeMemberRecord,
            dt_scope: ScopeID,
            active_guard: GuardID,
        ) -> IntrinsicTypeExpr | None: ...
        def _dim_specs_const_shape(
            self,
            dim_specs: tuple[object, ...],
            scope_id: ScopeID,
            active_guard: GuardID,
        ) -> tuple[tuple[int, ...], tuple[int, ...]] | None: ...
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
        ] | None: ...
        def _eval_operand_byte_size(
            self,
            node_id: NodeID,
            scope_id: ScopeID,
            active_guard: GuardID,
        ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]: ...
        def _pack_const_struct_bytes(
            self,
            val: _ConstStruct | _ConstStructArray,
            eff_iw: int,
            eff_rw: int,
            active_guard: GuardID,
        ) -> bytes | None: ...
        def _unpack_const_struct_bytes(
            self,
            raw: bytes,
            dt_rec: CollectedDerivedTypeRecord,
            eff_iw: int,
            eff_rw: int,
            active_guard: GuardID,
        ) -> _ConstStruct | None: ...
        def _eval_derived_ctor_item(
            self,
            item_id: NodeID,
            scope_id: ScopeID,
            active_guard: GuardID,
            local_env: Mapping[str, ScalarConstValue] | None,
            seen_eids: frozenset[EntityID],
        ) -> list[tuple[GuardID, tuple[_ConstStruct, ...], tuple[OriginID, ...]]]: ...
        def _eval_derived_const_under_guard(
            self,
            node_id: NodeID,
            scope_id: ScopeID,
            active_guard: GuardID,
            *,
            local_env: Mapping[str, ScalarConstValue] | None = None,
            _seen_eids: frozenset[EntityID] = frozenset(),
        ) -> list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]]: ...
        def _eval_member_const_under_guard(
            self,
            node: SourceNode,
            tag: str,
            scope_id: ScopeID,
            active_guard: GuardID,
            *,
            local_env: Mapping[str, ScalarConstValue] | None = None,
        ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]: ...
else:
    class _ConstEvaluatorBase:
        __slots__ = ()
