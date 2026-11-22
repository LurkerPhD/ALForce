"""WP2.5 Pass 3: collect explicit declarations and reject unsupported M2 declaration forms."""

from __future__ import annotations

from src.hir.semantic_builder import (
    CellKey,
    CollectedDeclArm,
    CollectedImplicitRule,
    SemanticBuilder,
    SourceDimSpec,
    StageToken,
    source_decl_dimensions,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_values import EntityID, EntityKind, NodeID
from src.hir.source_model import (
    NoSourceValue,
    SourceChild,
    SourceMappingEntry,
    SourceMappingValue,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
    SourceToken,
    SourceTypeSelectorSyntax,
)
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from src.passes.scope_collect import iter_unit_body_nodes

_SUPPORTED_DECL_TYPES = frozenset({
    "INTEGER",
    "REAL",
    "DOUBLE PRECISION",
    "LOGICAL",
    "CHARACTER",
    "COMPLEX",
    "DOUBLE COMPLEX",
})
_SUPPORTED_ATTRS = frozenset({"PARAMETER", "DIMENSION"})


def _unsupported_family_for_type(var_type: str) -> str:
    if var_type in {"TYPE", "CLASS", "DERIVED"}:
        return "R4"
    return "R3"


def _unsupported_family_for_attr(attr: str) -> str:
    if attr in {"DIMENSION", "ALLOCATABLE", "POINTER", "TARGET", "CONTIGUOUS"}:
        return "R3"
    if attr in {"INTENT", "OPTIONAL", "VALUE", "EXTERNAL", "INTRINSIC"}:
        return "R5"
    if attr in {"PUBLIC", "PRIVATE"}:
        return "R6"
    return "R3"


def _validate_decl_dims(
    builder: SemanticBuilder,
    dim_specs: tuple[SourceDimSpec, ...],
    err_node_id: NodeID,
    raw_name: str,
    dc: DiagnosticCollector,
) -> bool:
    if not dim_specs:
        return True
    if len(dim_specs) > 7:
        err = builder.mark_unsupported(
            CellKey(err_node_id, "R3", "shape"),
            "R3",
            f"array rank {len(dim_specs)} > 7 is not supported in M5.d: '{raw_name}'",
            err_node_id,
        ).error
        dc.error("E_UNSUP", str(err))
        return False
    for spec in dim_specs:
        if spec.form_hint != "explicit":
            err = builder.mark_unsupported(
                CellKey(err_node_id, "R3", "shape"),
                "R3",
                f"non-explicit ({spec.form_hint}) array shape is not supported in M5.d: '{raw_name}'",
                err_node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return False
    return True


def _extract_attributes(decl_node: SourceNode) -> list[str]:
    out: list[str] = []
    for item in source_field(decl_node, "attributes"):
        if isinstance(item, SourceScalarValue) and isinstance(item.value, str):
            for part in item.value.replace(",", " ").split():
                tok = part.strip().upper()
                if tok:
                    out.append(tok)
    return out


class DeclarationCollectPass(Pass):
    """Collect IMPLICIT NONE, scalar declarations, and PARAMETER declarations."""

    name = "declaration-collect"
    description = "Collect explicit declarations from M2 PROGRAM units"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "scopes_collected"}
    produces = {"declarations_collected"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "declaration-collect missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        entity_counter: dict[tuple[object, str], tuple[EntityID, str]] = {}

        for unit in builder.units():
            unit_node = builder.source_node(unit.unit_node_id)
            for _phase, child_id in iter_unit_body_nodes(builder, unit_node):
                child = builder.source_node(child_id)
                if child.kind is SourceNodeKind.USE_STATEMENT:
                    err = builder.mark_unsupported(
                        CellKey(child_id, "R6", "use"),
                        "R6",
                        "USE statements are not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    continue
                if child.kind is SourceNodeKind.INTERFACE_BLOCK:
                    err = builder.mark_unsupported(
                        CellKey(child_id, "R5", "interface"),
                        "R5",
                        "interface blocks are not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    continue
                if child.kind is not SourceNodeKind.DECLARATION:
                    continue

                var_type = source_scalar_str(child, "var_type").strip().upper()
                decl_guard = builder.node_guard(child_id)

                if var_type == "IMPLICIT":
                    rules = source_single_field(child, "implicit_rules")
                    if isinstance(rules, SourceMappingValue) and not rules.entries:
                        builder.set_implicit_none(unit.unit_scope, decl_guard)
                    elif isinstance(rules, SourceMappingValue):
                        for entry in rules.entries:
                            if not isinstance(entry, SourceMappingEntry):
                                continue
                            letter = str(entry.key).strip().lower()
                            val = entry.value
                            if not isinstance(val, SourceSequenceValue) or not val.items:
                                continue
                            items = val.items
                            r_type = (
                                str(items[0].value).strip().upper()
                                if isinstance(items[0], SourceScalarValue)
                                else ""
                            )
                            if r_type not in _SUPPORTED_DECL_TYPES:
                                family = "R3" if r_type in ("TYPE", "CLASS") else "R2"
                                err = builder.mark_unsupported(
                                    CellKey(child_id, family, "implicit_rules"),
                                    family,
                                    f"unsupported IMPLICIT type '{r_type}'",
                                    child_id,
                                ).error
                                dc.error("E_UNSUP", str(err))
                                continue
                            k_or_l = 0
                            if len(items) >= 2 and isinstance(items[1], SourceScalarValue):
                                raw_kl = items[1].value
                                if isinstance(raw_kl, int) and not isinstance(raw_kl, bool):
                                    k_or_l = raw_kl
                            len_name = ""
                            len_inq = False
                            if len(items) >= 3 and isinstance(items[2], SourceMappingValue):
                                for sub_entry in items[2].entries:
                                    if sub_entry.key == "name" and isinstance(sub_entry.value, SourceScalarValue):
                                        len_name = str(sub_entry.value.value).strip().lower()
                                    elif sub_entry.key == "inquiry" and isinstance(sub_entry.value, SourceScalarValue):
                                        len_inq = bool(sub_entry.value.value)
                            if r_type == "CHARACTER" and k_or_l == -1 and not len_name:
                                err = builder.mark_unsupported(
                                    CellKey(child_id, "R3", "implicit_char_len"),
                                    "R3",
                                    "assumed-length IMPLICIT CHARACTER(*) is not supported in PROGRAM",
                                    child_id,
                                ).error
                                dc.error("E_UNSUP", str(err))
                                continue
                            builder.add_implicit_rule(
                                CollectedImplicitRule(
                                    scope_id=unit.unit_scope,
                                    letter=letter,
                                    guard=decl_guard,
                                    var_type=r_type,
                                    kind_or_len=k_or_l,
                                    length_name=len_name,
                                    length_inquiry=len_inq,
                                    origin=child.origin,
                                )
                            )
                    else:
                        err = builder.mark_unsupported(
                            CellKey(child_id, "R2", "implicit_rules"),
                            "R2",
                            "unsupported IMPLICIT statement payload",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                    continue

                if var_type == "PARAMETER":
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            err = builder.mark_unsupported(
                                CellKey(child_id, "R2", f"var_{pos}"),
                                "R2",
                                "split declarator list choice requires normalization before M2 collection",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        dim_specs = source_decl_dimensions(var_node, child)
                        if not _validate_decl_dims(builder, dim_specs, var_item.node_id, raw_name, dc):
                            continue
                        param_init_node: NodeID | None = None
                        init_val = source_single_field(var_node, "initial_value")
                        if isinstance(init_val, SourceChild):
                            param_init_node = init_val.node_id
                        if param_init_node is None:
                            err = builder.mark_unsupported(
                                CellKey(var_item.node_id, "R2", "param_init"),
                                "R2",
                                f"PARAMETER '{raw_name}' requires an initializer expression",
                                var_item.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        key = (unit.unit_scope, var_name)
                        if key in entity_counter:
                            entity_id, _preferred = entity_counter[key]
                        else:
                            entity_id = EntityID(
                                kind=EntityKind.DATA,
                                scope=unit.unit_scope,
                                declaration_node=var_item.node_id,
                                item_position=pos,
                            )
                            entity_counter[key] = (entity_id, raw_name)
                            builder.set_entity_name(entity_id, raw_name)
                        arm = CollectedDeclArm(
                            entity_id=entity_id,
                            scope_id=unit.unit_scope,
                            var_name=var_name,
                            guard=builder.guard_arena().and_(
                                decl_guard, builder.node_guard(var_item.node_id)
                            ),
                            var_type="PARAMETER",
                            kind_value=0,
                            kind_name="",
                            kind_selector_node=None,
                            kind_selector_token="",
                            is_parameter=True,
                            initializer_node=param_init_node,
                            decl_node_id=child_id,
                            origin=var_node.origin,
                            dim_specs=dim_specs,
                        )
                        builder.add_decl_arm(arm)
                        builder.associate_node_record(var_item.node_id, entity_id)
                        builder.associate_node_record(child_id, entity_id)
                    continue

                attrs = _extract_attributes(child)
                is_standalone_dim = var_type == "DIMENSION" or (
                    var_type == ""
                    and not attrs
                    and any(
                        isinstance(vi, SourceChild)
                        and bool(source_decl_dimensions(builder.source_node(vi.node_id), child))
                        for vi in source_field(child, "variables")
                    )
                )
                if is_standalone_dim:
                    bad_dim_attrs = [a for a in attrs if a != "DIMENSION"]
                    if bad_dim_attrs:
                        family = _unsupported_family_for_attr(bad_dim_attrs[0])
                        err = builder.mark_unsupported(
                            CellKey(child_id, family, "attribute"),
                            family,
                            f"declaration attribute '{bad_dim_attrs[0]}' is not supported in M2",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            err = builder.mark_unsupported(
                                CellKey(child_id, "R2", f"var_{pos}"),
                                "R2",
                                "split declarator list choice requires normalization before M2 collection",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        dim_specs = source_decl_dimensions(var_node, child)
                        if not dim_specs:
                            err = builder.mark_unsupported(
                                CellKey(var_item.node_id, "R3", "shape"),
                                "R3",
                                f"DIMENSION statement entry '{raw_name}' requires dimensions",
                                var_item.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        if not _validate_decl_dims(builder, dim_specs, var_item.node_id, raw_name, dc):
                            continue
                        key = (unit.unit_scope, var_name)
                        if key in entity_counter:
                            entity_id, _preferred = entity_counter[key]
                        else:
                            entity_id = EntityID(
                                kind=EntityKind.DATA,
                                scope=unit.unit_scope,
                                declaration_node=var_item.node_id,
                                item_position=pos,
                            )
                            entity_counter[key] = (entity_id, raw_name)
                            builder.set_entity_name(entity_id, raw_name)
                        arm = CollectedDeclArm(
                            entity_id=entity_id,
                            scope_id=unit.unit_scope,
                            var_name=var_name,
                            guard=builder.guard_arena().and_(
                                decl_guard, builder.node_guard(var_item.node_id)
                            ),
                            var_type="DIMENSION",
                            kind_value=0,
                            kind_name="",
                            kind_selector_node=None,
                            kind_selector_token="",
                            is_parameter=False,
                            initializer_node=None,
                            decl_node_id=child_id,
                            origin=var_node.origin,
                            dim_specs=dim_specs,
                        )
                        builder.add_decl_arm(arm)
                        builder.associate_node_record(var_item.node_id, entity_id)
                        builder.associate_node_record(child_id, entity_id)
                    continue

                if var_type not in _SUPPORTED_DECL_TYPES:
                    family = _unsupported_family_for_type(var_type)
                    err = builder.mark_unsupported(
                        CellKey(child_id, family, "type"),
                        family,
                        f"declaration type '{var_type}' is not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    continue

                common_name = source_scalar_str(child, "common_name")
                if common_name:
                    err = builder.mark_unsupported(
                        CellKey(child_id, "R3", "common"),
                        "R3",
                        "COMMON blocks are not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    continue

                if source_scalar_bool(child, "is_polymorphic", False):
                    err = builder.mark_unsupported(
                        CellKey(child_id, "R4", "polymorphic"),
                        "R4",
                        "polymorphic declarations are not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    continue

                bad_attrs = [attr for attr in attrs if attr not in _SUPPORTED_ATTRS]
                if bad_attrs:
                    family = _unsupported_family_for_attr(bad_attrs[0])
                    err = builder.mark_unsupported(
                        CellKey(child_id, family, "attribute"),
                        family,
                        f"declaration attribute '{bad_attrs[0]}' is not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    continue
                is_parameter = "PARAMETER" in attrs

                kind_value = source_scalar_int(child, "kind", 0)
                kind_name = source_scalar_str(child, "kind_name").strip().lower()
                kind_selector_node: NodeID | None = None
                kind_selector_token = ""
                ks_field = source_single_field(child, "kind_selector")
                if isinstance(ks_field, SourceTypeSelectorSyntax):
                    if isinstance(ks_field.expression, SourceChild):
                        kind_selector_node = ks_field.expression.node_id
                    elif isinstance(ks_field.expression, SourceToken):
                        kind_selector_token = ks_field.expression.spelling.strip()

                decl_len_val = 0
                decl_len_name = ""
                decl_len_inq = False
                decl_len_spec = False
                decl_len_expr_node: NodeID | None = None
                if var_type == "CHARACTER":
                    if source_scalar_bool(child, "length_deferred", False):
                        err = builder.mark_unsupported(
                            CellKey(child_id, "R3", "length_deferred"),
                            "R3",
                            "deferred-length CHARACTER(LEN=:) is not supported in M5.b",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue
                    decl_len_val = source_scalar_int(child, "length", 0)
                    decl_len_name = source_scalar_str(child, "length_name").strip().lower()
                    decl_len_inq = source_scalar_bool(child, "length_inquiry", False)
                    decl_len_spec = source_scalar_bool(child, "length_specified", False)
                    ls_field = source_single_field(child, "length_selector")
                    if isinstance(ls_field, SourceTypeSelectorSyntax):
                        ls_expr = ls_field.expression
                        if isinstance(ls_expr, SourceSequenceValue) and ls_expr.items:
                            len_part = ls_expr.items[0]
                            if isinstance(len_part, SourceChild):
                                decl_len_expr_node = len_part.node_id
                            elif isinstance(len_part, SourceToken) and len_part.spelling.strip().isdigit():
                                decl_len_val = int(len_part.spelling.strip())
                            if len(ls_expr.items) >= 2:
                                kind_part = ls_expr.items[1]
                                if isinstance(kind_part, SourceChild) and kind_selector_node is None:
                                    kind_selector_node = kind_part.node_id
                                elif isinstance(kind_part, SourceToken) and not kind_selector_token:
                                    kind_selector_token = kind_part.spelling.strip()
                        elif isinstance(ls_expr, SourceChild):
                            decl_len_expr_node = ls_expr.node_id
                        elif isinstance(ls_expr, SourceToken) and ls_expr.spelling.strip().isdigit():
                            decl_len_val = int(ls_expr.spelling.strip())

                var_items = source_field(child, "variables")
                for pos, var_item in enumerate(var_items):
                    if not isinstance(var_item, SourceChild):
                        err = builder.mark_unsupported(
                            CellKey(child_id, "R2", f"var_{pos}"),
                            "R2",
                            "split declarator list choice requires normalization before M2 collection",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue
                    var_node = builder.source_node(var_item.node_id)
                    raw_name = source_scalar_str(var_node, "name").strip()
                    var_name = raw_name.lower()
                    if not var_name:
                        continue
                    dim_specs = source_decl_dimensions(var_node, child)
                    if not _validate_decl_dims(builder, dim_specs, var_item.node_id, raw_name, dc):
                        continue
                    v_len_val = 0
                    v_len_name = ""
                    v_len_inq = False
                    v_len_expr: NodeID | None = None
                    v_is_assumed = False
                    if var_type == "CHARACTER":
                        var_ls = source_single_field(var_node, "length_selector")
                        var_cl = source_scalar_int(var_node, "char_len", 0)
                        if isinstance(var_ls, SourceTypeSelectorSyntax):
                            v_ls_expr = var_ls.expression
                            first = (
                                v_ls_expr.items[0]
                                if isinstance(v_ls_expr, SourceSequenceValue) and v_ls_expr.items
                                else v_ls_expr
                            )
                            if isinstance(first, SourceChild):
                                v_len_expr = first.node_id
                            elif isinstance(first, SourceToken) and first.spelling.strip().isdigit():
                                v_len_val = int(first.spelling.strip())
                            elif (
                                var_cl == -1
                                or (isinstance(first, SourceToken) and first.spelling.strip() == "*")
                                or isinstance(first, NoSourceValue)
                            ):
                                v_is_assumed = True
                        elif var_cl > 0 and (var_cl != decl_len_val or decl_len_val == 0):
                            v_len_val = var_cl
                        else:
                            v_len_expr = decl_len_expr_node
                            v_len_name = decl_len_name
                            v_len_inq = decl_len_inq
                            if decl_len_val > 0:
                                v_len_val = decl_len_val
                            elif decl_len_val == -1 or var_cl == -1:
                                if v_len_expr is None and not v_len_name:
                                    v_is_assumed = True
                            elif not decl_len_spec and v_len_expr is None and not v_len_name:
                                v_len_val = 1
                    elif source_scalar_int(var_node, "char_len", 0) != 0:
                        err = builder.mark_unsupported(
                            CellKey(var_item.node_id, "R3", "char_len"),
                            "R3",
                            f"character length declarations are not supported in M2: '{raw_name}'",
                            var_item.node_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue

                    init_node: NodeID | None = None
                    init_val = source_single_field(var_node, "initial_value")
                    if isinstance(init_val, SourceChild):
                        init_node = init_val.node_id
                    if is_parameter and init_node is None:
                        err = builder.mark_unsupported(
                            CellKey(var_item.node_id, "R2", "param_init"),
                            "R2",
                            f"PARAMETER '{raw_name}' requires an initializer expression",
                            var_item.node_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue

                    key = (unit.unit_scope, var_name)
                    if key in entity_counter:
                        entity_id, preferred = entity_counter[key]
                    else:
                        entity_id = EntityID(
                            kind=EntityKind.DATA,
                            scope=unit.unit_scope,
                            declaration_node=var_item.node_id,
                            item_position=pos,
                        )
                        preferred = raw_name
                        entity_counter[key] = (entity_id, preferred)
                        builder.set_entity_name(entity_id, preferred)

                    arm = CollectedDeclArm(
                        entity_id=entity_id,
                        scope_id=unit.unit_scope,
                        var_name=var_name,
                        guard=builder.guard_arena().and_(
                            decl_guard, builder.node_guard(var_item.node_id)
                        ),
                        var_type=var_type,
                        kind_value=kind_value,
                        kind_name=kind_name,
                        kind_selector_node=kind_selector_node,
                        kind_selector_token=kind_selector_token,
                        is_parameter=is_parameter,
                        initializer_node=init_node,
                        decl_node_id=child_id,
                        origin=var_node.origin,
                        char_len_value=v_len_val,
                        char_len_name=v_len_name,
                        char_len_inquiry=v_len_inq,
                        char_len_expr_node=v_len_expr,
                        char_len_is_assumed=v_is_assumed,
                        dim_specs=dim_specs,
                    )
                    builder.add_decl_arm(arm)
                    builder.associate_node_record(var_item.node_id, entity_id)
                    builder.associate_node_record(child_id, entity_id)

        ctx.declarations_collected = StageToken("declaration-collect", self.name, ())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
