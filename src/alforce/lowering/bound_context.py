"""Output-only context for lowering a sealed BoundProgram."""

from __future__ import annotations

from dataclasses import dataclass, field

from alforce.abi.target import AbiTarget
from alforce.hir.bound_program import BoundProgram
from alforce.hir.semantic_values import EntityID, NodeID


@dataclass(slots=True)
class OptionalBindings:
    """Names of the ABI slots used to query optional dummy presence."""

    optional_value_flags: dict[EntityID, str] = field(default_factory=dict)
    optional_ptr_names: dict[EntityID, str] = field(default_factory=dict)
    optional_const_ptrs: set[EntityID] = field(default_factory=set)


@dataclass(slots=True)
class TemporaryAllocator:
    next_value: int = 0

    def allocate(self) -> int:
        value = self.next_value
        self.next_value += 1
        return value


@dataclass(slots=True)
class EmissionContext:
    bound_program: BoundProgram
    abi_target: AbiTarget
    output_file: str
    node_position: NodeID | None
    temporary_allocator: TemporaryAllocator = field(default_factory=TemporaryAllocator)
    emitted_nodes: set[NodeID] = field(default_factory=set)
