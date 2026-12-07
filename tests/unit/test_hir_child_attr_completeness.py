"""Every Path A SourceNode child/body field must be accounted for by the schema registries.

Replaces legacy ``HIR_EXPR_CHILD_ATTRS`` / ``HIR_EXPR_ITEM_ATTRS`` dataclass checks
with checks over Path A's authoritative registries in ``src.hir.source_model``:
- ``SOURCE_AST_FIELD_REGISTRY``
- ``SOURCE_PROGRAM_NODE_FIELD_REGISTRY``
- ``_NATIVE_SOURCE_NODE_FIELDS``
- ``SOURCE_NODE_REGISTRY``
- ``SOURCE_CONSTRUCT_BODY_FIELDS``
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.source_model import (  # noqa: E402
    SOURCE_AST_FIELD_REGISTRY,
    SOURCE_CONSTRUCT_BODY_FIELDS,
    SOURCE_NODE_REGISTRY,
    SOURCE_PROGRAM_NODE_FIELD_REGISTRY,
    SourceFieldName,
    SourceNodeKind,
    SourceSyntaxClass,
    _NATIVE_SOURCE_NODE_FIELDS,
    validate_source_node_registry,
)


def test_every_syntax_class_is_registered() -> None:
    """Every non-GENERIC SourceSyntaxClass has a SourceProgram field schema."""
    expected = {sc for sc in SourceSyntaxClass if sc is not SourceSyntaxClass.GENERIC}
    missing = expected - set(SOURCE_PROGRAM_NODE_FIELD_REGISTRY)
    assert not missing, f"unregistered SourceSyntaxClass entries: {sorted(m.value for m in missing)}"


def test_every_ast_field_registry_entry_is_in_program_registry() -> None:
    """Every class in SOURCE_AST_FIELD_REGISTRY and _NATIVE_SOURCE_NODE_FIELDS is in SOURCE_PROGRAM_NODE_FIELD_REGISTRY."""
    for sc in SOURCE_AST_FIELD_REGISTRY:
        assert sc in SOURCE_PROGRAM_NODE_FIELD_REGISTRY
    for sc in _NATIVE_SOURCE_NODE_FIELDS:
        assert sc in SOURCE_PROGRAM_NODE_FIELD_REGISTRY


def test_construct_body_fields_exist_in_node_schemas() -> None:
    """Every body attribute named in SOURCE_CONSTRUCT_BODY_FIELDS exists on its syntax class."""
    by_value = {sc.value: sc for sc in SourceSyntaxClass}
    for tag, body_fields in SOURCE_CONSTRUCT_BODY_FIELDS.items():
        assert tag in by_value, f"unknown construct tag in SOURCE_CONSTRUCT_BODY_FIELDS: {tag}"
        sc = by_value[tag]
        schema_fields = set(SOURCE_PROGRAM_NODE_FIELD_REGISTRY[sc])
        if tag == "BlockConstruct":
            # BlockConstruct wraps an inner specification/unit body in SourceProgram
            assert "body" in schema_fields
            continue
        missing = set(body_fields) - schema_fields
        assert not missing, f"{tag} lists non-existent body fields: {sorted(missing)}"


def test_generic_source_node_registry_is_complete_and_consistent() -> None:
    validate_source_node_registry(
        SOURCE_NODE_REGISTRY,
        set(SourceNodeKind),
        set(SourceFieldName),
    )


def test_io_expression_fields_are_registered() -> None:
    """IOStatement retains io_list, fmt_expr, internal_file, unit, file, rec, pos, iolength_expr."""
    io_fields = set(SOURCE_PROGRAM_NODE_FIELD_REGISTRY[SourceSyntaxClass.IOSTATEMENT])
    for attr in ("io_list", "fmt_expr", "internal_file", "unit", "file", "rec", "pos", "iolength_expr"):
        assert attr in io_fields, f"IoStatement schema missing expression field {attr!r}"
