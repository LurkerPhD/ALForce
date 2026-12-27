"""Immutable identity and guarded-value contracts for semantic analysis."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
import hashlib
from typing import TYPE_CHECKING, Any, Generic, TypeAlias, TypeVar


_HASH_UNSET: Any = object()


class _CachedHash:
    """Immutable slot-backed cached hash for frozen identity dataclasses."""

    __slots__ = ("_h",)
    if TYPE_CHECKING:
        _h: Any

    def __hash__(self) -> int:
        h = self._h
        if h is _HASH_UNSET:
            try:
                h = self._compute_hash()
            except TypeError:
                h = None
            object.__setattr__(self, "_h", h)
        if h is None:
            raise TypeError(f"unhashable type: {type(self).__name__!r}")
        return h

    def _compute_hash(self) -> int:
        raise NotImplementedError

    def __deepcopy__(self, _memo: Any) -> Any:
        return self

    def __copy__(self) -> Any:
        return self


GuardExpressionPart: TypeAlias = str | int | tuple["GuardExpressionPart", ...]


class EntityKind(Enum):
    DATA = "data"
    PROCEDURE = "procedure"
    DERIVED_TYPE = "derived_type"
    GENERIC = "generic"
    LABEL = "label"
    SYNTHETIC = "synthetic"


class IntentMode(Enum):
    IN = "in"
    OUT = "out"
    INOUT = "inout"
    UNSPECIFIED = "unspecified"


@dataclass(frozen=True, slots=True)
class Role:
    entity_kind: EntityKind
    parameter: bool
    statement_function: bool
    dummy: bool
    result: bool
    component: bool
    optional: bool
    value: bool
    intent: IntentMode
    allocatable: bool
    pointer: bool
    target: bool
    polymorphic: bool
    save: bool
    external: bool
    intrinsic: bool
    contiguous: bool
    volatile: bool
    asynchronous: bool


class ScopeKind(Enum):
    FILE = "file"
    MODULE = "module"
    SUBMODULE = "submodule"
    PROGRAM = "program"
    BLOCK_DATA = "block_data"
    PROCEDURE = "procedure"
    INTERFACE = "interface"
    BLOCK = "block"
    ASSOCIATE = "associate"
    SELECT = "select"
    IMPLIED_DO = "implied_do"
    SYNTHETIC = "synthetic"


class OperationKind(Enum):
    PROCEDURE = "procedure"
    CALL = "call"
    ASSIGNMENT = "assignment"
    EXPRESSION = "expression"
    IO = "io"
    ALLOCATION = "allocation"
    LIFECYCLE = "lifecycle"
    SYNTHETIC = "synthetic"


class StorageKind(Enum):
    LOCAL = "local"
    COMMON = "common"
    EQUIVALENCE = "equivalence"
    MODULE = "module"
    SAVED = "saved"
    ENTRY_SHARED = "entry_shared"
    CRAY_POINTEE = "cray_pointee"
    HOST = "host"


class PlanFamily(Enum):
    ACCESS = "access"
    PROCEDURE = "procedure"
    CALL = "call"
    INTRINSIC_CALL = "intrinsic_call"
    TYPE_LAYOUT = "type_layout"
    STORAGE = "storage"
    LIFECYCLE = "lifecycle"
    IO = "io"
    NAME = "name"
    EXPORT = "export"


@dataclass(frozen=True, slots=True)
class CompilationID:
    source_digest: str
    abi_axis_key: tuple[str | int, ...]
    external_domain_key: tuple[str | int, ...]
    semantic_digest: str


@dataclass(frozen=True, slots=True)
class SourceID(_CachedHash):
    key: tuple[str | int, ...]
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "_h", hash((self.key,)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[SourceID], tuple[Any, ...]]:
        return (type(self), (self.key,))


@dataclass(frozen=True, slots=True)
class FileID(_CachedHash):
    key: tuple[str | int, ...]
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "_h", hash((self.key,)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[FileID], tuple[Any, ...]]:
        return (type(self), (self.key,))


class _ExpansionSlots(_CachedHash):
    """Non-dataclass Merkle digest slot kept out of dataclasses.fields(ExpansionID)."""

    __slots__ = ("_digest",)
    if TYPE_CHECKING:
        _digest: str


@dataclass(frozen=True, slots=True)
class ExpansionID(_ExpansionSlots):
    caller: ExpansionID | None
    include_origin_key: tuple[str | int, ...]
    source_ordinal: int
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        object.__setattr__(self, "_digest", "")
        try:
            object.__setattr__(
                self, "_h", hash((self.caller, self.include_origin_key, self.source_ordinal)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    @property
    def digest(self) -> str:
        """Content-addressed fixed-size Merkle digest for this expansion chain."""
        cached = self._digest
        if cached:
            return cached
        pending: list[ExpansionID] = []
        current: ExpansionID | None = self
        parent_digest = ""
        while current is not None:
            current_digest = current._digest
            if current_digest:
                parent_digest = current_digest
                break
            pending.append(current)
            current = current.caller
        for frame in reversed(pending):
            payload = repr(
                (parent_digest, frame.include_origin_key, frame.source_ordinal)
            )
            parent_digest = hashlib.sha256(
                payload.encode("utf-8", errors="surrogateescape")
            ).hexdigest()
            object.__setattr__(frame, "_digest", parent_digest)
        return parent_digest

    def __reduce__(self) -> tuple[type[ExpansionID], tuple[Any, ...]]:
        return (type(self), (self.caller, self.include_origin_key, self.source_ordinal))


_SOURCE_SPAN_INTERN: dict[tuple[int, int, int, int], "SourceSpan"] = {}
_SOURCE_SPAN_INTERN_LIMIT = 200_000


def _intern_source_span(
    start_line: int,
    start_column: int,
    end_line: int,
    end_column: int,
) -> "SourceSpan":
    if (
        type(start_line) is int
        and type(start_column) is int
        and type(end_line) is int
        and type(end_column) is int
    ):
        key = (start_line, start_column, end_line, end_column)
        cached = _SOURCE_SPAN_INTERN.get(key)
        if cached is not None:
            return cached
        span = SourceSpan(start_line, start_column, end_line, end_column)
        return span
    return SourceSpan(start_line, start_column, end_line, end_column)


@dataclass(frozen=True, slots=True)
class SourceSpan(_CachedHash):
    start_line: int
    start_column: int
    end_line: int
    end_column: int
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        object.__setattr__(self, "_h", _HASH_UNSET)
        if (
            type(self.start_line) is int
            and type(self.start_column) is int
            and type(self.end_line) is int
            and type(self.end_column) is int
        ):
            key = (self.start_line, self.start_column, self.end_line, self.end_column)
            if key not in _SOURCE_SPAN_INTERN:
                if len(_SOURCE_SPAN_INTERN) >= _SOURCE_SPAN_INTERN_LIMIT:
                    _SOURCE_SPAN_INTERN.clear()
                _SOURCE_SPAN_INTERN[key] = self

    def _compute_hash(self) -> int:
        return hash((self.start_line, self.start_column, self.end_line, self.end_column))

    def __reduce__(self) -> tuple[Any, tuple[Any, ...]]:
        return (
            _intern_source_span,
            (self.start_line, self.start_column, self.end_line, self.end_column),
        )


@dataclass(frozen=True, slots=True)
class OriginID(_CachedHash):
    file_id: FileID
    source_span: SourceSpan
    expansion_id: ExpansionID
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        object.__setattr__(self, "_h", _HASH_UNSET)

    def _compute_hash(self) -> int:
        return hash((self.file_id, self.source_span, self.expansion_id))

    def local_site_key(self) -> tuple[str | int, ...]:
        """O(1) site key within the current expansion frame (excludes caller chain)."""
        span = self.source_span
        return (
            "origin-site",
            *self.file_id.key,
            span.start_line,
            span.start_column,
            span.end_line,
            span.end_column,
        )

    def identity_key(self) -> tuple[str | int, ...]:
        """O(1) deterministic key identifying file, span, and full expansion chain."""
        expansion = self.expansion_id
        if not isinstance(expansion, ExpansionID) or expansion.caller is None:
            return (repr(self),)
        return (
            "origin",
            *self.file_id.key,
            repr(self.source_span),
            expansion.digest,
        )

    def __reduce__(self) -> tuple[type[OriginID], tuple[Any, ...]]:
        return (type(self), (self.file_id, self.source_span, self.expansion_id))


@dataclass(frozen=True, slots=True)
class NodeID(_CachedHash):
    origin: OriginID
    structural_path: tuple[str | int, ...]
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "_h", hash((self.origin, self.structural_path)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[NodeID], tuple[Any, ...]]:
        return (type(self), (self.origin, self.structural_path))


@dataclass(frozen=True, slots=True)
class ScopeID(_CachedHash):
    file_id: FileID
    parent: ScopeID | None
    kind: ScopeKind
    owner_node: NodeID
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(
                self, "_h", hash((self.file_id, self.parent, self.kind, self.owner_node)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[ScopeID], tuple[Any, ...]]:
        return (type(self), (self.file_id, self.parent, self.kind, self.owner_node))


@dataclass(frozen=True, slots=True)
class EntityID(_CachedHash):
    kind: EntityKind
    scope: ScopeID
    declaration_node: NodeID
    item_position: int
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(
                self,
                "_h",
                hash((self.kind, self.scope, self.declaration_node, self.item_position)),
            )
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[EntityID], tuple[Any, ...]]:
        return (type(self), (self.kind, self.scope, self.declaration_node, self.item_position))


@dataclass(frozen=True, slots=True)
class ReferenceID(_CachedHash):
    owner: ScopeID
    node_id: NodeID
    field_path: tuple[str | int, ...]
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "_h", hash((self.owner, self.node_id, self.field_path)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[ReferenceID], tuple[Any, ...]]:
        return (type(self), (self.owner, self.node_id, self.field_path))


def _is_hashable_part(value: object) -> bool:
    """Return True iff *value* is hashable, visiting shared tuple DAGs in O(|DAG|)."""
    t = type(value)
    if t is str or t is int or t is bool:
        return True
    if isinstance(value, tuple) and t is tuple:
        seen: set[int] = {id(value)}
        stack: list[object] = list(value)
        while stack:
            item = stack.pop()
            it = type(item)
            if it is str or it is int or it is bool:
                continue
            if isinstance(item, tuple) and it is tuple:
                iid = id(item)
                if iid in seen:
                    continue
                seen.add(iid)
                stack.extend(item)
                continue
            try:
                hash(item)
            except TypeError:
                return False
        return True
    try:
        hash(value)
        return True
    except TypeError:
        return False


def _leaf_digest(prefix: str, payload: object) -> str:
    """Format a type-distinguishing digest for a leaf guard payload."""
    if type(payload) is str:
        return f"{prefix}s:{payload}"
    if isinstance(payload, int):
        return f"{prefix}i:{int(payload)}"
    return f"{prefix}r:{type(payload).__qualname__}:{payload!r}"


def _guard_node_digest(
    tag: str,
    children: tuple[GuardID, ...],
    payload: object,
) -> str:
    """Compute a fixed-size content-addressed Merkle digest for one guard node."""
    if tag == "bool":
        return _leaf_digest("b", payload)
    if tag == "atom":
        return _leaf_digest("a", payload)
    if tag == "unknown":
        return _leaf_digest("u", payload)
    if tag == "not" and len(children) == 1:
        return "n:" + hashlib.sha256(children[0]._digest.encode("utf-8")).hexdigest()
    if tag == "and":
        body = ",".join(f"{len(c._digest)}:{c._digest}" for c in children)
        return "A:" + hashlib.sha256(body.encode("utf-8")).hexdigest()
    if tag == "or":
        body = ",".join(f"{len(c._digest)}:{c._digest}" for c in children)
        return "O:" + hashlib.sha256(body.encode("utf-8")).hexdigest()
    return "x:" + hashlib.sha256(repr(payload).encode("utf-8")).hexdigest()


def _classify_guard_tuple(
    ek: object,
) -> tuple[str, tuple[tuple[GuardExpressionPart, ...], ...] | None]:
    """Return (tag, child_tuples) for a compound guard tuple, else (tag, None)."""
    if not isinstance(ek, tuple) or not ek:
        return "", None
    tag = ek[0]
    if tag in ("bool", "atom", "unknown") and len(ek) == 2:
        return str(tag), None
    if tag == "not" and len(ek) == 2 and isinstance(ek[1], tuple):
        return "not", (ek[1],)
    if tag in ("and", "or"):
        parts: list[tuple[GuardExpressionPart, ...]] = []
        for part in ek[1:]:
            if not isinstance(part, tuple):
                return str(tag), None
            parts.append(part)
        return str(tag), tuple(parts)
    tag_str = str(tag) if isinstance(tag, str) else ""
    return tag_str, None


def _parse_guard_key_leaf(
    ek: object,
    tag: str,
) -> tuple[str, tuple[GuardID, ...], str, bool, bool]:
    """Decode a leaf or fallback expression_key without recursing."""
    if isinstance(ek, tuple) and tag in ("bool", "atom", "unknown") and len(ek) == 2:
        payload = ek[1]
        digest = _guard_node_digest(tag, (), payload)
        hashable = (
            _is_hashable_part(payload)
            if type(ek) is tuple
            else _is_hashable_part(ek)
        )
        return tag, (), digest, tag == "unknown", hashable
    digest = _guard_node_digest("", (), ek)
    return tag, (), digest, False, _is_hashable_part(ek)


def _parse_guard_key_root(
    ek: object,
) -> tuple[str, tuple[GuardID, ...], str, bool, bool]:
    """Decode *ek* into DAG metadata iteratively in O(|DAG|) time."""
    root_tag, root_child_eks = _classify_guard_tuple(ek)
    if root_child_eks is None:
        return _parse_guard_key_leaf(ek, root_tag)

    memo: dict[int, GuardID] = {}
    stack: list[tuple[tuple[GuardExpressionPart, ...], bool]] = [
        (child_ek, False) for child_ek in root_child_eks
    ]
    while stack:
        cur_ek, ready = stack.pop()
        cur_id = id(cur_ek)
        if cur_id in memo:
            continue
        cur_tag, child_eks = _classify_guard_tuple(cur_ek)
        if child_eks is None:
            l_tag, l_children, l_digest, l_has_unk, l_hashable = _parse_guard_key_leaf(
                cur_ek, cur_tag
            )
            memo[cur_id] = GuardID._from_parts(
                cur_ek, l_tag, l_children, l_digest, l_has_unk, l_hashable
            )
            continue
        if not ready:
            stack.append((cur_ek, True))
            for child_ek in child_eks:
                if id(child_ek) not in memo:
                    stack.append((child_ek, False))
            continue
        children = tuple(memo[id(child_ek)] for child_ek in child_eks)
        digest = _guard_node_digest(cur_tag, children, None)
        has_unknown = any(c._has_unknown for c in children)
        hashable = (
            all(c._h is not None for c in children)
            if type(cur_ek) is tuple
            else _is_hashable_part(cur_ek)
        )
        memo[cur_id] = GuardID._from_parts(
            cur_ek, cur_tag, children, digest, has_unknown, hashable
        )

    root_children = tuple(memo[id(child_ek)] for child_ek in root_child_eks)
    root_digest = _guard_node_digest(root_tag, root_children, None)
    root_has_unknown = any(c._has_unknown for c in root_children)
    root_hashable = (
        all(c._h is not None for c in root_children)
        if type(ek) is tuple
        else _is_hashable_part(ek)
    )
    return root_tag, root_children, root_digest, root_has_unknown, root_hashable


class _GuardDAGSlots(_CachedHash):
    """Non-dataclass DAG metadata slots kept out of dataclasses.fields(GuardID)."""

    __slots__ = ("_tag", "_children", "_digest", "_has_unknown")
    if TYPE_CHECKING:
        _tag: str
        _children: tuple[GuardID, ...]
        _digest: str
        _has_unknown: bool


@dataclass(frozen=True, slots=True, eq=False)
class GuardID(_GuardDAGSlots):
    expression_key: tuple[GuardExpressionPart, ...]
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        tag, children, digest, has_unknown, hashable = _parse_guard_key_root(
            self.expression_key
        )
        object.__setattr__(self, "_tag", tag)
        object.__setattr__(self, "_children", children)
        object.__setattr__(self, "_digest", digest)
        object.__setattr__(self, "_has_unknown", has_unknown)
        object.__setattr__(self, "_h", hash(digest) if hashable else None)

    @classmethod
    def _from_parts(
        cls,
        expression_key: tuple[GuardExpressionPart, ...],
        tag: str,
        children: tuple[GuardID, ...],
        digest: str,
        has_unknown: bool,
        hashable: bool = True,
    ) -> GuardID:
        node = object.__new__(cls)
        object.__setattr__(node, "expression_key", expression_key)
        object.__setattr__(node, "_tag", tag)
        object.__setattr__(node, "_children", children)
        object.__setattr__(node, "_digest", digest)
        object.__setattr__(node, "_has_unknown", has_unknown)
        object.__setattr__(node, "_h", hash(digest) if hashable else None)
        return node

    @classmethod
    def make(
        cls,
        tag: str,
        children: tuple[GuardID, ...],
        expression_key: tuple[GuardExpressionPart, ...],
    ) -> GuardID:
        """Construct a DAG-backed GuardID in O(arity) without walking subtrees."""
        is_leaf = tag in ("bool", "atom", "unknown") and len(expression_key) == 2
        payload: object = expression_key[1] if is_leaf else expression_key
        digest = _guard_node_digest(tag, children, payload)
        has_unknown = (tag == "unknown") or any(c._has_unknown for c in children)
        if is_leaf:
            hashable = (
                _is_hashable_part(payload)
                if type(expression_key) is tuple
                else _is_hashable_part(expression_key)
            )
        elif tag in ("not", "and", "or"):
            hashable = (
                all(c._h is not None for c in children)
                if type(expression_key) is tuple
                else _is_hashable_part(expression_key)
            )
        else:
            hashable = _is_hashable_part(expression_key)
        return cls._from_parts(
            expression_key, tag, children, digest, has_unknown, hashable
        )

    @property
    def tag(self) -> str:
        return self._tag

    @property
    def children(self) -> tuple[GuardID, ...]:
        return self._children

    @property
    def digest(self) -> str:
        return self._digest

    @property
    def has_unknown(self) -> bool:
        return self._has_unknown

    def __eq__(self, other: object) -> bool:
        if self is other:
            return True
        if type(other) is not GuardID:
            return NotImplemented
        return self._digest == other._digest

    def __reduce__(self) -> tuple[type[GuardID], tuple[Any, ...]]:
        return (type(self), (self.expression_key,))


@dataclass(frozen=True, slots=True)
class TypeID(_CachedHash):
    defining_entity: EntityID
    declaration_node: NodeID
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "_h", hash((self.defining_entity, self.declaration_node)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[TypeID], tuple[Any, ...]]:
        return (type(self), (self.defining_entity, self.declaration_node))


class IntrinsicCategory(Enum):
    INTEGER = "integer"
    REAL = "real"
    COMPLEX = "complex"
    CHARACTER = "character"
    LOGICAL = "logical"


class UnaryConstOperator(Enum):
    PLUS = "plus"
    MINUS = "minus"
    NOT = "not"


class BinaryConstOperator(Enum):
    ADD = "add"
    SUBTRACT = "subtract"
    MULTIPLY = "multiply"
    DIVIDE = "divide"
    POWER = "power"
    CONCATENATE = "concatenate"
    EQUAL = "equal"
    NOT_EQUAL = "not_equal"
    LESS = "less"
    LESS_EQUAL = "less_equal"
    GREATER = "greater"
    GREATER_EQUAL = "greater_equal"
    AND = "and"
    OR = "or"
    EQUIVALENT = "equivalent"
    NOT_EQUIVALENT = "not_equivalent"


class BozBase(Enum):
    BINARY = "binary"
    OCTAL = "octal"
    HEXADECIMAL = "hexadecimal"


@dataclass(frozen=True, slots=True)
class DefaultKind:
    """Selects the processor default kind for an intrinsic type or literal."""

    def __new__(cls) -> "DefaultKind":
        return _DEFAULT_KIND if cls is DefaultKind else object.__new__(cls)


_DEFAULT_KIND = object.__new__(DefaultKind)


@dataclass(frozen=True, slots=True)
class ExplicitKind:
    expression: ConstExpr


KindSelector = DefaultKind | ExplicitKind


@dataclass(frozen=True, slots=True)
class IntegerLiteral:
    value: int
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class RealLiteral:
    spelling: str
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class CharacterLiteral:
    value: str
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class LogicalLiteral:
    value: bool
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class ComplexLiteral:
    real_part: ConstExpr
    imaginary_part: ConstExpr
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class BozLiteral:
    base: BozBase
    digits: str


@dataclass(frozen=True, slots=True)
class ParameterReference:
    entity: EntityID


@dataclass(frozen=True, slots=True)
class ConstantComponentReference:
    entity: EntityID
    component_path: tuple[EntityID, ...]


@dataclass(frozen=True, slots=True)
class UnaryConstExpr:
    operator: UnaryConstOperator
    operand: ConstExpr


@dataclass(frozen=True, slots=True)
class BinaryConstExpr:
    operator: BinaryConstOperator
    left: ConstExpr
    right: ConstExpr


@dataclass(frozen=True, slots=True)
class IntrinsicConstExpr:
    intrinsic: EntityID
    arguments: tuple[ConstExpr, ...]


@dataclass(frozen=True, slots=True)
class NoImpliedDoStep:
    """Explicitly denotes the default increment in a constant implied-do."""


@dataclass(frozen=True, slots=True)
class ArrayImpliedDo:
    index: EntityID
    objects: tuple[ConstExpr, ...]
    lower: ConstExpr
    upper: ConstExpr
    step: ConstExpr | NoImpliedDoStep


@dataclass(frozen=True, slots=True)
class ArrayConstructor:
    elements: tuple[ConstExpr | ArrayImpliedDo, ...]


@dataclass(frozen=True, slots=True)
class NullPointerConstant:
    """Represents the permitted NULL() initializer for a structure component."""


@dataclass(frozen=True, slots=True)
class StructureComponentValue:
    component: EntityID
    value: ConstExpr | NullPointerConstant


@dataclass(frozen=True, slots=True)
class StructureConstructor:
    type_id: TypeID
    components: tuple[StructureComponentValue, ...]


ConstExpr = (
    IntegerLiteral | RealLiteral | CharacterLiteral | LogicalLiteral | ComplexLiteral
    | BozLiteral | ParameterReference | ConstantComponentReference | UnaryConstExpr
    | BinaryConstExpr | IntrinsicConstExpr | ArrayConstructor | ArrayImpliedDo
    | StructureConstructor
)

ScalarConstValue: TypeAlias = int | float | Decimal | bool | str | complex


@dataclass(frozen=True, slots=True)
class ConstArrayValue:
    """Folded constant array value with Fortran column-major elements."""

    shape: tuple[int, ...]
    elements: tuple[ScalarConstValue, ...]
    lower_bounds: tuple[int, ...] = ()


SemanticConstValue: TypeAlias = ScalarConstValue | ConstArrayValue


@dataclass(frozen=True, slots=True)
class BuildConstantExpression:
    """Constant expression whose value needs a build-supplied macro."""

    node_id: NodeID


ParameterValue: TypeAlias = SemanticConstValue | BuildConstantExpression


@dataclass(frozen=True, slots=True)
class DefaultCharacterLength:
    """Selects the default character length (one character)."""


@dataclass(frozen=True, slots=True)
class ExplicitCharacterLength:
    expression: ConstExpr


@dataclass(frozen=True, slots=True)
class AssumedCharacterLength:
    """Represents an assumed character length in a dummy declaration."""


@dataclass(frozen=True, slots=True)
class DeferredCharacterLength:
    """Represents deferred character length for an allocatable or pointer."""


@dataclass(frozen=True, slots=True)
class SpecificationCharacterLength:
    """Represents a non-constant specification-expression character length."""

    expression_node: NodeID


@dataclass(frozen=True, slots=True)
class NoCharacterLength:
    """Marks the non-character intrinsic type branch."""


CharacterLength = (
    DefaultCharacterLength | ExplicitCharacterLength
    | AssumedCharacterLength | DeferredCharacterLength
    | SpecificationCharacterLength | NoCharacterLength
)


@dataclass(frozen=True, slots=True)
class IntrinsicTypeExpr:
    category: IntrinsicCategory
    kind: KindSelector
    character_length: CharacterLength

    def __post_init__(self) -> None:
        is_character_length = not isinstance(self.character_length, NoCharacterLength)
        if (self.category is IntrinsicCategory.CHARACTER) != is_character_length:
            raise ValueError("character length selector must match intrinsic category")


class TypeParameterKind(Enum):
    KIND = "kind"
    LENGTH = "length"


@dataclass(frozen=True, slots=True)
class AssumedTypeParameter:
    """An assumed type-parameter actual in a permitted dummy context."""


@dataclass(frozen=True, slots=True)
class DeferredTypeParameter:
    """A deferred type-parameter actual in a permitted allocatable/pointer context."""


TypeParameterValue = ConstExpr | AssumedTypeParameter | DeferredTypeParameter


@dataclass(frozen=True, slots=True)
class TypeParameterActual:
    parameter: EntityID
    kind: TypeParameterKind
    value: TypeParameterValue


@dataclass(frozen=True, slots=True)
class DerivedTypeExpr:
    type_id: TypeID
    polymorphic: bool
    parameters: tuple[TypeParameterActual, ...]


@dataclass(frozen=True, slots=True)
class AssumedTypeExpr:
    """TYPE(*): assumed-type, with no declared type or type parameters."""


@dataclass(frozen=True, slots=True)
class UnlimitedPolymorphicTypeExpr:
    """CLASS(*): dynamic type is carried by the object, with no TypeID."""


TypeExpr = (
    IntrinsicTypeExpr | DerivedTypeExpr | AssumedTypeExpr
    | UnlimitedPolymorphicTypeExpr
)


@dataclass(frozen=True, slots=True)
class StorageID(_CachedHash):
    owner: ScopeID
    kind: StorageKind
    declaration_node: NodeID
    slot: int = 0
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "_h", hash((self.owner, self.kind, self.declaration_node, self.slot)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[StorageID], tuple[Any, ...]]:
        return (type(self), (self.owner, self.kind, self.declaration_node, self.slot))


@dataclass(frozen=True, slots=True)
class OperationID(_CachedHash):
    node_id: NodeID
    kind: OperationKind
    suboperation_position: int
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(
                self, "_h", hash((self.node_id, self.kind, self.suboperation_position)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[OperationID], tuple[Any, ...]]:
        return (type(self), (self.node_id, self.kind, self.suboperation_position))


@dataclass(frozen=True, slots=True)
class PlanID(_CachedHash):
    owner: EntityID | OperationID
    family: PlanFamily
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "_h", hash((self.owner, self.family)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[PlanID], tuple[Any, ...]]:
        return (type(self), (self.owner, self.family))


@dataclass(frozen=True, slots=True)
class NoPlan:
    """Explicitly states that this source reference needs no plan of a family."""
    family: PlanFamily


class CoverageState(Enum):
    RESOLVED = "resolved"
    MISSING = "missing"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"


class CoverageEvidenceKind(Enum):
    SOURCE_ARM_GROUP = "source_arm_group"
    SCOPE_RESOLUTION = "scope_resolution"
    PLAN_CONSTRUCTION = "plan_construction"
    PROOF = "proof"


class CoverageClaim(Enum):
    DOMAIN_COVERED_BY_CASES = "domain_covered_by_cases"


CoverageInput = OriginID | NodeID | ScopeID | EntityID | ReferenceID | PlanID | CompilationID


@dataclass(frozen=True, slots=True)
class CoverageEvidence:
    kind: CoverageEvidenceKind
    claim: CoverageClaim
    domain: GuardID
    covered_domain: GuardID
    input_ids: tuple[CoverageInput, ...]
    result: CoverageState


T = TypeVar("T", covariant=True)


@dataclass(frozen=True, slots=True)
class GuardedCase(Generic[T]):
    guard: GuardID
    value: T
    provenance: tuple[OriginID, ...]


@dataclass(frozen=True, slots=True)
class GuardedValue(Generic[T]):
    domain: GuardID
    cases: tuple[GuardedCase[T], ...]
    missing: GuardID
    conflict: GuardID
    unknown: GuardID
    evidence: tuple[CoverageEvidence, ...]


@dataclass(frozen=True, slots=True)
class BoundReference:
    reference_id: ReferenceID
    source_domain: GuardID
    targets: GuardedValue[EntityID]
    association_path: tuple[EntityID, ...]
    access_plan_id: PlanID | NoPlan
    value_type: GuardedValue[TypeExpr]
    object_type: GuardedValue[TypeExpr]


class ConfigDomainStatus(Enum):
    """Per-configuration semantic domain status (Spec §10)."""

    RESOLVED = "resolved"
    SOURCE_INVALID = "source_invalid"
    ANALYSIS_INCOMPLETE = "analysis_incomplete"
    INPUT_MISSING = "input_missing"
    UNSUPPORTED = "unsupported"
    PROOF_UNKNOWN = "proof_unknown"


@dataclass(frozen=True, slots=True)
class InvalidSubdomainRecord:
    """Proven-invalid configuration subdomain paired with a valid sibling domain."""

    guard: GuardID
    node_id: NodeID
    scope_id: ScopeID
    status: ConfigDomainStatus
    reason: str
    candidate_entities: tuple[EntityID, ...] = ()


class SourceFormatHint(Enum):
    """Command-line source-form flag; AUTO infers fixed/free from the file."""

    AUTO = "auto"
    FIXED = "fixed"
    FREE = "free"


@dataclass(frozen=True, slots=True)
class FileCompileOptions:
    """Per-file compiler options propagated onto SemanticBuilder and BoundProgram."""

    int_width: int = 4
    real_width: int = 4
    fno_automatic: bool = False
    finit_local_zero: bool = False
    module_dir: str = ""
    compiler: str = "gfortran"
    include_dirs: tuple[str, ...] = ()
    defines: tuple[str, ...] = ()
    source_format: SourceFormatHint = SourceFormatHint.AUTO

    def effective_width(self, texpr: IntrinsicTypeExpr) -> int:
        """Return the effective Fortran kind/byte width of *texpr* under these file options."""
        if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral):
            return texpr.kind.expression.value
        if texpr.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.LOGICAL):
            return self.int_width
        if texpr.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
            return self.real_width
        return 1
