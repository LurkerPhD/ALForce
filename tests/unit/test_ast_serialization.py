"""AST serialization retains typed fields and compatibility records."""

from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from alforce.ast_nodes import (
    ArrayType, CharacterType, DerivedType, FortranType, ImportStmt, NodeType, ScalarType,
    ast_node_to_dict,
)


@dataclass(slots=True)
class SelectorRecord:
    """Slot-backed records carry their label even without instance dictionaries."""

    node_type: NodeType | str | None
    names: tuple[str, ...]
    position: int


@pytest.mark.parametrize("encoder_enabled", [False, True])
@pytest.mark.parametrize("node_type", [NodeType.IMPORT_STMT, "selector", None])
def test_slot_backed_records_keep_fields_and_omit_unspecified_node_type(encoder_enabled, node_type):
    def keep_record(value):
        return value

    node = SelectorRecord(node_type, ("n",), 4)
    result = ast_node_to_dict(node, keep_record if encoder_enabled else None)

    expected = {"__type__": "SelectorRecord", "names": ["n"], "position": 4}
    if isinstance(node_type, NodeType):
        expected["node_type"] = node_type.value
    elif node_type is not None:
        expected["node_type"] = node_type
    assert result == expected


@pytest.mark.parametrize("encoder_enabled", [False, True])
@pytest.mark.parametrize("node_type", [NodeType.IMPORT_STMT, "legacy_import"])
def test_plain_legacy_record_uses_the_same_nested_encoder(encoder_enabled, node_type):
    imported = ImportStmt(mode="ONLY", names=["n", "k"])
    record = SimpleNamespace(node_type=node_type, child=imported, tags=frozenset(("import",)))

    def encode_import(value):
        if value is imported:
            return {"record": "ImportNames", "names": imported.names}
        return value

    result = ast_node_to_dict(record, encode_import if encoder_enabled else None)
    assert result["tags"] == ["import"]
    assert result["node_type"] == (node_type.value if isinstance(node_type, NodeType) else node_type)
    if encoder_enabled:
        assert result["child"] == {"record": "ImportNames", "names": ["n", "k"]}
    else:
        assert result["child"]["node_type"] == NodeType.IMPORT_STMT.value
        assert result["child"]["mode"] == "ONLY"
        assert result["child"]["names"] == ["n", "k"]


def test_dataclass_ast_preserves_custom_discriminator_and_dynamic_fields():
    node = ImportStmt(mode="NONE")
    node.__dict__["__type__"] = "LegacyImport"
    node.__dict__["scope_hint"] = SimpleNamespace(name="local")

    for encoder in (None, lambda value: value):
        result = ast_node_to_dict(node, encoder)
        assert result["__type__"] == "LegacyImport"
        assert result["scope_hint"] == {"name": "local"}
        assert result["names"] == []
        assert result["mode"] == "NONE"


def test_type_checkpoint_restores_derived_members_and_character_length():
    existing = ScalarType(base="INTEGER", kind=4)
    encoded = {
        "__type__": "DerivedType",
        "base": "TYPE(message)",
        "members": {
            "name": {"__type__": "CharacterType", "base": "CHARACTER", "kind": 1,
                     "length": 0, "length_specified": True},
            "lengths": {
                "__type__": "ArrayType", "base": "INTEGER", "dimensions": [2],
                "element_type": {"__type__": "ScalarType", "base": "INTEGER", "kind": 8},
            },
            "count": existing,
        },
    }

    restored = FortranType.from_dict(encoded)

    assert isinstance(restored, DerivedType)
    assert restored.members["name"] == CharacterType(
        base="CHARACTER", kind=1, length=0, length_specified=True)
    lengths = restored.members["lengths"]
    assert isinstance(lengths, ArrayType)
    assert lengths.is_array and lengths.dimensions == [2]
    assert lengths.element_type == ScalarType(base="INTEGER", kind=8)
    assert restored.members["count"] is existing


@pytest.mark.parametrize("spelling,explicit,size", [("real*8", 0, 8), ("real*8", 4, 4)])
def test_type_text_supplies_kind_only_when_a_separate_kind_is_absent(spelling, explicit, size):
    result = FortranType.from_decl(spelling, explicit, 0, dimension=[2])

    assert isinstance(result, ArrayType)
    assert result.kind == result.element_type.kind == size
    assert result.dimensions == [2]
    if not explicit:
        assert result.base == result.element_type.base == "REAL"
