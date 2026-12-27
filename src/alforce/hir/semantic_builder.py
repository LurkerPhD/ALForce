"""Private semantic analysis workspace with phase locking and SCC scheduling."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, is_dataclass, replace
from enum import Enum
from itertools import product
from pathlib import Path
from types import MappingProxyType
from typing import Any, TypeVar, cast

from alforce.hir.associations import (
    AssociationEdge,
    AssociationStepKind,
    ResolvedBindingCase,
    ResolvedNameResult,
)
from alforce.hir.bound_program import (
    BoundAssociations,
    BoundEntity,
    BoundNode,
    BoundRecordID,
    NoBoundAssociations,
    PlanRecord,
    wrap_bound_syntax,
)
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_plans import (
    BoundDeclaration,
    ExportPlan,
    IOPlan,
    LifecyclePlan,
    NamePlan,
    NoShape,
    ProcedurePlan,
    SaveEvidenceKind,
    ShapeForm,
    ShapeSpec,
    ShapeState,
    StorageAction,
    StoragePlan,
    TypeLayout,
)
from alforce.hir.semantic_values import (
    BoundReference,
    CompilationID,
    ConfigDomainStatus,
    CoverageClaim,
    CoverageEvidence,
    CoverageEvidenceKind,
    CoverageInput,
    CoverageState,
    EntityID,
    EntityKind,
    ExpansionID,
    ExplicitCharacterLength,
    ExplicitKind,
    FileID,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    InvalidSubdomainRecord,
    FileCompileOptions,
    DefaultCharacterLength,
    DefaultKind,
    DerivedTypeExpr,
    AssumedCharacterLength,
    NodeID,
    OriginID,
    PlanID,
    ReferenceID,
    ScopeID,
    ScopeKind,
    ParameterValue,
    SemanticConstValue,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
    AssumedTypeExpr,
)
from alforce.hir.source_model import (
    ActualKeywordToken,
    ArmID,
    ConditionalArmKind,
    ExpressionActual,
    GuardDomainSnapshot,
    GuardedExpressionActual,
    NoActualKeyword,
    NoSourceValue,
    PercentValueActual,
    SourceChoice,
    SourceActual,
    SourceChild,
    SourceConditionalArmEvent,
    SourceConditionalEndEvent,
    SourceDummyArgument,
    SourceField,
    SourceFieldName,
    SourceFieldValueChoice,
    MacroForm,
    SourceForm,
    SourceMacroDefineEvent,
    SourceMacroEnvironmentEvent,
    SourceMacroUndefEvent,
    SourceMappingEntry,
    SourceMappingValue,
    SourceNameSyntax,
    SourceNode,
    SourceNodeKind,
    SourceProgram,
    SourceScalarValue,
    SourceSequenceValue,
    SourceSyntaxClass,
    SourceSyntaxValue,
    SourceTextEvent,
    SourceToken,
    SourceTokenSlice,
    SourceTypeSelectorSyntax,
    SourceUnitBodySyntax,
)

_REMAP_LEAF_TYPES: frozenset[type] = frozenset((
    type(None),
    str,
    int,
    float,
    bool,
    OriginID,
    NodeID,
    FileID,
    NoSourceValue,
    SourceNameSyntax,
    SourceChild,
    SourceScalarValue,
    SourceToken,
    SourceTokenSlice,
    ExpressionActual,
    PercentValueActual,
))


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


_REMAP_DC_FIELDS: dict[type, tuple[str, ...]] = {}


def _remap_guard_tree(
    guard: GuardID,
    program_index: int,
    guard_map: Mapping[tuple[str, int], GuardID],
    arena: GuardArena,
) -> GuardID:
    cached = guard_map.get((guard.digest, program_index))
    if cached is not None:
        return cached
    memo: dict[GuardID, GuardID] = {}
    stack: list[tuple[GuardID, bool]] = [(guard, False)]
    while stack:
        node, ready = stack.pop()
        if node in memo:
            continue
        hit = guard_map.get((node.digest, program_index))
        if hit is not None:
            memo[node] = hit
            continue
        key = node.expression_key
        if not key:
            memo[node] = node
            continue
        tag = node.tag
        if tag == "bool" and len(key) == 2:
            memo[node] = arena.true() if key[1] == 1 else arena.false()
            continue
        if tag in ("atom", "unknown") and len(key) == 2:
            mapped = guard_map.get((str(key[1]), program_index))
            if mapped is None:
                raise KeyError(
                    f"missing merged guard mapping for {tag} {key[1]!r} in program {program_index}")
            memo[node] = mapped
            continue
        if tag not in ("not", "and", "or"):
            raise ValueError(f"unsupported guard expression tag during domain merge: {key!r}")
        if not ready:
            stack.append((node, True))
            for child in node.children:
                if child not in memo:
                    stack.append((child, False))
            continue
        if tag == "not":
            memo[node] = arena.not_(memo[node.children[0]])
        elif tag == "and":
            memo[node] = arena.and_(*(memo[c] for c in node.children))
        else:
            memo[node] = arena.or_(*(memo[c] for c in node.children))
    return memo[guard]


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
        env_epoch_keys: set[tuple[str | int, ...]] = {external_epoch_key}
        selector_digests: dict[GuardID, str] = {}

        if program.macro_epochs and program.macro_epochs[0].epoch_id.predecessor is None:
            env_epoch_keys.add(program.macro_epochs[0].epoch_id.event_origin.identity_key())

        for source_file in program.files:
            for event in source_file.events:
                payload = event.payload
                if isinstance(payload, SourceMacroEnvironmentEvent):
                    env_epoch_keys.add(event.origin.identity_key())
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
            guard_map[(orig_guard.digest, program_index)] = mapped

        for unknown_key in snapshot.unknowns:
            orig_unknown = GuardID(("unknown", unknown_key))
            mapped_unknown = merged_arena.unknown(
                ("source-unknown", program_index, source_scope, unknown_key),
                ("unknown",),
                (unknown_key,),
            )
            guard_map[(unknown_key, program_index)] = mapped_unknown
            guard_map[(orig_unknown.digest, program_index)] = mapped_unknown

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
            from alforce.hir.guards import GuardGroup
            merged_arena._groups[scoped_group_key] = GuardGroup(
                scoped_group_key, mapped_arms, group.complete
            )

        for node in program.nodes:
            node_guard = _remap_guard_tree(
                node.source_guard, program_index, guard_map, merged_arena
            )
            guard_map[(node.source_guard.digest, program_index)] = node_guard

    return merged_arena.snapshot(), guard_map


def remap_source_guard(
    guard: GuardID,
    program_index: int,
    guard_map: Mapping[tuple[str, int], GuardID],
    arena: GuardArena,
) -> GuardID:
    """Translate a SourceProgram GuardID into a merged compilation GuardArena."""
    return _remap_guard_tree(guard, program_index, guard_map, arena)


_T = TypeVar("_T")


def source_actual_nodes(actual: SourceActual) -> tuple[NodeID, ...]:
    """Return each source expression alternative of one actual argument."""
    if not isinstance(actual.value, GuardedExpressionActual):
        return (actual.value.expression_node,)
    nodes: list[NodeID] = []

    def collect(choice: SourceChoice) -> None:
        for alternative in choice.alternatives:
            for item in alternative.items:
                if isinstance(item, SourceChild):
                    nodes.append(item.node_id)
                elif isinstance(item, SourceChoice):
                    collect(item)

    collect(actual.value.choice)
    return tuple(nodes)


def source_actual_slots(node: SourceNode) -> tuple[tuple[str | None, tuple[NodeID, ...]], ...]:
    """Read ordered actual slots while retaining each slot's source alternatives."""
    slots: list[tuple[str | None, tuple[NodeID, ...]]] = []
    stack: list[object] = list(reversed(source_field(node, "actuals")))
    while stack:
        item = stack.pop()
        if isinstance(item, SourceActual):
            keyword = item.keyword.spelling.strip().lower() if isinstance(item.keyword, ActualKeywordToken) else None
            slots.append((keyword, source_actual_nodes(item)))
        elif isinstance(item, SourceChild):
            slots.append((None, (item.node_id,)))
        elif isinstance(item, SourceSequenceValue):
            stack.extend(reversed(item.items))
    return tuple(slots)


def source_has_guarded_actuals(node: SourceNode) -> bool:
    stack: list[object] = list(source_field(node, "actuals"))
    while stack:
        item = stack.pop()
        if isinstance(item, SourceActual):
            if isinstance(item.value, GuardedExpressionActual):
                return True
        elif isinstance(item, SourceSequenceValue):
            stack.extend(item.items)
    return False


def source_actual_variants(node: SourceNode, arena: GuardArena, domain: GuardID,
                           node_guard: Callable[[NodeID], GuardID]
                           ) -> tuple[tuple[GuardID, tuple[tuple[str | None, NodeID], ...]], ...]:
    """Project source alternatives for an intrinsic or array-designator expression.

    Procedure CallPlan slots remain independent and do not use this projection.
    """
    slots = source_actual_slots(node)
    result: list[tuple[GuardID, tuple[tuple[str | None, NodeID], ...]]] = []
    for selected in product(*(nodes for _, nodes in slots)):
        active = arena.and_(domain, *(node_guard(node_id) for node_id in selected))
        if arena.satisfiable(active) is not Proof.NO:
            result.append((active, tuple((slot[0], node_id) for slot, node_id in zip(slots, selected))))
    return tuple(result)


_NO_SOURCE_VALUE = NoSourceValue()
_NO_SHAPE = NoShape()


def source_subtree_has_macro_operand(
    builder: "SemanticBuilder", node_id: NodeID,
    *,
    active_guard: GuardID | None = None,
) -> bool:
    """Whether *node_id*'s syntax subtree holds a symbolic macro operand.

    A macro the source layer left symbolic keeps its spelling as a token
    OriginID recorded in the macro-invocation inventory; that origin is the
    authority for "this identifier is a preprocessor macro, not a Fortran
    object" (never an all-caps name heuristic).  With *active_guard*, only an
    operand whose node guard is satisfiable together with the guard counts:
    a guarded macro-expansion choice spells the macro in its externally
    supplied arm and a literal in its source arm, and the declaration arm
    under consideration owns only one of them.
    """
    operands = builder.macro_operand_origins()
    if not operands:
        return False
    arena = builder.guard_arena()
    stack: list[object] = [SourceChild(node_id)]
    seen_nodes: set[NodeID] = set()
    while stack:
        item = stack.pop()
        if isinstance(item, SourceChild):
            if item.node_id in seen_nodes or not builder.has_source_node(item.node_id):
                continue
            seen_nodes.add(item.node_id)
            node = builder.source_node(item.node_id)
            live = (
                active_guard is None
                or arena.satisfiable(
                    arena.and_(active_guard, builder.node_guard(item.node_id)))
                is not Proof.NO
            )
            if node.origin in operands and live:
                return True
            for fld in node.fields:
                stack.extend(fld.items)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                stack.extend(alt.items)
        elif isinstance(item, SourceSequenceValue):
            stack.extend(item.items)
        elif isinstance(item, SourceMappingValue):
            for entry in item.entries:
                stack.append(entry.value)
        elif isinstance(item, SourceActual):
            stack.append(item.value)
        elif isinstance(item, GuardedExpressionActual):
            stack.append(item.choice)
        elif isinstance(item, SourceFieldValueChoice):
            for val_alt in item.alternatives:
                stack.append(val_alt.value)
        elif hasattr(item, "choice") and isinstance(getattr(item, "choice"), SourceChoice):
            stack.append(getattr(item, "choice"))
        elif hasattr(item, "expression_node") and isinstance(getattr(item, "expression_node"), NodeID):
            stack.append(SourceChild(getattr(item, "expression_node")))
    return False
_STR_TO_FIELD_NAME: dict[str, SourceFieldName] = {m.value: m for m in SourceFieldName}


def source_field(node: SourceNode, field_name: str) -> tuple[SourceSyntaxValue, ...]:
    """Return the items sequence for a named field on a SourceNode."""
    str_match: tuple[SourceSyntaxValue, ...] | None = None
    name_match: tuple[SourceSyntaxValue, ...] | None = None
    target_enum = _STR_TO_FIELD_NAME.get(field_name)
    for fld in node.fields:
        fk = fld.field_key
        if fk:
            last = fk[-1]
            if last == field_name:
                return fld.items
            if str_match is None and type(last) is not str and str(last) == field_name:
                str_match = fld.items
        if name_match is None and fld.name is target_enum:
            name_match = fld.items
    if str_match is not None:
        return str_match
    return () if name_match is None else name_match


def is_assignment_shaped_data_stmt(node: SourceNode) -> bool:
    """Return True when a ``DataStmt`` node encodes an executable assignment misparsed as DATA."""
    tgt_items = source_field(node, "targets")
    val_items = source_field(node, "values")
    return (
        len(tgt_items) == 3
        and isinstance(tgt_items[0], SourceChild)
        and isinstance(tgt_items[1], NoSourceValue)
        and isinstance(tgt_items[2], SourceChild)
        and not val_items
    )


def extract_io_stmt_keyword_specs(
    builder: SemanticBuilder,
    node: SourceNode,
    keys: frozenset[str] = frozenset({
        "ACTION", "POSITION", "DELIM", "SIGN", "PAD", "BLANK", "DECIMAL",
    }),
) -> dict[str, tuple[bool, str]]:
    """Recover keyword I/O specifiers from *node*'s logical statement tokens."""
    from bisect import bisect_right

    fid = node.origin.file_id
    anchor = node.origin.source_span.start_line
    if anchor <= 0:
        return {}
    starts, items = builder.text_events_for_file(fid)
    if not items:
        return {}
    pos = bisect_right(starts, anchor) - 1
    if pos < 0:
        return {}

    _IO_HEADS = frozenset({"OPEN", "CLOSE", "READ", "WRITE", "INQUIRE"})

    def _ev_raw_toks(idx: int) -> list[tuple[str, int]]:
        return [
            (t.spelling.strip(), int(t.origin.source_span.start_column))
            for t in items[idx][2]
            if t.spelling.strip()
        ]

    # Walk backward if anchor landed on a continuation line.
    head_idx = pos
    for back in range(pos, max(-1, pos - 25), -1):
        rtoks = _ev_raw_toks(back)
        if not rtoks:
            continue
        is_cont = (rtoks[0][0] == "&") or (rtoks[0][1] == 6 and rtoks[0][0] in ("*", "&", "+"))
        if is_cont:
            head_idx = back
            continue
        head_tok = rtoks[1][0] if (rtoks[0][0].isdigit() and len(rtoks) > 1) else rtoks[0][0]
        if head_tok.upper() in _IO_HEADS or back == pos:
            head_idx = back
            break
        if back < pos:
            break

    # Walk forward assembling tokens across continuations while parentheses balance.
    combined: list[str] = []
    depth = 0
    seen_open_paren = False
    for fwd in range(head_idx, min(len(items), head_idx + 25)):
        rtoks = _ev_raw_toks(fwd)
        if not rtoks:
            continue
        if fwd > head_idx:
            is_cont = (rtoks[0][0] == "&") or (rtoks[0][1] == 6 and rtoks[0][0] in ("*", "&", "+"))
            if is_cont:
                rtoks = rtoks[1:]
            elif not seen_open_paren or depth <= 0:
                break
        if rtoks and rtoks[-1][0] == "&":
            rtoks = rtoks[:-1]
        for tok_s, _col in rtoks:
            if tok_s == ";" and depth == 0:
                break
            combined.append(tok_s)
            if tok_s == "(":
                depth += 1
                seen_open_paren = True
            elif tok_s == ")":
                depth = max(0, depth - 1)
        if seen_open_paren and depth == 0:
            break

    open_idx = -1
    for i, t in enumerate(combined):
        if t.upper() in _IO_HEADS and i + 1 < len(combined) and combined[i + 1] == "(":
            open_idx = i + 1
            break
    if open_idx < 0:
        return {}

    args_toks: list[list[str]] = []
    cur: list[str] = []
    pdepth = 0
    for t in combined[open_idx:]:
        if t == "(":
            pdepth += 1
            if pdepth == 1:
                continue
        elif t == ")":
            pdepth -= 1
            if pdepth == 0:
                if cur:
                    args_toks.append(cur)
                break
        elif t == "," and pdepth == 1:
            if cur:
                args_toks.append(cur)
                cur = []
            continue
        if pdepth >= 1:
            cur.append(t)

    out: dict[str, tuple[bool, str]] = {}
    for part in args_toks:
        if len(part) >= 3 and part[1] == "=" and part[0].upper() in keys:
            k_low = part[0].lower()
            val_part = part[2:]
            if len(val_part) == 1:
                vs = val_part[0]
                if len(vs) >= 2 and vs[0] == "'" and vs[-1] == "'":
                    inner = vs[1:-1].replace("''", "'").replace("\\", "\\\\").replace('"', '\\"')
                    out[k_low] = (True, inner)
                elif len(vs) >= 2 and vs[0] == '"' and vs[-1] == '"':
                    inner = vs[1:-1].replace('""', '"').replace("\\", "\\\\").replace('"', '\\"')
                    out[k_low] = (True, inner)
                elif vs.isidentifier():
                    out[k_low] = (False, vs.lower())
    return out


def source_single_field(node: SourceNode, field_name: str) -> SourceSyntaxValue:
    """Return the single value for a field on a SourceNode, or NoSourceValue."""
    items = source_field(node, field_name)
    if not items:
        return _NO_SOURCE_VALUE
    return items[0]


def source_scalar_str(node: SourceNode, field_name: str, default: str = "") -> str:
    """Return a string scalar or SourceNameSyntax spelling from a SourceNode field."""
    item = source_single_field(node, field_name)
    if isinstance(item, SourceScalarValue) and isinstance(item.value, str):
        return item.value
    if isinstance(item, SourceNameSyntax):
        return item.spelling
    return default


def source_scalar_int(node: SourceNode, field_name: str, default: int = 0) -> int:
    """Return an int scalar from a SourceNode field."""
    item = source_single_field(node, field_name)
    if isinstance(item, SourceScalarValue) and type(item.value) is int:
        return item.value
    return default


def source_scalar_bool(node: SourceNode, field_name: str, default: bool = False) -> bool:
    """Return a bool scalar from a SourceNode field."""
    item = source_single_field(node, field_name)
    if isinstance(item, SourceScalarValue) and isinstance(item.value, bool):
        return item.value
    return default


def source_substring_parts(
    node: SourceNode,
) -> tuple[str | None, NodeID | None, NodeID | None, NodeID | None] | None:
    """Decode a CHARACTER substring SourceNode (ArrayRef range or SubstringRef).

    Returns ``(base_name, base_target_node_id, lo_node_id, hi_node_id)`` when *node*
    represents a substring slice ``parent(lo:hi)``, or ``None`` otherwise.
    """
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    if tag == "SubstringRef":
        base_name = (
            source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        ).strip() or None
        tgt = source_single_field(node, "target")
        base_target_id = tgt.node_id if isinstance(tgt, SourceChild) else None
        st_f = source_single_field(node, "start")
        en_f = source_single_field(node, "end")
        if not (
            isinstance(st_f, (SourceChild, NoSourceValue))
            and isinstance(en_f, (SourceChild, NoSourceValue))
        ):
            return None
        if base_name is None and base_target_id is None:
            return None
        return (
            base_name,
            base_target_id,
            st_f.node_id if isinstance(st_f, SourceChild) else None,
            en_f.node_id if isinstance(en_f, SourceChild) else None,
        )
    if tag == "ArrayRef":
        base_name = (
            source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        ).strip() or None
        if base_name is None:
            return None
        idx_field = source_field(node, "subscripts") or source_field(node, "indices")
        idx_items = (
            idx_field[0].items
            if (len(idx_field) == 1 and isinstance(idx_field[0], SourceSequenceValue))
            else idx_field
        )
        if len(idx_items) == 2 and all(
            isinstance(x, (SourceChild, NoSourceValue)) for x in idx_items
        ):
            lo_item, hi_item = idx_items[0], idx_items[1]
            return (
                base_name,
                None,
                lo_item.node_id if isinstance(lo_item, SourceChild) else None,
                hi_item.node_id if isinstance(hi_item, SourceChild) else None,
            )
        if len(idx_items) == 1 and isinstance(idx_items[0], SourceMappingValue):
            for entry in idx_items[0].entries:
                if (
                    entry.key == "expression"
                    and isinstance(entry.value, SourceSequenceValue)
                    and len(entry.value.items) == 2
                    and all(
                        isinstance(x, (SourceChild, NoSourceValue))
                        for x in entry.value.items
                    )
                ):
                    lo_item, hi_item = entry.value.items[0], entry.value.items[1]
                    return (
                        base_name,
                        None,
                        lo_item.node_id if isinstance(lo_item, SourceChild) else None,
                        hi_item.node_id if isinstance(hi_item, SourceChild) else None,
                    )
        return None
    return None


def flatten_io_group_node_ids(
    items: Sequence[object],
    get_source_node: Callable[[NodeID], SourceNode | None],
    is_const_node: Callable[[NodeID], bool],
) -> list[NodeID]:
    """Flatten parenthesized I/O item groups parsed as non-constant COMPLEX literals."""
    result: list[NodeID] = []

    def _visit(nid: NodeID) -> None:
        sn = get_source_node(nid)
        if sn is not None:
            st = sn.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Literal" and source_scalar_str(sn, "lit_type").strip().upper() in (
                "COMPLEX",
                "DOUBLE_COMPLEX",
            ):
                comp_nodes = [
                    it.node_id for it in source_field(sn, "value") if isinstance(it, SourceChild)
                ]
                if len(comp_nodes) == 2 and not is_const_node(nid):
                    _visit(comp_nodes[0])
                    _visit(comp_nodes[1])
                    return
        result.append(nid)

    for item in items:
        if isinstance(item, SourceChild):
            _visit(item.node_id)
    return result


@dataclass(frozen=True, slots=True)
class SourceDimSpec:
    """Decoded single dimension from a Fortran declaration."""

    lower_node: NodeID | None = None
    upper_node: NodeID | None = None
    lower_scalar: int | str | None = None
    upper_scalar: int | str | None = None
    form_hint: str = "explicit"


@dataclass(frozen=True, slots=True)
class SourceSubscriptSpec:
    """Decoded single subscript or section triplet from an ArrayRef."""

    is_range: bool
    expr_node: NodeID | None = None
    lower_node: NodeID | None = None
    upper_node: NodeID | None = None
    step_node: NodeID | None = None


def _decode_dim_bound_slot(
    part: object,
    fallback: object | None,
) -> tuple[NodeID | None, int | str | None, str]:
    if isinstance(part, SourceChild):
        return part.node_id, None, "explicit"
    if isinstance(fallback, SourceChild):
        return fallback.node_id, None, "explicit"
    if isinstance(part, SourceScalarValue) and not isinstance(part.value, bool):
        if part.value == ":":
            return None, None, "deferred"
        if part.value == "*":
            return None, None, "assumed_size"
        if part.value == "..":
            return None, None, "assumed_rank"
        if isinstance(part.value, (int, str)):
            return None, part.value, "explicit"
    if isinstance(part, NoSourceValue):
        return None, None, "deferred"
    return None, None, "unsupported"


def _decode_dim_parts(
    parts: tuple[object, ...],
    fb_parts: tuple[object, ...],
) -> SourceDimSpec:
    """Decode one concrete dimension slot's parts into a SourceDimSpec."""
    if not parts:
        return SourceDimSpec(form_hint="unsupported")
    if len(parts) == 1:
        fb0 = fb_parts[0] if len(fb_parts) == 1 else None
        u_node, u_scalar, hint = _decode_dim_bound_slot(parts[0], fb0)
        if hint == "assumed_size":
            return SourceDimSpec(lower_scalar=1, form_hint="assumed_size")
        if hint != "explicit":
            return SourceDimSpec(form_hint=hint)
        return SourceDimSpec(
            lower_scalar=1,
            upper_node=u_node,
            upper_scalar=u_scalar,
            form_hint="explicit",
        )
    if len(parts) == 2:
        p0, p1 = parts[0], parts[1]
        fb0 = fb_parts[0] if len(fb_parts) == 2 else None
        fb1 = fb_parts[1] if len(fb_parts) == 2 else None
        if isinstance(p1, NoSourceValue) or (
            isinstance(p1, SourceScalarValue) and p1.value == ":"
        ):
            l_node, l_scalar, l_hint = _decode_dim_bound_slot(p0, fb0)
            if l_hint == "explicit":
                return SourceDimSpec(
                    lower_node=l_node,
                    lower_scalar=l_scalar,
                    form_hint="assumed_shape",
                )
            return SourceDimSpec(form_hint=l_hint)
        if isinstance(p1, SourceScalarValue) and p1.value == "*":
            l_node, l_scalar, l_hint = _decode_dim_bound_slot(p0, fb0)
            if l_hint == "explicit":
                return SourceDimSpec(
                    lower_node=l_node,
                    lower_scalar=l_scalar,
                    form_hint="assumed_size",
                )
            return SourceDimSpec(form_hint=l_hint)
        l_node, l_scalar, l_hint = _decode_dim_bound_slot(p0, fb0)
        u_node, u_scalar, u_hint = _decode_dim_bound_slot(p1, fb1)
        if l_hint != "explicit":
            return SourceDimSpec(form_hint=l_hint)
        if u_hint != "explicit":
            return SourceDimSpec(form_hint=u_hint)
        return SourceDimSpec(
            lower_node=l_node,
            upper_node=u_node,
            lower_scalar=l_scalar,
            upper_scalar=u_scalar,
            form_hint="explicit",
        )
    return SourceDimSpec(form_hint="unsupported")


def source_decl_dimension_arms(
    builder: SemanticBuilder,
    var_node: SourceNode,
    decl_node: SourceNode | None = None,
) -> tuple[tuple[GuardID, tuple[SourceDimSpec, ...]], ...]:
    """Decode declared array dimensions per guard arm from VariableInfo and/or Declaration."""
    var_dims = source_field(var_node, "dimension")
    decl_dims = source_field(decl_node, "dimension") if decl_node is not None else ()
    raw_dims = var_dims if var_dims else decl_dims
    owner_node = var_node if var_dims else decl_node
    if not raw_dims or owner_node is None:
        return ()
    use_decl_fallback = (
        bool(var_dims)
        and len(var_dims) == len(decl_dims)
    )
    arena = builder.guard_arena()
    prog_idx = builder.node_program_index(owner_node.node_id)
    decl_prog_idx = builder.node_program_index(decl_node.node_id) if decl_node is not None else prog_idx
    owner_guard = builder.node_guard(owner_node.node_id)
    prune_owner = arena.satisfiable(owner_guard) is not Proof.NO

    def _is_live(g: GuardID) -> bool:
        return arena.satisfiable(arena.and_(owner_guard, g) if prune_owner else g) is not Proof.NO

    def _expand_choice_value(
        val: object,
        p_idx: int,
        active_g: GuardID,
    ) -> list[tuple[GuardID, object]]:
        if isinstance(val, SourceChoice):
            out: list[tuple[GuardID, object]] = []
            for alt in val.alternatives:
                inter = arena.and_(active_g, builder.remap_guard(alt.guard, p_idx))
                if not _is_live(inter):
                    continue
                if len(alt.items) == 1:
                    out.extend(_expand_choice_value(alt.items[0], p_idx, inter))
                else:
                    out.append((inter, alt.items))
            return out
        return [(active_g, val)]

    def _expand_dim_item(
        item: object,
        fb_raw: object | None,
        active_g: GuardID,
    ) -> list[tuple[GuardID, tuple[SourceDimSpec, ...]]]:
        out: list[tuple[GuardID, tuple[SourceDimSpec, ...]]] = []
        for item_g, concrete_item in _expand_choice_value(item, prog_idx, active_g):
            if isinstance(concrete_item, tuple):
                if not concrete_item:
                    out.append((item_g, (SourceDimSpec(form_hint="unsupported"),)))
                    continue
                sub_combos: list[tuple[GuardID, tuple[SourceDimSpec, ...]]] = [(item_g, ())]
                for sub in concrete_item:
                    sub_arms = _expand_dim_item(sub, None, item_g)
                    next_sub: list[tuple[GuardID, tuple[SourceDimSpec, ...]]] = []
                    for cg, cur_specs in sub_combos:
                        for sg, s_specs in sub_arms:
                            ig = arena.and_(cg, sg)
                            if _is_live(ig):
                                next_sub.append((ig, (*cur_specs, *s_specs)))
                    sub_combos = next_sub
                    if not sub_combos:
                        break
                out.extend(sub_combos)
                continue
            parts = concrete_item.items if isinstance(concrete_item, SourceSequenceValue) else (concrete_item,)
            fb_parts = (
                fb_raw.items
                if isinstance(fb_raw, SourceSequenceValue)
                else ((fb_raw,) if fb_raw is not None else ())
            )
            if not parts:
                out.append((item_g, (SourceDimSpec(form_hint="unsupported"),)))
                continue
            part_combos: list[tuple[GuardID, tuple[object, ...], tuple[object, ...]]] = [
                (item_g, (), ())
            ]
            for p_idx_slot, part in enumerate(parts):
                fb_p = fb_parts[p_idx_slot] if len(fb_parts) == len(parts) else None
                expanded_parts = _expand_choice_value(part, prog_idx, item_g)
                if isinstance(fb_p, SourceChoice):
                    expanded_fbs = _expand_choice_value(fb_p, decl_prog_idx, item_g)
                else:
                    expanded_fbs = [(item_g, fb_p)]
                next_parts: list[tuple[GuardID, tuple[object, ...], tuple[object, ...]]] = []
                for pg, acc_p, acc_fb in part_combos:
                    for ep_g, ep_val in expanded_parts:
                        for ef_g, ef_val in expanded_fbs:
                            ig = arena.and_(pg, ep_g, ef_g)
                            if _is_live(ig):
                                next_parts.append((ig, (*acc_p, ep_val), (*acc_fb, ef_val)))
                part_combos = next_parts
                if not part_combos:
                    break
            for pg, c_parts, c_fb_parts in part_combos:
                out.append((pg, (_decode_dim_parts(c_parts, c_fb_parts),)))
        return out

    combos: list[tuple[GuardID, tuple[SourceDimSpec, ...]]] = [(arena.true(), ())]
    for idx, item in enumerate(raw_dims):
        fb_raw = decl_dims[idx] if (use_decl_fallback and idx < len(decl_dims)) else None
        dim_arms = _expand_dim_item(item, fb_raw, arena.true())
        next_combos: list[tuple[GuardID, tuple[SourceDimSpec, ...]]] = []
        for cg, cur_specs in combos:
            for dg, d_specs in dim_arms:
                ig = arena.and_(cg, dg)
                if _is_live(ig):
                    next_combos.append((ig, (*cur_specs, *d_specs)))
        combos = next_combos
        if not combos:
            break
    return tuple(combos)


def source_char_len_selector_arms(
    builder: SemanticBuilder,
    selector: SourceTypeSelectorSyntax,
    owner_node_id: NodeID,
) -> tuple[tuple[GuardID, object], ...]:
    """Expand a CHARACTER length selector into per-guard written LEN port items.

    A guarded preprocessor macro at the length position reaches the source
    layer as a ``SourceChoice`` whose alternatives spell the build-supplied
    macro operand and its source-expanded sibling value.  The alternative's
    guard is the guard under which that written length applies, so a consumer
    must collect one declaration arm per returned choice rather than pick one
    spelling.  Nested choices inside an expression node stay inside that node:
    the constant evaluator walks them under the same guard, so only a choice
    that owns the LEN port itself is expanded here.
    """
    arena = builder.guard_arena()
    prog_idx = builder.node_program_index(owner_node_id)
    owner_guard = builder.node_guard(owner_node_id)
    expr = selector.expression
    length_port = (
        expr.items[0]
        if isinstance(expr, SourceSequenceValue) and expr.items
        else expr
    )

    def _live(g: GuardID) -> bool:
        return arena.satisfiable(arena.and_(owner_guard, g)) is not Proof.NO

    out: list[tuple[GuardID, object]] = []

    def _expand(val: object, active_g: GuardID) -> None:
        if isinstance(val, SourceChoice):
            for alt in val.alternatives:
                child = next(
                    (it for it in alt.items if isinstance(it, SourceChild)), None
                )
                if child is not None and builder.has_source_node(child.node_id):
                    arm_g = builder.node_guard(child.node_id)
                else:
                    arm_g = builder.remap_guard(alt.guard, prog_idx)
                inter = arena.and_(active_g, arm_g)
                if not _live(inter):
                    continue
                if len(alt.items) == 1:
                    _expand(alt.items[0], inter)
                else:
                    out.append((inter, alt.items))
            return
        out.append((active_g, val))

    _expand(length_port, arena.true())
    if not out:
        return ((arena.true(), length_port),)
    return tuple(out)


def _decode_triplet_items(
    items: tuple[SourceSyntaxValue, ...],
) -> SourceSubscriptSpec | None:
    if len(items) not in (2, 3) or not all(
        isinstance(sub, (SourceChild, NoSourceValue)) for sub in items
    ):
        return None
    lo = items[0].node_id if isinstance(items[0], SourceChild) else None
    hi = items[1].node_id if isinstance(items[1], SourceChild) else None
    step = items[2].node_id if (len(items) == 3 and isinstance(items[2], SourceChild)) else None
    return SourceSubscriptSpec(
        is_range=True,
        lower_node=lo,
        upper_node=hi,
        step_node=step,
    )


def source_array_subscripts(
    node: SourceNode,
) -> tuple[str | None, tuple[SourceSubscriptSpec, ...]] | None:
    """Decode an ArrayRef or MemberArrayRef SourceNode into (base_name, subscript_specs)."""
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    if tag not in ("ArrayRef", "MemberArrayRef"):
        return None
    base_name = (
        source_scalar_str(node, "name")
        or source_scalar_str(node, "base_name")
        or (source_scalar_str(node, "member") if tag == "MemberArrayRef" else "")
    ).strip() or None
    if base_name is None:
        return None
    idx_field = source_field(node, "indices")
    if (
        len(idx_field) == 1
        and isinstance(idx_field[0], SourceSequenceValue)
        and (
            tag == "MemberArrayRef"
            or (
                idx_field[0].items
                and all(isinstance(it, SourceMappingValue) for it in idx_field[0].items)
            )
        )
    ):
        raw_items = idx_field[0].items
    else:
        raw_items = idx_field
    specs: list[SourceSubscriptSpec] = []
    for item in raw_items:
        if isinstance(item, SourceChild):
            specs.append(SourceSubscriptSpec(is_range=False, expr_node=item.node_id))
        elif isinstance(item, SourceSequenceValue):
            tri = _decode_triplet_items(item.items)
            if tri is None:
                return None
            specs.append(tri)
        elif isinstance(item, SourceMappingValue):
            expr_val = next(
                (entry.value for entry in item.entries if entry.key == "expression"),
                None,
            )
            if isinstance(expr_val, SourceChild):
                specs.append(SourceSubscriptSpec(is_range=False, expr_node=expr_val.node_id))
            elif isinstance(expr_val, SourceSequenceValue):
                tri = _decode_triplet_items(expr_val.items)
                if tri is None:
                    return None
                specs.append(tri)
            else:
                return None
        else:
            return None
    return base_name, tuple(specs)


def source_implied_do_parts(
    node: SourceNode,
) -> tuple[str, NodeID, NodeID, NodeID, NodeID | None] | None:
    """Decode a native or ast ImpliedDo into (var_name, body, start, end, step)."""
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    if tag != "ImpliedDo":
        return None
    var_name = source_scalar_str(node, "var").strip()
    body_f = source_single_field(node, "body")
    start_f = source_single_field(node, "start")
    end_f = source_single_field(node, "end")
    step_f = source_single_field(node, "step")
    if (
        not var_name
        or not isinstance(body_f, SourceChild)
        or not isinstance(start_f, SourceChild)
        or not isinstance(end_f, SourceChild)
    ):
        return None
    step_id = step_f.node_id if isinstance(step_f, SourceChild) else None
    return var_name, body_f.node_id, start_f.node_id, end_f.node_id, step_id


def source_implied_do_all_parts(
    node: SourceNode,
) -> tuple[str, tuple[NodeID, ...], NodeID, NodeID, NodeID | None] | None:
    """Decode a native or ast ImpliedDo into (var_name, body_ids, start, end, step)."""
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    if tag != "ImpliedDo":
        return None
    var_name = source_scalar_str(node, "var").strip()
    body_ids = tuple(item.node_id for item in source_field(node, "body") if isinstance(item, SourceChild))
    start_f = source_single_field(node, "start")
    end_f = source_single_field(node, "end")
    step_f = source_single_field(node, "step")
    if (
        not var_name
        or not body_ids
        or not isinstance(start_f, SourceChild)
        or not isinstance(end_f, SourceChild)
    ):
        return None
    step_id = step_f.node_id if isinstance(step_f, SourceChild) else None
    return var_name, body_ids, start_f.node_id, end_f.node_id, step_id


_TRUE_GUARD = GuardArena.true()
_FALSE_GUARD = GuardArena.false()
_TRUE_NO_SHAPE_GV: GuardedValue[ShapeState] = GuardedValue(
    domain=_TRUE_GUARD,
    cases=(GuardedCase(_TRUE_GUARD, _NO_SHAPE, ()),),
    missing=_FALSE_GUARD,
    conflict=_FALSE_GUARD,
    unknown=_FALSE_GUARD,
    evidence=(),
)
_TRUE_RESOLVED_EVIDENCE: dict[CoverageEvidenceKind, tuple[CoverageEvidence, ...]] = {
    k: (CoverageEvidence(
        kind=k,
        claim=CoverageClaim.DOMAIN_COVERED_BY_CASES,
        domain=_TRUE_GUARD,
        covered_domain=_TRUE_GUARD,
        input_ids=(),
        result=CoverageState.RESOLVED,
    ),)
    for k in CoverageEvidenceKind
}


def _coalesce_hir_cases(
    arena: GuardArena,
    cases: tuple[GuardedCase[_T], ...],
) -> tuple[GuardedCase[_T], ...]:
    """Merge GuardedCase entries with identical values (type-strict to keep bool/int distinct)."""
    groups: list[tuple[_T, list[GuardID], list[OriginID]]] = []
    by_key: dict[tuple[type[object], object], int] = {}
    for c in cases:
        val = c.value
        idx: int | None = None
        try:
            key: tuple[type[object], object] | None = (type(val), val)
            hash(key)
        except TypeError:
            key = None
        if key is not None:
            idx = by_key.get(key)
        else:
            for i, (gv, _gs, _ps) in enumerate(groups):
                if type(gv) is type(val) and gv == val:
                    idx = i
                    break
        if idx is None:
            idx = len(groups)
            groups.append((val, [c.guard], list(c.provenance)))
            if key is not None:
                by_key[key] = idx
        else:
            groups[idx][1].append(c.guard)
            groups[idx][2].extend(c.provenance)
    if len(groups) == len(cases):
        return cases
    return tuple(
        GuardedCase(
            gs[0] if len(gs) == 1 else arena.or_(*gs),
            val,
            tuple(dict.fromkeys(ps)),
        )
        for val, gs, ps in groups
    )


def make_guarded_value(
    arena: GuardArena,
    domain: GuardID,
    cases: tuple[GuardedCase[_T], ...],
    *,
    kind: CoverageEvidenceKind = CoverageEvidenceKind.PROOF,
    input_ids: tuple[CoverageInput, ...] = (),
) -> GuardedValue[_T]:
    """Construct a GuardedValue with exact GuardArena coverage and conflict fields."""
    if len(cases) > 1:
        cases = _coalesce_hir_cases(arena, cases)
        if (
            len(cases) == 1
            and cases[0].guard != domain
            and arena.implies(domain, cases[0].guard) is Proof.YES
            and arena.implies(cases[0].guard, domain) is Proof.YES
        ):
            cases = (GuardedCase(domain, cases[0].value, cases[0].provenance),)
    if len(cases) == 1 and cases[0].guard == domain:
        ev_tuple = (
            _TRUE_RESOLVED_EVIDENCE.get(kind)
            if domain == _TRUE_GUARD and not input_ids
            else None
        )
        if ev_tuple is None:
            ev_tuple = (
                CoverageEvidence(
                    kind=kind,
                    claim=CoverageClaim.DOMAIN_COVERED_BY_CASES,
                    domain=domain,
                    covered_domain=domain,
                    input_ids=input_ids,
                    result=CoverageState.RESOLVED,
                ),
            )
        return GuardedValue(
            domain=domain,
            cases=cases,
            missing=_FALSE_GUARD,
            conflict=_FALSE_GUARD,
            unknown=_FALSE_GUARD,
            evidence=ev_tuple,
        )
    covered = arena.or_(*(case.guard for case in cases)) if cases else arena.false()
    missing_raw = arena.and_(domain, arena.not_(covered))
    missing = (
        arena.false()
        if covered == domain
        else missing_raw
        if arena.satisfiable(missing_raw) is not Proof.NO
        else arena.false()
    )
    conflict_terms: list[GuardID] = []
    for idx, c1 in enumerate(cases):
        for c2 in cases[idx + 1:]:
            if c1.value == c2.value:
                continue
            inter = arena.and_(domain, c1.guard, c2.guard)
            if arena.satisfiable(inter) is not Proof.NO:
                conflict_terms.append(inter)
    conflict = arena.or_(*conflict_terms) if conflict_terms else arena.false()
    unknown = arena.false()
    if conflict != arena.false():
        state = CoverageState.CONFLICT
    elif missing != arena.false():
        state = CoverageState.MISSING
    else:
        state = CoverageState.RESOLVED
    evidence = (
        CoverageEvidence(
            kind=kind,
            claim=CoverageClaim.DOMAIN_COVERED_BY_CASES,
            domain=domain,
            covered_domain=arena.and_(domain, covered),
            input_ids=input_ids,
            result=state,
        ),
    )
    return GuardedValue(
        domain=domain,
        cases=cases,
        missing=missing,
        conflict=conflict,
        unknown=unknown,
        evidence=evidence,
    )


def source_dummy_arguments(
    unit_node: SourceNode,
) -> tuple[tuple[tuple[NodeID, str, bool], ...], bool]:
    """Decode procedure header dummy arguments from SourceDummyArgument items."""
    dummies: list[tuple[NodeID, str, bool]] = []
    has_guarded_choice = False
    for item in source_field(unit_node, "params"):
        if isinstance(item, SourceFieldValueChoice):
            has_guarded_choice = True
            continue
        if isinstance(item, SourceDummyArgument) and isinstance(item.value, SourceMappingValue):
            entries = {
                entry.key: entry.value
                for entry in item.value.entries
                if isinstance(entry, SourceMappingEntry)
            }
            arg_type_val = entries.get("type")
            arg_type = (
                str(arg_type_val.value).strip().lower()
                if isinstance(arg_type_val, SourceScalarValue)
                else ""
            )
            if arg_type == "alt_return":
                dummies.append((item.node_id, "*", True))
                continue
            name_val = entries.get("name")
            if isinstance(name_val, SourceScalarValue) and isinstance(name_val.value, str):
                raw_name = name_val.value.strip()
                if raw_name:
                    dummies.append((item.node_id, raw_name, False))
    return tuple(dummies), has_guarded_choice


@dataclass(frozen=True, slots=True)
class CollectedEntryRecord:
    """One ENTRY statement collected inside a SUBROUTINE or FUNCTION unit."""

    name: str
    proc_entity_id: EntityID
    node_id: NodeID
    body_pos: int
    dummy_names: tuple[str, ...]
    dummy_node_ids: tuple[NodeID, ...]
    alt_return_count: int
    result_name: str
    guard: GuardID


@dataclass(frozen=True, slots=True)
class ProcedureActualType:
    """Lightweight marker used only during generic/TBP overload matching for procedure actuals."""

    name: str = ""


@dataclass(frozen=True, slots=True)
class CollectedInterfaceProcedure:
    """One explicit or abstract procedure signature inside an InterfaceBlock."""

    scope_id: ScopeID
    node_id: NodeID
    proc_name: str
    is_module_procedure: bool
    bind_c_name: str
    return_type: str
    result_name: str
    param_names: tuple[str, ...]
    param_types: dict[str, str]
    param_ranks: dict[str, int]
    param_lengths: dict[str, int]
    param_dims: dict[str, tuple[str, ...]]
    param_attrs: dict[str, tuple[str, ...]]
    bind_c_params: tuple[tuple[str, str, bool], ...]
    bind_c_result: str
    guard: GuardID
    is_bind_c: bool = False
    bind_c_name_expr_node: NodeID | None = None
    result_dims: tuple[str, ...] = ()
    result_attrs: tuple[str, ...] = ()
    is_elemental: bool = False
    return_length: int = 0
    result_char_len_expr: str = ""
    uses: tuple[tuple[str, bool, tuple[tuple[str, str], ...]], ...] = ()


@dataclass(frozen=True, slots=True)
class CollectedTypeMemberRecord:
    """Collected component of a derived type or VAX STRUCTURE before semantic solving."""

    entity_id: EntityID
    name: str
    raw_name: str
    node_id: NodeID
    guard: GuardID
    var_type: str
    kind_value: int
    kind_name: str
    kind_selector_node: NodeID | None
    kind_selector_token: str
    char_len_value: int
    char_len_name: str
    char_len_inquiry: str
    char_len_expr_node: NodeID | None
    char_len_assumed: bool
    dim_specs: tuple[SourceDimSpec, ...]
    initializer_node: NodeID | None
    is_pointer: bool = False
    is_allocatable: bool = False
    is_polymorphic: bool = False
    nopass: bool = False
    pass_arg: str = ""
    char_len_deferred: bool = False
    is_procedure: bool = False
    procedure_interface: str = ""
    origin: OriginID | None = None


@dataclass(frozen=True, slots=True)
class CollectedTypeBindingRecord:
    """Collected type-bound procedure or generic binding before semantic solving."""

    name: str
    target: str
    nopass: bool
    pass_arg: str
    generics: tuple[str, ...]
    deferred: bool
    non_overridable: bool
    iface: str
    guard: GuardID
    origin: OriginID
    generic_guards: tuple[tuple[str, GuardID], ...] = ()


@dataclass(frozen=True, slots=True)
class CollectedDerivedTypeRecord:
    """Collected derived TYPE or VAX STRUCTURE definition before semantic solving."""

    type_id: TypeID
    entity_id: EntityID
    scope_id: ScopeID
    name: str
    raw_name: str
    node_id: NodeID
    guard: GuardID
    is_sequence: bool
    extends_name: str
    access: str
    members: tuple[CollectedTypeMemberRecord, ...]
    origin: OriginID
    bindings: tuple[CollectedTypeBindingRecord, ...] = ()
    finals: tuple[str, ...] = ()
    guarded_finals: tuple[tuple[str, GuardID, OriginID], ...] = ()


def normalize_derived_type_spelling(raw_type: str) -> str:
    """Normalize TYPE(...) / CLASS(...) / RECORD /name/ spellings."""
    text = raw_type.strip()
    upper = text.upper()
    if upper.startswith("RECORD"):
        rest = text[6:].strip()
        if rest.startswith("/") and rest.endswith("/") and len(rest) >= 2:
            return f"TYPE({rest[1:-1].strip()})"
    if upper.startswith("TYPE(") and text.endswith(")"):
        return f"TYPE({text[5:-1].strip()})"
    if upper.startswith("CLASS(") and text.endswith(")"):
        return f"CLASS({text[6:-1].strip()})"
    return upper


@dataclass(frozen=True, slots=True)
class CollectedInterfaceRecord:
    """One INTERFACE / ABSTRACT INTERFACE / generic INTERFACE block."""

    scope_id: ScopeID
    node_id: NodeID
    generic_name: str
    procedures: tuple[str, ...]
    module_procedures: tuple[str, ...]
    entries: tuple[CollectedInterfaceProcedure, ...]
    guard: GuardID
    origin: OriginID
    is_abstract: bool = False


@dataclass(frozen=True, slots=True)
class CollectedUnitRecord:
    """Collected top-level program unit before semantic solving."""

    program_index: int
    file_id: FileID
    unit_node_id: NodeID
    unit_scope: ScopeID
    name: str
    unit_kind: str = "Program"
    proc_entity_id: EntityID | None = None
    dummy_names: tuple[str, ...] = ()
    dummy_node_ids: tuple[NodeID, ...] = ()
    result_name: str = ""
    has_explicit_result_clause: bool = False
    prefix_return_type: str = ""
    prefix_return_kind: int = 0
    prefix_return_kind_name: str = ""
    prefix_return_kind_node: NodeID | None = None
    prefix_return_len: int = 0
    prefix_return_len_node: NodeID | None = None
    prefix_return_len_is_assumed: bool = False
    is_pure: bool = False
    is_recursive: bool = False
    alt_return_count: int = 0
    parent_scope: ScopeID | None = None
    enclosing_module_name: str = ""
    ancestor_module_name: str = ""
    parent_submodule_name: str = ""
    is_module_procedure: bool = False
    is_internal_procedure: bool = False
    is_separate_module_procedure: bool = False
    is_bind_c: bool = False
    bind_c_name: str = ""
    bind_c_name_expr_node: NodeID | None = None
    is_elemental: bool = False
    entries: tuple[CollectedEntryRecord, ...] = ()


@dataclass(frozen=True, slots=True)
class CollectedImplicitRule:
    """One guarded IMPLICIT letter rule collected for a unit scope."""

    scope_id: ScopeID
    letter: str
    guard: GuardID
    var_type: str
    kind_or_len: int
    length_name: str = ""
    length_inquiry: bool = False
    length_expr_node: NodeID | None = None
    kind_name: str = ""
    kind_expr_node: NodeID | None = None
    origin: OriginID | None = None

    def to_decl_type_fields(self) -> tuple[str, int, int, str, bool, NodeID | None, bool]:
        """Return ``(var_type, kind_value, char_len_value, char_len_name, char_len_inquiry, char_len_expr_node, char_len_is_assumed)``."""
        vt_raw = self.var_type.strip().upper()
        is_char = vt_raw == "CHARACTER"
        r_vtype = "INTEGER" if vt_raw == "BYTE" else vt_raw
        r_kind = (
            self.kind_or_len
            if (not is_char and self.kind_or_len > 0)
            else (1 if vt_raw == "BYTE" else 0)
        )
        is_assumed_char = (
            is_char
            and self.kind_or_len == -1
            and not self.length_name
            and self.length_expr_node is None
        )
        r_clen = (
            self.kind_or_len
            if (is_char and self.kind_or_len > 0)
            else (
                0
                if (is_assumed_char or self.length_name or self.length_expr_node is not None)
                else (1 if is_char else 0)
            )
        )
        return (
            r_vtype,
            r_kind,
            r_clen,
            self.length_name,
            self.length_inquiry,
            self.length_expr_node,
            is_assumed_char,
        )


@dataclass(frozen=True, slots=True)
class CollectedDeclArm:
    """One guarded declaration arm collected for a variable or PARAMETER."""

    entity_id: EntityID
    scope_id: ScopeID
    var_name: str
    guard: GuardID
    var_type: str
    kind_value: int
    kind_name: str
    kind_selector_node: NodeID | None
    kind_selector_token: str
    is_parameter: bool
    initializer_node: NodeID | None
    decl_node_id: NodeID
    origin: OriginID
    char_len_value: int = 0
    char_len_name: str = ""
    char_len_inquiry: bool = False
    char_len_expr_node: NodeID | None = None
    char_len_is_assumed: bool = False
    dim_specs: tuple[SourceDimSpec, ...] = ()
    intent: str = ""
    is_optional: bool = False
    is_value: bool = False
    is_attr_only: bool = False
    is_from_function_header: bool = False
    is_external: bool = False
    is_intrinsic: bool = False
    is_procedure: bool = False
    procedure_interface: str = ""
    is_pointer: bool = False
    is_allocatable: bool = False
    is_target: bool = False
    is_contiguous: bool = False
    char_len_deferred: bool = False
    is_save: bool = False
    #: When this PARAMETER arm's initializer came from a preprocessor macro
    #: expansion choice, the macro's name and whether this arm is the
    #: externally-supplied ("defined by the build") side.  Lowering emits the
    #: arm under a synthesized ``#ifdef <name>`` / ``#else`` so the C++
    #: preprocessor selects the same arm the Fortran build does.  Empty name
    #: for an ordinary arm.
    macro_arm_name: str = ""
    macro_arm_external: bool = False


@dataclass(frozen=True, slots=True)
class CollectedSaveStmtRecord:
    """One standalone SAVE statement collected in a scope."""

    scope_id: ScopeID
    node_id: NodeID
    var_names: tuple[str, ...]
    common_names: tuple[str, ...]
    is_bare: bool
    guard: GuardID
    origin: OriginID


@dataclass(frozen=True, slots=True)
class CollectedDataStmtRecord:
    """One DATA statement collected in a scope."""

    scope_id: ScopeID
    node_id: NodeID
    guard: GuardID
    origin: OriginID


@dataclass(frozen=True, slots=True)
class CollectedCommonBlockRecord:
    """One COMMON block declaration statement collected in a scope."""

    block_name: str
    scope_id: ScopeID
    node_id: NodeID
    member_names: tuple[str, ...]
    member_nodes: tuple[NodeID, ...]
    guard: GuardID
    origin: OriginID


@dataclass(frozen=True, slots=True)
class CollectedEquivalenceItem:
    """One variable/array-element/substring designator in an EQUIVALENCE group."""

    var_name: str
    index_values: tuple[int | NodeID, ...]
    substr_start: int | NodeID | None
    substr_end: int | NodeID | None


@dataclass(frozen=True, slots=True)
class CollectedEquivalenceGroupRecord:
    """One parenthesized EQUIVALENCE group collected in a scope."""

    scope_id: ScopeID
    node_id: NodeID
    group_ordinal: int
    items: tuple[CollectedEquivalenceItem, ...]
    guard: GuardID
    origin: OriginID


@dataclass(frozen=True, slots=True)
class CollectedCrayPointerRecord:
    """One Cray POINTER(ptr, pointee) pair collected in a scope."""

    scope_id: ScopeID
    node_id: NodeID
    pointer_name: str
    pointee_name: str
    dim_specs: tuple[SourceDimSpec, ...]
    guard: GuardID
    origin: OriginID


@dataclass(frozen=True, slots=True)
class CollectedFormatRecord:
    """One FORMAT statement collected in a scope."""

    scope_id: ScopeID
    node_id: NodeID
    label: int
    format_string: str
    guard: GuardID
    origin: OriginID


@dataclass(frozen=True, slots=True)
class CollectedNamelistRecord:
    """One NAMELIST /group/ var1, ... declaration collected in a scope."""

    scope_id: ScopeID
    node_id: NodeID
    group_name: str
    member_names: tuple[str, ...]
    guard: GuardID
    origin: OriginID


def unwrap_percent_val_node(
    builder: SemanticBuilder,
    node_id: NodeID,
    guard: GuardID,
) -> NodeID | None:
    """Return inner actual expression NodeID if *node_id* is a `%VAL(expr)` call parsed as `val(expr)`."""
    if not builder.has_source_node(node_id):
        return None
    sn = builder.source_node(node_id)
    if sn.syntax_class is not SourceSyntaxClass.FUNCTIONCALL:
        return None
    fn_name = (source_scalar_str(sn, "name") or source_scalar_str(sn, "base_name")).strip().lower()
    if fn_name != "val":
        return None
    act_nodes: list[NodeID] = []
    for item in source_field(sn, "actuals"):
        if isinstance(item, SourceActual):
            if not isinstance(item.keyword, NoActualKeyword):
                return None
            act_nodes.extend(source_actual_nodes(item))
        elif isinstance(item, SourceSequenceValue):
            for sub in item.items:
                if isinstance(sub, SourceActual):
                    if not isinstance(sub.keyword, NoActualKeyword):
                        return None
                    act_nodes.extend(source_actual_nodes(sub))
    if len(act_nodes) != 1:
        return None
    span = sn.origin.source_span
    arena = builder.guard_arena()
    for prog_idx, sp in enumerate(builder.source_programs()):
        for sf in sp.files:
            if sf.file_id != sn.origin.file_id:
                continue
            for ev in sf.events:
                if not isinstance(ev.payload, SourceTextEvent):
                    continue
                ev_g = builder.remap_guard(ev.guard, prog_idx)
                if arena.satisfiable(arena.and_(guard, ev_g)) is Proof.NO:
                    continue
                prev_spelling = ""
                for tok in ev.payload.tokens:
                    sp_str = tok.spelling.strip()
                    if not sp_str:
                        continue
                    tsp = tok.origin.source_span
                    if (
                        tsp.start_line == span.start_line
                        and tsp.start_column == span.start_column
                        and sp_str.lower() == "val"
                    ):
                        if prev_spelling == "%":
                            return act_nodes[0]
                    if tsp.start_line == span.start_line:
                        prev_spelling = sp_str
    return None


def _resolve_iface_use_candidates(
    iface_uses: tuple[tuple[str, bool, tuple[tuple[str, str], ...]], ...],
    target_low: str,
) -> list[tuple[str, str]]:
    """Return ``(module_name, original_name)`` candidates visible via interface-body USE."""
    out: list[tuple[str, str]] = []
    for mod_name, is_only, renames in iface_uses:
        if is_only:
            for local_n, orig_n in renames:
                if local_n == target_low:
                    out.append((mod_name, orig_n))
        else:
            renamed_origs = {orig_n for local_n, orig_n in renames if local_n != orig_n}
            matched = False
            for local_n, orig_n in renames:
                if local_n == target_low:
                    out.append((mod_name, orig_n))
                    matched = True
            if not matched and target_low not in renamed_origs:
                out.append((mod_name, target_low))
    return out


_IFACE_CAT_MAP: dict[str, IntrinsicCategory] = {
    "INTEGER": IntrinsicCategory.INTEGER,
    "REAL": IntrinsicCategory.REAL,
    "DOUBLE PRECISION": IntrinsicCategory.REAL,
    "DOUBLE_PRECISION": IntrinsicCategory.REAL,
    "LOGICAL": IntrinsicCategory.LOGICAL,
    "CHARACTER": IntrinsicCategory.CHARACTER,
    "COMPLEX": IntrinsicCategory.COMPLEX,
    "DOUBLE COMPLEX": IntrinsicCategory.COMPLEX,
    "DOUBLE_COMPLEX": IntrinsicCategory.COMPLEX,
}


def _build_iface_intrinsic_type(
    base: str,
    kind_val: int | None,
    char_len: int,
) -> IntrinsicTypeExpr | None:
    cat = _IFACE_CAT_MAP.get(base)
    if cat is None:
        return None
    if base in ("DOUBLE PRECISION", "DOUBLE_PRECISION", "DOUBLE COMPLEX", "DOUBLE_COMPLEX") and kind_val is None:
        kind_val = 8
    kind_spec = ExplicitKind(IntegerLiteral(kind_val, DefaultKind())) if kind_val is not None else DefaultKind()
    if cat is IntrinsicCategory.CHARACTER:
        if char_len == -2:
            from alforce.hir.semantic_values import DeferredCharacterLength

            clen: Any = DeferredCharacterLength()
        elif char_len == -1:
            clen = AssumedCharacterLength()
        elif char_len > 0:
            clen = ExplicitCharacterLength(IntegerLiteral(char_len, DefaultKind()))
        else:
            clen = DefaultCharacterLength()
        return IntrinsicTypeExpr(cat, kind_spec, clen)
    from alforce.hir.semantic_values import NoCharacterLength
    return IntrinsicTypeExpr(cat, kind_spec, NoCharacterLength())


def _collect_iface_kind_cases(
    inner: str,
    *,
    builder: SemanticBuilder,
    scope_id: ScopeID | None,
    eff_guard: GuardID,
    iface_uses: tuple[tuple[str, bool, tuple[tuple[str, str], ...]], ...],
) -> list[tuple[GuardID, int]]:
    """Resolve an interface kind-parameter name across all satisfiable guard cases."""
    from alforce.intrinsics import intrinsic_module_kind

    arena = builder.guard_arena()
    cases: list[tuple[GuardID, int]] = []
    covered = arena.false()

    def _add(kg: GuardID, kv: int) -> None:
        nonlocal covered
        rem = arena.and_(kg, arena.not_(covered))
        if arena.satisfiable(rem) is not Proof.NO:
            cases.append((rem, kv))
            covered = arena.or_(covered, rem)

    def _collect_from_res(res: Any) -> None:
        for rc in res.cases:
            rc_guard = arena.and_(eff_guard, rc.guard)
            if arena.satisfiable(rc_guard) is Proof.NO:
                continue
            pv = builder.param_value(rc.entity_id)
            found_pv = False
            if pv is not None:
                for pc in pv.cases:
                    if isinstance(pc.value, int) and not isinstance(pc.value, bool):
                        kg = arena.and_(rc_guard, pc.guard)
                        if arena.satisfiable(kg) is not Proof.NO:
                            _add(kg, pc.value)
                            found_pv = True
            if not found_pv:
                im_spec = builder.intrinsic_module_entity(rc.entity_id)
                if (
                    im_spec is not None
                    and (im_spec.is_width_only or im_spec.kind_category == "kind_param")
                    and isinstance(im_spec.const_value, int)
                    and not isinstance(im_spec.const_value, bool)
                ):
                    _add(rc_guard, im_spec.const_value)

    if iface_uses:
        for mod_name, orig_name in _resolve_iface_use_candidates(iface_uses, inner.lower()):
            if mod_name in ("iso_c_binding", "iso_fortran_env"):
                mod_k_u = intrinsic_module_kind(orig_name.upper())
                if mod_k_u is not None:
                    _add(eff_guard, mod_k_u)
                    break
            for mod_scope in builder.module_scopes_by_name(mod_name):
                _collect_from_res(builder.resolve_name_in_scope(mod_scope, orig_name, eff_guard))
            if arena.implies(eff_guard, covered) is Proof.YES:
                break

    if not cases:
        mod_k = intrinsic_module_kind(inner)
        if mod_k is not None:
            _add(eff_guard, mod_k)
        elif scope_id is not None:
            _collect_from_res(builder.resolve_name_in_scope(scope_id, inner.lower(), eff_guard))

    return cases


def interface_type_str_to_expr_cases(
    raw_type: str,
    char_len: int = 0,
    *,
    builder: SemanticBuilder,
    scope_id: ScopeID | None = None,
    guard: GuardID | None = None,
    iface_uses: tuple[tuple[str, bool, tuple[tuple[str, str], ...]], ...] = (),
) -> list[tuple[GuardID, TypeExpr]]:
    """Parse an InterfaceBlock type string into guarded ``(GuardID, TypeExpr)`` cases.

    Unlike ``interface_type_str_to_expr``, this preserves ``#ifdef``-guarded kind
    parameters (e.g. ``REAL(wp)`` under ``REAL32 / REAL64 / REAL128``) instead of
    collapsing to the first satisfiable ``param_value`` case.
    """
    eff_guard = guard if guard is not None else builder.guard_arena().true()
    t = raw_type.strip().upper()
    if not t:
        return []
    if t in ("TYPE(*)", "CLASS(*)") or ((t.startswith("TYPE(") or t.startswith("CLASS(")) and t.endswith(")")):
        single = interface_type_str_to_expr(
            raw_type,
            char_len=char_len,
            builder=builder,
            scope_id=scope_id,
            guard=eff_guard,
            iface_uses=iface_uses,
        )
        return [(eff_guard, single)] if single is not None else []

    kind_val: int | None = None
    inner_name = ""
    base = t
    if "(" in t and t.endswith(")"):
        base_part, inner = t.split("(", 1)
        base = base_part.strip()
        inner = inner[:-1].strip()
        if inner.startswith("KIND="):
            inner = inner[5:].strip()
        elif base == "CHARACTER" and inner == "*":
            char_len = -1
            inner = ""
        elif base == "CHARACTER" and inner == ":":
            char_len = -2
            inner = ""
        elif inner.startswith("LEN=") and base == "CHARACTER":
            len_part = inner[4:].strip()
            if len_part == "*":
                char_len = -1
            elif len_part == ":":
                char_len = -2
            elif len_part.isdigit():
                char_len = int(len_part)
            inner = ""
        if inner.isdigit():
            kind_val = int(inner)
        elif inner:
            inner_name = inner

    if base not in _IFACE_CAT_MAP:
        return []

    if inner_name:
        kind_cases = _collect_iface_kind_cases(
            inner_name,
            builder=builder,
            scope_id=scope_id,
            eff_guard=eff_guard,
            iface_uses=iface_uses,
        )
        if kind_cases:
            out: list[tuple[GuardID, TypeExpr]] = []
            for kg, kv in kind_cases:
                te = _build_iface_intrinsic_type(base, kv, char_len)
                if te is not None:
                    out.append((kg, te))
            return out

    single_i = _build_iface_intrinsic_type(base, kind_val, char_len)
    return [(eff_guard, single_i)] if single_i is not None else []


def interface_type_str_to_expr(
    raw_type: str,
    char_len: int = 0,
    *,
    builder: SemanticBuilder | None = None,
    scope_id: ScopeID | None = None,
    guard: GuardID | None = None,
    iface_uses: tuple[tuple[str, bool, tuple[tuple[str, str], ...]], ...] = (),
) -> TypeExpr | None:
    """Parse an InterfaceBlock type string (e.g. 'INTEGER', 'REAL(8)', 'TYPE(C_PTR)') into TypeExpr."""
    t = raw_type.strip().upper()
    if not t:
        return None
    if t == "TYPE(*)":
        return AssumedTypeExpr()
    if t == "CLASS(*)":
        return UnlimitedPolymorphicTypeExpr()
    if (t.startswith("TYPE(") or t.startswith("CLASS(")) and t.endswith(")"):
        is_poly = t.startswith("CLASS(")
        inner_dt = t[6:-1].strip() if is_poly else t[5:-1].strip()
        if builder is not None and scope_id is not None:
            eff_guard = guard if guard is not None else builder.guard_arena().true()
            if iface_uses:
                for mod_name, orig_name in _resolve_iface_use_candidates(iface_uses, inner_dt.lower()):
                    if mod_name == "iso_c_binding" and orig_name in ("c_ptr", "c_funptr"):
                        res_ct = builder.resolve_name_in_scope(scope_id, orig_name, eff_guard)
                        for rc in res_ct.cases:
                            im_ct = builder.intrinsic_module_entity(rc.entity_id)
                            if im_ct is not None and im_ct.kind_category == "intrinsic_type":
                                return DerivedTypeExpr(
                                    type_id=TypeID(
                                        defining_entity=rc.entity_id,
                                        declaration_node=rc.entity_id.declaration_node,
                                    ),
                                    polymorphic=False,
                                    parameters=(),
                                )
                    for mod_scope in builder.module_scopes_by_name(mod_name):
                        dt_rec = builder.resolve_derived_type_in_scope(mod_scope, orig_name, eff_guard)
                        if dt_rec is not None:
                            return DerivedTypeExpr(
                                type_id=dt_rec.type_id,
                                polymorphic=is_poly,
                                parameters=(),
                            )
            if inner_dt in ("C_PTR", "C_FUNPTR"):
                res_ct = builder.resolve_name_in_scope(scope_id, inner_dt.lower(), eff_guard)
                for rc in res_ct.cases:
                    im_ct = builder.intrinsic_module_entity(rc.entity_id)
                    if im_ct is not None and im_ct.kind_category == "intrinsic_type":
                        return DerivedTypeExpr(
                            type_id=TypeID(
                                defining_entity=rc.entity_id,
                                declaration_node=rc.entity_id.declaration_node,
                            ),
                            polymorphic=False,
                            parameters=(),
                        )
            dt_rec = builder.resolve_derived_type_in_scope(scope_id, inner_dt, eff_guard)
            if dt_rec is not None:
                return DerivedTypeExpr(
                    type_id=dt_rec.type_id,
                    polymorphic=is_poly,
                    parameters=(),
                )
        return None
    if builder is not None:
        cases = interface_type_str_to_expr_cases(
            raw_type,
            char_len=char_len,
            builder=builder,
            scope_id=scope_id,
            guard=guard,
            iface_uses=iface_uses,
        )
        return cases[0][1] if cases else None
    kind_val: int | None = None
    base = t
    if "(" in t and t.endswith(")"):
        base_part, inner = t.split("(", 1)
        base = base_part.strip()
        inner = inner[:-1].strip()
        if inner.startswith("KIND="):
            inner = inner[5:].strip()
        elif base == "CHARACTER" and inner == "*":
            char_len = -1
            inner = ""
        elif base == "CHARACTER" and inner == ":":
            char_len = -2
            inner = ""
        elif inner.startswith("LEN=") and base == "CHARACTER":
            len_part = inner[4:].strip()
            if len_part == "*":
                char_len = -1
            elif len_part == ":":
                char_len = -2
            elif len_part.isdigit():
                char_len = int(len_part)
            inner = ""
        if inner.isdigit():
            kind_val = int(inner)
        elif inner:
            from alforce.intrinsics import intrinsic_module_kind

            mod_k = intrinsic_module_kind(inner)
            if mod_k is not None:
                kind_val = mod_k
    return _build_iface_intrinsic_type(base, kind_val, char_len)


@dataclass(frozen=True, slots=True)
class CollectedStmtFuncRecord:
    entity_id: EntityID
    scope_id: ScopeID
    name: str
    guard: GuardID
    stmt_node_id: NodeID
    body_node_id: NodeID
    dummy_names: tuple[str, ...]
    dummy_node_ids: tuple[NodeID, ...]
    dummy_entities: tuple[EntityID, ...]
    origin: OriginID


@dataclass(frozen=True, slots=True)
class CollectedCallRecord:
    node_id: NodeID
    scope_id: ScopeID
    guard: GuardID
    callee_name: str
    is_subroutine_call: bool
    origin: OriginID


@dataclass(frozen=True, slots=True)
class CollectedRefRecord:
    """One collected identifier reference site in a unit."""

    reference_id: ReferenceID
    scope_id: ScopeID
    node_id: NodeID
    name: str
    guard: GuardID
    origin: OriginID
    is_write: bool
    is_pointer_assoc: bool = False


@dataclass(frozen=True, slots=True)
class SolvedExprFact:
    """Solved type, rank, and optional constant value for an expression node."""

    node_id: NodeID
    guard: GuardID
    type_expr: TypeExpr | None
    const_value: SemanticConstValue | None = None
    rank: int = 0
    guarded_type: GuardedValue[TypeExpr] | None = None
    guarded_rank: GuardedValue[int] | None = None
    guarded_shape: GuardedValue[ShapeState] | None = None
    guarded_constant: GuardedValue[SemanticConstValue] | None = None


@dataclass(frozen=True, slots=True)
class WritePlanRecord:
    """Lowerable print/write operation plan anchored to a statement node."""

    plan_id: PlanID
    stmt_node_id: NodeID
    guard: GuardID
    unit: str
    fmt: str
    is_list_directed: bool
    item_nodes: tuple[NodeID, ...]
    io_plan: IOPlan


@dataclass(frozen=True, slots=True)
class ResolvedCallOverride:
    """Resolved target procedure & passed-object metadata for type-bound / operator / assignment nodes."""

    node_id: NodeID
    target_unit: CollectedUnitRecord | None
    iface_proc: CollectedInterfaceProcedure | None
    passed_obj_node: NodeID | None
    passed_obj_type: TypeExpr | None
    binding: CollectedTypeBindingRecord | None
    owner_type: CollectedDerivedTypeRecord | None
    arg_nodes: tuple[NodeID, ...]
    keyword_args: tuple[tuple[str | None, NodeID], ...] = ()
    is_dynamic: bool = False
    ppc_member: CollectedTypeMemberRecord | None = None
    ppc_expr_node: NodeID | None = None
    specific_name: str = ""


@dataclass(slots=True)
class SemanticBuilder:
    """Mutable private semantic workspace consumed prior to BoundProgram sealing."""

    compilation_id: CompilationID
    guard_domain: GuardDomainSnapshot
    int_width: int = 4
    real_width: int = 4
    _domain_states: dict[str, DomainState] = field(
        default_factory=lambda: {name: DomainState.OPEN for name in SEMANTIC_DOMAINS}
    )
    _sealed: bool = False
    _cells: dict[CellKey, SemanticCell] = field(default_factory=dict)
    _dependencies: dict[CellKey, dict[CellKey, None]] = field(default_factory=dict)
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
    _save_stmt_records: list[CollectedSaveStmtRecord] = field(default_factory=list)
    _save_stmt_records_by_scope: dict[ScopeID, list[CollectedSaveStmtRecord]] = field(default_factory=dict)
    _data_stmt_records: list[CollectedDataStmtRecord] = field(default_factory=list)
    _data_stmt_records_by_scope: dict[ScopeID, list[CollectedDataStmtRecord]] = field(default_factory=dict)
    _common_blocks: list[CollectedCommonBlockRecord] = field(default_factory=list)
    _common_blocks_by_scope: dict[ScopeID, list[CollectedCommonBlockRecord]] = field(default_factory=dict)
    _equivalence_groups: list[CollectedEquivalenceGroupRecord] = field(default_factory=list)
    _equivalence_groups_by_scope: dict[ScopeID, list[CollectedEquivalenceGroupRecord]] = field(default_factory=dict)
    _cray_pointers: list[CollectedCrayPointerRecord] = field(default_factory=list)
    _cray_pointers_by_scope: dict[ScopeID, list[CollectedCrayPointerRecord]] = field(default_factory=dict)
    _format_records: list[CollectedFormatRecord] = field(default_factory=list)
    _namelist_records: list[CollectedNamelistRecord] = field(default_factory=list)
    _solved_data_actions: dict[EntityID, tuple[GuardedValue[StorageAction], ...]] = field(default_factory=dict)
    _save_evidence: dict[EntityID, tuple[GuardedValue[SaveEvidenceKind], ...]] = field(default_factory=dict)
    _exports: dict[PlanID, ExportPlan] = field(default_factory=dict)
    _call_overrides: dict[NodeID, ResolvedCallOverride] = field(default_factory=dict)
    _stage_tokens: list[StageToken] = field(default_factory=list)
    _unsupported_constructs: list[UnsupportedConstructError] = field(default_factory=list)
    _conflicts: list[BoundConflictError] = field(default_factory=list)
    _unbound_references: list[UnboundReferenceError] = field(default_factory=list)
    _invalid_subdomains: list[InvalidSubdomainRecord] = field(default_factory=list)
    _arena: GuardArena = field(init=False)
    _source_programs: list[SourceProgram] = field(default_factory=list)
    _guard_map: dict[tuple[str, int], GuardID] = field(default_factory=dict)
    _source_nodes: dict[NodeID, tuple[int, SourceNode, GuardID]] = field(default_factory=dict)
    _file_paths: dict[FileID, str] = field(default_factory=dict)
    _file_source_forms: dict[FileID, SourceForm] = field(default_factory=dict)
    _file_compilers: dict[FileID, str] = field(default_factory=dict)
    _arm_directives: dict[ArmID, str] = field(default_factory=dict)
    _macro_operand_origins: set[OriginID] = field(default_factory=set)
    _macro_operand_names: set[str] = field(default_factory=set)
    _end_directives: dict[OriginID, str] = field(default_factory=dict)
    _conditional_groups: dict[OriginID, list[tuple[ArmID, GuardID]]] = field(default_factory=dict)
    _file_macro_directives: dict[FileID, list[tuple[tuple[str, ...], str, str]]] = field(default_factory=dict)
    _units: list[CollectedUnitRecord] = field(default_factory=list)
    _units_by_scope: dict[ScopeID, CollectedUnitRecord] = field(default_factory=dict)
    _module_scopes_cache: dict[str, tuple[ScopeID, ...]] = field(default_factory=dict)
    _units_by_proc_eid: dict[EntityID, CollectedUnitRecord] = field(default_factory=dict)
    _ext_proc_units_by_name: dict[str, list[CollectedUnitRecord]] = field(default_factory=dict)
    _proc_units_by_parent_name: dict[tuple[ScopeID | None, str], list[CollectedUnitRecord]] = field(default_factory=dict)
    _mod_procs_by_mod_and_name: dict[tuple[str, str], CollectedUnitRecord] = field(default_factory=dict)
    _entries_by_eid: dict[EntityID, tuple[CollectedUnitRecord, CollectedEntryRecord]] = field(default_factory=dict)
    _ext_entries_by_name: dict[str, list[tuple[CollectedUnitRecord, CollectedEntryRecord]]] = field(default_factory=dict)
    _file_parent_parts_cache: dict[FileID, tuple[str, ...]] = field(default_factory=dict)
    _stmt_funcs: list[CollectedStmtFuncRecord] = field(default_factory=list)
    _calls: list[CollectedCallRecord] = field(default_factory=list)
    _implicit_none: dict[ScopeID, GuardID] = field(default_factory=dict)
    _implicit_rules: dict[ScopeID, list[CollectedImplicitRule]] = field(default_factory=dict)
    _decl_arms: dict[tuple[ScopeID, str], list[CollectedDeclArm]] = field(default_factory=dict)
    _entity_names: dict[EntityID, str] = field(default_factory=dict)
    _ref_records: list[CollectedRefRecord] = field(default_factory=list)
    _node_ref_ids: dict[NodeID, ReferenceID] = field(default_factory=dict)
    _node_record_ids: dict[NodeID, list[BoundRecordID]] = field(default_factory=dict)
    _solved_exprs: dict[NodeID, SolvedExprFact] = field(default_factory=dict)
    _expr_guarded_types: dict[NodeID, GuardedValue[TypeExpr]] = field(default_factory=dict)
    _expr_guarded_shapes: dict[NodeID, GuardedValue[ShapeState]] = field(default_factory=dict)
    _expr_guarded_constants: dict[NodeID, GuardedValue[SemanticConstValue]] = field(default_factory=dict)
    _param_values: dict[EntityID, GuardedValue[ParameterValue]] = field(default_factory=dict)
    _write_plans: dict[PlanID, WritePlanRecord] = field(default_factory=dict)
    _bound_declarations: dict[EntityID, list[BoundDeclaration]] = field(default_factory=dict)
    _procedure_plans: dict[ScopeID, ProcedurePlan] = field(default_factory=dict)
    _blocks: list[Any] = field(default_factory=list)
    _blocks_by_node: dict[NodeID, Any] = field(default_factory=dict)
    _use_records: dict[ScopeID, list[Any]] = field(default_factory=dict)
    _accessibility_records: dict[ScopeID, list[Any]] = field(default_factory=dict)
    _import_records: dict[ScopeID, list[Any]] = field(default_factory=dict)
    _submodule_parents: dict[ScopeID, ScopeID] = field(default_factory=dict)
    _module_topo_scopes: list[ScopeID] = field(default_factory=list)
    _module_exports: dict[ScopeID, dict[str, tuple[tuple[EntityID, GuardID, tuple[EntityID, ...]], ...]]] = field(default_factory=dict)
    _scope_use_visible: dict[ScopeID, dict[str, tuple[tuple[EntityID, GuardID, tuple[EntityID, ...]], ...]]] = field(default_factory=dict)
    _scope_use_ambiguous: dict[ScopeID, dict[str, GuardID]] = field(default_factory=dict)
    _scope_local_entities: dict[ScopeID, dict[str, list[tuple[EntityID, GuardID]]]] = field(default_factory=dict)
    _intrinsic_module_entities: dict[EntityID, Any] = field(default_factory=dict)
    _host_captures: dict[ScopeID, list[tuple[EntityID, GuardID]]] = field(default_factory=dict)
    _internal_proc_topo: dict[ScopeID, tuple[ScopeID, ...]] = field(default_factory=dict)
    _internal_proc_recursive: dict[ScopeID, frozenset[ScopeID]] = field(default_factory=dict)
    _module_deps: dict[ScopeID, tuple[ScopeID, ...]] = field(default_factory=dict)
    _interfaces: dict[ScopeID, list[CollectedInterfaceRecord]] = field(default_factory=dict)
    _generic_use_map: dict[ScopeID, dict[str, list[tuple[CollectedInterfaceRecord, GuardID]]]] = field(default_factory=dict)
    _derived_types: list[CollectedDerivedTypeRecord] = field(default_factory=list)
    _derived_types_by_id: dict[TypeID, CollectedDerivedTypeRecord] = field(default_factory=dict)
    _derived_types_by_entity: dict[EntityID, CollectedDerivedTypeRecord] = field(default_factory=dict)
    _derived_types_by_scope_name: dict[tuple[ScopeID, str], list[CollectedDerivedTypeRecord]] = field(default_factory=dict)
    _procedure_plans_cache: tuple[ProcedurePlan, ...] | None = None
    _external_file_ids: set[FileID] = field(default_factory=set)
    _file_compile_options: dict[FileID, FileCompileOptions] = field(default_factory=dict)
    _io_text_events_by_file: dict[FileID, tuple[list[int], list[tuple[int, int, tuple[Any, ...]]]]] | None = None

    def set_external_file_ids(self, file_ids: frozenset[FileID] | set[FileID]) -> None:
        self._external_file_ids = set(file_ids)

    def is_external_file(self, file_id: FileID) -> bool:
        return file_id in self._external_file_ids

    def external_file_ids(self) -> tuple[FileID, ...]:
        return tuple(sorted(self._external_file_ids, key=lambda f: repr(f.key)))

    def set_file_compile_options(
        self, options: Mapping[FileID, FileCompileOptions]
    ) -> None:
        self._require_open_write()
        self._file_compile_options = dict(options)

    def file_compile_options(self, file_id: FileID) -> FileCompileOptions:
        self._require_open_read()
        found = self._file_compile_options.get(file_id)
        if found is not None:
            return found
        return FileCompileOptions(
            int_width=int(self.int_width),
            real_width=int(self.real_width),
        )

    def source_form_for_file(self, file_id: FileID) -> SourceForm:
        self._require_open_read()
        return self._file_source_forms.get(file_id, SourceForm.FREE)

    def compiler_for_file(self, file_id: FileID) -> str:
        self._require_open_read()
        return self._file_compilers.get(file_id, "gfortran")

    def all_file_compile_options(self) -> tuple[tuple[FileID, FileCompileOptions], ...]:
        self._require_open_read()
        return tuple(sorted(self._file_compile_options.items(), key=lambda it: repr(it[0].key)))

    _identity_guard_programs: dict[int, bool] = field(default_factory=dict)
    _decl_arms_by_scope: dict[ScopeID, dict[str, list[CollectedDeclArm]]] = field(default_factory=dict)
    _decl_arms_by_entity: dict[EntityID, list[CollectedDeclArm]] = field(default_factory=dict)
    _decl_arms_for_scope_cache: dict[ScopeID, Mapping[str, tuple[CollectedDeclArm, ...]]] = field(default_factory=dict)
    _scope_decls_by_key_cache: dict[tuple[ScopeID, str], tuple[CollectedDeclArm, ...]] | None = None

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

    def issue_stage_token(
        self,
        stage_name: str,
        completed_pass: str,
        domains: tuple[str, ...] = (),
    ) -> StageToken:
        """Freeze *domains* (if not yet frozen) and record a readiness StageToken."""
        self._require_open_read()
        for dom in domains:
            if self._domain_states[dom] is not DomainState.FROZEN:
                self._require_open_write(dom)
                self._domain_states[dom] = DomainState.FROZEN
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
        self._dependencies.setdefault(dependent, {})[dependency] = None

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
            call_stack: list[tuple[CellKey, Iterator[CellKey]]] = [
                (root, iter(self._dependencies.get(root, ())))
            ]
            indices[root] = lowlink[root] = index_counter
            index_counter += 1
            tarjan_stack.append(root)
            on_stack.add(root)

            while call_stack:
                node, dep_iter = call_stack[-1]
                dep = next(dep_iter, None)
                if dep is not None:
                    if dep not in indices:
                        indices[dep] = lowlink[dep] = index_counter
                        index_counter += 1
                        tarjan_stack.append(dep)
                        on_stack.add(dep)
                        call_stack.append((dep, iter(self._dependencies.get(dep, ()))))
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
        if isinstance(plan, ProcedurePlan):
            self._procedure_plans_cache = None

    def operations(self) -> tuple[tuple[PlanID, PlanRecord], ...]:
        self._require_open_read()
        return tuple(self._operations.items())

    def add_layout(self, layout: TypeLayout) -> None:
        self._require_open_write("layouts")
        self._layouts.append(layout)

    def set_call_override(self, override: ResolvedCallOverride) -> None:
        self._require_open_write("operations")
        self._call_overrides[override.node_id] = override

    def call_override(self, node_id: NodeID) -> ResolvedCallOverride | None:
        self._require_open_read()
        return self._call_overrides.get(node_id)

    def call_overrides(self) -> tuple[ResolvedCallOverride, ...]:
        self._require_open_read()
        return tuple(self._call_overrides.values())

    def layouts(self) -> tuple[TypeLayout, ...]:
        self._require_open_read()
        return tuple(self._layouts)

    def add_storage(self, plan: StoragePlan) -> None:
        self._require_open_write("storage")
        self._storage.append(plan)

    def storage_plans(self) -> tuple[StoragePlan, ...]:
        self._require_open_read()
        return tuple(self._storage)

    def add_save_stmt_record(self, rec: CollectedSaveStmtRecord) -> None:
        self._require_open_write("entities")
        self._save_stmt_records.append(rec)
        self._save_stmt_records_by_scope.setdefault(rec.scope_id, []).append(rec)

    def save_stmt_records(self) -> tuple[CollectedSaveStmtRecord, ...]:
        self._require_open_read()
        return tuple(self._save_stmt_records)

    def save_stmt_records_in_scope(self, scope_id: ScopeID) -> tuple[CollectedSaveStmtRecord, ...]:
        self._require_open_read()
        return tuple(self._save_stmt_records_by_scope.get(scope_id, ()))

    def add_data_stmt_record(self, rec: CollectedDataStmtRecord) -> None:
        self._require_open_write("entities")
        self._data_stmt_records.append(rec)
        self._data_stmt_records_by_scope.setdefault(rec.scope_id, []).append(rec)

    def data_stmt_records(self) -> tuple[CollectedDataStmtRecord, ...]:
        self._require_open_read()
        return tuple(self._data_stmt_records)

    def data_stmt_records_in_scope(self, scope_id: ScopeID) -> tuple[CollectedDataStmtRecord, ...]:
        self._require_open_read()
        return tuple(self._data_stmt_records_by_scope.get(scope_id, ()))

    def add_common_block(self, rec: CollectedCommonBlockRecord) -> None:
        self._require_open_write("entities")
        self._common_blocks.append(rec)
        self._common_blocks_by_scope.setdefault(rec.scope_id, []).append(rec)

    def common_blocks(self) -> tuple[CollectedCommonBlockRecord, ...]:
        self._require_open_read()
        return tuple(self._common_blocks)

    def common_blocks_for_scope(self, scope_id: ScopeID) -> tuple[CollectedCommonBlockRecord, ...]:
        self._require_open_read()
        return tuple(self._common_blocks_by_scope.get(scope_id, ()))

    def add_equivalence_group(self, rec: CollectedEquivalenceGroupRecord) -> None:
        self._require_open_write("entities")
        self._equivalence_groups.append(rec)
        self._equivalence_groups_by_scope.setdefault(rec.scope_id, []).append(rec)

    def equivalence_groups(self) -> tuple[CollectedEquivalenceGroupRecord, ...]:
        self._require_open_read()
        return tuple(self._equivalence_groups)

    def equivalence_groups_for_scope(self, scope_id: ScopeID) -> tuple[CollectedEquivalenceGroupRecord, ...]:
        self._require_open_read()
        return tuple(self._equivalence_groups_by_scope.get(scope_id, ()))

    def add_cray_pointer(self, rec: CollectedCrayPointerRecord) -> None:
        self._require_open_write("entities")
        self._cray_pointers.append(rec)
        self._cray_pointers_by_scope.setdefault(rec.scope_id, []).append(rec)

    def cray_pointers(self) -> tuple[CollectedCrayPointerRecord, ...]:
        self._require_open_read()
        return tuple(self._cray_pointers)

    def cray_pointers_for_scope(self, scope_id: ScopeID) -> tuple[CollectedCrayPointerRecord, ...]:
        self._require_open_read()
        return tuple(self._cray_pointers_by_scope.get(scope_id, ()))

    def add_format_record(self, rec: CollectedFormatRecord) -> None:
        self._require_open_write("entities")
        self._format_records.append(rec)

    def format_records_for_scope(self, scope_id: ScopeID) -> tuple[CollectedFormatRecord, ...]:
        self._require_open_read()
        return tuple(r for r in self._format_records if r.scope_id == scope_id)

    def add_namelist_record(self, rec: CollectedNamelistRecord) -> None:
        self._require_open_write("entities")
        self._namelist_records.append(rec)

    def namelist_records_for_scope(self, scope_id: ScopeID) -> tuple[CollectedNamelistRecord, ...]:
        self._require_open_read()
        return tuple(r for r in self._namelist_records if r.scope_id == scope_id)

    def visible_namelist_records(
        self, scope_id: ScopeID, group_name: str = ""
    ) -> tuple[CollectedNamelistRecord, ...]:
        """Return NAMELIST records visible in *scope_id* (local, USE-imported, and host ancestors)."""
        self._require_open_read()
        target_group = group_name.strip().lower()
        units_by_name: dict[str, CollectedUnitRecord] = {}
        for u in self._units:
            if u.unit_kind in ("Module", "Submodule") and u.name:
                units_by_name.setdefault(u.name.lower(), u)

        out: list[CollectedNamelistRecord] = []
        claimed_groups: set[str] = set()
        cur: ScopeID | None = scope_id
        visited: set[ScopeID] = set()
        while cur is not None and cur not in visited:
            visited.add(cur)
            scope_locals: dict[str, list[CollectedNamelistRecord]] = {}
            for rec in self._namelist_records:
                if rec.scope_id != cur:
                    continue
                if target_group and rec.group_name != target_group:
                    continue
                if rec.group_name in claimed_groups:
                    continue
                scope_locals.setdefault(rec.group_name, []).append(rec)
            for gname, recs in scope_locals.items():
                out.extend(recs)
                claimed_groups.add(gname)

            scope_imported: dict[str, list[CollectedNamelistRecord]] = {}
            for use_rec in self._use_records.get(cur, ()):
                mod_u = units_by_name.get(use_rec.module_name.lower())
                if mod_u is None:
                    continue
                mod_scope = mod_u.unit_scope
                # Respect PRIVATE visibility inside the exporting module when stated.
                default_private = False
                explicit_pub: set[str] = set()
                explicit_priv: set[str] = set()
                for acc in self._accessibility_records.get(mod_scope, ()):
                    if not acc.names:
                        default_private = acc.access == "PRIVATE"
                    elif acc.access == "PUBLIC":
                        explicit_pub.update(acc.names)
                    elif acc.access == "PRIVATE":
                        explicit_priv.update(acc.names)

                rename_pairs = getattr(use_rec, "rename_pairs", ()) or ()
                by_remote: dict[str, list[str]] = {}
                for local_n, remote_n in rename_pairs:
                    by_remote.setdefault(remote_n, []).append(local_n)
                only_flag = bool(getattr(use_rec, "only_flag", False))

                for rec in self._namelist_records:
                    if rec.scope_id != mod_scope:
                        continue
                    rname = rec.group_name
                    if rname in explicit_priv or (default_private and rname not in explicit_pub):
                        continue
                    if only_flag:
                        local_aliases = by_remote.get(rname, ())
                    else:
                        local_aliases = by_remote.get(rname, [rname])
                    for alias in local_aliases:
                        if target_group and alias != target_group:
                            continue
                        if alias in claimed_groups:
                            continue
                        eff_rec = (
                            rec
                            if alias == rname
                            else CollectedNamelistRecord(
                                scope_id=rec.scope_id,
                                node_id=rec.node_id,
                                group_name=alias,
                                member_names=rec.member_names,
                                guard=rec.guard,
                                origin=rec.origin,
                            )
                        )
                        scope_imported.setdefault(alias, []).append(eff_rec)
            for gname, recs in scope_imported.items():
                out.extend(recs)
                claimed_groups.add(gname)

            cur = self.parent_scope_of(cur)
        return tuple(out)

    def set_solved_data_actions(
        self, entity_id: EntityID, actions: tuple[GuardedValue[StorageAction], ...]
    ) -> None:
        self._require_open_write("values")
        self._solved_data_actions[entity_id] = actions

    def solved_data_actions(self, entity_id: EntityID) -> tuple[GuardedValue[StorageAction], ...]:
        self._require_open_read()
        return self._solved_data_actions.get(entity_id, ())

    def set_save_evidence(
        self, entity_id: EntityID, evidence: tuple[GuardedValue[SaveEvidenceKind], ...]
    ) -> None:
        self._require_open_write("values")
        self._save_evidence[entity_id] = evidence

    def save_evidence(self, entity_id: EntityID) -> tuple[GuardedValue[SaveEvidenceKind], ...]:
        self._require_open_read()
        return self._save_evidence.get(entity_id, ())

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

    def refused_file_ids(self) -> frozenset[FileID]:
        """Source files that own at least one fatal semantic record.

        A file is refused when a construct in it is unsupported, a binding
        conflict is recorded, or a reference in it is unbound.  Every such
        record carries the node (or entity/reference) that owns it, so the
        failing compilation unit's FileID is read from the record itself
        rather than guessed from diagnostics.
        """
        self._require_open_read()
        files: set[FileID] = set()
        for unsup in self._unsupported_constructs:
            if unsup.node_id is not None:
                files.add(unsup.node_id.origin.file_id)
        for conf in self._conflicts:
            if conf.node_id is not None:
                files.add(conf.node_id.origin.file_id)
            elif isinstance(conf.subject, EntityID):
                files.add(conf.subject.scope.file_id)
        for unbound in self._unbound_references:
            if unbound.node_id is not None:
                files.add(unbound.node_id.origin.file_id)
            elif unbound.reference_id is not None:
                files.add(unbound.reference_id.owner.file_id)
        return frozenset(files)

    def has_unattributed_fatal(self) -> bool:
        """Whether a fatal semantic record names no source file."""
        self._require_open_read()
        if any(unsup.node_id is None for unsup in self._unsupported_constructs):
            return True
        for conf in self._conflicts:
            if conf.node_id is None and not isinstance(conf.subject, EntityID):
                return True
        return any(
            unbound.node_id is None and unbound.reference_id is None
            for unbound in self._unbound_references
        )

    def conflicts(self) -> tuple[BoundConflictError, ...]:
        self._require_open_read()
        return tuple(self._conflicts)

    def unbound_references(self) -> tuple[UnboundReferenceError, ...]:
        self._require_open_read()
        return tuple(self._unbound_references)

    def add_invalid_subdomain(self, record: InvalidSubdomainRecord) -> None:
        self._require_open_read()
        self._invalid_subdomains.append(record)

    def enclosing_unit_guard(self, scope_id: ScopeID) -> GuardID:
        """Guard of the nearest enclosing program unit for *scope_id*, or TRUE."""
        self._require_open_read()
        units_by_scope = {u.unit_scope: u for u in self._units}
        cur: ScopeID | None = scope_id
        while cur is not None:
            unit = units_by_scope.get(cur)
            if unit is not None:
                return self.node_guard(unit.unit_node_id)
            cur = self.parent_scope_of(cur) or cur.parent
        return self._arena.true()

    def try_isolate_invalid_subdomain(
        self,
        scope_id: ScopeID,
        node_id: NodeID,
        guard: GuardID,
        reason: str,
        *,
        status: ConfigDomainStatus = ConfigDomainStatus.SOURCE_INVALID,
        candidate_entities: tuple[EntityID, ...] = (),
        domain_guard: GuardID | None = None,
        require_known: bool = False,
    ) -> bool:
        """Canonical sparse-domain isolation primitive (Spec §10).

        Isolates *guard* as an ``InvalidSubdomainRecord`` if a valid sibling
        configuration exists in *domain_guard* (default: global ``TRUE``):
          - If *guard* is ``Proof.NO`` (vacuous), returns ``True`` without
            recording.
          - When *require_known* is ``True`` (e.g. unbound identifier
            resolution in ``CollectionValidationPass``), ``Proof.UNKNOWN`` on
            *guard* or on the complement ``domain_guard & ~guard`` is
            conservatively rejected (returns ``False``).
          - When *require_known* is ``False`` (e.g. ``#elif MACRO == val``
            arithmetic kind arms whose macro value is proof-unknown), isolation
            succeeds whenever ``domain_guard & ~guard`` is not provably
            unsatisfiable (``is not Proof.NO``).
        """
        self._require_open_read()
        arena = self._arena
        sat = arena.satisfiable(guard)
        if sat is Proof.NO:
            return True
        if require_known and sat is Proof.UNKNOWN:
            return False
        comp = (
            arena.not_(guard)
            if domain_guard is None
            else arena.and_(domain_guard, arena.not_(guard))
        )
        comp_sat = arena.satisfiable(comp)
        if require_known:
            if comp_sat is not Proof.YES:
                return False
        elif comp_sat is Proof.NO:
            return False
        self._invalid_subdomains.append(
            InvalidSubdomainRecord(
                guard=guard,
                node_id=node_id,
                scope_id=scope_id,
                status=status,
                reason=reason,
                candidate_entities=candidate_entities,
            )
        )
        return True

    def missing_use_provider_info(
        self,
        scope_id: ScopeID,
        name: str,
        ref_guard: GuardID,
    ) -> tuple[bool, bool]:
        """Return ``(can_provide_guarded, has_uncond_missing_use)`` for *name*.

        Walks *scope_id* and enclosing host scopes to inspect unresolved ``USE``
        statements recorded in either ``unsupported_constructs()`` (unconditional)
        or ``invalid_subdomains(INPUT_MISSING)`` (guarded):
          - A broad ``USE missing_mod`` (without ``ONLY:``) can supply any name.
          - A ``USE missing_mod, ONLY: local => remote`` can supply *name* only
            when *name* matches a local name in ``rename_pairs`` (and, for a
            guarded ``USE, ONLY:``, *ref_guard* implies the missing ``USE``'s
            guard).  Unrelated names under either a different guard or the same
            guard are never contaminated as ``INPUT_MISSING``.
        """
        self._require_open_read()
        arena = self._arena
        low_name = name.strip().lower()
        uncond_nodes = {
            uc.node_id for uc in self._unsupported_constructs if uc.node_id is not None
        }
        guarded_use_guards: dict[NodeID, GuardID] = {}
        for rec in self._invalid_subdomains:
            if rec.status is ConfigDomainStatus.INPUT_MISSING:
                prev = guarded_use_guards.get(rec.node_id)
                guarded_use_guards[rec.node_id] = (
                    rec.guard if prev is None else arena.or_(prev, rec.guard)
                )

        can_provide_guarded = False
        has_uncond = False
        cur: ScopeID | None = scope_id
        while cur is not None:
            for ur in self.use_records(cur):
                if ur.only_flag:
                    if not any(
                        local.strip().lower() == low_name
                        for local, _remote in ur.rename_pairs
                    ):
                        continue
                if ur.node_id in uncond_nodes:
                    has_uncond = True
                ur_im_guard = guarded_use_guards.get(ur.node_id)
                if ur_im_guard is not None:
                    if not ur.only_flag:
                        can_provide_guarded = True
                    elif arena.implies(ref_guard, ur_im_guard) is Proof.YES:
                        can_provide_guarded = True
            cur = self.parent_scope_of(cur) or cur.parent
        return can_provide_guarded, has_uncond

    def non_use_input_missing_guard(self, scope_id: ScopeID) -> GuardID:
        """Union of non-USE ``INPUT_MISSING`` guards visible from *scope_id*.

        Excludes ``USE`` statement nodes so guarded ``USE, ONLY:`` imports are
        governed strictly by ``missing_use_provider_info`` and never pollute
        unrelated names under the same guard.
        """
        self._require_open_read()
        arena = self._arena
        use_nodes: set[NodeID] = set()
        scopes_chain: set[ScopeID] = set()
        cur: ScopeID | None = scope_id
        while cur is not None:
            scopes_chain.add(cur)
            for ur in self.use_records(cur):
                use_nodes.add(ur.node_id)
            cur = self.parent_scope_of(cur) or cur.parent
        guards = [
            rec.guard
            for rec in self._invalid_subdomains
            if rec.status is ConfigDomainStatus.INPUT_MISSING
            and rec.scope_id in scopes_chain
            and rec.node_id not in use_nodes
        ]
        return arena.or_(*guards) if guards else arena.false()

    def invalid_subdomains(self) -> tuple[InvalidSubdomainRecord, ...]:
        self._require_open_read()
        return tuple(self._invalid_subdomains)

    def invalid_guard_for_node(self, node_id: NodeID) -> GuardID:
        self._require_open_read()
        guards = [
            rec.guard
            for rec in self._invalid_subdomains
            if rec.node_id == node_id
            and rec.status in (ConfigDomainStatus.SOURCE_INVALID, ConfigDomainStatus.INPUT_MISSING)
        ]
        if not guards:
            return self._arena.false()
        return self._arena.or_(*guards)

    def stage_tokens(self) -> tuple[StageToken, ...]:
        self._require_open_read()
        return tuple(self._stage_tokens)

    def remap_guard(self, guard: GuardID, program_index: int) -> GuardID:
        """Translate a per-SourceProgram guard into the builder's compilation GuardArena."""
        self._require_open_read()
        return remap_source_guard(guard, program_index, self._guard_map, self._arena)

    def _record_group_arm(self, origin: OriginID, arm_id: ArmID, guard: GuardID) -> None:
        arms = self._conditional_groups.setdefault(origin, [])
        for existing_arm, _existing_guard in arms:
            if existing_arm == arm_id:
                return
        arms.append((arm_id, guard))

    def _scan_choice_guards(self, val: Any, prog_idx: int) -> None:
        vt = type(val)
        if vt in _REMAP_LEAF_TYPES:
            return
        if vt is SourceChoice:
            for alt in val.alternatives:
                if isinstance(alt.arm_id, ArmID):
                    if alt.arm_id.is_implicit_else:
                        self._arm_directives.setdefault(alt.arm_id, "#else")
                    else:
                        self._record_group_arm(
                            alt.arm_id.conditional_origin,
                            alt.arm_id,
                            self.remap_guard(alt.guard, prog_idx),
                        )
                for item in alt.items:
                    if type(item) not in _REMAP_LEAF_TYPES:
                        self._scan_choice_guards(item, prog_idx)
        elif vt is SourceFieldValueChoice:
            for fv_alt in val.alternatives:
                if isinstance(fv_alt.arm_id, ArmID):
                    if fv_alt.arm_id.is_implicit_else:
                        self._arm_directives.setdefault(fv_alt.arm_id, "#else")
                    else:
                        self._record_group_arm(
                            fv_alt.arm_id.conditional_origin,
                            fv_alt.arm_id,
                            self.remap_guard(fv_alt.guard, prog_idx),
                        )
        elif vt is SourceUnitBodySyntax:
            for body_item in val.source_order:
                if type(body_item.child) not in _REMAP_LEAF_TYPES:
                    self._scan_choice_guards(body_item.child, prog_idx)
        elif vt is SourceActual and type(val.value) is GuardedExpressionActual:
            self._scan_choice_guards(val.value.choice, prog_idx)
        elif vt is SourceSequenceValue:
            for seq_item in val.items:
                if type(seq_item) not in _REMAP_LEAF_TYPES:
                    self._scan_choice_guards(seq_item, prog_idx)
        elif vt is SourceMappingValue:
            for entry in val.entries:
                if type(entry.value) not in _REMAP_LEAF_TYPES:
                    self._scan_choice_guards(entry.value, prog_idx)

    def register_source_programs(
        self,
        programs: Sequence[SourceProgram],
        guard_map: Mapping[tuple[str, int], GuardID],
        file_paths: Mapping[FileID, str] | None = None,
    ) -> None:
        """Register decoded SourcePrograms, merged guard mappings, and directives."""
        self._require_open_write()
        self._source_programs = list(programs)
        self._io_text_events_by_file = None
        self._guard_map = dict(guard_map)
        self._file_paths = dict(file_paths or {})
        for program in programs:
            for invocation in getattr(program, "macro_invocations", ()):
                self._macro_operand_origins.add(invocation.invocation_origin)
                self._macro_operand_names.add(invocation.macro_name)
        for prog_idx, program in enumerate(programs):
            line_guards: dict[tuple[FileID, ExpansionID, int], GuardID] = {}
            for sf in program.files:
                self._file_source_forms[sf.file_id] = program.normalization.form
                self._file_compilers[sf.file_id] = program.normalization.fc
                if sf.file_id not in self._file_paths:
                    self._file_paths[sf.file_id] = (
                        str(sf.file_id.key[0]) if sf.file_id.key else ""
                    )
                pending_arm: ArmID | None = None
                pending_end: OriginID | None = None
                active_cond_stack: list[tuple[OriginID, ArmID, str]] = []
                for ev in sf.events:
                    payload = ev.payload
                    if isinstance(payload, SourceConditionalArmEvent):
                        remapped = self.remap_guard(ev.guard, prog_idx)
                        self._record_group_arm(
                            payload.arm_id.conditional_origin, payload.arm_id, remapped
                        )
                        pending_arm = payload.arm_id
                        pending_end = None
                        cond_text = "".join(
                            tok.spelling for tok in payload.condition_tokens
                        ).strip()
                        if payload.kind is ConditionalArmKind.ELSE:
                            arm_dir = "#else"
                        elif payload.kind is ConditionalArmKind.ELIF:
                            arm_dir = f"#elif {cond_text}"
                        else:
                            arm_dir = f"#if {cond_text}"
                        self._arm_directives.setdefault(payload.arm_id, arm_dir)
                        co = payload.arm_id.conditional_origin
                        if active_cond_stack and active_cond_stack[-1][0] == co:
                            active_cond_stack[-1] = (co, payload.arm_id, arm_dir)
                        else:
                            active_cond_stack.append((co, payload.arm_id, arm_dir))
                    elif isinstance(payload, SourceConditionalEndEvent):
                        pending_end = payload.conditional_origin
                        pending_arm = None
                        self._end_directives.setdefault(payload.conditional_origin, "#endif")
                        if active_cond_stack and active_cond_stack[-1][0] == payload.conditional_origin:
                            active_cond_stack.pop()
                    elif isinstance(payload, SourceMacroDefineEvent):
                        if ev.origin.source_span.start_line > 0 and payload.form is MacroForm.OBJECT:
                            repl_text = "".join(tok.spelling for tok in payload.replacement).strip()
                            dtext = f"#define {payload.name} {repl_text}" if repl_text else f"#define {payload.name}"
                            tu_fid = program.files[0].file_id if program.files else sf.file_id
                            enclosing = tuple(
                                self._arm_directives.get(aid, adir)
                                for _co, aid, adir in active_cond_stack
                            )
                            self._file_macro_directives.setdefault(tu_fid, []).append(
                                (enclosing, payload.name, dtext)
                            )
                    elif isinstance(payload, SourceMacroUndefEvent):
                        if ev.origin.source_span.start_line > 0:
                            tu_fid = program.files[0].file_id if program.files else sf.file_id
                            enclosing = tuple(
                                self._arm_directives.get(aid, adir)
                                for _co, aid, adir in active_cond_stack
                            )
                            self._file_macro_directives.setdefault(tu_fid, []).append(
                                (enclosing, payload.name, f"#undef {payload.name}")
                            )
                    elif isinstance(payload, SourceTextEvent):
                        text = "".join(tok.spelling for tok in payload.tokens).strip()
                        if text.startswith("#"):
                            if pending_arm is not None:
                                self._arm_directives[pending_arm] = text
                                if active_cond_stack and active_cond_stack[-1][1] == pending_arm:
                                    co_a, aid_a, _ = active_cond_stack[-1]
                                    active_cond_stack[-1] = (co_a, aid_a, text)
                                pending_arm = None
                            elif pending_end is not None:
                                self._end_directives[pending_end] = text
                                pending_end = None
                        elif text:
                            ev_guard = self.remap_guard(ev.guard, prog_idx)
                            for tok in payload.tokens:
                                if tok.spelling.strip():
                                    key = (
                                        tok.origin.file_id,
                                        tok.origin.expansion_id,
                                        tok.origin.source_span.start_line,
                                    )
                                    prev = line_guards.get(key)
                                    line_guards[key] = (
                                        ev_guard
                                        if prev is None
                                        else self._arena.or_(prev, ev_guard)
                                    )
            for node in program.nodes:
                remapped = self.remap_guard(node.source_guard, prog_idx)
                if (
                    remapped == self._arena.true()
                    and node.kind is not SourceNodeKind.PROGRAM_UNIT
                    and node.origin.source_span.start_line > 0
                ):
                    lguard = line_guards.get(
                        (
                            node.origin.file_id,
                            node.origin.expansion_id,
                            node.origin.source_span.start_line,
                        )
                    )
                    if lguard is not None and lguard != self._arena.true():
                        remapped = lguard
                self._source_nodes[node.node_id] = (prog_idx, node, remapped)
                for fld in node.fields:
                    for item in fld.items:
                        self._scan_choice_guards(item, prog_idx)
            for node in program.nodes:
                p_idx, _pnode, parent_guard = self._source_nodes[node.node_id]
                if parent_guard == self._arena.true():
                    continue
                for fld in node.fields:
                    for item in fld.items:
                        if isinstance(item, SourceChild) and item.node_id in self._source_nodes:
                            c_idx, c_node, c_guard = self._source_nodes[item.node_id]
                            if c_guard == self._arena.true():
                                self._source_nodes[item.node_id] = (
                                    c_idx,
                                    c_node,
                                    parent_guard,
                                )

    def source_programs(self) -> tuple[SourceProgram, ...]:
        self._require_open_read()
        return tuple(self._source_programs)

    def text_events_for_file(
        self, file_id: FileID
    ) -> tuple[list[int], list[tuple[int, int, tuple[Any, ...]]]]:
        """Return cached (starts, items) text-event index for *file_id*."""
        self._require_open_read()
        by_file = self._io_text_events_by_file
        if by_file is None:
            from alforce.hir.source_model import SourceTextEvent

            grouped: dict[FileID, list[tuple[int, int, tuple[Any, ...]]]] = {}
            for sp in self._source_programs:
                for sf in sp.files:
                    if sf.file_id in grouped:
                        continue
                    bucket = grouped.setdefault(sf.file_id, [])
                    for ev in sf.events:
                        tev = ev if isinstance(ev, SourceTextEvent) else getattr(ev, "payload", None)
                        if isinstance(tev, SourceTextEvent):
                            sp_ev = ev.origin.source_span
                            bucket.append((sp_ev.start_line, sp_ev.end_line, tev.tokens))
            by_file = {}
            for fid_k, items in grouped.items():
                items.sort(key=lambda it: (it[0], it[1]))
                by_file[fid_k] = ([it[0] for it in items], items)
            self._io_text_events_by_file = by_file
        return by_file.get(file_id, ([], []))

    def has_source_node(self, node_id: NodeID) -> bool:
        self._require_open_read()
        return node_id in self._source_nodes

    def has_syntax_class(self, *syntax_classes: SourceSyntaxClass) -> bool:
        """Return True if any registered SourceNode has one of *syntax_classes*."""
        self._require_open_read()
        targets = frozenset(syntax_classes)
        return any(rec[1].syntax_class in targets for rec in self._source_nodes.values())

    def source_node(self, node_id: NodeID) -> SourceNode:
        self._require_open_read()
        return self._source_nodes[node_id][1]

    def node_guard(self, node_id: NodeID) -> GuardID:
        self._require_open_read()
        return self._source_nodes[node_id][2]

    def node_program_index(self, node_id: NodeID) -> int:
        self._require_open_read()
        return self._source_nodes[node_id][0]

    def file_paths(self) -> tuple[tuple[FileID, str], ...]:
        self._require_open_read()
        return tuple(self._file_paths.items())

    def register_macro_conditional_group(
        self,
        arm_id: ArmID,
        guard: GuardID,
        directive: str,
        end_origin: OriginID,
        end_directive: str = "#endif",
    ) -> None:
        """Register a macro-expansion choice as a source conditional group.

        A PARAMETER initializer taken from a macro has one arm per build
        possibility (``#ifdef NAME`` vs ``#else``).  Turning that choice into
        the SAME conditional-group record the existing `#if/#else` machinery
        already emits lets a guarded declaration be split by that
        preprocessor state without a second mechanism.
        """
        self._require_open_write()
        self._arm_directives.setdefault(arm_id, directive)
        self._end_directives.setdefault(end_origin, end_directive)
        arms = self._conditional_groups.setdefault(end_origin, [])
        if (arm_id, guard) not in arms:
            arms.append((arm_id, guard))

    def macro_operand_origins(self) -> frozenset[OriginID]:
        self._require_open_read()
        return frozenset(self._macro_operand_origins)

    def macro_operand_names(self) -> tuple[str, ...]:
        self._require_open_read()
        return tuple(sorted(self._macro_operand_names))

    def is_macro_operand(self, node_id: NodeID) -> bool:
        self._require_open_read()
        return node_id.origin in self._macro_operand_origins

    def arm_directives(self) -> tuple[tuple[ArmID, str], ...]:
        self._require_open_read()
        return tuple(self._arm_directives.items())

    def file_macro_directives(self) -> tuple[tuple[FileID, tuple[tuple[tuple[str, ...], str, str], ...]], ...]:
        self._require_open_read()
        return tuple((fid, tuple(items)) for fid, items in self._file_macro_directives.items())

    def end_directives(self) -> tuple[tuple[OriginID, str], ...]:
        self._require_open_read()
        return tuple(self._end_directives.items())

    def conditional_groups(self) -> tuple[tuple[OriginID, tuple[tuple[ArmID, GuardID], ...]], ...]:
        self._require_open_read()
        return tuple((origin, tuple(arms)) for origin, arms in self._conditional_groups.items())

    def add_unit(self, unit: CollectedUnitRecord) -> None:
        self._require_open_write("entities")
        self._units.append(unit)
        self._units_by_scope[unit.unit_scope] = unit
        if unit.unit_kind == "Module":
            self._module_scopes_cache.clear()
        if unit.proc_entity_id is not None:
            self._units_by_proc_eid[unit.proc_entity_id] = unit
            self._proc_units_by_parent_name.setdefault(
                (unit.parent_scope, unit.name), []
            ).append(unit)
            if unit.parent_scope is None:
                self._ext_proc_units_by_name.setdefault(unit.name, []).append(unit)
            if unit.is_module_procedure and unit.enclosing_module_name:
                self._mod_procs_by_mod_and_name.setdefault(
                    (unit.enclosing_module_name, unit.name), unit
                )
        for ent in unit.entries:
            self._entries_by_eid[ent.proc_entity_id] = (unit, ent)
            if unit.parent_scope is None:
                self._ext_entries_by_name.setdefault(ent.name, []).append((unit, ent))

    def units(self) -> tuple[CollectedUnitRecord, ...]:
        self._require_open_read()
        return tuple(self._units)

    def replace_unit(self, updated: CollectedUnitRecord) -> None:
        """Replace the collected unit with the same unit_scope and refresh its indexes."""
        self._require_open_write("entities")
        old = self._units_by_scope.get(updated.unit_scope)
        if old is None:
            raise KeyError(f"no collected unit for scope {updated.unit_scope!r}")
        if old == updated:
            return
        for idx, item in enumerate(self._units):
            if item is old:
                self._units[idx] = updated
                break
        self._units_by_scope[updated.unit_scope] = updated
        if updated.proc_entity_id is not None:
            self._units_by_proc_eid[updated.proc_entity_id] = updated
            key = (updated.parent_scope, updated.name)
            bucket = self._proc_units_by_parent_name.get(key)
            if bucket is not None:
                for idx, item in enumerate(bucket):
                    if item is old:
                        bucket[idx] = updated
            if updated.parent_scope is None:
                ext = self._ext_proc_units_by_name.get(updated.name)
                if ext is not None:
                    for idx, item in enumerate(ext):
                        if item is old:
                            ext[idx] = updated
            if updated.is_module_procedure and updated.enclosing_module_name:
                self._mod_procs_by_mod_and_name[
                    (updated.enclosing_module_name, updated.name)
                ] = updated
        for eid, pair in list(self._entries_by_eid.items()):
            if pair[0] is old:
                self._entries_by_eid[eid] = (updated, pair[1])
        for name, pairs in self._ext_entries_by_name.items():
            for idx, pair in enumerate(pairs):
                if pair[0] is old:
                    pairs[idx] = (updated, pair[1])

    def module_scopes_by_name(self, mod_name: str) -> tuple[ScopeID, ...]:
        self._require_open_read()
        low = mod_name.strip().lower()
        cached = self._module_scopes_cache.get(low)
        if cached is not None:
            return cached
        scopes = tuple(u.unit_scope for u in self._units if u.unit_kind == "Module" and u.name == low)
        self._module_scopes_cache[low] = scopes
        return scopes

    def add_stmt_func(self, record: CollectedStmtFuncRecord) -> None:
        self._require_open_write("entities")
        self._stmt_funcs.append(record)

    def stmt_funcs(self) -> tuple[CollectedStmtFuncRecord, ...]:
        self._require_open_read()
        return tuple(self._stmt_funcs)

    def add_call(self, record: CollectedCallRecord) -> None:
        self._require_open_write("references")
        self._calls.append(record)

    def calls(self) -> tuple[CollectedCallRecord, ...]:
        self._require_open_read()
        return tuple(self._calls)

    def procedure_unit_by_scope(self) -> dict[ScopeID, CollectedUnitRecord]:
        self._require_open_read()
        return {unit.unit_scope: unit for unit in self._units if unit.proc_entity_id is not None}

    def _enclosing_unit_for_scope(self, scope_id: ScopeID) -> CollectedUnitRecord | None:
        walk_scope: ScopeID | None = scope_id
        caller = self._units_by_scope.get(scope_id)
        while caller is None and walk_scope is not None:
            walk_scope = self.parent_scope_of(walk_scope)
            if walk_scope is None:
                break
            caller = self._units_by_scope.get(walk_scope)
        return caller

    def enclosing_unit_scope_of(self, scope_id: ScopeID) -> ScopeID | None:
        """Unit scope whose translation unit contains ``scope_id`` (e.g. a BLOCK scope's procedure)."""
        self._require_open_read()
        unit = self._enclosing_unit_for_scope(scope_id)
        return unit.unit_scope if unit is not None else None

    def _nearest_unit_order_key(self, caller: CollectedUnitRecord, unit: CollectedUnitRecord) -> tuple[int, int, str]:
        parts_cache = self._file_parent_parts_cache
        caller_parts = parts_cache.get(caller.file_id)
        if caller_parts is None:
            caller_parts = Path(self._file_paths.get(caller.file_id, "")).parent.parts
            parts_cache[caller.file_id] = caller_parts
        path = self._file_paths.get(unit.file_id, "")
        u_parts = parts_cache.get(unit.file_id)
        if u_parts is None:
            u_parts = Path(path).parent.parts
            parts_cache[unit.file_id] = u_parts
        common = 0
        for left, right in zip(caller_parts, u_parts):
            if left != right:
                break
            common += 1
        return (0 if unit.file_id == caller.file_id else 1, -common, path)

    def entry_by_entity_id(self, entity_id: EntityID) -> tuple[CollectedUnitRecord, CollectedEntryRecord] | None:
        """Return the ``(unit, entry)`` pair for an ENTRY procedure ``EntityID``, if any."""
        self._require_open_read()
        return self._entries_by_eid.get(entity_id)

    def resolve_external_entry(
        self, caller_scope: ScopeID, name: str
    ) -> tuple[CollectedUnitRecord, CollectedEntryRecord] | None:
        """Resolve a compilation-local external ENTRY by file, then nearest source tree."""
        self._require_open_read()
        caller = self._enclosing_unit_for_scope(caller_scope)
        if caller is None:
            return None
        candidates = self._ext_entries_by_name.get(name.lower())
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        return min(candidates, key=lambda pair: self._nearest_unit_order_key(caller, pair[0]))

    def resolve_procedure_units(
        self, caller_scope: ScopeID, name: str
    ) -> tuple[CollectedUnitRecord, ...]:
        """Resolve all compilation-local external procedure variants ordered by nearest source tree."""
        self._require_open_read()
        caller = self._enclosing_unit_for_scope(caller_scope)
        if caller is None:
            return ()
        candidates = self._ext_proc_units_by_name.get(name.lower())
        if not candidates:
            return ()
        if len(candidates) == 1:
            return (candidates[0],)
        return tuple(
            sorted(candidates, key=lambda unit: self._nearest_unit_order_key(caller, unit))
        )

    def resolve_procedure_unit(self, caller_scope: ScopeID, name: str) -> CollectedUnitRecord | None:
        """Resolve a compilation-local external procedure by file, then nearest source tree."""
        self._require_open_read()
        caller = self._enclosing_unit_for_scope(caller_scope)
        if caller is None:
            return None
        candidates = self._ext_proc_units_by_name.get(name.lower())
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        return min(candidates, key=lambda unit: self._nearest_unit_order_key(caller, unit))

    def resolve_contained_or_external_procedure(self, scope_id: ScopeID, name: str) -> CollectedUnitRecord | None:
        """Resolve a procedure in *scope_id*, its enclosing/USE scopes, or external units."""
        self._require_open_read()
        low = name.lower()
        cur: ScopeID | None = scope_id
        while cur is not None:
            matched = self._proc_units_by_parent_name.get((cur, low))
            if matched:
                return matched[0]
            cur = cur.parent
        res = self.resolve_name_in_scope(scope_id, low, self._arena.true())
        if res.cases:
            for rc in res.cases:
                matched_eid = self._units_by_proc_eid.get(rc.entity_id)
                if matched_eid is not None:
                    return matched_eid
        return self.resolve_procedure_unit(scope_id, name)

    def procedure_plans(self) -> tuple[ProcedurePlan, ...]:
        self._require_open_read()
        cached = self._procedure_plans_cache
        if cached is None:
            cached = tuple(plan for plan in self._operations.values() if isinstance(plan, ProcedurePlan))
            self._procedure_plans_cache = cached
        return cached

    def add_block(self, record: Any) -> None:
        self._require_open_write("entities")
        self._blocks.append(record)
        self._blocks_by_node[record.block_node_id] = record

    def blocks(self) -> tuple[Any, ...]:
        self._require_open_read()
        return tuple(self._blocks)

    def block_for_node(self, node_id: NodeID) -> Any:
        self._require_open_read()
        return self._blocks_by_node.get(node_id)

    def blocks_in_scope(self, scope_id: ScopeID) -> tuple[Any, ...]:
        self._require_open_read()
        return tuple(b for b in self._blocks if b.parent_scope == scope_id)

    def add_use_record(self, record: Any) -> None:
        self._require_open_write("entities")
        self._use_records.setdefault(record.scope_id, []).append(record)

    def use_records(self, scope_id: ScopeID) -> tuple[Any, ...]:
        self._require_open_read()
        return tuple(self._use_records.get(scope_id, ()))

    def all_use_records(self) -> tuple[Any, ...]:
        self._require_open_read()
        return tuple(rec for recs in self._use_records.values() for rec in recs)

    def add_accessibility_record(self, record: Any) -> None:
        self._require_open_write("entities")
        self._accessibility_records.setdefault(record.scope_id, []).append(record)

    def accessibility_records(self, scope_id: ScopeID) -> tuple[Any, ...]:
        self._require_open_read()
        return tuple(self._accessibility_records.get(scope_id, ()))

    def add_import_record(self, record: Any) -> None:
        self._require_open_write("entities")
        self._import_records.setdefault(record.scope_id, []).append(record)

    def import_records(self, scope_id: ScopeID) -> tuple[Any, ...]:
        self._require_open_read()
        return tuple(self._import_records.get(scope_id, ()))

    def set_submodule_parent(self, sub_scope: ScopeID, parent_scope: ScopeID) -> None:
        self._require_open_write("entities")
        self._submodule_parents[sub_scope] = parent_scope

    def parent_scope_of(self, scope_id: ScopeID) -> ScopeID | None:
        self._require_open_read()
        if scope_id in self._submodule_parents:
            return self._submodule_parents[scope_id]
        return scope_id.parent

    def set_module_topo_order(self, order: Sequence[ScopeID]) -> None:
        self._require_open_write("entities")
        self._module_topo_scopes = list(order)

    def solve_unit_order(self) -> list[CollectedUnitRecord]:
        self._require_open_read()
        rank = {sid: idx for idx, sid in enumerate(self._module_topo_scopes)}
        modules: list[CollectedUnitRecord] = []
        submodules: list[CollectedUnitRecord] = []
        others: list[CollectedUnitRecord] = []
        for u in self._units:
            if u.unit_kind == "Module":
                modules.append(u)
            elif u.unit_kind == "Submodule":
                submodules.append(u)
            else:
                others.append(u)
        modules.sort(key=lambda u: rank.get(u.unit_scope, len(rank)))
        submodules.sort(key=lambda u: rank.get(u.unit_scope, len(rank)))
        return [*modules, *submodules, *others]

    def register_intrinsic_module_entity(self, spec: Any) -> None:
        self._require_open_write("entities")
        self._intrinsic_module_entities[spec.entity_id] = spec
        if getattr(spec, "entity_name", None):
            self._entity_names.setdefault(spec.entity_id, spec.entity_name)

    def intrinsic_module_entity(self, entity_id: EntityID) -> Any:
        self._require_open_read()
        return self._intrinsic_module_entities.get(entity_id)

    def intrinsic_module_entities(self) -> tuple[Any, ...]:
        self._require_open_read()
        return tuple(self._intrinsic_module_entities.values())

    def set_association_tables(
        self,
        *,
        local_entities: dict[ScopeID, dict[str, list[tuple[EntityID, GuardID]]]],
        module_exports: dict[ScopeID, dict[str, tuple[tuple[EntityID, GuardID, tuple[EntityID, ...]], ...]]],
        use_visible: dict[ScopeID, dict[str, tuple[tuple[EntityID, GuardID, tuple[EntityID, ...]], ...]]],
        use_ambiguous: dict[ScopeID, dict[str, GuardID]],
        module_deps: dict[ScopeID, tuple[ScopeID, ...]],
    ) -> None:
        self._require_open_write("entities")
        self._scope_local_entities = local_entities
        self._module_exports = module_exports
        self._scope_use_visible = use_visible
        self._scope_use_ambiguous = use_ambiguous
        self._module_deps = module_deps

    def register_local_entity(self, scope_id: ScopeID, name: str, entity_id: EntityID, guard: GuardID) -> None:
        self._require_open_write("entities")
        self._scope_local_entities.setdefault(scope_id, {}).setdefault(name.lower(), []).append((entity_id, guard))

    def module_dependencies(self, scope_id: ScopeID) -> tuple[ScopeID, ...]:
        self._require_open_read()
        return self._module_deps.get(scope_id, ())

    def add_interface_record(self, record: CollectedInterfaceRecord) -> None:
        self._require_open_write("entities")
        self._interfaces.setdefault(record.scope_id, []).append(record)

    def interfaces_in_scope(self, scope_id: ScopeID) -> tuple[CollectedInterfaceRecord, ...]:
        self._require_open_read()
        return tuple(self._interfaces.get(scope_id, ()))

    def all_interfaces(self) -> tuple[CollectedInterfaceRecord, ...]:
        self._require_open_read()
        return tuple(rec for recs in self._interfaces.values() for rec in recs)

    def replace_interface_record(self, updated: CollectedInterfaceRecord) -> None:
        """Replace the interface record with the same scope, node, and guard."""
        self._require_open_write("entities")
        records = self._interfaces.get(updated.scope_id, ())
        target: CollectedInterfaceRecord | None = None
        for rec in records:
            if rec.node_id == updated.node_id and rec.guard == updated.guard:
                target = rec
                break
        if target is None:
            raise KeyError(f"no interface record for node {updated.node_id!r}")
        if target == updated:
            return
        bucket = self._interfaces[updated.scope_id]
        for idx, item in enumerate(bucket):
            if item is target:
                bucket[idx] = updated
        for scope_map in self._generic_use_map.values():
            for gname, entries in scope_map.items():
                for idx, (rec, g) in enumerate(entries):
                    if rec is target:
                        entries[idx] = (updated, g)

    def find_interface_proc(
        self, scope_id: ScopeID, proc_name: str
    ) -> CollectedInterfaceProcedure | None:
        self._require_open_read()
        low = proc_name.strip().lower()
        walk: ScopeID | None = scope_id
        visited: set[ScopeID] = set()
        while walk is not None and walk not in visited:
            visited.add(walk)
            for rec in self._interfaces.get(walk, ()):
                for ent in rec.entries:
                    if ent.proc_name == low:
                        return ent
            for rec, _g in self._generic_use_map.get(walk, {}).get("*", ()):
                for ent in rec.entries:
                    if ent.proc_name == low:
                        return ent
            for recs in self._generic_use_map.get(walk, {}).values():
                for rec, _g in recs:
                    for ent in rec.entries:
                        if ent.proc_name == low:
                            return ent
            walk = self.parent_scope_of(walk)
        return None

    def find_interface_procs_with_guards(
        self,
        scope_id: ScopeID,
        proc_name: str,
        guard: GuardID,
        *,
        include_module_procedures: bool = False,
    ) -> tuple[tuple[GuardID, CollectedInterfaceProcedure], ...]:
        """Return guarded interface procedures matching *proc_name* visible in *scope_id*."""
        self._require_open_read()
        arena = self._arena
        low = proc_name.strip().lower()
        out: list[tuple[GuardID, CollectedInterfaceProcedure]] = []
        g_rem = guard
        walk: ScopeID | None = scope_id
        visited: set[ScopeID] = set()
        while walk is not None and walk not in visited and arena.satisfiable(g_rem) is not Proof.NO:
            visited.add(walk)
            for rec in self._interfaces.get(walk, ()):
                for ent in rec.entries:
                    if ent.proc_name == low and (include_module_procedures or not ent.is_module_procedure):
                        g_hit = arena.and_(g_rem, ent.guard)
                        if arena.satisfiable(g_hit) is not Proof.NO:
                            out.append((g_hit, ent))
                            g_rem = arena.and_(g_rem, arena.not_(g_hit))
                            if arena.satisfiable(g_rem) is Proof.NO:
                                return tuple(out)
            for rec, g_use in self._generic_use_map.get(walk, {}).get("*", ()):
                for ent in rec.entries:
                    if ent.proc_name == low and (include_module_procedures or not ent.is_module_procedure):
                        g_hit = arena.and_(g_rem, g_use, ent.guard)
                        if arena.satisfiable(g_hit) is not Proof.NO:
                            out.append((g_hit, ent))
                            g_rem = arena.and_(g_rem, arena.not_(g_hit))
                            if arena.satisfiable(g_rem) is Proof.NO:
                                return tuple(out)
            for gname, recs in self._generic_use_map.get(walk, {}).items():
                if gname == "*":
                    continue
                for rec, g_use in recs:
                    for ent in rec.entries:
                        if ent.proc_name == low and (include_module_procedures or not ent.is_module_procedure):
                            g_hit = arena.and_(g_rem, g_use, ent.guard)
                            if arena.satisfiable(g_hit) is not Proof.NO:
                                out.append((g_hit, ent))
                                g_rem = arena.and_(g_rem, arena.not_(g_hit))
                                if arena.satisfiable(g_rem) is Proof.NO:
                                    return tuple(out)
            parent = self.parent_scope_of(walk)
            if parent is not None:
                g_rem = arena.and_(g_rem, self._import_allowed_guard(walk, low))
            walk = parent
        return tuple(out)

    def register_generic_use(
        self, scope_id: ScopeID, generic_name: str, record: CollectedInterfaceRecord, guard: GuardID
    ) -> None:
        self._require_open_write("entities")
        self._generic_use_map.setdefault(scope_id, {}).setdefault(generic_name.lower(), []).append(
            (record, guard)
        )

    def add_derived_type(self, record: CollectedDerivedTypeRecord) -> None:
        self._require_open_write("entities")
        self._derived_types.append(record)
        self._derived_types_by_id[record.type_id] = record
        self._derived_types_by_entity[record.entity_id] = record
        self._derived_types_by_scope_name.setdefault((record.scope_id, record.name), []).append(record)

    def derived_types(self) -> tuple[CollectedDerivedTypeRecord, ...]:
        self._require_open_read()
        return tuple(self._derived_types)

    def derived_type_for_id(self, type_id: TypeID) -> CollectedDerivedTypeRecord | None:
        self._require_open_read()
        return self._derived_types_by_id.get(type_id)

    def derived_type_for_entity(self, entity_id: EntityID) -> CollectedDerivedTypeRecord | None:
        self._require_open_read()
        return self._derived_types_by_entity.get(entity_id)

    def resolve_derived_types_in_scope(
        self, scope_id: ScopeID, type_name: str, guard: GuardID
    ) -> tuple[tuple[GuardID, CollectedDerivedTypeRecord], ...]:
        self._require_open_read()
        low = type_name.strip().lower()
        arena = self._arena
        out_by_tid: dict[TypeID, tuple[GuardID, CollectedDerivedTypeRecord]] = {}
        res = self.resolve_name_in_scope(scope_id, low, guard)
        for rc in res.cases:
            dt = self._derived_types_by_entity.get(rc.entity_id)
            if dt is None:
                continue
            inter = arena.and_(guard, rc.guard, dt.guard)
            if arena.satisfiable(inter) is Proof.NO:
                continue
            if dt.type_id in out_by_tid:
                prev_g, prev_dt = out_by_tid[dt.type_id]
                out_by_tid[dt.type_id] = (arena.or_(prev_g, inter), prev_dt)
            else:
                out_by_tid[dt.type_id] = (inter, dt)
        if out_by_tid:
            return tuple(out_by_tid.values())
        walk: ScopeID | None = scope_id
        visited: set[ScopeID] = set()
        while walk is not None and walk not in visited:
            visited.add(walk)
            found_in_scope: dict[TypeID, tuple[GuardID, CollectedDerivedTypeRecord]] = {}
            for dt in self._derived_types_by_scope_name.get((walk, low), ()):
                inter = arena.and_(guard, dt.guard)
                if arena.satisfiable(inter) is Proof.NO:
                    continue
                if dt.type_id in found_in_scope:
                    prev_g, prev_dt = found_in_scope[dt.type_id]
                    found_in_scope[dt.type_id] = (arena.or_(prev_g, inter), prev_dt)
                else:
                    found_in_scope[dt.type_id] = (inter, dt)
            if found_in_scope:
                return tuple(found_in_scope.values())
            walk = self.parent_scope_of(walk)
        return ()

    def resolve_derived_type_in_scope(
        self, scope_id: ScopeID, type_name: str, guard: GuardID
    ) -> CollectedDerivedTypeRecord | None:
        matches = self.resolve_derived_types_in_scope(scope_id, type_name, guard)
        return matches[0][1] if matches else None

    def derived_type_ancestors(
        self, type_id: TypeID, guard: GuardID
    ) -> tuple[tuple[GuardID, CollectedDerivedTypeRecord], ...]:
        """Return ordered EXTENDS ancestor (intersected_guard, record) pairs from immediate parent up."""
        self._require_open_read()
        out: list[tuple[GuardID, CollectedDerivedTypeRecord]] = []
        visited: set[tuple[TypeID, GuardID]] = {(type_id, guard)}
        start = self._derived_types_by_id.get(type_id)
        if start is None:
            return ()
        queue: list[tuple[GuardID, CollectedDerivedTypeRecord]] = [(guard, start)]
        while queue:
            cur_guard, cur = queue.pop(0)
            if not cur.extends_name:
                continue
            for inter, parent_dt in self.resolve_derived_types_in_scope(
                cur.scope_id, cur.extends_name, cur_guard
            ):
                key = (parent_dt.type_id, inter)
                if key in visited:
                    continue
                visited.add(key)
                out.append((inter, parent_dt))
                queue.append((inter, parent_dt))
        return tuple(out)

    def resolve_type_binding(
        self, type_id: TypeID, binding_name: str, guard: GuardID
    ) -> tuple[CollectedTypeBindingRecord, CollectedDerivedTypeRecord] | None:
        """Resolve a type-bound procedure or generic binding on *type_id* or its EXTENDS ancestors."""
        self._require_open_read()
        low = binding_name.strip().lower()
        arena = self.guard_arena()
        first_generic: CollectedTypeBindingRecord | None = None
        first_generic_dt: CollectedDerivedTypeRecord | None = None
        merged_generics: list[str] = []
        merged_generic_guards: dict[str, GuardID] = {}
        generic_guards_all: list[GuardID] = []

        def _collect_from(
            rec_dt: CollectedDerivedTypeRecord, eff_guard: GuardID
        ) -> tuple[CollectedTypeBindingRecord, CollectedDerivedTypeRecord] | None:
            nonlocal first_generic, first_generic_dt
            first_spec: CollectedTypeBindingRecord | None = None
            first_spec_key: tuple[str, bool, str, str, bool, bool] | None = None
            spec_guards: list[GuardID] = []
            for b in rec_dt.bindings:
                if b.name != low:
                    continue
                inter = arena.and_(eff_guard, b.guard)
                if arena.satisfiable(inter) is Proof.NO:
                    continue
                if not b.generics:
                    if first_generic is None:
                        key = (
                            b.target,
                            b.nopass,
                            b.pass_arg,
                            b.iface,
                            b.deferred,
                            b.non_overridable,
                        )
                        if first_spec is None:
                            first_spec = b
                            first_spec_key = key
                            spec_guards.append(inter)
                        elif key == first_spec_key:
                            spec_guards.append(inter)
                    continue
                if first_generic is None:
                    first_generic = b
                    first_generic_dt = rec_dt
                generic_guards_all.append(inter)
                for spec in b.generics:
                    if spec not in merged_generic_guards:
                        merged_generics.append(spec)
                        merged_generic_guards[spec] = inter
                    else:
                        merged_generic_guards[spec] = arena.or_(
                            merged_generic_guards[spec], inter
                        )
            if first_spec is not None and first_generic is None:
                merged_g = (
                    spec_guards[0]
                    if len(spec_guards) == 1
                    else arena.or_(*spec_guards)
                )
                return (
                    first_spec
                    if merged_g == first_spec.guard
                    else replace(first_spec, guard=merged_g)
                ), rec_dt
            return None

        dt = self._derived_types_by_id.get(type_id)
        if dt is not None:
            direct = _collect_from(dt, guard)
            if direct is not None:
                return direct
        for anc_guard, anc_dt in self.derived_type_ancestors(type_id, guard):
            direct = _collect_from(anc_dt, anc_guard)
            if direct is not None:
                return direct
        if first_generic is not None and first_generic_dt is not None:
            merged_gen_g = (
                generic_guards_all[0]
                if len(generic_guards_all) == 1
                else arena.or_(*generic_guards_all)
            )
            return (
                replace(
                    first_generic,
                    generics=tuple(merged_generics),
                    guard=merged_gen_g,
                    generic_guards=tuple(
                        (s, merged_generic_guards[s]) for s in merged_generics
                    ),
                ),
                first_generic_dt,
            )
        return None

    def visible_generics_in_scope(
        self, scope_id: ScopeID, generic_name: str
    ) -> tuple[tuple[CollectedInterfaceRecord, GuardID], ...]:
        self._require_open_read()
        low = generic_name.strip().lower()
        out: list[tuple[CollectedInterfaceRecord, GuardID]] = []
        walk: ScopeID | None = scope_id
        visited: set[ScopeID] = set()
        while walk is not None and walk not in visited:
            visited.add(walk)
            for rec in self._interfaces.get(walk, ()):
                if rec.generic_name == low:
                    out.append((rec, rec.guard))
            for rec, g in self._generic_use_map.get(walk, {}).get(low, ()):
                out.append((rec, g))
            walk = self.parent_scope_of(walk)
        return tuple(out)

    def generic_uses_in_scope(
        self, scope_id: ScopeID
    ) -> dict[str, tuple[tuple[CollectedInterfaceRecord, GuardID], ...]]:
        self._require_open_read()
        return {
            k: tuple(v)
            for k, v in self._generic_use_map.get(scope_id, {}).items()
        }

    def resolve_generic_specific(
        self,
        scope_id: ScopeID,
        generic_name: str,
        actual_facts: Sequence[tuple[str | None, TypeExpr | None, int]],
        is_subroutine: bool,
        guard: GuardID,
        entity_type_gvs: Mapping[EntityID, Any] | None = None,
        entity_shapes: Mapping[EntityID, Any] | None = None,
    ) -> tuple[str, CollectedUnitRecord | None, CollectedInterfaceProcedure | None, CollectedEntryRecord | None] | None:
        """Resolve a call to a generic interface name against visible specific procedures."""
        generics = self.visible_generics_in_scope(scope_id, generic_name)
        if not generics:
            return None
        decls_by_key = self.scope_decls_by_key()
        units_by_eid = self._units_by_proc_eid
        mod_procs_by_mod_and_name = self._mod_procs_by_mod_and_name
        entries_by_eid = self._entries_by_eid
        units_by_scope = self._units_by_scope
        candidates: list[
            tuple[str, CollectedUnitRecord | None, CollectedInterfaceProcedure | None, CollectedEntryRecord | None]
        ] = []
        seen_names: set[tuple[ScopeID, str]] = set()
        for irec, ig in generics:
            if self._arena.satisfiable(self._arena.and_(guard, ig)) is Proof.NO:
                continue
            entry_by_name = {e.proc_name: e for e in irec.entries}
            irec_unit = units_by_scope.get(irec.scope_id)
            irec_mod_name = (
                irec_unit.name
                if irec_unit is not None and irec_unit.unit_kind == "Module"
                else irec_unit.ancestor_module_name
                if irec_unit is not None and irec_unit.unit_kind == "Submodule"
                else ""
            )
            for sp_name in (*irec.module_procedures, *irec.procedures):
                if (irec.scope_id, sp_name) in seen_names:
                    continue
                seen_names.add((irec.scope_id, sp_name))
                target_unit: CollectedUnitRecord | None = None
                target_entry: CollectedEntryRecord | None = None
                if irec.scope_id != scope_id:
                    if irec_mod_name:
                        target_unit = mod_procs_by_mod_and_name.get((irec_mod_name, sp_name.lower()))
                    if target_unit is None:
                        res_def = self.resolve_name_in_scope(irec.scope_id, sp_name, guard)
                        for rc in res_def.cases:
                            if rc.entity_id in units_by_eid:
                                target_unit = units_by_eid[rc.entity_id]
                                break
                            if rc.entity_id in entries_by_eid:
                                target_unit, target_entry = entries_by_eid[rc.entity_id]
                                break
                    if target_unit is None:
                        target_unit = self.resolve_procedure_unit(irec.scope_id, sp_name)
                if target_unit is None:
                    res = self.resolve_name_in_scope(scope_id, sp_name, guard)
                    for rc in res.cases:
                        if rc.entity_id in units_by_eid:
                            target_unit = units_by_eid[rc.entity_id]
                            break
                        if rc.entity_id in entries_by_eid:
                            target_unit, target_entry = entries_by_eid[rc.entity_id]
                            break
                if target_unit is None and irec_mod_name:
                    target_unit = mod_procs_by_mod_and_name.get((irec_mod_name, sp_name.lower()))
                if target_unit is None:
                    target_unit = self.resolve_procedure_unit(scope_id, sp_name)
                if target_unit is None:
                    ext_ent = self.resolve_external_entry(irec.scope_id, sp_name) or self.resolve_external_entry(scope_id, sp_name)
                    if ext_ent is not None:
                        target_unit, target_entry = ext_ent
                iface_proc = (
                    entry_by_name.get(sp_name)
                    or self.find_interface_proc(scope_id, sp_name)
                    or (self.find_interface_proc(irec.scope_id, sp_name) if irec.scope_id != scope_id else None)
                )
                if target_unit is not None or iface_proc is not None:
                    candidates.append((sp_name, target_unit, iface_proc, target_entry))

        def _types_match(act_t: object, dum_t: TypeExpr | None, dum_is_proc: bool = False) -> bool:
            if isinstance(act_t, ProcedureActualType):
                return dum_is_proc
            if dum_is_proc:
                return False
            if act_t is None or dum_t is None:
                return True
            if isinstance(dum_t, UnlimitedPolymorphicTypeExpr):
                return True
            if isinstance(act_t, DerivedTypeExpr) and isinstance(dum_t, DerivedTypeExpr):
                if act_t.type_id == dum_t.type_id:
                    return True
                if dum_t.polymorphic:
                    return any(
                        anc_dt.type_id == dum_t.type_id
                        for _ag, anc_dt in self.derived_type_ancestors(act_t.type_id, guard)
                    )
                return False
            if not isinstance(act_t, IntrinsicTypeExpr) or not isinstance(dum_t, IntrinsicTypeExpr):
                return False
            if act_t.category is not dum_t.category:
                return False
            def _eff_kw(tp: IntrinsicTypeExpr) -> int:
                if isinstance(tp.kind, ExplicitKind) and isinstance(tp.kind.expression, IntegerLiteral):
                    return tp.kind.expression.value
                if tp.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.LOGICAL):
                    return self.int_width
                if tp.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
                    return self.real_width
                return 1

            return _eff_kw(act_t) == _eff_kw(dum_t)

        elem_fallback: tuple[str, CollectedUnitRecord | None, CollectedInterfaceProcedure | None, CollectedEntryRecord | None] | None = None
        for sp_name, u_rec, i_proc, e_rec in candidates:
            if u_rec is not None:
                if is_subroutine and u_rec.unit_kind == "Function":
                    continue
                if not is_subroutine and u_rec.unit_kind != "Function":
                    continue
                dnames = list(e_rec.dummy_names if e_rec is not None else u_rec.dummy_names)
                d_opt: dict[str, bool] = {}
                d_type: dict[str, TypeExpr | None] = {}
                d_types_all: dict[str, list[TypeExpr | None]] = {}
                d_rank: dict[str, int] = {}
                d_proc: dict[str, bool] = {}
                d_invalid = False
                for dn in dnames:
                    arms = decls_by_key.get((u_rec.unit_scope, dn), ())
                    bds = self._bound_declarations.get(arms[0].entity_id, ()) if arms else ()
                    d_opt[dn] = (
                        any(rc.value.optional for rc in bds[0].role.cases)
                        if bds
                        else any(a.is_optional for a in arms)
                    )
                    d_proc[dn] = (
                        any(rc.value.entity_kind is EntityKind.PROCEDURE or rc.value.external for rc in bds[0].role.cases)
                        if bds
                        else any(a.is_procedure or a.is_external for a in arms)
                    )
                    dt: TypeExpr | None = None
                    dt_cands: list[TypeExpr | None] = []
                    if bds:
                        if not bds[0].type.cases:
                            d_invalid = True
                            break
                        dt_cands = [
                            c.value for c in bds[0].type.cases
                            if self._arena.satisfiable(self._arena.and_(guard, c.guard)) is not Proof.NO
                        ]
                        dt = dt_cands[0] if dt_cands else bds[0].type.cases[0].value
                    elif arms and entity_type_gvs and arms[0].entity_id in entity_type_gvs:
                        gv = entity_type_gvs[arms[0].entity_id]
                        if not gv.cases:
                            d_invalid = True
                            break
                        dt_cands = [
                            c.value  # type: ignore[misc]
                            for c in gv.cases
                            if self._arena.satisfiable(self._arena.and_(guard, c.guard)) is not Proof.NO
                        ]
                        dt = dt_cands[0] if dt_cands else gv.cases[0].value  # type: ignore[assignment]
                    elif arms and entity_type_gvs is not None and not d_proc[dn]:
                        # Dummy was explicitly declared (not a procedure), yet produced
                        # no valid type in entity_type_gvs (e.g. unsupported kind arm).
                        inv_g = self.invalid_guard_for_node(arms[0].kind_selector_node) if arms[0].kind_selector_node is not None else self._arena.false()
                        if inv_g != self._arena.false():
                            d_invalid = True
                            break
                        raw_vt = arms[0].var_type
                        if arms[0].kind_value > 0 and "(" not in raw_vt:
                            raw_vt = f"{raw_vt}({arms[0].kind_value})"
                        elif arms[0].kind_name and "(" not in raw_vt:
                            raw_vt = f"{raw_vt}({arms[0].kind_name})"
                        dt = interface_type_str_to_expr(
                            raw_vt, arms[0].char_len_value,
                            builder=self, scope_id=u_rec.unit_scope, guard=guard,
                        )
                        dt_cands = [dt]
                    elif arms:
                        raw_vt = arms[0].var_type
                        if arms[0].kind_value > 0 and "(" not in raw_vt:
                            raw_vt = f"{raw_vt}({arms[0].kind_value})"
                        elif arms[0].kind_name and "(" not in raw_vt:
                            raw_vt = f"{raw_vt}({arms[0].kind_name})"
                        dt = interface_type_str_to_expr(
                            raw_vt, arms[0].char_len_value,
                            builder=self, scope_id=u_rec.unit_scope, guard=guard,
                        )
                        dt_cands = [dt]
                    else:
                        dt_cands = [None]
                    d_type[dn] = dt
                    d_types_all[dn] = dt_cands or [dt]
                    dr = 0
                    if bds and bds[0].shape.cases and hasattr(bds[0].shape.cases[0].value, "dimensions"):
                        dr = len(bds[0].shape.cases[0].value.dimensions)
                    elif arms and entity_shapes and arms[0].entity_id in entity_shapes:
                        sgv = entity_shapes[arms[0].entity_id]
                        if sgv.cases and hasattr(sgv.cases[0].value, "dimensions"):
                            dr = len(sgv.cases[0].value.dimensions)
                    elif arms:
                        dr = max((len(a.dim_specs) for a in arms if a.dim_specs), default=0)
                    d_rank[dn] = dr
                if d_invalid:
                    continue
                is_elem = u_rec.is_elemental
            elif i_proc is not None:
                if is_subroutine and bool(i_proc.return_type):
                    continue
                if not is_subroutine and not i_proc.return_type:
                    continue
                dnames = list(i_proc.param_names)
                d_opt = {dn: "OPTIONAL" in i_proc.param_attrs.get(dn, ()) for dn in dnames}
                d_proc = {
                    dn: (
                        "EXTERNAL" in i_proc.param_attrs.get(dn, ())
                        or any(pa.upper().startswith("PROCEDURE") for pa in i_proc.param_attrs.get(dn, ()))
                    )
                    for dn in dnames
                }
                d_type = {
                    dn: interface_type_str_to_expr(
                        i_proc.param_types.get(dn, ""),
                        i_proc.param_lengths.get(dn, 0),
                        builder=self,
                        scope_id=i_proc.scope_id,
                        guard=guard,
                        iface_uses=i_proc.uses,
                    )
                    for dn in dnames
                }
                d_rank = {dn: i_proc.param_ranks.get(dn, 0) for dn in dnames}
                is_elem = False
            else:
                continue

            if len(actual_facts) > len(dnames):
                continue
            matched: dict[str, tuple[object, int]] = {}
            pos = 0
            ok = True
            for kw, act_t, act_r in actual_facts:
                if kw is not None:
                    k_low = kw.lower()
                    if k_low not in dnames or k_low in matched:
                        ok = False
                        break
                    dn = k_low
                else:
                    if pos >= len(dnames):
                        ok = False
                        break
                    dn = dnames[pos]
                    pos += 1
                matched[dn] = (act_t, act_r)
                dt_cands_dn = d_types_all[dn] if u_rec is not None else [d_type[dn]]
                if not any(_types_match(act_t, cand_dt, d_proc.get(dn, False)) for cand_dt in dt_cands_dn):
                    ok = False
                    break
                if act_r != d_rank[dn] and not (is_elem and d_rank[dn] == 0 and act_r > 0):
                    ok = False
                    break
            if not ok:
                continue
            if any(dn not in matched and not d_opt.get(dn, False) for dn in dnames):
                continue
            if not is_elem:
                return (sp_name, u_rec, i_proc, e_rec)
            if elem_fallback is None:
                elem_fallback = (sp_name, u_rec, i_proc, e_rec)
        return elem_fallback

    def module_export_guard(self, mod_scope: ScopeID, name: str) -> GuardID:
        self._require_open_read()
        entries = self._module_exports.get(mod_scope, {}).get(name.lower(), ())
        if not entries:
            return self._arena.false()
        return self._arena.or_(*(g for _, g, _ in entries))

    def record_host_capture(self, child_scope: ScopeID, host_eid: EntityID, guard: GuardID) -> None:
        self._require_open_write("references")
        self._host_captures.setdefault(child_scope, []).append((host_eid, guard))

    def host_captures(self, child_scope: ScopeID) -> tuple[tuple[EntityID, GuardID], ...]:
        self._require_open_read()
        return tuple(self._host_captures.get(child_scope, ()))

    def set_internal_proc_scc_info(
        self,
        host_scope: ScopeID,
        topo_order: tuple[ScopeID, ...],
        recursive_scopes: frozenset[ScopeID],
    ) -> None:
        self._require_open_write("entities")
        self._internal_proc_topo[host_scope] = topo_order
        self._internal_proc_recursive[host_scope] = recursive_scopes

    def internal_proc_topo_order(self, host_scope: ScopeID) -> tuple[ScopeID, ...]:
        self._require_open_read()
        return self._internal_proc_topo.get(host_scope, ())

    def is_recursive_internal_proc(self, proc_scope: ScopeID, host_scope: ScopeID) -> bool:
        self._require_open_read()
        return proc_scope in self._internal_proc_recursive.get(host_scope, frozenset())

    def _import_allowed_guard(self, sid: ScopeID, low: str) -> GuardID:
        arena = self._arena
        imps = self._import_records.get(sid, ())
        if not imps:
            if sid.kind is ScopeKind.INTERFACE:
                return arena.false()
            return arena.true()
        allowed = arena.true() if sid.kind is not ScopeKind.INTERFACE else arena.false()
        none_g = arena.false()
        only_g = arena.false()
        only_allows = arena.false()
        add_g = arena.false()
        for imp in imps:
            if imp.mode == "NONE":
                none_g = arena.or_(none_g, imp.guard)
            elif imp.mode == "ONLY":
                only_g = arena.or_(only_g, imp.guard)
                if low in imp.names:
                    only_allows = arena.or_(only_allows, imp.guard)
            elif imp.mode == "ALL":
                if sid.kind is ScopeKind.INTERFACE:
                    allowed = arena.or_(allowed, imp.guard)
            elif imp.mode == "ADD":
                if low in imp.names:
                    add_g = arena.or_(add_g, imp.guard)
        if sid.kind is ScopeKind.INTERFACE:
            return arena.and_(
                arena.or_(allowed, add_g, only_allows),
                arena.not_(none_g),
            )
        return arena.and_(
            arena.or_(
                arena.and_(allowed, arena.not_(only_g)),
                only_allows,
                add_g,
            ),
            arena.not_(none_g),
        )

    def _walk_resolve_name(
        self,
        cur_scope: ScopeID,
        g_rem: GuardID,
        via_host: bool,
        low: str,
        cases: list[ResolvedBindingCase],
        ambig_guards: list[GuardID],
    ) -> GuardID:
        arena = self._arena
        if arena.satisfiable(g_rem) is Proof.NO:
            return g_rem
        # 1. Local declarations in cur_scope
        local_entries = self._scope_local_entities.get(cur_scope, {}).get(low, [])
        g_local_total = arena.false()
        for eid, g_decl in local_entries:
            g_hit = arena.and_(g_rem, g_decl)
            if arena.satisfiable(g_hit) is not Proof.NO:
                edge = (
                    AssociationEdge(
                        kind=AssociationStepKind.HOST_ASSOCIATION,
                        source_scope=cur_scope,
                        target_entity=eid,
                        local_name=low,
                        original_name=low,
                        guard=g_hit,
                        site_node=eid.declaration_node,
                        path=(eid,),
                    )
                    if via_host
                    else None
                )
                cases.append(ResolvedBindingCase(guard=g_hit, entity_id=eid, edge=edge))
                g_local_total = arena.or_(g_local_total, g_decl)
        g_rem = arena.and_(g_rem, arena.not_(g_local_total))
        if arena.satisfiable(g_rem) is Proof.NO:
            return g_rem

        # 2. USE-associated entities in cur_scope
        g_amb = self._scope_use_ambiguous.get(cur_scope, {}).get(low, arena.false())
        g_amb_hit = arena.and_(g_rem, g_amb)
        if arena.satisfiable(g_amb_hit) is not Proof.NO:
            ambig_guards.append(g_amb_hit)
        use_entries = self._scope_use_visible.get(cur_scope, {}).get(low, ())
        g_use_total = arena.false()
        for eid, g_u, path in use_entries:
            g_hit = arena.and_(g_rem, g_u, arena.not_(g_amb))
            if arena.satisfiable(g_hit) is not Proof.NO:
                kind = (
                    AssociationStepKind.HOST_ASSOCIATION
                    if via_host
                    else AssociationStepKind.USE_ASSOCIATION
                )
                cases.append(
                    ResolvedBindingCase(
                        guard=g_hit,
                        entity_id=eid,
                        edge=AssociationEdge(
                            kind=kind,
                            source_scope=cur_scope,
                            target_entity=eid,
                            local_name=low,
                            original_name=low,
                            guard=g_hit,
                            site_node=eid.declaration_node,
                            path=path,
                        ),
                    )
                )
                g_use_total = arena.or_(g_use_total, g_u)
        g_rem = arena.and_(g_rem, arena.not_(arena.or_(g_use_total, g_amb_hit)))
        if arena.satisfiable(g_rem) is Proof.NO:
            return g_rem

        # 3. Host association to parent scope
        parent = self.parent_scope_of(cur_scope)
        if parent is not None:
            allowed = self._import_allowed_guard(cur_scope, low)
            g_host = arena.and_(g_rem, allowed)
            if arena.satisfiable(g_host) is not Proof.NO:
                g_host_rem = self._walk_resolve_name(
                    parent, g_host, True, low, cases, ambig_guards)
                g_bound_in_host = arena.and_(g_host, arena.not_(g_host_rem))
                g_rem = arena.and_(g_rem, arena.not_(g_bound_in_host))
        return g_rem

    def resolve_name_in_scope(
        self,
        scope_id: ScopeID,
        name: str,
        ref_guard: GuardID,
    ) -> Any:
        """Resolve *name* in *scope_id* under *ref_guard* with complement-guard shadowing."""
        self._require_open_read()
        arena = self._arena
        low = name.lower()
        if ref_guard == _TRUE_GUARD and not arena._constraints:
            local_map = self._scope_local_entities.get(scope_id)
            local_entries = local_map.get(low) if local_map is not None else None
            if local_entries:
                if len(local_entries) == 1 and local_entries[0][1] == _TRUE_GUARD:
                    return ResolvedNameResult(
                        cases=(ResolvedBindingCase(guard=_TRUE_GUARD, entity_id=local_entries[0][0], edge=None),),
                        ambiguous_guard=_FALSE_GUARD,
                        unresolved_guard=_FALSE_GUARD,
                    )
            else:
                amb_map = self._scope_use_ambiguous.get(scope_id)
                amb = amb_map.get(low) if amb_map is not None else None
                if amb is None or amb == _FALSE_GUARD:
                    use_map = self._scope_use_visible.get(scope_id)
                    use_entries = use_map.get(low) if use_map is not None else None
                    if use_entries and len(use_entries) == 1 and use_entries[0][1] == _TRUE_GUARD:
                        eid, _, path = use_entries[0]
                        return ResolvedNameResult(
                            cases=(
                                ResolvedBindingCase(
                                    guard=_TRUE_GUARD,
                                    entity_id=eid,
                                    edge=AssociationEdge(
                                        kind=AssociationStepKind.USE_ASSOCIATION,
                                        source_scope=scope_id,
                                        target_entity=eid,
                                        local_name=low,
                                        original_name=low,
                                        guard=_TRUE_GUARD,
                                        site_node=eid.declaration_node,
                                        path=path,
                                    ),
                                ),
                            ),
                            ambiguous_guard=_FALSE_GUARD,
                            unresolved_guard=_FALSE_GUARD,
                        )
        cases: list[ResolvedBindingCase] = []
        ambig_guards: list[GuardID] = []
        unresolved = self._walk_resolve_name(scope_id, ref_guard, False, low, cases, ambig_guards)
        ambiguous = arena.or_(*ambig_guards) if ambig_guards else arena.false()
        return ResolvedNameResult(
            cases=tuple(cases),
            ambiguous_guard=ambiguous,
            unresolved_guard=unresolved,
        )

    def set_implicit_none(self, scope_id: ScopeID, guard: GuardID) -> None:
        self._require_open_write("entities")
        existing = self._implicit_none.get(scope_id)
        self._implicit_none[scope_id] = (
            guard if existing is None else self._arena.or_(existing, guard)
        )

    def implicit_none_guard(self, scope_id: ScopeID, name: str | None = None) -> GuardID:
        """Return guard under which IMPLICIT NONE applies in *scope_id* (inheriting host per F2018 8.7)."""
        self._require_open_read()
        arena = self._arena
        local_none = self._implicit_none.get(scope_id, arena.false())
        if scope_id.kind is ScopeKind.INTERFACE:
            return local_none
        parent = self.parent_scope_of(scope_id)
        if parent is None or parent.kind is ScopeKind.INTERFACE:
            return local_none
        parent_none = self.implicit_none_guard(parent, name)
        if parent_none == arena.false():
            return local_none
        if name:
            ch = name[:1].lower()
            rule_guards = [r.guard for r in self._implicit_rules.get(scope_id, ()) if r.letter == ch]
            if rule_guards:
                rule_cov = arena.or_(*rule_guards)
                return arena.or_(local_none, arena.and_(parent_none, arena.not_(rule_cov)))
        return arena.or_(local_none, parent_none)

    def is_implicit_none(self, scope_id: ScopeID, guard: GuardID) -> bool:
        self._require_open_read()
        none_guard = self._implicit_none.get(scope_id, self._arena.false())
        return self._arena.implies(guard, none_guard) is Proof.YES

    def add_implicit_rule(self, rule: CollectedImplicitRule) -> None:
        self._require_open_write("entities")
        self._implicit_rules.setdefault(rule.scope_id, []).append(rule)

    def implicit_rules_for_scope(self, scope_id: ScopeID) -> tuple[CollectedImplicitRule, ...]:
        self._require_open_read()
        return tuple(self._implicit_rules.get(scope_id, ()))

    def effective_implicit_rules(
        self,
        scope_id: ScopeID,
        name: str,
        guard: GuardID,
    ) -> tuple[tuple[GuardID, CollectedImplicitRule], ...]:
        """Return guarded IMPLICIT rules effective for *name* in *scope_id* (per F2018 8.7)."""
        self._require_open_read()
        ch = name[:1].lower()
        if not ch:
            return ()
        arena = self._arena
        remaining = guard
        out: list[tuple[GuardID, CollectedImplicitRule]] = []
        cur: ScopeID | None = scope_id
        visited: set[ScopeID] = set()
        while (
            cur is not None
            and cur not in visited
            and arena.satisfiable(remaining) is not Proof.NO
        ):
            visited.add(cur)
            local_none = self._implicit_none.get(cur, arena.false())
            if local_none != arena.false():
                remaining = arena.and_(remaining, arena.not_(local_none))
                if arena.satisfiable(remaining) is Proof.NO:
                    break
            for rule in reversed(self._implicit_rules.get(cur, ())):
                if rule.letter != ch:
                    continue
                hit = arena.and_(remaining, rule.guard)
                if arena.satisfiable(hit) is Proof.NO:
                    continue
                out.append((hit, rule))
                remaining = arena.and_(remaining, arena.not_(hit))
                if arena.satisfiable(remaining) is Proof.NO:
                    break
            if cur.kind is ScopeKind.INTERFACE:
                break
            parent = self.parent_scope_of(cur)
            if parent is None or parent.kind is ScopeKind.INTERFACE:
                break
            cur = parent
        return tuple(out)

    def add_decl_arm(self, arm: CollectedDeclArm) -> None:
        self._require_open_write("entities")
        self._decl_arms.setdefault((arm.scope_id, arm.var_name), []).append(arm)
        self._decl_arms_by_scope.setdefault(arm.scope_id, {}).setdefault(arm.var_name, []).append(arm)
        self._decl_arms_by_entity.setdefault(arm.entity_id, []).append(arm)
        self._scope_decls_by_key_cache = None
        self._decl_arms_for_scope_cache.pop(arm.scope_id, None)

    def decl_arms_for_scope(self, scope_id: ScopeID) -> Mapping[str, tuple[CollectedDeclArm, ...]]:
        self._require_open_read()
        cached = self._decl_arms_for_scope_cache.get(scope_id)
        if cached is not None:
            return cached
        by_name = self._decl_arms_by_scope.get(scope_id)
        built = MappingProxyType(
            {name: tuple(arms) for name, arms in by_name.items()} if by_name else {}
        )
        self._decl_arms_for_scope_cache[scope_id] = built
        return built

    def decl_arms_for_key(self, scope_id: ScopeID, var_name: str) -> tuple[CollectedDeclArm, ...]:
        self._require_open_read()
        return tuple(self._decl_arms.get((scope_id, var_name), ()))

    def decl_arms_for_entity(self, entity_id: EntityID) -> tuple[CollectedDeclArm, ...]:
        self._require_open_read()
        return tuple(self._decl_arms_by_entity.get(entity_id, ()))

    def scope_decls_by_key(self) -> dict[tuple[ScopeID, str], tuple[CollectedDeclArm, ...]]:
        self._require_open_read()
        cached = self._scope_decls_by_key_cache
        if cached is None:
            cached = {k: tuple(v) for k, v in self._decl_arms.items()}
            self._scope_decls_by_key_cache = cached
        return cached

    def replace_decl_arms(
        self,
        scope_id: ScopeID,
        var_name: str,
        arms: Sequence[CollectedDeclArm],
    ) -> None:
        self._require_open_write("entities")
        old_arms = self._decl_arms.get((scope_id, var_name), ())
        arms_list = list(arms)
        self._decl_arms[(scope_id, var_name)] = arms_list
        self._decl_arms_by_scope.setdefault(scope_id, {})[var_name] = arms_list
        if old_arms:
            old_ids = {id(a) for a in old_arms}
            for eid in {a.entity_id for a in old_arms}:
                remaining = [
                    a for a in self._decl_arms_by_entity.get(eid, ())
                    if id(a) not in old_ids
                ]
                if remaining:
                    self._decl_arms_by_entity[eid] = remaining
                else:
                    self._decl_arms_by_entity.pop(eid, None)
        for arm in arms_list:
            self._decl_arms_by_entity.setdefault(arm.entity_id, []).append(arm)
        self._scope_decls_by_key_cache = None
        self._decl_arms_for_scope_cache.pop(scope_id, None)

    def set_entity_name(self, entity_id: EntityID, name: str) -> None:
        self._require_open_write("entities")
        self._entity_names[entity_id] = name

    def entity_name(self, entity_id: EntityID) -> str:
        self._require_open_read()
        return self._entity_names[entity_id]

    def add_ref_record(self, rec: CollectedRefRecord) -> None:
        self._require_open_write("references")
        self._ref_records.append(rec)
        self._node_ref_ids[rec.node_id] = rec.reference_id

    def ref_records(self) -> tuple[CollectedRefRecord, ...]:
        self._require_open_read()
        return tuple(self._ref_records)

    def ref_id_for_node(self, node_id: NodeID) -> ReferenceID | None:
        self._require_open_read()
        return self._node_ref_ids.get(node_id)

    def associate_node_record(self, node_id: NodeID, record_id: BoundRecordID) -> None:
        self._require_open_write()
        bucket = self._node_record_ids.setdefault(node_id, [])
        if record_id not in bucket:
            bucket.append(record_id)

    def _wrap_single_guard_value(self, guard: GuardID, value: _T) -> GuardedValue[_T]:
        return GuardedValue(
            domain=guard,
            cases=(GuardedCase(guard, value, ()),),
            missing=_FALSE_GUARD,
            conflict=_FALSE_GUARD,
            unknown=_FALSE_GUARD,
            evidence=(),
        )

    def _rank_to_shape(self, rank: int, guard: GuardID) -> ShapeState:
        if rank <= 0:
            return _NO_SHAPE
        return ShapeSpec(
            form=self._wrap_single_guard_value(guard, ShapeForm.EXPLICIT_SHAPE),
            rank=self._wrap_single_guard_value(guard, rank),
            dimensions=(),
            codimensions=(),
        )

    def set_solved_expr(self, fact: SolvedExprFact) -> None:
        self._require_open_write("types")
        self._solved_exprs[fact.node_id] = fact
        if fact.guarded_type is not None:
            self._expr_guarded_types[fact.node_id] = fact.guarded_type
        elif fact.type_expr is not None:
            self._expr_guarded_types[fact.node_id] = self._wrap_single_guard_value(
                fact.guard, fact.type_expr
            )
        if fact.guarded_shape is not None:
            self._expr_guarded_shapes[fact.node_id] = fact.guarded_shape
        elif fact.guarded_rank is not None:
            gr = fact.guarded_rank
            self._expr_guarded_shapes[fact.node_id] = GuardedValue(
                domain=gr.domain,
                cases=tuple(
                    GuardedCase(c.guard, self._rank_to_shape(c.value, c.guard), c.provenance)
                    for c in gr.cases
                ),
                missing=gr.missing,
                conflict=gr.conflict,
                unknown=gr.unknown,
                evidence=gr.evidence,
            )
        elif fact.rank <= 0 and fact.guard == _TRUE_GUARD:
            self._expr_guarded_shapes[fact.node_id] = _TRUE_NO_SHAPE_GV
        else:
            self._expr_guarded_shapes[fact.node_id] = self._wrap_single_guard_value(
                fact.guard, self._rank_to_shape(fact.rank, fact.guard)
            )
        if fact.guarded_constant is not None:
            self._expr_guarded_constants[fact.node_id] = fact.guarded_constant
        elif fact.const_value is not None:
            self._expr_guarded_constants[fact.node_id] = self._wrap_single_guard_value(
                fact.guard, fact.const_value
            )
        else:
            self._expr_guarded_constants.pop(fact.node_id, None)

    def solved_expr(self, node_id: NodeID) -> SolvedExprFact | None:
        self._require_open_read()
        return self._solved_exprs.get(node_id)

    def set_param_value(
        self, entity_id: EntityID, value: GuardedValue[ParameterValue]
    ) -> None:
        self._require_open_write("values")
        self._param_values[entity_id] = value

    def param_value(
        self, entity_id: EntityID
    ) -> GuardedValue[ParameterValue] | None:
        self._require_open_read()
        return self._param_values.get(entity_id)

    def param_values(
        self,
    ) -> tuple[tuple[EntityID, GuardedValue[ParameterValue]], ...]:
        self._require_open_read()
        return tuple(self._param_values.items())

    def expr_guarded_types(self) -> tuple[tuple[NodeID, GuardedValue[TypeExpr]], ...]:
        self._require_open_read()
        return tuple(self._expr_guarded_types.items())

    def expr_guarded_shapes(self) -> tuple[tuple[NodeID, GuardedValue[ShapeState]], ...]:
        self._require_open_read()
        return tuple(self._expr_guarded_shapes.items())

    def expr_guarded_constants(
        self,
    ) -> tuple[tuple[NodeID, GuardedValue[SemanticConstValue]], ...]:
        self._require_open_read()
        return tuple(self._expr_guarded_constants.items())

    def add_bound_declaration(self, entity_id: EntityID, decl: BoundDeclaration) -> None:
        self._require_open_write("entities")
        self._bound_declarations.setdefault(entity_id, []).append(decl)

    def bound_declarations(self, entity_id: EntityID) -> tuple[BoundDeclaration, ...]:
        self._require_open_read()
        return tuple(self._bound_declarations.get(entity_id, ()))

    def add_write_plan(self, record: WritePlanRecord) -> None:
        self._require_open_write("operations")
        self._write_plans[record.plan_id] = record
        self._operations[record.plan_id] = record.io_plan

    def add_procedure_plan(self, plan_id: PlanID, plan: ProcedurePlan) -> None:
        self._require_open_write("operations")
        self._operations[plan_id] = plan
        self._procedure_plans_cache = None
        if plan.owner not in self._procedure_plans:
            self._procedure_plans[plan.owner] = plan

    def procedure_plan_for_scope(self, scope_id: ScopeID) -> ProcedurePlan | None:
        self._require_open_read()
        return self._procedure_plans.get(scope_id)

    def write_plans(self) -> tuple[WritePlanRecord, ...]:
        self._require_open_read()
        return tuple(self._write_plans.values())

    def _remap_source_value(
        self,
        value: Any,
        prog_idx: int,
        *,
        owner_guard: GuardID | None = None,
    ) -> Any:
        if owner_guard is None:
            is_id = self._identity_guard_programs.get(prog_idx)
            if is_id is None:
                gd = self._source_programs[prog_idx].guard_domain
                is_id = not gd.unknowns and (
                    not gd.atoms
                    or all(
                        self._guard_map.get((atom.key, prog_idx)) == GuardID(("atom", atom.key))
                        for atom in gd.atoms
                    )
                )
                self._identity_guard_programs[prog_idx] = is_id
            if is_id:
                return value
        vtype = type(value)
        if vtype in _REMAP_LEAF_TYPES:
            return value
        if vtype is SourceActual and (
            type(value.value) is ExpressionActual
            or type(value.value) is PercentValueActual
        ):
            return value
        if vtype is GuardID:
            return self.remap_guard(value, prog_idx)
        if vtype is tuple:
            n_val = len(value)
            if n_val == 0:
                return value
            if n_val == 1:
                it0 = value[0]
                if type(it0) in _REMAP_LEAF_TYPES:
                    return value
                new0 = self._remap_source_value(it0, prog_idx, owner_guard=owner_guard)
                return value if new0 is it0 else (new0,)
            remap_val = self._remap_source_value
            leaf_types = _REMAP_LEAF_TYPES
            changed = False
            out_list: list[Any] | None = None
            for idx, item in enumerate(value):
                if type(item) in leaf_types:
                    if out_list is not None:
                        out_list.append(item)
                    continue
                new_item = remap_val(item, prog_idx, owner_guard=owner_guard)
                if new_item is not item:
                    if out_list is None:
                        out_list = list(value[:idx])
                    changed = True
                if out_list is not None:
                    out_list.append(new_item)
            return tuple(out_list) if changed and out_list is not None else value
        if vtype is SourceField:
            items = value.items
            if not items or (len(items) == 1 and type(items[0]) in _REMAP_LEAF_TYPES):
                return value
            new_items = self._remap_source_value(
                items, prog_idx, owner_guard=owner_guard
            )
            if new_items is items:
                return value
            return SourceField(field_key=value.field_key, name=value.name, items=new_items)
        if vtype is SourceNode:
            new_guard = self.remap_guard(value.source_guard, prog_idx)
            if owner_guard is not None and new_guard == self._arena.true():
                new_guard = owner_guard
            new_fields = self._remap_source_value(
                value.fields, prog_idx, owner_guard=owner_guard
            )
            if new_guard == value.source_guard and new_fields is value.fields:
                return value
            return SourceNode(
                node_id=value.node_id,
                kind=value.kind,
                origin=value.origin,
                source_guard=new_guard,
                fields=new_fields,
                syntax_class=value.syntax_class,
            )
        if isinstance(value, Enum):
            return value
        if is_dataclass(value) and not isinstance(value, type):
            changes = {}
            fld_names = _REMAP_DC_FIELDS.get(vtype)
            if fld_names is None:
                fld_names = tuple(vtype.__dataclass_fields__.keys())
                _REMAP_DC_FIELDS[vtype] = fld_names
            true_guard = self._arena.true()
            remap_val = self._remap_source_value
            for fld_name in fld_names:
                old_val = getattr(value, fld_name)
                new_val = remap_val(
                    old_val, prog_idx, owner_guard=owner_guard
                )
                if (
                    owner_guard is not None
                    and fld_name == "source_guard"
                    and type(new_val) is GuardID
                    and new_val == true_guard
                ):
                    new_val = owner_guard
                if new_val is not old_val:
                    changes[fld_name] = new_val
            return replace(cast(Any, value), **changes) if changes else value
        return value

    def finalize_bound_nodes(self) -> None:
        """Materialize immutable BoundNodes for every registered SourceNode."""
        self._require_open_write()
        root_ids: set[NodeID] = {u.unit_node_id for u in self._units}
        remap_guard = self.remap_guard
        remap_val = self._remap_source_value
        add_bound_node = self.add_bound_node
        node_record_ids = self._node_record_ids
        for node_id, (prog_idx, src_node, remapped_guard) in self._source_nodes.items():
            orig_remapped = remap_guard(src_node.source_guard, prog_idx)
            owner_override = (
                remapped_guard
                if remapped_guard != orig_remapped
                else None
            )
            remapped_node = cast(
                SourceNode,
                remap_val(
                    src_node, prog_idx, owner_guard=owner_override
                ),
            )
            if remapped_node.source_guard != remapped_guard:
                remapped_node = SourceNode(
                    node_id=remapped_node.node_id,
                    kind=remapped_node.kind,
                    origin=remapped_node.origin,
                    source_guard=remapped_guard,
                    fields=remapped_node.fields,
                    syntax_class=remapped_node.syntax_class,
                )
            syntax = wrap_bound_syntax(remapped_node)
            recs = node_record_ids.get(node_id)
            records: BoundAssociations = tuple(recs) if recs else NoBoundAssociations()
            bound_node = BoundNode(
                node_id=node_id,
                syntax=syntax,
                source_guard=remapped_guard,
                records=records,
            )
            add_bound_node(bound_node, is_root=node_id in root_ids)

    def seal(self) -> None:
        """Permanently seal SemanticBuilder so every subsequent read or write fails."""
        if self._sealed:
            raise PhaseOrderViolation("SemanticBuilder is already sealed")
        self._sealed = True
        for domain in SEMANTIC_DOMAINS:
            self._domain_states[domain] = DomainState.SEALED
        self._source_programs.clear()
        self._source_nodes.clear()
        self._cells.clear()
        self._dependencies.clear()
        self._nodes.clear()
        self._units.clear()
        self._units_by_scope.clear()
        self._units_by_proc_eid.clear()
        self._ext_proc_units_by_name.clear()
        self._proc_units_by_parent_name.clear()
        self._mod_procs_by_mod_and_name.clear()
        self._entries_by_eid.clear()
        self._ext_entries_by_name.clear()
        self._file_parent_parts_cache.clear()
        self._save_stmt_records_by_scope.clear()
        self._data_stmt_records_by_scope.clear()
        self._common_blocks_by_scope.clear()
        self._equivalence_groups_by_scope.clear()
        self._cray_pointers_by_scope.clear()
        self._io_text_events_by_file = None
        self._scope_local_entities.clear()
        self._scope_use_visible.clear()
        self._scope_use_ambiguous.clear()
        self._module_exports.clear()
        self._node_record_ids.clear()
        self._node_ref_ids.clear()
        self._ref_records.clear()
        self._calls.clear()
        self._solved_exprs.clear()
        self._write_plans.clear()
        self._bound_declarations.clear()
        self._decl_arms_by_scope.clear()
        self._decl_arms_by_entity.clear()
        self._decl_arms_for_scope_cache.clear()
        self._scope_decls_by_key_cache = None
        self._derived_types_by_scope_name.clear()
        self._procedure_plans_cache = None
        self._guard_map.clear()
