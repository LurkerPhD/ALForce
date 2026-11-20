"""Private semantic analysis workspace with phase locking and SCC scheduling."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from src.hir.bound_program import BoundEntity, BoundNode, PlanRecord
from src.hir.guards import GuardArena
from src.hir.semantic_plans import (
    ExportPlan,
    LifecyclePlan,
    NamePlan,
    StoragePlan,
    TypeLayout,
)
from src.hir.semantic_values import (
    BoundReference,
    CompilationID,
    EntityID,
    GuardID,
    NodeID,
    PlanID,
    ReferenceID,
    ScopeID,
)
from src.hir.source_model import (
    GuardDomainSnapshot,
    SourceMacroDefineEvent,
    SourceMacroEnvironmentEvent,
    SourceMacroUndefEvent,
    SourceProgram,
)


class DomainState(Enum):
    """Lifecycle state of a semantic domain inside SemanticBuilder."""

    OPEN = "open"
    SOLVING = "solving"
    FROZEN = "frozen"
    SEALED = "sealed"


class CellState(Enum):
    """Solver state of a single semantic property cell."""

    UNSOLVED = "unsolved"
    SOLVING = "solving"
    SOLVED = "solved"
    CONFLICTED = "conflicted"
    UNSUPPORTED = "unsupported"


class PhaseOrderViolation(RuntimeError):
    """Raised on illegal access after sealing or writes to a frozen domain."""


class UnsupportedConstructError(ValueError):
    """Structured error tagged with the owning R-family when syntax is out of scope."""

    def __init__(
        self,
        family: str,
        message: str,
        *,
        code: str = "UNSUPPORTED_CONSTRUCT",
        node_id: NodeID | None = None,
    ) -> None:
        self.family = family
        self.code = code
        self.message = message
        self.node_id = node_id
        super().__init__(f"[{family}] {message}")


class BoundConflictError(ValueError):
    """Structured error raised when overlapping guards have incompatible bindings."""

    def __init__(
        self,
        message: str,
        *,
        subject: Any = None,
        guard: GuardID | None = None,
        node_id: NodeID | None = None,
    ) -> None:
        self.subject = subject
        self.guard = guard
        self.node_id = node_id
        self.message = message
        super().__init__(message)


class UnboundReferenceError(ValueError):
    """Structured error raised when a reference guard is not covered by visible definitions."""

    def __init__(
        self,
        message: str,
        *,
        reference_id: ReferenceID | None = None,
        guard: GuardID | None = None,
        node_id: NodeID | None = None,
    ) -> None:
        self.reference_id = reference_id
        self.guard = guard
        self.node_id = node_id
        self.message = message
        super().__init__(message)


class BoundValidationError(ValueError):
    """Raised when sealed BoundProgram or post-seal consumer invariants fail."""


SEMANTIC_DOMAINS: tuple[str, ...] = (
    "entities",
    "references",
    "types",
    "values",
    "layouts",
    "operations",
    "storage",
    "exports",
)


@dataclass(frozen=True, slots=True)
class CellKey:
    """Unique identifier for one semantic property cell."""

    subject: Any
    family: str
    property: str


@dataclass(slots=True)
class SemanticCell:
    """Mutable working cell owned by SemanticBuilder prior to sealing."""

    key: CellKey
    state: CellState = CellState.UNSOLVED
    value: Any = None
    error: Exception | None = None


@dataclass(frozen=True, slots=True)
class StageToken:
    """Phase completion token recording frozen domains after a pass boundary."""

    stage_name: str
    completed_pass: str
    frozen_domains: tuple[str, ...]


_EXTERNAL_MACRO_ATOM_PREFIXES = frozenset({
    "macro-defined",
    "macro-nonzero",
    "macro-value-positive",
    "macro-value-negative",
})


def _remap_guard_tree(
    guard: GuardID,
    program_index: int,
    guard_map: Mapping[tuple[str, int], GuardID],
    arena: GuardArena,
) -> GuardID:
    cached = guard_map.get((repr(guard.expression_key), program_index))
    if cached is not None:
        return cached
    key = guard.expression_key
    if not key:
        return guard
    tag = key[0]
    if tag == "bool" and len(key) == 2:
        return arena.true() if key[1] == 1 else arena.false()
    if tag in ("atom", "unknown") and len(key) == 2:
        mapped = guard_map.get((str(key[1]), program_index))
        if mapped is None:
            raise KeyError(
                f"missing merged guard mapping for {tag} {key[1]!r} in program {program_index}")
        return mapped
    if tag == "not" and len(key) == 2 and isinstance(key[1], tuple):
        return arena.not_(_remap_guard_tree(GuardID(key[1]), program_index, guard_map, arena))
    if tag in ("and", "or"):
        children = tuple(
            _remap_guard_tree(GuardID(part), program_index, guard_map, arena)
            for part in key[1:]
            if isinstance(part, tuple)
        )
        return arena.and_(*children) if tag == "and" else arena.or_(*children)
    raise ValueError(f"unsupported guard expression tag during domain merge: {key!r}")


def _map_external_macro_atom(
    arena: GuardArena,
    kind: str,
    macro_name: str,
    epoch_key: tuple[str | int, ...],
) -> GuardID:
    if kind == "macro-defined":
        return arena.macro_defined(epoch_key, macro_name)
    if kind == "macro-nonzero":
        return arena.macro_nonzero(epoch_key, macro_name)
    if kind == "macro-value-positive":
        return arena.macro_positive(epoch_key, macro_name)
    if kind == "macro-value-negative":
        return arena.macro_negative(epoch_key, macro_name)
    raise ValueError(f"unexpected external macro atom kind: {kind!r}")


def merge_source_guard_domains(
    programs: Sequence[SourceProgram],
) -> tuple[GuardDomainSnapshot, dict[tuple[str, int], GuardID]]:
    """Merge per-SourceProgram GuardDomainSnapshots into one compilation domain.

    Per docs/architecture/branch-aware-hir.md §4.1:
    - Unmodified external macro condition atoms (in the initial environment epoch)
      and external candidate-set selectors with identical operation digests coalesce
      across files.
    - Macro condition atoms touched by in-source #define/#undef, local conditional
      group/arm atoms, and unknown atoms retain per-source/per-epoch scope keys and
      never coalesce across files or epochs.
    """
    max_atoms = max([14, *(program.guard_domain.max_atoms for program in programs)])
    merged_arena = GuardArena(max_atoms=max_atoms)
    guard_map: dict[tuple[str, int], GuardID] = {}
    external_epoch_key: tuple[str | int, ...] = ("compilation-external-env",)

    for program_index, program in enumerate(programs):
        touched_macros: set[str] = set()
        env_epoch_keys: set[tuple[str | int, ...]] = set()
        selector_digests: dict[GuardID, str] = {}

        if program.macro_epochs and program.macro_epochs[0].epoch_id.predecessor is None:
            env_epoch_keys.add((repr(program.macro_epochs[0].epoch_id.event_origin),))

        for source_file in program.files:
            for event in source_file.events:
                payload = event.payload
                if isinstance(payload, SourceMacroEnvironmentEvent):
                    env_epoch_keys.add((repr(event.origin),))
                    for candidate_set in payload.candidate_sets:
                        selector_digests[candidate_set.selector_guard] = (
                            candidate_set.candidate_set_id.operations_digest
                        )
                elif isinstance(payload, (SourceMacroDefineEvent, SourceMacroUndefEvent)):
                    touched_macros.add(payload.name)

        source_scope = repr(program.source_id.key)
        snapshot = program.guard_domain

        for atom in snapshot.atoms:
            orig_guard = GuardID(("atom", atom.key))
            if orig_guard in selector_digests:
                digest = selector_digests[orig_guard]
                mapped = merged_arena.atom(
                    ("external-candidate-set", digest),
                    external_epoch_key,
                    ("candidate", digest),
                )
            elif (
                len(atom.source_key) == 2
                and str(atom.source_key[0]) in _EXTERNAL_MACRO_ATOM_PREFIXES
                and atom.epoch_key in env_epoch_keys
                and str(atom.source_key[1]) not in touched_macros
            ):
                mapped = _map_external_macro_atom(
                    merged_arena,
                    str(atom.source_key[0]),
                    str(atom.source_key[1]),
                    external_epoch_key,
                )
            else:
                scoped_source = ("source", program_index, source_scope, *atom.source_key)
                scoped_epoch = ("source-epoch", program_index, source_scope, *atom.epoch_key)
                mapped = merged_arena.atom(scoped_source, scoped_epoch, atom.tokens)

            guard_map[(atom.key, program_index)] = mapped
            guard_map[(repr(orig_guard.expression_key), program_index)] = mapped

        for unknown_key in snapshot.unknowns:
            orig_unknown = GuardID(("unknown", unknown_key))
            mapped_unknown = merged_arena.unknown(
                ("source-unknown", program_index, source_scope, unknown_key),
                ("unknown",),
                (unknown_key,),
            )
            guard_map[(unknown_key, program_index)] = mapped_unknown
            guard_map[(repr(orig_unknown.expression_key), program_index)] = mapped_unknown

        for constraint in snapshot.constraints:
            mapped_constraint = _remap_guard_tree(
                constraint, program_index, guard_map, merged_arena
            )
            if mapped_constraint not in merged_arena._constraints:
                merged_arena._constraints.append(mapped_constraint)

        for group in snapshot.groups:
            mapped_arms = tuple(
                _remap_guard_tree(arm, program_index, guard_map, merged_arena)
                for arm in group.arm_guards
            )
            scoped_group_key = f"{program_index}:{group.key}"
            from src.hir.guards import GuardGroup
            merged_arena._groups[scoped_group_key] = GuardGroup(
                scoped_group_key, mapped_arms, group.complete
            )

        for node in program.nodes:
            node_guard = _remap_guard_tree(
                node.source_guard, program_index, guard_map, merged_arena
            )
            guard_map[(repr(node.source_guard.expression_key), program_index)] = node_guard

    return merged_arena.snapshot(), guard_map


def remap_source_guard(
    guard: GuardID,
    program_index: int,
    guard_map: Mapping[tuple[str, int], GuardID],
    arena: GuardArena,
) -> GuardID:
    """Translate a SourceProgram GuardID into a merged compilation GuardArena."""
    return _remap_guard_tree(guard, program_index, guard_map, arena)


@dataclass(slots=True)
class SemanticBuilder:
    """Mutable private semantic workspace consumed prior to BoundProgram sealing."""

    compilation_id: CompilationID
    guard_domain: GuardDomainSnapshot
    _domain_states: dict[str, DomainState] = field(
        default_factory=lambda: {name: DomainState.OPEN for name in SEMANTIC_DOMAINS}
    )
    _sealed: bool = False
    _cells: dict[CellKey, SemanticCell] = field(default_factory=dict)
    _dependencies: dict[CellKey, list[CellKey]] = field(default_factory=dict)
    _scopes: list[ScopeID] = field(default_factory=list)
    _nodes: dict[NodeID, BoundNode] = field(default_factory=dict)
    _root_node_ids: list[NodeID] = field(default_factory=list)
    _entities: dict[EntityID, BoundEntity] = field(default_factory=dict)
    _references: dict[ReferenceID, BoundReference] = field(default_factory=dict)
    _operations: dict[PlanID, PlanRecord] = field(default_factory=dict)
    _layouts: list[TypeLayout] = field(default_factory=list)
    _storage: list[StoragePlan] = field(default_factory=list)
    _lifecycles: list[LifecyclePlan] = field(default_factory=list)
    _names: list[NamePlan] = field(default_factory=list)
    _exports: dict[PlanID, ExportPlan] = field(default_factory=dict)
    _stage_tokens: list[StageToken] = field(default_factory=list)
    _unsupported_constructs: list[UnsupportedConstructError] = field(default_factory=list)
    _conflicts: list[BoundConflictError] = field(default_factory=list)
    _unbound_references: list[UnboundReferenceError] = field(default_factory=list)
    _arena: GuardArena = field(init=False)

    def __post_init__(self) -> None:
        self._arena = GuardArena.from_snapshot(self.guard_domain)

    @property
    def is_sealed(self) -> bool:
        """Whether SemanticBuilder has been permanently sealed."""
        return self._sealed

    def _require_open_read(self) -> None:
        if self._sealed:
            raise PhaseOrderViolation(
                "SemanticBuilder is sealed; all post-seal reads are forbidden"
            )

    def _require_open_write(self, domain: str | None = None) -> None:
        if self._sealed:
            raise PhaseOrderViolation(
                "SemanticBuilder is sealed; all post-seal writes are forbidden"
            )
        if domain is not None:
            if domain not in self._domain_states:
                raise KeyError(f"unknown semantic domain: {domain!r}")
            state = self._domain_states[domain]
            if state in (DomainState.FROZEN, DomainState.SEALED):
                raise PhaseOrderViolation(
                    f"semantic domain {domain!r} is {state.value}; writes are forbidden"
                )

    def domain_state(self, domain: str) -> DomainState:
        self._require_open_read()
        if domain not in self._domain_states:
            raise KeyError(f"unknown semantic domain: {domain!r}")
        return self._domain_states[domain]

    def freeze_domain(
        self,
        domain: str,
        stage_name: str = "",
        completed_pass: str = "",
    ) -> StageToken:
        self._require_open_write(domain)
        self._domain_states[domain] = DomainState.FROZEN
        frozen = tuple(
            name for name in SEMANTIC_DOMAINS
            if self._domain_states[name] is DomainState.FROZEN
        )
        token = StageToken(stage_name, completed_pass, frozen)
        self._stage_tokens.append(token)
        return token

    def guard_arena(self) -> GuardArena:
        self._require_open_read()
        return self._arena

    def get_or_create_cell(self, key: CellKey) -> SemanticCell:
        self._require_open_write()
        cell = self._cells.get(key)
        if cell is None:
            cell = SemanticCell(key=key)
            self._cells[key] = cell
        return cell

    def get_cell(self, key: CellKey) -> SemanticCell:
        self._require_open_read()
        if key not in self._cells:
            raise KeyError(f"semantic cell not registered: {key!r}")
        return self._cells[key]

    def solve_cell(
        self,
        key: CellKey,
        value: Any,
        *,
        domain: str | None = None,
    ) -> SemanticCell:
        self._require_open_write(domain)
        cell = self._cells.get(key)
        if cell is None:
            cell = SemanticCell(key=key)
            self._cells[key] = cell
        cell.state = CellState.SOLVED
        cell.value = value
        cell.error = None
        return cell

    def mark_unsupported(
        self,
        key: CellKey,
        family: str,
        message: str,
        node_id: NodeID | None = None,
        *,
        code: str = "UNSUPPORTED_CONSTRUCT",
    ) -> SemanticCell:
        self._require_open_write()
        err = UnsupportedConstructError(family, message, code=code, node_id=node_id)
        cell = self._cells.get(key)
        if cell is None:
            cell = SemanticCell(key=key)
            self._cells[key] = cell
        cell.state = CellState.UNSUPPORTED
        cell.error = err
        self._unsupported_constructs.append(err)
        return cell

    def mark_conflict(
        self,
        key: CellKey,
        message: str,
        *,
        subject: Any = None,
        guard: GuardID | None = None,
        node_id: NodeID | None = None,
    ) -> SemanticCell:
        self._require_open_write()
        err = BoundConflictError(message, subject=subject, guard=guard, node_id=node_id)
        cell = self._cells.get(key)
        if cell is None:
            cell = SemanticCell(key=key)
            self._cells[key] = cell
        cell.state = CellState.CONFLICTED
        cell.error = err
        self._conflicts.append(err)
        return cell

    def record_unbound_reference(
        self,
        reference_id: ReferenceID,
        guard: GuardID,
        message: str,
        *,
        node_id: NodeID | None = None,
    ) -> None:
        self._require_open_write()
        self._unbound_references.append(
            UnboundReferenceError(
                message, reference_id=reference_id, guard=guard, node_id=node_id
            )
        )

    def add_dependency(self, dependent: CellKey, dependency: CellKey) -> None:
        self._require_open_write()
        if dependent not in self._cells:
            self._cells[dependent] = SemanticCell(key=dependent)
        if dependency not in self._cells:
            self._cells[dependency] = SemanticCell(key=dependency)
        edges = self._dependencies.setdefault(dependent, [])
        if dependency not in edges:
            edges.append(dependency)

    def solve_sccs(
        self,
        evaluator: Callable[[tuple[CellKey, ...]], None],
    ) -> tuple[tuple[CellKey, ...], ...]:
        """Schedule cell evaluation in dependency-first Tarjan SCC order."""
        self._require_open_write()
        index_counter = 0
        indices: dict[CellKey, int] = {}
        lowlink: dict[CellKey, int] = {}
        on_stack: set[CellKey] = set()
        tarjan_stack: list[CellKey] = []
        sccs: list[tuple[CellKey, ...]] = []

        for root in list(self._cells):
            if root in indices:
                continue
            call_stack: list[tuple[CellKey, int]] = [(root, 0)]
            indices[root] = lowlink[root] = index_counter
            index_counter += 1
            tarjan_stack.append(root)
            on_stack.add(root)

            while call_stack:
                node, dep_pos = call_stack[-1]
                deps = self._dependencies.get(node, ())
                if dep_pos < len(deps):
                    call_stack[-1] = (node, dep_pos + 1)
                    dep = deps[dep_pos]
                    if dep not in indices:
                        indices[dep] = lowlink[dep] = index_counter
                        index_counter += 1
                        tarjan_stack.append(dep)
                        on_stack.add(dep)
                        call_stack.append((dep, 0))
                    elif dep in on_stack:
                        lowlink[node] = min(lowlink[node], indices[dep])
                    continue

                call_stack.pop()
                if call_stack:
                    parent, _ = call_stack[-1]
                    lowlink[parent] = min(lowlink[parent], lowlink[node])
                if lowlink[node] == indices[node]:
                    component: list[CellKey] = []
                    while True:
                        member = tarjan_stack.pop()
                        on_stack.remove(member)
                        component.append(member)
                        if member == node:
                            break
                    sccs.append(tuple(component))

        for scc_group in sccs:
            for key in scc_group:
                cell = self._cells[key]
                if cell.state is CellState.UNSOLVED:
                    cell.state = CellState.SOLVING
            evaluator(scc_group)
        return tuple(sccs)

    def add_scope(self, scope_id: ScopeID) -> None:
        self._require_open_write("entities")
        if scope_id not in self._scopes:
            self._scopes.append(scope_id)

    def scopes(self) -> tuple[ScopeID, ...]:
        self._require_open_read()
        return tuple(self._scopes)

    def add_bound_node(self, node: BoundNode, *, is_root: bool = False) -> None:
        self._require_open_write()
        self._nodes[node.node_id] = node
        if is_root and node.node_id not in self._root_node_ids:
            self._root_node_ids.append(node.node_id)

    def bound_nodes(self) -> tuple[BoundNode, ...]:
        self._require_open_read()
        return tuple(self._nodes.values())

    def root_node_ids(self) -> tuple[NodeID, ...]:
        self._require_open_read()
        return tuple(self._root_node_ids)

    def add_entity(self, entity: BoundEntity) -> None:
        self._require_open_write("entities")
        self._entities[entity.entity_id] = entity

    def entities(self) -> tuple[BoundEntity, ...]:
        self._require_open_read()
        return tuple(self._entities.values())

    def add_reference(self, reference_id: ReferenceID, reference: BoundReference) -> None:
        self._require_open_write("references")
        self._references[reference_id] = reference

    def references(self) -> tuple[tuple[ReferenceID, BoundReference], ...]:
        self._require_open_read()
        return tuple(self._references.items())

    def add_operation(self, plan_id: PlanID, plan: PlanRecord) -> None:
        self._require_open_write("operations")
        self._operations[plan_id] = plan

    def operations(self) -> tuple[tuple[PlanID, PlanRecord], ...]:
        self._require_open_read()
        return tuple(self._operations.items())

    def add_layout(self, layout: TypeLayout) -> None:
        self._require_open_write("layouts")
        self._layouts.append(layout)

    def layouts(self) -> tuple[TypeLayout, ...]:
        self._require_open_read()
        return tuple(self._layouts)

    def add_storage(self, plan: StoragePlan) -> None:
        self._require_open_write("storage")
        self._storage.append(plan)

    def storage_plans(self) -> tuple[StoragePlan, ...]:
        self._require_open_read()
        return tuple(self._storage)

    def add_lifecycle_plan(self, plan: LifecyclePlan) -> None:
        self._require_open_write("storage")
        self._lifecycles.append(plan)

    def lifecycle_plans(self) -> tuple[LifecyclePlan, ...]:
        self._require_open_read()
        return tuple(self._lifecycles)

    def add_name_plan(self, plan: NamePlan) -> None:
        self._require_open_write("exports")
        self._names.append(plan)

    def name_plans(self) -> tuple[NamePlan, ...]:
        self._require_open_read()
        return tuple(self._names)

    def add_export_plan(self, plan_id: PlanID, plan: ExportPlan) -> None:
        self._require_open_write("exports")
        self._exports[plan_id] = plan

    def export_plans(self) -> tuple[tuple[PlanID, ExportPlan], ...]:
        self._require_open_read()
        return tuple(self._exports.items())

    def unsupported_constructs(self) -> tuple[UnsupportedConstructError, ...]:
        self._require_open_read()
        return tuple(self._unsupported_constructs)

    def conflicts(self) -> tuple[BoundConflictError, ...]:
        self._require_open_read()
        return tuple(self._conflicts)

    def unbound_references(self) -> tuple[UnboundReferenceError, ...]:
        self._require_open_read()
        return tuple(self._unbound_references)

    def stage_tokens(self) -> tuple[StageToken, ...]:
        self._require_open_read()
        return tuple(self._stage_tokens)

    def seal(self) -> None:
        """Permanently seal SemanticBuilder so every subsequent read or write fails."""
        if self._sealed:
            raise PhaseOrderViolation("SemanticBuilder is already sealed")
        self._sealed = True
        for domain in SEMANTIC_DOMAINS:
            self._domain_states[domain] = DomainState.SEALED
