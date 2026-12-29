"""Pre-seal association data model and intrinsic-module entity registry."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Literal

from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    ConstArrayValue,
    DefaultKind,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    ExpansionID,
    ExplicitCharacterLength,
    ExplicitKind,
    FileID,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
    NodeID,
    OriginID,
    ScopeID,
    ScopeKind,
    SemanticConstValue,
    SourceSpan,
    TypeExpr,
    TypeID,
)
from alforce.intrinsics import (
    INTRINSIC_MODULE_CONSTANTS,
    INTRINSIC_MODULE_CONSTANT_VALUES,
    INTRINSIC_MODULE_KIND_ARRAYS,
    INTRINSIC_MODULE_KINDS,
    INTRINSIC_MODULE_KIND_WIDTH_ONLY,
    INTRINSIC_MODULE_PROCEDURE_SPECS,
    INTRINSIC_MODULE_TYPED_CONSTANT_SPECS,
    INTRINSIC_MODULE_TYPE_SPECS,
)


class AssociationStepKind(Enum):
    """How a name binding reached a consumer scope."""

    LOCAL = "local"
    USE_ASSOCIATION = "use_association"
    HOST_ASSOCIATION = "host_association"
    INTRINSIC_MODULE = "intrinsic_module"
    SUBMODULE_PARENT = "submodule_parent"


@dataclass(frozen=True, slots=True)
class AssociationEdge:
    """One directed association step from provider scope to consumer scope."""

    kind: AssociationStepKind
    source_scope: ScopeID
    target_entity: EntityID
    local_name: str
    original_name: str
    guard: GuardID
    site_node: NodeID
    path: tuple[EntityID, ...] = ()


@dataclass(frozen=True, slots=True)
class IntrinsicModuleEntitySpec:
    """Canonical specification for an intrinsic-module constant or kind parameter."""

    module_name: str
    entity_name: str
    kind_category: Literal["kind_param", "kind_array", "const_value", "const_ref", "intrinsic_proc", "intrinsic_type"]
    fortran_type: TypeExpr
    const_value: SemanticConstValue | None
    cpp_runtime_ref: str | None
    entity_id: EntityID
    is_width_only: bool = False


@dataclass(frozen=True, slots=True)
class ResolvedBindingCase:
    """One guarded binding outcome for a name lookup in a scope."""

    guard: GuardID
    entity_id: EntityID
    edge: AssociationEdge | None


@dataclass(frozen=True, slots=True)
class ResolvedNameResult:
    """Full guarded result of resolving an identifier name in a scope."""

    cases: tuple[ResolvedBindingCase, ...]
    ambiguous_guard: GuardID
    unresolved_guard: GuardID


@dataclass(frozen=True, slots=True)
class CollectedUseRecord:
    """One USE statement collected from a unit or BLOCK specification section."""

    scope_id: ScopeID
    node_id: NodeID
    module_name: str
    module_nature: str
    only_flag: bool
    rename_pairs: tuple[tuple[str, str], ...]
    guard: GuardID


@dataclass(frozen=True, slots=True)
class CollectedAccessibilityRecord:
    """One PUBLIC / PRIVATE statement or inline attribute collected in a module."""

    scope_id: ScopeID
    node_id: NodeID
    access: str
    names: tuple[str, ...]
    guard: GuardID


@dataclass(frozen=True, slots=True)
class CollectedImportRecord:
    """One F2018 8.8 IMPORT statement collected in a BLOCK, interface, or internal proc."""

    scope_id: ScopeID
    node_id: NodeID
    mode: str
    names: tuple[str, ...]
    guard: GuardID


@dataclass(frozen=True, slots=True)
class CollectedBlockRecord:
    """One BLOCK ... END BLOCK lexical scope collected from execution syntax."""

    block_node_id: NodeID
    block_scope: ScopeID
    parent_scope: ScopeID
    construct_name: str
    guard: GuardID


def _synthetic_intrinsic_node_id(module_name: str, entity_name: str, index: int) -> NodeID:
    file_id = FileID(("intrinsic_module", module_name))
    origin = OriginID(
        file_id=file_id,
        source_span=SourceSpan(1, 1, 1, 1),
        expansion_id=ExpansionID(
            caller=None,
            include_origin_key=("intrinsic_module", module_name),
            source_ordinal=0,
        ),
    )
    return NodeID(origin=origin, structural_path=("IntrinsicModule", module_name, entity_name, index))


def build_intrinsic_module_specs() -> dict[str, dict[str, IntrinsicModuleEntitySpec]]:
    """Build canonical specs for all standard intrinsic-module constants & kinds."""
    int_default = IntrinsicTypeExpr(IntrinsicCategory.INTEGER, DefaultKind(), NoCharacterLength())
    real_default = IntrinsicTypeExpr(IntrinsicCategory.REAL, DefaultKind(), NoCharacterLength())
    char_one = IntrinsicTypeExpr(
        IntrinsicCategory.CHARACTER,
        DefaultKind(),
        ExplicitCharacterLength(IntegerLiteral(1, DefaultKind())),
    )

    out: dict[str, dict[str, IntrinsicModuleEntitySpec]] = {}
    idx = 0

    def reg(
        mod_name: str,
        ent_name: str,
        cat: Literal["kind_param", "kind_array", "const_value", "const_ref", "intrinsic_proc", "intrinsic_type"],
        ftype: TypeExpr,
        cval: SemanticConstValue | None,
        cref: str | None,
        *,
        width_only: bool = False,
    ) -> EntityID:
        nonlocal idx
        idx += 1
        file_id = FileID(("intrinsic_module", mod_name))
        scope = ScopeID(
            file_id=file_id,
            parent=None,
            kind=ScopeKind.SYNTHETIC,
            owner_node=_synthetic_intrinsic_node_id(mod_name, "__module__", 0),
        )
        node_id = _synthetic_intrinsic_node_id(mod_name, ent_name, idx)
        eid = EntityID(
            kind=EntityKind.SYNTHETIC,
            scope=scope,
            declaration_node=node_id,
            item_position=idx,
        )
        out.setdefault(mod_name, {})[ent_name.lower()] = IntrinsicModuleEntitySpec(
            module_name=mod_name,
            entity_name=ent_name,
            kind_category=cat,
            fortran_type=ftype,
            const_value=cval,
            cpp_runtime_ref=cref,
            entity_id=eid,
            is_width_only=width_only,
        )
        return eid

    for mod_name, kinds in INTRINSIC_MODULE_KINDS.items():
        for ent_name, kind_val in kinds.items():
            reg(
                mod_name,
                ent_name,
                "kind_param",
                int_default,
                int(kind_val),
                None,
                width_only=(ent_name in INTRINSIC_MODULE_KIND_WIDTH_ONLY),
            )

    for mod_name, arrays in INTRINSIC_MODULE_KIND_ARRAYS.items():
        for ent_name, vals in arrays.items():
            reg(
                mod_name,
                ent_name,
                "kind_array",
                int_default,
                ConstArrayValue((len(vals),), tuple(int(v) for v in vals)),
                None,
            )

    for mod_name, consts in INTRINSIC_MODULE_CONSTANT_VALUES.items():
        for ent_name, (ftype_str, cpp_lit) in consts.items():
            if ftype_str == "CHARACTER":
                cval: SemanticConstValue = "\0"
                ftype = char_one
            else:
                cval = int(cpp_lit)
                ftype = int_default
            reg(mod_name, ent_name, "const_value", ftype, cval, cpp_lit)

    def _type_expr_from_spec(
        type_spec: tuple[str, int | str | None],
    ) -> IntrinsicTypeExpr:
        cat_name, kind_or_len = type_spec
        cat = IntrinsicCategory[cat_name]
        if cat is IntrinsicCategory.CHARACTER:
            if kind_or_len == "*":
                clen: AssumedCharacterLength | ExplicitCharacterLength | NoCharacterLength = (
                    AssumedCharacterLength()
                )
            elif isinstance(kind_or_len, int):
                clen = ExplicitCharacterLength(IntegerLiteral(kind_or_len, DefaultKind()))
            else:
                clen = NoCharacterLength()
            return IntrinsicTypeExpr(cat, DefaultKind(), clen)
        if isinstance(kind_or_len, int):
            kexpr: ExplicitKind | DefaultKind = ExplicitKind(
                IntegerLiteral(kind_or_len, DefaultKind())
            )
        else:
            kexpr = DefaultKind()
        return IntrinsicTypeExpr(cat, kexpr, NoCharacterLength())

    for mod_name, refs in INTRINSIC_MODULE_CONSTANTS.items():
        typed_overrides = INTRINSIC_MODULE_TYPED_CONSTANT_SPECS.get(mod_name, {})
        for ent_name, cpp_ref in refs.items():
            if ent_name.lower() in typed_overrides:
                continue
            ftype = real_default if mod_name == "IEEE_ARITHMETIC" else int_default
            reg(mod_name, ent_name, "const_ref", ftype, None, cpp_ref)

    type_eids: dict[tuple[str, str], EntityID] = {}
    for mod_name, type_specs in INTRINSIC_MODULE_TYPE_SPECS.items():
        for ent_name, (type_spec, cpp_ref) in type_specs.items():
            type_eids[(mod_name, ent_name.lower())] = reg(
                mod_name,
                ent_name,
                "intrinsic_type",
                _type_expr_from_spec(type_spec),
                None,
                cpp_ref,
            )

    for mod_name, typed_consts in INTRINSIC_MODULE_TYPED_CONSTANT_SPECS.items():
        for ent_name, (target_type_name, cpp_ref) in typed_consts.items():
            target_eid = type_eids[(mod_name, target_type_name.lower())]
            dt_expr = DerivedTypeExpr(
                type_id=TypeID(
                    defining_entity=target_eid,
                    declaration_node=target_eid.declaration_node,
                ),
                polymorphic=False,
                parameters=(),
            )
            reg(mod_name, ent_name, "const_ref", dt_expr, None, cpp_ref)

    for mod_name, proc_specs in INTRINSIC_MODULE_PROCEDURE_SPECS.items():
        for proc_name, (type_spec, cpp_ref) in proc_specs.items():
            reg(
                mod_name,
                proc_name,
                "intrinsic_proc",
                _type_expr_from_spec(type_spec),
                None,
                cpp_ref,
            )

    return out
