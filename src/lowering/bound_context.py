"""Output-only context for lowering a sealed BoundProgram."""

from __future__ import annotations

from dataclasses import dataclass, field

from src.abi.target import AbiTarget
from src.hir.bound_program import BoundProgram
from src.hir.semantic_values import NodeID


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
