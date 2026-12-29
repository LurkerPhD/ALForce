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
    FORTRAN_INTRINSIC_TO_C,
    INTRINSIC_MODULE_CONSTANTS,
    INTRINSIC_MODULE_CONSTANT_VALUES,
    INTRINSIC_MODULE_KIND_ARRAYS,
    INTRINSIC_MODULE_KINDS,
    INTRINSIC_MODULE_KIND_WIDTH_ONLY,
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

    for mod_name, refs in INTRINSIC_MODULE_CONSTANTS.items():
        for ent_name, cpp_ref in refs.items():
            ftype = real_default if mod_name == "IEEE_ARITHMETIC" else int_default
            reg(mod_name, ent_name, "const_ref", ftype, None, cpp_ref)

    int64_t = IntrinsicTypeExpr(IntrinsicCategory.INTEGER, ExplicitKind(IntegerLiteral(8, DefaultKind())), NoCharacterLength())
    c_ptr_eid = reg("ISO_C_BINDING", "c_ptr", "intrinsic_type", int64_t, None, "void*")
    c_funptr_eid = reg("ISO_C_BINDING", "c_funptr", "intrinsic_type", int64_t, None, "void*")
    # F2018 18.2.2: C_NULL_PTR has type C_PTR and C_NULL_FUNPTR has type C_FUNPTR.
    c_ptr_type = DerivedTypeExpr(
        type_id=TypeID(defining_entity=c_ptr_eid, declaration_node=c_ptr_eid.declaration_node),
        polymorphic=False,
        parameters=(),
    )
    c_funptr_type = DerivedTypeExpr(
        type_id=TypeID(defining_entity=c_funptr_eid, declaration_node=c_funptr_eid.declaration_node),
        polymorphic=False,
        parameters=(),
    )
    reg("ISO_C_BINDING", "c_null_ptr", "const_ref", c_ptr_type, None, "nullptr")
    reg("ISO_C_BINDING", "c_null_funptr", "const_ref", c_funptr_type, None, "nullptr")
    logical_default = IntrinsicTypeExpr(IntrinsicCategory.LOGICAL, DefaultKind(), NoCharacterLength())
    for proc_name, ptype in (
        ("c_loc", int64_t),
        ("c_funloc", int64_t),
        ("c_associated", logical_default),
        ("c_sizeof", int64_t),
        ("c_f_pointer", int_default),
        ("c_f_procpointer", int_default),
    ):
        reg("ISO_C_BINDING", proc_name, "intrinsic_proc", ptype, None, f"f2c::{proc_name}")
    for proc_name, ptype in (
        ("ieee_value", real_default),
        ("ieee_is_nan", logical_default),
        ("ieee_is_finite", logical_default),
        ("ieee_support_inf", logical_default),
        ("ieee_support_nan", logical_default),
        ("ieee_is_normal", logical_default),
        ("ieee_support_datatype", logical_default),
        ("ieee_copy_sign", real_default),
    ):
        reg("IEEE_ARITHMETIC", proc_name, "intrinsic_proc", ptype, None, f"f2c::{proc_name}")

    real8_t = IntrinsicTypeExpr(IntrinsicCategory.REAL, ExplicitKind(IntegerLiteral(8, DefaultKind())), NoCharacterLength())
    for proc_name, ptype in (
        ("omp_get_num_threads", int_default),
        ("omp_get_max_threads", int_default),
        ("omp_get_thread_num", int_default),
        ("omp_get_num_procs", int_default),
        ("omp_in_parallel", logical_default),
        ("omp_set_num_threads", int_default),
        ("omp_get_wtime", real8_t),
        ("omp_get_wtick", real8_t),
    ):
        reg("OMP_LIB", proc_name, "intrinsic_proc", ptype, None, proc_name)

    int4_t = IntrinsicTypeExpr(IntrinsicCategory.INTEGER, ExplicitKind(IntegerLiteral(4, DefaultKind())), NoCharacterLength())
    reg("IFPORT", "isatty", "intrinsic_proc", logical_default, None, "f2c::fortran_isatty")
    reg("IFPORT", "fstat", "intrinsic_proc", int4_t, None, "f2c::fortran_fstat")
    reg("IFPORT", "getcwd", "intrinsic_proc", int4_t, None, "f2c::fortran_getcwd")

    # F2018 16.10.2.6 / 16.10.2.7: COMPILER_OPTIONS() / COMPILER_VERSION()
    # return default CHARACTER scalars of processor-dependent length.
    char_assumed = IntrinsicTypeExpr(
        IntrinsicCategory.CHARACTER,
        DefaultKind(),
        AssumedCharacterLength(),
    )
    for proc_name in ("compiler_version", "compiler_options"):
        reg(
            "ISO_FORTRAN_ENV",
            proc_name,
            "intrinsic_proc",
            char_assumed,
            None,
            FORTRAN_INTRINSIC_TO_C[proc_name.upper()],
        )

    return out
