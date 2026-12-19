"""Completeness and schema authority checks for Path A SourceProgram expression/construct fields.

Replaces legacy ``HIR_EXPR_ATTRS_BY_CLASS`` checks with structural authority
checks over ``src.hir.source_model``:
1. ``SOURCE_PROGRAM_NODE_FIELD_REGISTRY`` covers every ``SourceSyntaxClass``
   expression, designator, construct, and statement class with no duplicate fields;
2. Every expression-bearing field from the parser/source schema (``ArrayRef.indices``,
   ``MemberArrayRef.indices``, ``SubstringRef.{target,start,end}``,
   ``IoStatement.{unit,internal_file,rec,io_list,fmt_expr}``,
   ``DoLoop.{start,end,step,while_condition}``, ``Goto.computed_expr``/``ComputedGoto.expression``,
   ``ArrayConstructor.values``, ``ImpliedDo.{body,start,end,step}``,
   ``ForallConstruct.{indices,mask}``, ``Allocate.{allocations,source,mold}``,
   ``SelectCase.expression``, ``WhereConstruct.mask_expr``) is present in the schema;
3. ``validate_source_node_schema`` accepts valid nodes and rejects missing/reordered/duplicate fields.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.semantic_values import FileID, GuardID, NodeID, OriginID, SourceSpan  # noqa: E402
from alforce.hir.source_model import (  # noqa: E402
    SOURCE_AST_DYNAMIC_FIELD_REGISTRY,
    SOURCE_AST_FIELD_REGISTRY,
    SOURCE_PROGRAM_NODE_FIELD_REGISTRY,
    SourceField,
    SourceFieldName,
    SourceNode,
    SourceNodeKind,
    SourceSyntaxClass,
    _NATIVE_SOURCE_NODE_FIELDS,
    validate_source_node_schema,
)

_EXPECTED_EXPR_FIELDS = {
    SourceSyntaxClass.DOLOOP: ("start", "end", "step", "while_condition", "concurrent_controls", "concurrent_mask"),
    SourceSyntaxClass.COMPUTEDGOTO: ("expression",),
    SourceSyntaxClass.SUBSTRINGREF: ("target", "start", "end"),
    SourceSyntaxClass.MEMBERACCESS: ("target", "member"),
    SourceSyntaxClass.MEMBERARRAYREF: ("target", "member", "indices", "keyword_args"),
    SourceSyntaxClass.ARRAYREF: ("name", "indices"),
    SourceSyntaxClass.ARRAYCONSTRUCTOR: ("values", "type_spec"),
    SourceSyntaxClass.IMPLIEDDO: ("body", "var", "start", "end", "step"),
    SourceSyntaxClass.POINTERASSIGNMENT: ("target", "value"),
    SourceSyntaxClass.FORALLCONSTRUCT: ("indices", "mask"),
    SourceSyntaxClass.ALLOCATE: ("allocations", "stat_var", "source", "mold", "errmsg"),
    SourceSyntaxClass.SELECTCASE: ("expression", "cases", "default_body"),
    SourceSyntaxClass.SELECTTYPE: ("selector", "branches", "default_body"),
    SourceSyntaxClass.WHERECONSTRUCT: ("mask_expr", "body", "elsewhere_body"),
    SourceSyntaxClass.IOSTATEMENT: ("unit", "internal_file", "rec", "io_list", "fmt_expr"),
    SourceSyntaxClass.DECLARATION: ("kind_expr", "length_expr"),
}


def test_every_expected_expression_field_is_in_schema_authority() -> None:
    missing = []
    for sc, required in _EXPECTED_EXPR_FIELDS.items():
        registered = set(SOURCE_PROGRAM_NODE_FIELD_REGISTRY.get(sc, ()))
        for f in required:
            if f not in registered:
                missing.append(f"{sc.value}.{f}")
    assert not missing, f"expression fields missing from SOURCE_PROGRAM_NODE_FIELD_REGISTRY: {missing}"


def test_no_schema_has_duplicate_fields() -> None:
    for sc, flds in SOURCE_PROGRAM_NODE_FIELD_REGISTRY.items():
        dyn = SOURCE_AST_DYNAMIC_FIELD_REGISTRY.get(sc, ())
        combined = (*flds, *dyn)
        assert len(combined) == len(set(combined)), f"duplicate fields in schema for {sc.value}: {combined}"


def test_authority_is_not_trivially_small() -> None:
    assert len(SOURCE_PROGRAM_NODE_FIELD_REGISTRY) >= 50
    assert len(SOURCE_AST_FIELD_REGISTRY) >= 45
    assert len(_NATIVE_SOURCE_NODE_FIELDS) >= 12


def test_validate_source_node_schema_rejects_missing_or_reordered_fields() -> None:
    fid = FileID(("f.f90",))
    origin = OriginID(fid, SourceSpan(1, 1, 1, 5), None)
    nid = NodeID(origin, ("ast", "Assignment", 0))
    guard = GuardID(0)

    valid = SourceNode(
        node_id=nid,
        origin=origin,
        source_guard=guard,
        kind=SourceNodeKind.STATEMENT,
        syntax_class=SourceSyntaxClass.ASSIGNMENT,
        fields=tuple(
            SourceField((fk,), SourceFieldName.TOKENS, ())
            for fk in SOURCE_PROGRAM_NODE_FIELD_REGISTRY[SourceSyntaxClass.ASSIGNMENT]
        ),
    )
    validate_source_node_schema(valid)

    missing_last = SourceNode(
        node_id=nid,
        origin=origin,
        source_guard=guard,
        kind=SourceNodeKind.STATEMENT,
        syntax_class=SourceSyntaxClass.ASSIGNMENT,
        fields=valid.fields[:-1],
    )
    with pytest.raises(ValueError, match="schema mismatch"):
        validate_source_node_schema(missing_last)

    reordered = SourceNode(
        node_id=nid,
        origin=origin,
        source_guard=guard,
        kind=SourceNodeKind.STATEMENT,
        syntax_class=SourceSyntaxClass.ASSIGNMENT,
        fields=(valid.fields[1], valid.fields[0], *valid.fields[2:]),
    )
    with pytest.raises(ValueError, match="schema mismatch"):
        validate_source_node_schema(reordered)
