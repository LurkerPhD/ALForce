"""Semantic keys retain their identity across copies and process serialization."""

from copy import copy, deepcopy
import pickle

import pytest

from alforce.hir.semantic_values import (
    EntityID,
    EntityKind,
    ExpansionID,
    FileID,
    GuardID,
    NodeID,
    OperationID,
    OperationKind,
    OriginID,
    PlanFamily,
    PlanID,
    ReferenceID,
    ScopeID,
    ScopeKind,
    SourceID,
    SourceSpan,
    StorageID,
    StorageKind,
    TypeID,
)
from alforce.hir.source_model import MacroEpochAnchor, MacroEpochID


def _identities(path, column):
    key = (path,)
    source = SourceID(key)
    file = FileID(key)
    expansion = ExpansionID(None, key, 0)
    span = SourceSpan(2, 1, 2, column)
    origin = OriginID(file, span, expansion)
    node = NodeID(origin, ("declaration", 0))
    scope = ScopeID(file, None, ScopeKind.MODULE, node)
    entity = EntityID(EntityKind.DERIVED_TYPE, scope, node, 0)
    reference = ReferenceID(scope, node, ("name",))
    guard = GuardID(("defined", key))
    type_id = TypeID(entity, node)
    storage = StorageID(scope, StorageKind.MODULE, node)
    operation = OperationID(node, OperationKind.EXPRESSION, 0)
    plan = PlanID(operation, PlanFamily.ACCESS)
    anchor = MacroEpochAnchor(origin, 0)
    epoch = MacroEpochID(origin, anchor)
    return (
        source, file, expansion, span, origin, node, scope, entity,
        reference, guard, type_id, storage, operation, plan, anchor, epoch,
    )


@pytest.mark.parametrize("identity", _identities("module.f90", 12), ids=lambda item: type(item).__name__)
def test_semantic_key_roundtrip_preserves_equality_hash_and_dictionary_lookup(identity):
    assert copy(identity) is identity
    assert deepcopy(identity) is identity
    restored = pickle.loads(pickle.dumps(identity))
    assert type(restored) is type(identity)
    assert restored == identity
    assert hash(restored) == hash(identity)
    by_identity = {identity: "original record"}
    assert by_identity[restored] == "original record"


@pytest.mark.parametrize("identity", _identities(["module.f90"], [12]), ids=lambda item: type(item).__name__)
def test_semantic_key_with_a_mutable_component_is_rejected_as_a_dictionary_key(identity):
    with pytest.raises(TypeError, match=f"unhashable type: '{type(identity).__name__}'"):
        hash(identity)
