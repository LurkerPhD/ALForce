"""Structural contracts for the branch-aware semantic/output boundary."""

from __future__ import annotations

import ast
import collections.abc
import dataclasses
import importlib
import pathlib
import types
import typing

import pytest

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "alforce"


def test_legacy_hir_inventory_is_isolated_from_source_model():
    from alforce.hir.source_model import (
        LEGACY_HIR_FIELD_INVENTORY,
        SourceFieldName,
        SourceNodeKind,
        validate_legacy_hir_field_inventory,
    )

    assert not (SRC / "hir" / "nodes.py").exists(), "legacy src/hir/nodes.py must stay deleted"
    assert isinstance(LEGACY_HIR_FIELD_INVENTORY, types.MappingProxyType)
    assert all(name.startswith("Hir") for name in LEGACY_HIR_FIELD_INVENTORY)
    assert "cpp_type" in LEGACY_HIR_FIELD_INVENTORY["HirExpr"]
    assert "is_parameter" in LEGACY_HIR_FIELD_INVENTORY["HirSymbol"]
    assert set(LEGACY_HIR_FIELD_INVENTORY).isdisjoint({k.value for k in SourceNodeKind})
    assert {f.value for f in SourceFieldName}.isdisjoint(set(LEGACY_HIR_FIELD_INVENTORY))
    validate_legacy_hir_field_inventory(LEGACY_HIR_FIELD_INVENTORY, dict(LEGACY_HIR_FIELD_INVENTORY))


@pytest.mark.parametrize("omission", ["class", "field"])
def test_legacy_inventory_gate_rejects_an_unregistered_node_or_field(omission):
    from alforce.hir.source_model import (
        LEGACY_HIR_FIELD_INVENTORY,
        validate_legacy_hir_field_inventory,
    )

    discovered = dict(LEGACY_HIR_FIELD_INVENTORY)
    if omission == "class":
        discovered["HirUnregisteredProbe"] = ("node_id", "source_guard")
    else:
        name = next(iter(discovered))
        discovered[name] += ("unregistered_probe_field",)
    with pytest.raises(ValueError, match="inventory mismatch"):
        validate_legacy_hir_field_inventory(LEGACY_HIR_FIELD_INVENTORY, discovered)


def test_source_syntax_registry_excludes_legacy_semantic_nodes_and_covers_kinds_fields():
    from alforce.hir.source_model import (
        SOURCE_NODE_REGISTRY,
        SourceFieldName,
        SourceNodeKind,
        validate_source_node_registry,
    )

    validate_source_node_registry(SOURCE_NODE_REGISTRY, set(SourceNodeKind), set(SourceFieldName))
    assert all(not kind.value.startswith("Hir") for kind in SourceNodeKind)
    assert {field for fields in SOURCE_NODE_REGISTRY.values() for field in fields} == set(SourceFieldName)
    assert all(len(fields) == len(set(fields)) for fields in SOURCE_NODE_REGISTRY.values())


@pytest.mark.parametrize("omission", ["node_kind", "field_name", "duplicate_field"])
def test_source_syntax_registry_gate_rejects_omissions_and_duplicates(omission):
    from alforce.hir.source_model import (
        SOURCE_NODE_REGISTRY,
        SourceFieldName,
        SourceNodeKind,
        validate_source_node_registry,
    )

    registry = dict(SOURCE_NODE_REGISTRY)
    kinds = set(SourceNodeKind)
    fields = set(SourceFieldName)
    if omission == "node_kind":
        kinds.add("unregistered_syntax_node")
    elif omission == "field_name":
        fields.add("unregistered_syntax_field")
    else:
        registry[SourceNodeKind.DESIGNATOR] += (registry[SourceNodeKind.DESIGNATOR][0],)
    with pytest.raises(ValueError, match="source syntax registry mismatch"):
        validate_source_node_registry(registry, kinds, fields)


def test_emission_context_has_only_frozen_output_capabilities():
    from alforce.lowering.bound_context import EmissionContext

    allowed = {
        "bound_program", "abi_target", "output_file", "node_position",
        "temporary_allocator", "emitted_nodes",
    }
    fields = dataclasses.fields(EmissionContext)
    names = {field.name for field in fields}
    assert names == allowed
    assert "global_symbols" not in names
    assert "extras" not in names
    assert "builder" not in names
    assert getattr(EmissionContext, "__slots__", None)
    resolved = typing.get_type_hints(EmissionContext)

    def contains_forbidden(annotation):
        if annotation is typing.Any:
            return True
        if annotation in (typing.Callable, collections.abc.Callable):
            return True
        return any(contains_forbidden(arg) for arg in typing.get_args(annotation))

    for name in names:
        assert not contains_forbidden(resolved[name]), f"forbidden annotation on {name}"


def _runtime_imports(path: pathlib.Path, src_root: pathlib.Path = SRC) -> set[str]:
    tree = ast.parse(path.read_text())
    imports: set[str] = set()
    relative = path.relative_to(src_root)
    parts = list(relative.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    package = ["alforce", *parts[:-1]]

    def resolve_relative(level: int, module: str | None) -> str:
        base = package[:len(package) - level + 1]
        if module:
            base.extend(module.split("."))
        return ".".join(base)

    def walk(body):
        for node in body:
            if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                continue
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = resolve_relative(node.level, node.module)
                    imports.add(base)
                    if node.module is None or node.module == "alforce":
                        imports.update(f"{base}.{alias.name}" for alias in node.names)
                elif node.module:
                    imports.add(node.module)
                    if node.module == "alforce":
                        imports.update(f"alforce.{alias.name}" for alias in node.names)
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.stmt):
                    walk([child])

    walk(tree.body)
    return imports


def test_abi_and_cppir_do_not_import_hir():
    violations = []
    for layer in ("abi", "cpp_ir"):
        for path in sorted((SRC / layer).rglob("*.py")):
            for imported in _runtime_imports(path):
                if imported == "hir" or imported.startswith("alforce.hir"):
                    violations.append(f"{path.relative_to(SRC)} -> {imported}")
    assert not violations, violations


def test_import_scanner_resolves_absolute_and_relative_hir_imports(tmp_path):
    package = tmp_path / "alforce" / "abi" / "nested"
    package.mkdir(parents=True)
    source = package / "module.py"
    source.write_text("from ...hir.nodes import HirUnit\nimport alforce.hir.semantic_values\n")
    imports = _runtime_imports(source, tmp_path / "alforce")
    assert "alforce.hir.nodes" in imports
    assert "alforce.hir.semantic_values" in imports


def test_all_public_contract_types_are_frozen_dataclasses_or_value_types():
    modules = {
        "alforce.hir.source_model": {"SourceProgram", "SourceNode", "SourceEvent", "SourceChoice"},
        "alforce.hir.semantic_values": {
            "GuardedValue", "CoverageEvidence", "EntityID", "BoundReference", "NoPlan",
            "Role", "AssumedTypeExpr", "UnlimitedPolymorphicTypeExpr",
        },
        "alforce.hir.semantic_plans": {
            "AccessPlan", "ProcedurePlan", "CallPlan", "TypeLayout",
            "StoragePlan", "LifecyclePlan", "IOPlan", "NamePlan", "ExportPlan",
            "NoResult",
        },
        "alforce.hir.bound_program": {"BoundEntity", "BoundNode", "BoundProgram"},
    }
    for module_name, expected in modules.items():
        module = importlib.import_module(module_name)
        for name in expected:
            value = getattr(module, name)
            assert dataclasses.is_dataclass(value), f"{module_name}.{name} must be a dataclass"
            params = getattr(value, "__dataclass_params__")
            assert params.frozen, f"{module_name}.{name} must be frozen"
            assert getattr(value, "__slots__", None) is not None, f"{module_name}.{name} must use slots"


def test_public_contracts_use_ids_and_guarded_typed_alternatives():
    from alforce.hir.bound_program import BoundEntity, BoundProgram
    from alforce.hir.semantic_plans import (
        ArgumentPlan,
        IOControl,
        IOItem,
        LifecycleAction,
        NoPlan,
        NoResult,
        ProcedureResult,
        ResultKind,
        TypeLayout,
    )
    from alforce.hir.semantic_values import (
        CompilationID,
        CoverageClaim,
        CoverageEvidence,
        CoverageEvidenceKind,
        CoverageInput,
        CoverageState,
        EntityID,
        GuardID,
        GuardedValue,
        NodeID,
        OriginID,
        PlanFamily,
        PlanID,
        ReferenceID,
        ScopeID,
    )
    from alforce.hir.semantic_plans import (
        BoundDeclaration,
        DimensionPlan,
        NoBoundExpression,
        NoShape,
        ShapeForm,
        ShapeSpec,
    )
    from alforce.hir.source_model import (
        SourceField,
        SourceNode,
        SourceNodeKind,
    )

    assert typing.get_type_hints(ArgumentPlan)["actual_binding"].__name__ == "ActualBinding"
    assert typing.get_origin(typing.get_type_hints(IOControl)["value"]) is types.UnionType
    assert typing.get_type_hints(IOItem)["reference"].__name__ == "ReferenceID"
    assert typing.get_origin(typing.get_type_hints(LifecycleAction)["operation"]).__name__ == "GuardedValue"
    member_type = typing.get_type_hints(TypeLayout)["members"]
    assert typing.get_origin(member_type) is tuple
    assert typing.get_origin(typing.get_args(member_type)[0]).__name__ == "GuardedValue"
    from alforce.hir.semantic_plans import ByteExtent, DescriptorByteExtent, DynamicByteExtent, StaticByteExtent, StorageMember, StoragePlan
    assert set(typing.get_args(ByteExtent)) == {StaticByteExtent, DynamicByteExtent, DescriptorByteExtent}
    for field_owner, field_key in ((TypeLayout, "size"), (StorageMember, "byte_size"), (StoragePlan, "byte_size")):
        f_hint = typing.get_type_hints(field_owner)[field_key]
        assert typing.get_origin(f_hint).__name__ == "GuardedValue"
        assert typing.get_args(f_hint) == (ByteExtent,)
    source_items = typing.get_type_hints(SourceField)["items"]
    assert typing.get_origin(source_items) is tuple
    assert typing.get_origin(typing.get_args(source_items)[0]) is types.UnionType
    assert typing.get_type_hints(SourceNode)["kind"] is SourceNodeKind
    entities = typing.get_type_hints(BoundProgram)["entities"]
    assert typing.get_origin(entities) is tuple
    assert typing.get_args(entities)[0] is BoundEntity
    facts = typing.get_type_hints(BoundEntity)["declarations"]
    assert typing.get_origin(facts) is tuple
    assert typing.get_args(facts)[0].__name__ == "BoundDeclaration"
    expression_access = typing.get_type_hints(ArgumentPlan)["expression_access"]
    assert NoPlan in typing.get_args(expression_access)
    assert NoResult in typing.get_args(ProcedureResult)
    assert NoResult is not type(None)
    assert isinstance(NoPlan(PlanFamily.ACCESS), NoPlan)
    assert isinstance(NoResult(), ProcedureResult)
    assert "NONE" not in ResultKind.__members__

    shape = typing.get_type_hints(BoundDeclaration)["shape"]
    assert typing.get_origin(shape).__name__ == "GuardedValue"
    shape_state = typing.get_args(shape)[0]
    assert typing.get_origin(shape_state) is types.UnionType
    assert set(typing.get_args(shape_state)) == {ShapeSpec, NoShape}
    assert NoShape is not type(None)
    assert NoShape.__dataclass_params__.frozen
    assert getattr(NoShape, "__slots__", None) is not None
    shape_hints = typing.get_type_hints(ShapeSpec)
    for field_name in ("rank",):
        assert typing.get_origin(shape_hints[field_name]).__name__ == "GuardedValue"
    assert typing.get_origin(shape_hints["form"]).__name__ == "GuardedValue"
    assert typing.get_args(shape_hints["form"]) == (ShapeForm,)
    for field_name in ("dimensions", "codimensions"):
        assert typing.get_args(shape_hints[field_name]) == (DimensionPlan, Ellipsis)
    dimension_hints = typing.get_type_hints(DimensionPlan)
    for field_name in ("lower_expression", "upper_expression"):
        assert NoBoundExpression in typing.get_args(dimension_hints[field_name])
    for field_name in ("lower_value", "upper_value"):
        assert typing.get_origin(dimension_hints[field_name]).__name__ == "GuardedValue"
        assert typing.get_args(dimension_hints[field_name]) == (int,)
    assert set(ShapeForm) == {
        ShapeForm.EXPLICIT_SHAPE, ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_SIZE,
        ShapeForm.DEFERRED_SHAPE, ShapeForm.ASSUMED_RANK,
    }

    evidence = typing.get_type_hints(GuardedValue)["evidence"]
    assert typing.get_origin(evidence) is tuple
    assert typing.get_args(evidence)[0] is CoverageEvidence
    evidence_fields = typing.get_type_hints(CoverageEvidence)
    assert {"kind", "claim", "domain", "covered_domain", "input_ids", "result"} == set(evidence_fields)
    assert evidence_fields["kind"] is CoverageEvidenceKind
    assert evidence_fields["claim"] is CoverageClaim
    assert evidence_fields["domain"] is GuardID
    assert evidence_fields["covered_domain"] is GuardID
    assert typing.get_origin(evidence_fields["input_ids"]) is tuple
    assert typing.get_args(evidence_fields["input_ids"]) == (CoverageInput, Ellipsis)
    assert set(typing.get_args(CoverageInput)) == {
        OriginID, NodeID, ScopeID, EntityID, ReferenceID, PlanID, CompilationID,
    }
    assert evidence_fields["result"] is CoverageState


def test_semantic_type_role_contracts_are_symbolic_and_closed():
    from alforce.hir.semantic_values import (
        ArrayConstructor,
        ArrayImpliedDo,
        AssumedCharacterLength,
        AssumedTypeExpr,
        AssumedTypeParameter,
        BinaryConstExpr,
        BinaryConstOperator,
        BozBase,
        BozLiteral,
        CharacterLiteral,
        ComplexLiteral,
        ConstantComponentReference,
        ConstExpr,
        DefaultCharacterLength,
        DefaultKind,
        DeferredTypeParameter,
        DerivedTypeExpr,
        EntityKind,
        ExplicitCharacterLength,
        ExplicitKind,
        IntrinsicConstExpr,
        IntrinsicCategory,
        IntrinsicTypeExpr,
        IntegerLiteral,
        IntentMode,
        KindSelector,
        LogicalLiteral,
        NoCharacterLength,
        NoImpliedDoStep,
        NodeID,
        ParameterReference,
        RealLiteral,
        Role,
        SpecificationCharacterLength,
        StructureComponentValue,
        StructureConstructor,
        TypeExpr,
        UnlimitedPolymorphicTypeExpr,
        TypeParameterKind,
        TypeParameterActual,
        TypeParameterValue,
        UnaryConstOperator,
        UnaryConstExpr,
        DeferredCharacterLength,
    )
    from alforce.hir.semantic_plans import (
        BoundDeclaration,
        FormalSlot,
        HiddenSlot,
        ResultProtocol,
        ShapeForm,
        StorageMember,
        TypeComponent,
    )
    from alforce.hir.semantic_values import BoundReference, EntityID

    assert set(typing.get_args(TypeExpr)) == {
        IntrinsicTypeExpr, DerivedTypeExpr, AssumedTypeExpr,
        UnlimitedPolymorphicTypeExpr,
    }
    assert typing.get_origin(TypeExpr) is types.UnionType
    assert set(typing.get_args(ConstExpr)) == {
        IntegerLiteral, RealLiteral, CharacterLiteral, LogicalLiteral, ComplexLiteral,
        BozLiteral, ParameterReference, ConstantComponentReference, UnaryConstExpr,
        BinaryConstExpr, IntrinsicConstExpr, ArrayConstructor, ArrayImpliedDo,
        StructureConstructor,
    }
    for variant in (*typing.get_args(TypeExpr), *typing.get_args(ConstExpr)):
        assert dataclasses.is_dataclass(variant)
        assert variant.__dataclass_params__.frozen
        assert getattr(variant, "__slots__", None) is not None
    assert dataclasses.fields(AssumedTypeExpr) == ()
    assert dataclasses.fields(UnlimitedPolymorphicTypeExpr) == ()
    assert set(ShapeForm) == {
        ShapeForm.EXPLICIT_SHAPE, ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_SIZE,
        ShapeForm.DEFERRED_SHAPE, ShapeForm.ASSUMED_RANK,
    }
    assert typing.get_origin(KindSelector) is types.UnionType
    assert DefaultKind in typing.get_args(KindSelector)
    assert ExplicitKind in typing.get_args(KindSelector)
    assert typing.get_type_hints(ExplicitKind)["expression"] is ConstExpr
    assert typing.get_type_hints(ExplicitCharacterLength)["expression"] is ConstExpr
    assert set(typing.get_args(typing.get_type_hints(IntrinsicTypeExpr)["character_length"])) == {
        DefaultCharacterLength, ExplicitCharacterLength, AssumedCharacterLength,
        DeferredCharacterLength, SpecificationCharacterLength, NoCharacterLength,
    }
    assert typing.get_type_hints(SpecificationCharacterLength)["expression_node"] is NodeID
    assert typing.get_type_hints(ParameterReference)["entity"] is EntityID
    for literal in (IntegerLiteral, RealLiteral, CharacterLiteral, LogicalLiteral, ComplexLiteral):
        assert typing.get_type_hints(literal)["kind"] is KindSelector
    assert typing.get_type_hints(TypeParameterActual)["parameter"] is EntityID
    assert typing.get_type_hints(TypeParameterActual)["value"] is TypeParameterValue
    assert typing.get_origin(TypeParameterValue) is types.UnionType
    assert set(typing.get_args(TypeParameterValue)) == {
        *typing.get_args(ConstExpr), AssumedTypeParameter, DeferredTypeParameter,
    }
    assert typing.get_type_hints(TypeParameterActual)["kind"] is TypeParameterKind
    assert typing.get_type_hints(IntrinsicConstExpr)["intrinsic"] is EntityID
    assert typing.get_type_hints(ConstantComponentReference)["component_path"] == tuple[EntityID, ...]
    assert typing.get_type_hints(StructureComponentValue)["component"] is EntityID
    assert typing.get_type_hints(StructureConstructor)["type_id"].__name__ == "TypeID"
    assert typing.get_type_hints(ArrayImpliedDo)["index"] is EntityID
    assert NoImpliedDoStep in typing.get_args(typing.get_type_hints(ArrayImpliedDo)["step"])
    assert typing.get_type_hints(UnaryConstExpr)["operator"] is UnaryConstOperator
    assert typing.get_type_hints(BinaryConstExpr)["operator"] is BinaryConstOperator

    type_expr = typing.get_type_hints(BoundDeclaration)["type"]
    assert typing.get_origin(type_expr).__name__ == "GuardedValue"
    assert typing.get_args(type_expr) == (TypeExpr,)
    for record, field_name in (
        (FormalSlot, "type"), (ResultProtocol, "type"),
        (HiddenSlot, "type"), (TypeComponent, "type"),
        (StorageMember, "type"),
    ):
        field_type = typing.get_type_hints(record)[field_name]
        assert typing.get_origin(field_type).__name__ == "GuardedValue"
        assert typing.get_args(field_type) == (TypeExpr,)
    for field_name in ("value_type", "object_type"):
        field_type = typing.get_type_hints(BoundReference)[field_name]
        assert typing.get_origin(field_type).__name__ == "GuardedValue"
        assert typing.get_args(field_type) == (TypeExpr,)

    role = typing.get_type_hints(BoundDeclaration)["role"]
    assert typing.get_origin(role).__name__ == "GuardedValue"
    assert typing.get_args(role) == (Role,)
    role_fields = typing.get_type_hints(Role)
    assert set(role_fields) == {
        "entity_kind", "parameter", "statement_function", "dummy", "result",
        "component", "optional", "value", "intent", "allocatable", "pointer",
        "target", "polymorphic", "save", "external", "intrinsic",
        "contiguous", "volatile", "asynchronous",
    }
    assert role_fields["entity_kind"] is EntityKind
    assert role_fields["intent"] is IntentMode
    assert all(role_fields[name] is bool for name in set(role_fields) - {"entity_kind", "intent"})
    combined_role = Role(
        entity_kind=EntityKind.DATA, parameter=True, statement_function=False,
        dummy=True, result=False, component=False, optional=True, value=True,
        intent=IntentMode.INOUT, allocatable=True, pointer=False, target=True,
        polymorphic=False, save=True, external=False, intrinsic=False,
        contiguous=True, volatile=False, asynchronous=False,
    )
    assert combined_role.parameter and combined_role.dummy and combined_role.optional
    assert combined_role.value and combined_role.intent is IntentMode.INOUT

    from alforce.hir.semantic_values import (
        ExpansionID,
        FileID,
        NodeID,
        OriginID,
        ScopeID,
        ScopeKind,
        SourceSpan,
        TypeID,
    )

    def entity_id(path, kind):
        file_id = FileID(("source",))
        origin = OriginID(file_id, SourceSpan(1, 1, 1, 2), ExpansionID(None, (), 0))
        node_id = NodeID(origin, path)
        scope_id = ScopeID(file_id, None, ScopeKind.MODULE, node_id)
        return EntityID(kind, scope_id, node_id, 0)

    parameter_id = entity_id(("parameter",), EntityKind.DATA)
    type_entity = entity_id(("derived_type",), EntityKind.DERIVED_TYPE)
    type_id = TypeID(type_entity, type_entity.declaration_node)
    named_kind = ParameterReference(parameter_id)
    real_type = IntrinsicTypeExpr(
        IntrinsicCategory.REAL, ExplicitKind(named_kind), NoCharacterLength(),
    )
    assert real_type.kind.expression.entity is parameter_id
    with pytest.raises(ValueError, match="character length selector"):
        IntrinsicTypeExpr(
            IntrinsicCategory.INTEGER, ExplicitKind(IntegerLiteral(4, DefaultKind())),
            ExplicitCharacterLength(IntegerLiteral(8, DefaultKind())),
        )
    character_type = IntrinsicTypeExpr(
        IntrinsicCategory.CHARACTER, DefaultKind(), ExplicitCharacterLength(named_kind),
    )
    assert character_type.character_length.expression.entity is parameter_id
    intrinsic_call = IntrinsicConstExpr(type_entity, (IntegerLiteral(32, DefaultKind()),))
    assert intrinsic_call.intrinsic is type_entity
    assert BozLiteral(BozBase.HEXADECIMAL, "FF").digits == "FF"
    complex_value = ComplexLiteral(
        IntegerLiteral(1, DefaultKind()), named_kind, ExplicitKind(named_kind),
    )
    assert complex_value.imaginary_part.entity is parameter_id
    assert complex_value.kind.expression.entity is parameter_id
    assert ArrayConstructor((IntegerLiteral(1, DefaultKind()), named_kind)).elements[1].entity is parameter_id
    assert NoImpliedDoStep()
    derived_type = DerivedTypeExpr(
        type_id, False, (TypeParameterActual(parameter_id, TypeParameterKind.KIND, named_kind),),
    )
    assert derived_type.parameters[0].parameter is parameter_id
    assert derived_type.parameters[0].value.entity is parameter_id
    assert isinstance(AssumedTypeParameter(), TypeParameterValue)
    assert isinstance(DeferredTypeParameter(), TypeParameterValue)
    named_polymorphic = DerivedTypeExpr(type_id, True, ())
    assumed_type = AssumedTypeExpr()
    unlimited_polymorphic = UnlimitedPolymorphicTypeExpr()
    assert isinstance(named_polymorphic, TypeExpr) and named_polymorphic.type_id is type_id
    assert isinstance(assumed_type, TypeExpr) and not hasattr(assumed_type, "type_id")
    assert isinstance(unlimited_polymorphic, TypeExpr) and not hasattr(unlimited_polymorphic, "type_id")
    assert not isinstance(assumed_type, UnlimitedPolymorphicTypeExpr)
    assert not isinstance(unlimited_polymorphic, DerivedTypeExpr)

def test_core_record_payload_fields_cover_the_specification():
    from alforce.hir.semantic_plans import (
        AccessPlan,
        BoundDeclaration,
        CallPlan,
        ExportPlan,
        IOPlan,
        LifecyclePlan,
        NamePlan,
        ProcedurePlan,
        ShapeSpec,
        StoragePlan,
        StorageMember,
        TypeComponent,
        TypeLayout,
    )
    from alforce.hir.semantic_values import BoundReference

    required_fields = {
        BoundDeclaration: {"entity", "guard", "type", "shape", "role", "initializer", "storage", "name_plan_id", "owner"},
        BoundReference: {"reference_id", "source_domain", "targets", "association_path", "access_plan_id", "value_type", "object_type"},
        AccessPlan: {"kind", "component_path", "rank", "dimensions", "descriptor", "writable", "aliases"},
        ProcedurePlan: {
            "procedure", "owner", "entry_entities", "formal_slots", "hidden_slots",
            "dependencies", "result", "linkage", "fixed_abi_name",
        },
        CallPlan: {"variant", "argument_slots"},
        TypeLayout: {"type_id", "guard", "parent_types", "members", "bindings", "generics", "finals", "size", "alignment"},
        TypeComponent: {"entity", "source_order", "type", "shape"},
        StorageMember: {"entity", "guard", "type", "shape", "byte_size", "byte_offset", "alignment", "alias_anchor"},
        StoragePlan: {"owner", "storage_id", "lifetime", "members", "byte_size", "alignment", "initialization"},
        LifecyclePlan: {"actions", "storage"},
        IOPlan: {"direction", "controls", "items", "format_source", "namelist_entities", "operation_plans"},
        NamePlan: {"entity", "guard", "emitted_name", "namespace_scope", "visibility", "name_kind"},
        ExportPlan: {"owner", "declarations", "prototypes", "definitions", "header_dependencies", "source_event_slice"},
        ShapeSpec: {"form", "rank", "dimensions", "codimensions"},
    }
    for record_type, required in required_fields.items():
        actual = {field.name for field in dataclasses.fields(record_type)}
        assert required <= actual, f"{record_type.__name__} lacks {sorted(required - actual)}"

    from alforce.hir.semantic_plans import HiddenSlot, ResultProtocol
    from alforce.hir.semantic_values import PlanID

    procedure_hints = typing.get_type_hints(ProcedurePlan)
    hidden_slots = procedure_hints["hidden_slots"]
    assert typing.get_origin(hidden_slots) is tuple
    guarded_hidden_slot = typing.get_args(hidden_slots)[0]
    assert typing.get_origin(guarded_hidden_slot).__name__ == "GuardedValue"
    assert typing.get_args(guarded_hidden_slot) == (HiddenSlot,)
    dependencies = procedure_hints["dependencies"]
    assert typing.get_origin(dependencies) is tuple
    assert typing.get_args(dependencies) == (PlanID, Ellipsis)
    result_hidden_slots = typing.get_type_hints(ResultProtocol)["hidden_slots"]
    assert typing.get_origin(result_hidden_slots) is tuple
    assert typing.get_args(result_hidden_slots) == (HiddenSlot, Ellipsis)


def test_bound_program_owns_typed_nodes_and_resolves_roots_and_node_ids():
    from alforce.hir.bound_program import (
        BOUND_SYNTAX_KINDS,
        BoundNode,
        BoundProgram,
        BoundRecordID,
        BoundStatementSyntax,
        MissingBoundRecord,
        NoBoundAssociations,
    )
    from alforce.hir.semantic_values import (
        CompilationID,
        ExpansionID,
        FileID,
        GuardID,
        NodeID,
        OriginID,
        SourceSpan,
    )
    from alforce.hir.source_model import SourceField, SourceNode, SourceNodeKind, SOURCE_NODE_REGISTRY

    assert dataclasses.fields(BoundNode)
    assert BoundNode.__dataclass_params__.frozen
    origin = OriginID(FileID(("file",)), SourceSpan(1, 1, 1, 2), ExpansionID(None, (), 0))
    guard = GuardID(("arm", 0))

    def statement(node_id):
        syntax_node = SourceNode(
            node_id,
            SourceNodeKind.STATEMENT,
            origin,
            guard,
            tuple(
                SourceField((index,), field, ())
                for index, field in enumerate(SOURCE_NODE_REGISTRY[SourceNodeKind.STATEMENT])
            ),
        )
        return BoundNode(node_id, BoundStatementSyntax(syntax_node), guard, NoBoundAssociations())

    first_id = NodeID(origin, ("statement", 0))
    second_id = NodeID(origin, ("statement", 1))
    bound_node = statement(first_id)
    second_node = statement(second_id)
    program = BoundProgram(
        compilation_id=CompilationID("source-digest", (), (), "semantic-digest"),
        nodes=(bound_node, second_node),
        root_node_ids=(second_id, first_id),
        entities=(),
        references=(),
        operations=(),
        layouts=(),
        storage=(),
        names=(),
        exports=(),
    )
    assert program.node(first_id) is bound_node
    assert program.root_nodes() == (second_node, bound_node)
    with pytest.raises(MissingBoundRecord):
        program.node(NodeID(origin, ("missing",)))
    with pytest.raises(MissingBoundRecord):
        BoundProgram(
            compilation_id=CompilationID("source-digest", (), (), "semantic-digest"),
            nodes=(bound_node,), root_node_ids=(second_id,),
            entities=(), references=(), operations=(), layouts=(), storage=(), names=(), exports=(),
        ).root_nodes()
    syntax = typing.get_type_hints(BoundNode)["syntax"]
    assert typing.get_origin(syntax) is types.UnionType
    assert BoundStatementSyntax in typing.get_args(syntax)
    assert len(typing.get_args(syntax)) == len(SourceNodeKind)
    assert set(BOUND_SYNTAX_KINDS.values()) == set(SourceNodeKind)
    assert all(dataclasses.is_dataclass(kind) and kind.__dataclass_params__.frozen for kind in typing.get_args(syntax))
    records = typing.get_type_hints(BoundNode)["records"]
    assert typing.get_origin(records) is types.UnionType
    record_alternatives = typing.get_args(records)
    assert record_alternatives[0] == tuple[BoundRecordID, ...]
    assert record_alternatives[1] is NoBoundAssociations
    assert BoundNode.__dataclass_params__.frozen

    bad_kind = SourceNode(first_id, SourceNodeKind.EXPRESSION, origin, guard, ())
    with pytest.raises(ValueError, match="kind mismatch"):
        BoundNode(first_id, BoundStatementSyntax(bad_kind), guard, NoBoundAssociations())
    with pytest.raises(ValueError, match="identity/guard mismatch"):
        BoundNode(second_id, BoundStatementSyntax(bound_node.syntax.source), guard, NoBoundAssociations())
    with pytest.raises(ValueError, match="identity/guard mismatch"):
        BoundNode(first_id, BoundStatementSyntax(bound_node.syntax.source), GuardID(("other",)), NoBoundAssociations())
    with pytest.raises(ValueError, match="NoBoundAssociations"):
        BoundNode(first_id, BoundStatementSyntax(bound_node.syntax.source), guard, ())


def test_semantic_absence_is_tagged_and_only_root_parent_links_are_optional():
    import alforce.hir.semantic_plans as plans
    import alforce.hir.source_model as source_model
    import alforce.hir.semantic_values as semantic_values
    from alforce.hir.semantic_values import ExpansionID, ScopeID
    from alforce.hir.source_model import MacroEpochID

    def contains_none(annotation):
        return annotation is type(None) or any(contains_none(arg) for arg in typing.get_args(annotation))

    root_links = {
        (ExpansionID, "caller"),
        (ScopeID, "parent"),
        (MacroEpochID, "predecessor"),
    }
    for module in (plans, source_model, semantic_values):
        for value in vars(module).values():
            if isinstance(value, type) and dataclasses.is_dataclass(value):
                for field_name, annotation in typing.get_type_hints(value).items():
                    if (value, field_name) in root_links:
                        continue
                    assert not contains_none(annotation), f"{value.__name__}.{field_name} uses None for absence"

    for value, field_name in root_links:
        annotation = typing.get_type_hints(value)[field_name]
        assert contains_none(annotation)


def test_source_program_core_is_ordered_syntax_with_no_semantic_node_payloads():
    from alforce.hir.source_model import (
        SOURCE_NODE_REGISTRY,
        SourceEvent,
        SourceField,
        SourceFile,
        SourceFieldName,
        SourceItem,
        SourceNode,
        SourceNodeKind,
        SourceProgram,
        validate_source_node_schema,
    )
    from alforce.hir.semantic_values import GuardID

    assert tuple(field.name for field in dataclasses.fields(SourceProgram)) == (
        "source_id", "files", "nodes", "macro_epochs", "diagnostics",
        "guard_domain", "macro_invocations", "normalization",
    )
    assert tuple(field.name for field in dataclasses.fields(SourceFile)) == (
        "file_id", "origins", "root_items", "events", "guard_domain", "source_id", "epoch_ids", "expansion_entries",
    )
    assert tuple(field.name for field in dataclasses.fields(SourceEvent)) == (
        "origin", "guard", "macro_epoch", "payload",
    )
    events = typing.get_type_hints(SourceFile)["events"]
    assert typing.get_origin(events) is tuple
    assert typing.get_args(events)[0] is SourceEvent
    source_payload = typing.get_type_hints(SourceEvent)["payload"]
    assert typing.get_origin(source_payload) is types.UnionType
    source_node_fields = {field.name for field in dataclasses.fields(SourceNode)}
    assert source_node_fields == {
        "node_id", "kind", "origin", "source_guard", "fields", "syntax_class",
    }
    assert "scope" not in source_node_fields
    assert "cpp_type" not in source_node_fields
    assert typing.get_args(SourceItem)

    kind = SourceNodeKind.PROGRAM_UNIT
    fields = tuple(
        SourceField((index,), name, ())
        for index, name in enumerate(SOURCE_NODE_REGISTRY[kind])
    )
    node = SourceNode(None, kind, None, GuardID(()), fields)
    validate_source_node_schema(node)
    optional_inventory_fields = {
        SourceFieldName.RETURN_KIND_SELECTOR,
        SourceFieldName.RETURN_LENGTH_SELECTOR,
        SourceFieldName.PROC_RETURN_KIND_SELECTORS,
    }
    required_fields = tuple(
        field for field in fields if field.name not in optional_inventory_fields
    )
    omitted_required = required_fields[-1].name
    missing_required_fields = tuple(
        field for field in fields if field.name != omitted_required
    )
    with pytest.raises(ValueError, match="source node schema mismatch"):
        validate_source_node_schema(
            SourceNode(None, kind, None, GuardID(()), missing_required_fields)
        )
    duplicate_fields = fields + (fields[0],)
    with pytest.raises(ValueError, match="duplicate fields"):
        validate_source_node_schema(SourceNode(None, kind, None, GuardID(()), duplicate_fields))


def test_bound_program_abolishes_unguarded_expression_tables():
    from alforce.hir.bound_program import BoundProgram

    field_names = {f.name for f in dataclasses.fields(BoundProgram)}
    for legacy in ("expr_types", "expr_ranks", "expr_constants", "expr_guarded_ranks"):
        assert legacy not in field_names, f"BoundProgram must not carry unguarded table {legacy}"
    for legacy_method in ("expr_type", "expr_rank", "expr_constant", "expr_guarded_rank"):
        assert not hasattr(BoundProgram, legacy_method), (
            f"BoundProgram must not expose unguarded lookup {legacy_method}()"
        )
    hints = typing.get_type_hints(BoundProgram)
    for guarded_field in ("expr_guarded_types", "expr_guarded_shapes", "expr_guarded_constants"):
        assert guarded_field in field_names
        entry_type = typing.get_args(hints[guarded_field])[0]
        gv_type = typing.get_args(entry_type)[1]
        assert typing.get_origin(gv_type).__name__ == "GuardedValue"


def test_no_legacy_cases_zero_or_manual_mangling_in_passes_and_bound_lowering():
    """Static AST gate: forbid .cases[0], names_for(...)[0], and manual f'{x}_' in passes and bound lowering."""
    import ast
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    targets = sorted((repo_root / "src" / "alforce" / "passes").glob("*.py")) + sorted(
        (repo_root / "src" / "alforce" / "lowering").glob("bound_*.py")
    )
    assert targets
    violations: list[str] = []

    for path in targets:
        rel = path.relative_to(repo_root)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(rel))
        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript):
                slice_val = node.slice
                is_zero = isinstance(slice_val, ast.Constant) and slice_val.value == 0
                if is_zero and isinstance(node.value, ast.Attribute) and node.value.attr == "cases":
                    violations.append(f"{rel}:{node.lineno}: forbidden .cases[0]")
                if (
                    is_zero
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Attribute)
                    and node.value.func.attr == "names_for"
                ):
                    violations.append(f"{rel}:{node.lineno}: forbidden names_for(...)[0]")
            elif isinstance(node, ast.JoinedStr) and len(node.values) >= 2:
                if (
                    isinstance(node.values[0], ast.FormattedValue)
                    and isinstance(node.values[-1], ast.Constant)
                    and node.values[-1].value == "_"
                    and len(node.values) == 2
                ):
                    violations.append(f"{rel}:{node.lineno}: forbidden manual f'{{...}}_' mangling")

    assert not violations, "Branch-aware contract violations:\n" + "\n".join(violations)


def test_no_deepcopy_in_branch_aware_production_modules():
    """Static AST gate: forbid copy.deepcopy in Path A HIR, passes, bound lowering, and guarded parser."""
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    targets = (
        sorted((repo_root / "src" / "alforce" / "hir").glob("*.py"))
        + sorted(
            p for p in (repo_root / "src" / "alforce" / "passes").glob("*.py")
            if p.name != "module_use_pass.py"
        )
        + sorted((repo_root / "src" / "alforce" / "lowering").glob("bound_*.py"))
        + [repo_root / "src" / "alforce" / "parser" / "guarded.py"]
    )
    violations: list[str] = []
    for path in targets:
        rel = path.relative_to(repo_root)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(rel))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "copy":
                if any(alias.name == "deepcopy" for alias in node.names):
                    violations.append(f"{rel}:{node.lineno}: forbidden 'from copy import deepcopy'")
            elif isinstance(node, ast.Attribute) and node.attr == "deepcopy":
                violations.append(f"{rel}:{node.lineno}: forbidden '.deepcopy'")
    assert not violations, "Deepcopy forbidden in branch-aware Path A:\n" + "\n".join(violations)


def test_no_json_dumps_in_source_checkpoint_and_shared_records_are_frozen():
    """Enforce zero json.dumps in source_checkpoint and strict frozen/disjoint _SHARED invariants."""
    from pathlib import Path
    from alforce.hir import source_checkpoint as sc

    repo_root = Path(__file__).resolve().parents[2]
    sc_path = repo_root / "src" / "alforce" / "hir" / "source_checkpoint.py"
    tree = ast.parse(sc_path.read_text(encoding="utf-8"), filename="src/alforce/hir/source_checkpoint.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "dumps":
            if isinstance(node.value, ast.Name) and node.value.id == "json":
                raise AssertionError(f"source_checkpoint.py:{node.lineno}: forbidden json.dumps")
        if isinstance(node, ast.Import) and any(a.name == "json" for a in node.names):
            raise AssertionError(f"source_checkpoint.py:{node.lineno}: forbidden import json")

    assert {"SourceFieldValueChoice", "SourceChoice"}.isdisjoint(sc._SHARED)
    for name in sc._SHARED:
        cls = sc._RECORDS[name]
        assert dataclasses.is_dataclass(cls), f"{name} in _SHARED must be a dataclass"
        params = getattr(cls, "__dataclass_params__", None)
        assert params is not None and params.frozen, f"{name} in _SHARED must be frozen"
        hints = typing.get_type_hints(cls)
        for fname, hint in hints.items():
            if typing.get_origin(hint) in (typing.Union, types.UnionType):
                args = set(typing.get_args(hint))
                assert not ({int, bool} <= args), (
                    f"{name}.{fname} mixes int and bool in Union, which breaks Python value hashing"
                )


def test_validate_and_seal_rejects_mutable_containers_and_mapping_proxy():
    """Enforce §3.2: validate_and_seal must reject mutable containers and MappingProxyType."""
    from alforce.hir.bound_program import validate_and_seal
    from alforce.hir.guards import GuardDomainSnapshot
    from alforce.hir.semantic_values import CompilationID

    class _FakeBuilder:
        def __init__(self, bad_payload):
            self.compilation_id = CompilationID(("test",), "i4r4", "ext", "dig")
            self.guard_domain = GuardDomainSnapshot(14, (), (), (), ())
            self._bad = bad_payload

        def bound_nodes(self):
            return ()

        def root_node_ids(self):
            return ()

        def entities(self):
            return ()

        def references(self):
            return ()

        def operations(self):
            return ()

        def layouts(self):
            return ()

        def storage_plans(self):
            return ()

        def name_plans(self):
            return ()

        def export_plans(self):
            return ()

        def param_values(self):
            return self._bad

        def seal(self):
            pass

    @dataclasses.dataclass
    class _NonFrozen:
        x: int = 1

    for bad in ([1, 2], {"a": 1}, types.MappingProxyType({"a": 1}), _NonFrozen()):
        with pytest.raises(TypeError, match="mutable or non-frozen"):
            validate_and_seal(_FakeBuilder(bad))


def test_source_program_builder_scales_linearly_and_preserves_comment_spans(tmp_path):
    """Guard against O(N^2) regressions in build_source_program and verify lossless comment spans."""
    import time
    from alforce.hir.source_event_builder import build_source_event_bundle, token_dag_from_source_bundle
    from alforce.hir.source_model import SourceToken
    from alforce.hir.source_program_builder import build_source_program
    from alforce.parser.guarded import parse_token_dag

    def _build_n(n_stmts: int) -> float:
        body = "\n".join(f"      x = x + {i}" for i in range(n_stmts))
        src = f"      program p\n      integer x\n      x = 0\n{body}\n      end\n"
        path = str(tmp_path / f"scale_{n_stmts}.f")
        bundle = build_source_event_bundle(src, path, lambda _n, _i: None, lambda _p: None)
        dag = token_dag_from_source_bundle(bundle, fixed_form=True)
        syntax = parse_token_dag(dag, source_path=path, free_format=False)
        t0 = time.perf_counter()
        build_source_program(syntax, bundle, dag)
        return time.perf_counter() - t0

    # Warm up once, then measure 100 vs 400 statements (O(N^2) would be ~16x; O(N) is ~4x)
    _build_n(50)
    t_100 = _build_n(100)
    t_400 = _build_n(400)
    assert t_400 / max(t_100, 1e-4) < 7.0, (
        f"build_source_program scaled superlinearly: 100 stmts={t_100:.4f}s, 400 stmts={t_400:.4f}s"
    )

    # Verify "C fixed comment\n" under fixed_form=False retains per-word SourceSpan columns
    comment_src = "C fixed comment\n      x = 1\n"
    c_bundle = build_source_event_bundle(
        comment_src, str(tmp_path / "comment.F90"), lambda _n, _i: None, lambda _p: None
    )
    c_dag = token_dag_from_source_bundle(c_bundle, fixed_form=False)
    word_cols = {
        tok.spelling: tok.origin.source_span.start_column
        for tok in c_dag.items
        if isinstance(tok, SourceToken) and tok.spelling in {"C", "fixed", "comment"}
    }
    assert word_cols == {"C": 1, "fixed": 3, "comment": 9}

    # Verify banner line coalesces repeated rule chars into O(1) tokens
    banner_src = "c" + "-" * 70 + "\n      end\n"
    b_bundle = build_source_event_bundle(
        banner_src, str(tmp_path / "banner.f"), lambda _n, _i: None, lambda _p: None
    )
    line1_tokens = b_bundle.files[0].events[1].payload.tokens
    assert len(line1_tokens) <= 3

    # Verify fixed-form comment line coalesces to <= 2 tokens and round-trips through forced free-form + checkpoint
    fixed_comment_src = "c     this is a ten word fixed form comment line\n      end\n"
    fc_bundle = build_source_event_bundle(
        fixed_comment_src, str(tmp_path / "fc.f"), lambda _n, _i: None, lambda _p: None
    )
    assert len(fc_bundle.files[0].events[1].payload.tokens) <= 2

    from alforce.hir.source_event_builder import source_token_dag_from_data, source_token_dag_to_data
    encoded_c_dag = source_token_dag_to_data(c_dag)
    first_ref = next(
        row["origin"]
        for row in encoded_c_dag["checkpoint"]["records"]
        if row["record"] == "SourceToken"
    )
    assert "source" not in first_ref
    assert source_token_dag_from_data(encoded_c_dag) == c_dag


def test_branch_aware_pipeline_has_no_hot_loop_quadratic_or_snapshot_antipatterns() -> None:
    """Guard permanent O(N) & single-arena invariants across lowering, passes, and step3_parse."""
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    # 1. bound_expr.py: at most 1 GuardArena.from_snapshot call (inside _get_arena helper).
    bound_expr_src = (repo_root / "src" / "alforce" / "lowering" / "bound_expr.py").read_text(encoding="utf-8")
    assert bound_expr_src.count("GuardArena.from_snapshot") <= 1

    # 2. operation_plan.py / name_export_plan.py: no builder.operations() inside builder.calls() or builder.units() loops.
    for rel_path in ("src/alforce/passes/operation_plan.py", "src/alforce/passes/name_export_plan.py"):
        tree = ast.parse((repo_root / rel_path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.For):
                iter_src = ast.unparse(node.iter)
                if "builder.calls()" in iter_src or "builder.units()" in iter_src:
                    for inner in ast.walk(node):
                        if isinstance(inner, ast.Call):
                            call_src = ast.unparse(inner.func)
                            assert call_src not in {"builder.operations", "builder.invalid_subdomains"}, (
                                f"{rel_path}: forbidden {call_src}() inside {iter_src} loop"
                            )

    # 3. step3_parse.py: collect_visible_slot_paths must not linearly scan native_* lists.
    step3_tree = ast.parse((repo_root / "src" / "alforce" / "steps" / "step3_parse.py").read_text(encoding="utf-8"))
    collect_fn = next(
        n for n in ast.walk(step3_tree)
        if isinstance(n, ast.FunctionDef) and n.name == "collect_visible_slot_paths"
    )
    for node in ast.walk(collect_fn):
        if isinstance(node, ast.For):
            iter_src = ast.unparse(node.iter)
            for forbidden in (
                "native_owned_node_refs",
                "native_list_owner_refs",
                "native_field_ref_candidates",
                "native_interface_site_refs",
                "native_references",
            ):
                assert forbidden not in iter_src, (
                    f"step3_parse.py: collect_visible_slot_paths must use id-indexed lookup, not {forbidden}"
                )


def test_emission_contexts_isolate_temporary_numbers_and_node_tracking_by_output():
    from alforce.abi.target import AbiTarget
    from alforce.hir.bound_program import BoundProgram
    from alforce.hir.semantic_values import CompilationID, ExpansionID, FileID, NodeID, OriginID, SourceSpan
    from alforce.lowering.bound_context import EmissionContext

    program = BoundProgram(
        compilation_id=CompilationID("source-digest", (), (), "semantic-digest"),
        nodes=(), root_node_ids=(), entities=(), references=(),
        operations=(), layouts=(), storage=(), names=(), exports=(),
    )
    target = AbiTarget()
    first = EmissionContext(program, target, "first.cpp", None)
    second = EmissionContext(program, target, "second.cpp", None)
    origin = OriginID(FileID(("file",)), SourceSpan(1, 1, 1, 2), ExpansionID(None, (), 0))
    node = NodeID(origin, ("statement", 0))

    assert first.temporary_allocator.allocate() == 0
    assert first.temporary_allocator.allocate() == 1
    first.emitted_nodes.add(node)

    assert second.temporary_allocator.allocate() == 0
    assert first.temporary_allocator.allocate() == 2
    assert first.emitted_nodes == {node}
    assert second.emitted_nodes == set()
