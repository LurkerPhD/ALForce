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

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"


def test_source_registry_covers_every_legacy_hir_node_and_field():
    from src.hir import nodes
    from src.hir.source_model import SOURCE_NODE_REGISTRY, SourceNodeKind, validate_source_node_registry

    actual = {
        name: tuple(field.name for field in dataclasses.fields(value))
        for name, value in vars(nodes).items()
        if isinstance(value, type) and dataclasses.is_dataclass(value)
        and name.startswith("Hir")
    }
    validate_source_node_registry(SOURCE_NODE_REGISTRY, actual)
    assert {kind.value for kind in SourceNodeKind} == set(SOURCE_NODE_REGISTRY)


@pytest.mark.parametrize("omission", ["class", "field"])
def test_source_registry_gate_rejects_an_unregistered_node_or_field(omission):
    from src.hir import nodes
    from src.hir.source_model import SOURCE_NODE_REGISTRY, validate_source_node_registry

    discovered = {
        name: tuple(field.name for field in dataclasses.fields(value))
        for name, value in vars(nodes).items()
        if isinstance(value, type) and dataclasses.is_dataclass(value)
        and name.startswith("Hir")
    }
    if omission == "class":
        discovered["HirUnregisteredProbe"] = ("node_id", "source_guard")
    else:
        name = next(iter(discovered))
        discovered[name] += ("unregistered_probe_field",)
    with pytest.raises(ValueError, match="registry mismatch"):
        validate_source_node_registry(SOURCE_NODE_REGISTRY, discovered)


def test_emission_context_has_only_frozen_output_capabilities():
    from src.lowering.bound_context import EmissionContext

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


def _runtime_imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text())
    imports: set[str] = set()

    def walk(body):
        for node in body:
            if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                continue
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imports.add(node.module)
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.stmt):
                    walk([child])

    walk(tree.body)
    return imports


def test_abi_and_cppir_do_not_import_hir():
    violations = []
    for layer in ("abi", "cpp_ir"):
        for path in sorted((SRC / layer).glob("*.py")):
            for imported in _runtime_imports(path):
                if imported == "hir" or imported.startswith("src.hir"):
                    violations.append(f"{path.relative_to(SRC)} -> {imported}")
    assert not violations, violations


def test_all_public_contract_types_are_frozen_dataclasses_or_value_types():
    modules = {
        "src.hir.source_model": {"SourceProgram"},
        "src.hir.semantic_values": {"GuardedValue", "EntityID", "BoundReference"},
        "src.hir.semantic_plans": {
            "AccessPlan", "ProcedurePlan", "CallPlan", "TypeLayout",
            "StoragePlan", "LifecyclePlan", "IOPlan", "NamePlan", "ExportPlan",
        },
        "src.hir.bound_program": {"BoundEntity", "BoundProgram"},
    }
    for module_name, expected in modules.items():
        module = importlib.import_module(module_name)
        for name in expected:
            value = getattr(module, name)
            assert dataclasses.is_dataclass(value), f"{module_name}.{name} must be a dataclass"
            params = getattr(value, "__dataclass_params__")
            assert params.frozen, f"{module_name}.{name} must be frozen"
            assert getattr(value, "__slots__", None), f"{module_name}.{name} must use slots"


def test_public_contracts_use_ids_and_guarded_typed_alternatives():
    from src.hir.bound_program import BoundEntity, BoundProgram
    from src.hir.semantic_plans import (
        ArgumentPlan,
        IOControl,
        IOItem,
        LifecycleAction,
        TypeLayout,
    )
    from src.hir.source_model import SourceField, SourceNode, SourceNodeKind

    assert typing.get_type_hints(ArgumentPlan)["actual_binding"].__name__ == "ActualBinding"
    assert typing.get_origin(typing.get_type_hints(IOControl)["value"]) is types.UnionType
    assert typing.get_type_hints(IOItem)["reference"].__name__ == "ReferenceID"
    assert typing.get_origin(typing.get_type_hints(LifecycleAction)["operation"]).__name__ == "GuardedValue"
    member_type = typing.get_type_hints(TypeLayout)["members"]
    assert typing.get_origin(member_type) is tuple
    assert typing.get_origin(typing.get_args(member_type)[0]).__name__ == "GuardedValue"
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
