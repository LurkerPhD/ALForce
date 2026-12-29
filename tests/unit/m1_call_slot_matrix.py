"""W2-M1: Deterministic valid-combination orthogonal matrix for call-slot lowering.

Generates a deterministic manifest classifying call-slot combinations across
orthogonal actual attributes and sealed formal semantic-plan axes
(``PassingKind``, ``PresenceRule``, ``LinkageKind``) into four disjoint buckets:

1. ``supported`` — legal Fortran combinations covered by native-differential or
   codegen tests.
2. ``gap``       — legal Fortran combinations with empirically reproduced bugs,
   each tracked by an independent ``gap:`` test before its ``fix:`` lands.
3. ``invalid``   — syntactically parseable illegal Fortran call combinations
   verified to produce semantic diagnostics rather than silent miscompilation.
4. ``N/A``       — illegal or meaningless cross-product combinations excluded
   by Fortran standard rules, each with an explicit exclusion rationale.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from alforce.hir.semantic_plans import LinkageKind, PassingKind, PresenceRule

# Orthogonal actual-side axes (mirroring W4 SlotState)
ACTUAL_STORAGES: tuple[str, ...] = (
    "VALUE",
    "LVALUE",
    "DESCRIPTOR",
    "POINTER_VAR",
    "POINTER_COMP",
    "PROC",
    "NULL_SENTINEL",
    "HOLLERITH",
    "CRAY_POINTEE",
)

ACTUAL_SHAPES: tuple[str, ...] = (
    "SCALAR",
    "ARRAY",
    "ASSUMED_RANK",
)

ACTUAL_CONTIGUITIES: tuple[str, ...] = (
    "CONTIGUOUS",
    "NONCONTIGUOUS",
)

ACTUAL_PRESENCES: tuple[str, ...] = (
    "ALWAYS_PRESENT",
    "ALLOC_OR_PTR_GUARDED",
    "OPTIONAL_FORWARD",
    "ABSENT",
)

ACTUAL_CHAR_LENS: tuple[str, ...] = (
    "NONE",
    "FIXED",
    "DEFERRED",
    "SUBSTRING",
)

FORMAL_PASSING: tuple[str, ...] = (
    PassingKind.BY_REFERENCE.value,
    PassingKind.BY_VALUE.value,
    PassingKind.DESCRIPTOR.value,
)

FORMAL_PRESENCE: tuple[str, ...] = (
    PresenceRule.REQUIRED.value,
    PresenceRule.OPTIONAL_PRESENCE.value,
    PresenceRule.OPTIONAL_FORWARD.value,
    PresenceRule.ABSENT_ACTUAL.value,
)

FORMAL_LINKAGE: tuple[str, ...] = (
    LinkageKind.FORTRAN_ABI.value,
    LinkageKind.BIND_C.value,
)

VALID_BUCKETS: frozenset[str] = frozenset({"supported", "gap", "invalid", "N/A"})


@dataclass(frozen=True, slots=True)
class MatrixEntry:
    """One classified entry in the W2-M1 orthogonal call-slot manifest."""

    cell_id: str
    bucket: str
    actual_storage: str
    actual_shape: str
    actual_contiguity: str
    actual_presence: str
    actual_char_len: str
    formal_passing: str
    formal_presence: str
    formal_linkage: str
    rationale: str
    test_ref: str = ""


# Curated, empirically probed executable entries (supported baselines + confirmed gaps)
SUPPORTED_BASELINE_SPECS: tuple[tuple[str, dict[str, str], str, str], ...] = (
    (
        "m1_s01_lvalue_scalar_byref_req",
        dict(
            actual_storage="LVALUE",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Standard definable scalar lvalue passed by reference",
        "test_m1_call_slot_matrix.py::m1_s01_lvalue_scalar_byref_req",
    ),
    (
        "m1_s02_rvalue_paren_scalar_byref_req",
        dict(
            actual_storage="VALUE",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Parenthesized scalar expression materialized at full ABI width",
        "test_m1_call_slot_matrix.py::m1_s02_rvalue_paren_scalar_byref_req",
    ),
    (
        "m1_s03_scalar_byvalue_bindc_and_fortran",
        dict(
            actual_storage="LVALUE",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_VALUE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.BIND_C.value,
        ),
        "Scalar passed BY_VALUE to both Fortran ABI and BIND(C) dummies",
        "test_m1_call_slot_matrix.py::m1_s03_scalar_byvalue_bindc_and_fortran",
    ),
    (
        "m1_s04_noncontig_section_byref_copyinout",
        dict(
            actual_storage="LVALUE",
            actual_shape="ARRAY",
            actual_contiguity="NONCONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Strided array section passed to explicit-shape INTENT(INOUT) dummy via copy-in/copy-out",
        "test_m1_call_slot_matrix.py::m1_s04_noncontig_section_byref_copyinout",
    ),
    (
        "m1_s05_contig_array_to_assumed_shape_desc",
        dict(
            actual_storage="LVALUE",
            actual_shape="ARRAY",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.DESCRIPTOR.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Explicit-shape contiguous array wrapped into Fortran descriptor for assumed-shape dummy",
        "test_m1_call_slot_matrix.py::m1_s05_contig_array_to_assumed_shape_desc",
    ),
    (
        "m1_s06_alloc_arr_opt_contiguous_desc",
        dict(
            actual_storage="DESCRIPTOR",
            actual_shape="ARRAY",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALLOC_OR_PTR_GUARDED",
            actual_char_len="NONE",
            formal_passing=PassingKind.DESCRIPTOR.value,
            formal_presence=PresenceRule.OPTIONAL_PRESENCE.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Unallocated/allocated allocatable array passed to OPTIONAL CONTIGUOUS assumed-shape dummy",
        "test_m1_call_slot_matrix.py::m1_s06_alloc_arr_opt_contiguous_desc",
    ),
    (
        "m1_s07_ptr_arr_opt_inout_explicit_and_desc",
        dict(
            actual_storage="POINTER_VAR",
            actual_shape="ARRAY",
            actual_contiguity="NONCONTIGUOUS",
            actual_presence="ALLOC_OR_PTR_GUARDED",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.OPTIONAL_PRESENCE.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Disassociated/strided pointer array passed to OPTIONAL INTENT(INOUT) explicit-shape and assumed-shape dummies",
        "test_m1_call_slot_matrix.py::m1_s07_ptr_arr_opt_inout_explicit_and_desc",
    ),
    (
        "m1_s08_opt_fwd_char_scalar_to_value",
        dict(
            actual_storage="LVALUE",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="OPTIONAL_FORWARD",
            actual_char_len="FIXED",
            formal_passing=PassingKind.BY_VALUE.value,
            formal_presence=PresenceRule.OPTIONAL_FORWARD.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "OPTIONAL fixed-length CHARACTER(1) scalar forwarded to OPTIONAL VALUE dummy",
        "test_m1_call_slot_matrix.py::m1_s08_opt_fwd_char_scalar_to_value",
    ),
    (
        "m1_s09_opt_fwd_alloc_and_ptr_arr",
        dict(
            actual_storage="DESCRIPTOR",
            actual_shape="ARRAY",
            actual_contiguity="CONTIGUOUS",
            actual_presence="OPTIONAL_FORWARD",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.OPTIONAL_FORWARD.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "OPTIONAL ALLOCATABLE/POINTER array forwarded to OPTIONAL explicit-shape and assumed-shape dummies",
        "test_m1_call_slot_matrix.py::m1_s09_opt_fwd_alloc_and_ptr_arr",
    ),
    (
        "m1_s10_opt_fwd_char_arr_expl_to_assumed",
        dict(
            actual_storage="LVALUE",
            actual_shape="ARRAY",
            actual_contiguity="CONTIGUOUS",
            actual_presence="OPTIONAL_FORWARD",
            actual_char_len="FIXED",
            formal_passing=PassingKind.DESCRIPTOR.value,
            formal_presence=PresenceRule.OPTIONAL_FORWARD.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "OPTIONAL explicit-shape CHARACTER array forwarded to OPTIONAL assumed-shape CHARACTER dummy",
        "test_m1_call_slot_matrix.py::m1_s10_opt_fwd_char_arr_expl_to_assumed",
    ),
    (
        "m1_s11_absent_optional_all_passing_kinds",
        dict(
            actual_storage="NULL_SENTINEL",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ABSENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.ABSENT_ACTUAL.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Omitted optional actuals for BY_REFERENCE, BY_VALUE, DESCRIPTOR, and deferred allocatable CHARACTER dummies",
        "test_m1_call_slot_matrix.py::m1_s11_absent_optional_all_passing_kinds",
    ),
    (
        "m1_s12_char_substring_scalar_and_array_copyinout",
        dict(
            actual_storage="LVALUE",
            actual_shape="ARRAY",
            actual_contiguity="NONCONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="SUBSTRING",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Scalar and rank-1 CHARACTER substring actuals with INTENT(INOUT) copy-in/copy-out",
        "test_m1_call_slot_matrix.py::m1_s12_char_substring_scalar_and_array_copyinout",
    ),
    (
        "m1_s13_deferred_alloc_char_scalar_req_and_opt",
        dict(
            actual_storage="DESCRIPTOR",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALLOC_OR_PTR_GUARDED",
            actual_char_len="DEFERRED",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.OPTIONAL_PRESENCE.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Deferred-length ALLOCATABLE CHARACTER scalar passed to required and optional deferred-length dummies",
        "test_m1_call_slot_matrix.py::m1_s13_deferred_alloc_char_scalar_req_and_opt",
    ),
    (
        "m1_s14_pointer_comp_to_pointer_dummy",
        dict(
            actual_storage="POINTER_COMP",
            actual_shape="ARRAY",
            actual_contiguity="NONCONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.DESCRIPTOR.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Derived-type POINTER array component passed to POINTER dummy (INTENT(IN) and INTENT(INOUT))",
        "test_m1_call_slot_matrix.py::m1_s14_pointer_comp_to_pointer_dummy",
    ),
    (
        "m1_s15_proc_actual_and_null_ptr",
        dict(
            actual_storage="PROC",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Internal/module procedure actual and NULL() pointer sentinel actual",
        "test_m1_call_slot_matrix.py::m1_s15_proc_actual_and_null_ptr",
    ),
    (
        "m1_s16_alloc_scalar_to_assumed_rank_opt",
        dict(
            actual_storage="DESCRIPTOR",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALLOC_OR_PTR_GUARDED",
            actual_char_len="NONE",
            formal_passing=PassingKind.DESCRIPTOR.value,
            formal_presence=PresenceRule.OPTIONAL_PRESENCE.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Unallocated/allocated scalar allocatable passed to OPTIONAL assumed-rank (..) dummy",
        "test_m1_call_slot_matrix.py::m1_s16_alloc_scalar_to_assumed_rank_opt",
    ),
)

# Empirically reproduced call-slot bugs from plan v1.1 (W2-M1 probes 1-6).
# Each begins in bucket="gap" and graduates to "supported" once its dedicated fix lands.
PROBE_GAP_SPECS: tuple[tuple[str, str, dict[str, str], str, str], ...] = (
    (
        "m1_g01_opt_ptr_arr_in_explicit_uaf",
        "gap",
        dict(
            actual_storage="POINTER_VAR",
            actual_shape="ARRAY",
            actual_contiguity="NONCONTIGUOUS",
            actual_presence="ALLOC_OR_PTR_GUARDED",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.OPTIONAL_PRESENCE.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Plan probe #1/#4 (_call_slot.py:2880-2927): POINTER array (numeric/char) passed to OPTIONAL INTENT(IN) explicit-shape dummy scopes auto temp inside if(_pres), causing ASan UAF / undeclared _copy",
        "tests/e2e_single/gap_call_slot_opt_ptr_arr_in_explicit.f90",
    ),
    (
        "m1_g02_opt_fwd_alloc_scalar_to_value",
        "gap",
        dict(
            actual_storage="DESCRIPTOR",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="OPTIONAL_FORWARD",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_VALUE.value,
            formal_presence=PresenceRule.OPTIONAL_FORWARD.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Plan probe #2 (_call_slot.py:809-838): OPTIONAL ALLOCATABLE/POINTER scalar forwarded to OPTIONAL VALUE dummy dereferences descriptor address as scalar value",
        "tests/e2e_single/gap_call_slot_opt_fwd_alloc_to_value.f90",
    ),
    (
        "m1_g03_opt_fwd_scalar_to_assumed_rank",
        "gap",
        dict(
            actual_storage="LVALUE",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="OPTIONAL_FORWARD",
            actual_char_len="NONE",
            formal_passing=PassingKind.DESCRIPTOR.value,
            formal_presence=PresenceRule.OPTIONAL_FORWARD.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Plan probe #3 (_call_slot.py:920): OPTIONAL scalar forwarded to OPTIONAL assumed-rank (..) dummy emits invalid from_strides(..., 0) instead of from_scalar",
        "tests/e2e_single/gap_call_slot_opt_fwd_scalar_assumed_rank.f90",
    ),
    (
        "m1_g04_opt_alloc_to_poly_class_star",
        "gap",
        dict(
            actual_storage="DESCRIPTOR",
            actual_shape="ARRAY",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALLOC_OR_PTR_GUARDED",
            actual_char_len="NONE",
            formal_passing=PassingKind.DESCRIPTOR.value,
            formal_presence=PresenceRule.OPTIONAL_PRESENCE.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Plan probe #4 (_call_slot.py:2824): unallocated ALLOCATABLE scalar/array passed to OPTIONAL CLASS(*) dummy bypasses presence guard, causing PRESENT=.TRUE. / null deref",
        "tests/e2e_single/gap_call_slot_opt_alloc_to_poly.f90",
    ),
    (
        "m1_g05_paren_array_single_copy_invariant",
        "gap",
        dict(
            actual_storage="VALUE",
            actual_shape="ARRAY",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Plan probe #5 (_call_slot.py:1319+1645): parenthesized array (a) copies twice via copy_array_value/char_array_pack followed by value_of (and value-copies _array for DESCRIPTOR)",
        "tests/unit/test_gap_call_slot_paren_array_single_copy.py",
    ),
    (
        "m1_g06_alloc_short_char_pad_temp",
        "gap",
        dict(
            actual_storage="DESCRIPTOR",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="FIXED",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "Plan probe #6 (_call_slot.py:2217-2247): short ALLOCATABLE CHARACTER scalar hitting needs_char_pad_temp emits invalid fstring<N>(fortran_char) and stale target_object(_char)",
        "tests/unit/test_gap_call_slot_alloc_char_pad_temp.py",
    ),
)

INVALID_SPECS: tuple[tuple[str, dict[str, str], str, str], ...] = (
    (
        "m1_inv01_missing_required_arg",
        dict(
            actual_storage="NULL_SENTINEL",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ABSENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "F2018 15.5.2.12: omitting a non-OPTIONAL required dummy must fail semantic validation",
        "test_m1_call_slot_matrix.py::m1_inv01_missing_required_arg",
    ),
    (
        "m1_inv02_unknown_keyword_arg",
        dict(
            actual_storage="VALUE",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "F2018 15.5.2.2: unknown keyword argument in explicit interface call must fail validation",
        "test_m1_call_slot_matrix.py::m1_inv02_unknown_keyword_arg",
    ),
    (
        "m1_inv03_duplicate_keyword_arg",
        dict(
            actual_storage="VALUE",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "F2018 15.5.2.2: duplicate actual argument for same dummy must fail validation",
        "test_m1_call_slot_matrix.py::m1_inv03_duplicate_keyword_arg",
    ),
    (
        "m1_inv04_too_many_actual_args",
        dict(
            actual_storage="VALUE",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_REFERENCE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "F2018 15.5.2.2: more actuals than dummies must fail semantic validation",
        "test_m1_call_slot_matrix.py::m1_inv04_too_many_actual_args",
    ),
    (
        "m1_inv05_value_conflicts_with_intent_out",
        dict(
            actual_storage="LVALUE",
            actual_shape="SCALAR",
            actual_contiguity="CONTIGUOUS",
            actual_presence="ALWAYS_PRESENT",
            actual_char_len="NONE",
            formal_passing=PassingKind.BY_VALUE.value,
            formal_presence=PresenceRule.REQUIRED.value,
            formal_linkage=LinkageKind.FORTRAN_ABI.value,
        ),
        "F2018 C865: VALUE attribute conflicts with INTENT(OUT)",
        "test_m1_call_slot_matrix.py::m1_inv05_value_conflicts_with_intent_out",
    ),
)


def classify_na_reason(
    *,
    actual_storage: str,
    actual_shape: str,
    actual_contiguity: str,
    actual_presence: str,
    actual_char_len: str,
    formal_passing: str,
    formal_presence: str,
    formal_linkage: str,
) -> str | None:
    """Return a non-empty Fortran-standard exclusion reason iff this combo is N/A."""
    if actual_shape == "SCALAR" and actual_contiguity == "NONCONTIGUOUS":
        return "Scalars are trivially contiguous (NONCONTIGUOUS is meaningless for rank 0)"
    if formal_passing == PassingKind.BY_VALUE.value and actual_shape != "SCALAR":
        return "F2018 C863/C1555: VALUE dummy in call-slot ABI is scalar-only (not assumed-shape/assumed-rank/array)"
    if formal_passing == PassingKind.BY_VALUE.value and actual_char_len == "DEFERRED":
        return "F2018 C864: VALUE dummy cannot have deferred character length (LEN=:)"
    if formal_linkage == LinkageKind.BIND_C.value and actual_char_len == "DEFERRED":
        return "F2018 18.3.6: deferred-length CHARACTER is not C-interoperable for BIND(C)"
    if formal_linkage == LinkageKind.BIND_C.value and actual_storage in ("HOLLERITH", "CRAY_POINTEE"):
        return "Legacy Hollerith/Cray-pointee extensions are not C-interoperable for BIND(C)"
    if formal_presence == PresenceRule.ABSENT_ACTUAL.value and actual_presence != "ABSENT":
        return "ABSENT_ACTUAL formal rule requires ABSENT actual presence state"
    if actual_presence == "ABSENT" and formal_presence != PresenceRule.ABSENT_ACTUAL.value:
        return "ABSENT actual requires OPTIONAL formal with ABSENT_ACTUAL presence rule"
    if formal_presence == PresenceRule.OPTIONAL_FORWARD.value and actual_presence != "OPTIONAL_FORWARD":
        return "OPTIONAL_FORWARD formal rule applies only when forwarding an outer optional dummy"
    if actual_presence == "OPTIONAL_FORWARD" and formal_presence != PresenceRule.OPTIONAL_FORWARD.value:
        return "Outer optional forwarding always uses OPTIONAL_FORWARD formal presence rule"
    if actual_presence == "ALLOC_OR_PTR_GUARDED" and actual_storage not in (
        "DESCRIPTOR",
        "POINTER_VAR",
        "POINTER_COMP",
    ):
        return "ALLOC_OR_PTR_GUARDED requires an allocatable or pointer actual storage form"
    if actual_storage == "PROC" and (
        actual_shape != "SCALAR"
        or actual_char_len != "NONE"
        or formal_passing != PassingKind.BY_REFERENCE.value
    ):
        return "Procedure actuals carry no array shape/char-len and pass as procedure addresses"
    if actual_storage == "HOLLERITH" and (
        actual_shape != "SCALAR"
        or actual_char_len != "NONE"
        or formal_passing == PassingKind.DESCRIPTOR.value
    ):
        return "Legacy Hollerith constants are non-descriptor scalar/sequence literals"
    if actual_storage == "CRAY_POINTEE" and (
        actual_shape != "SCALAR"
        or actual_char_len != "NONE"
        or formal_passing != PassingKind.BY_REFERENCE.value
    ):
        return "Scalar Cray pointee lowering applies to BY_REFERENCE non-char scalars"
    if actual_storage == "NULL_SENTINEL" and actual_char_len != "NONE":
        return "NULL() pointer sentinel has no character-length category"
    if actual_storage == "NULL_SENTINEL" and formal_presence == PresenceRule.REQUIRED.value and formal_passing != PassingKind.DESCRIPTOR.value:
        return "F2018 15.5.2.4: unassociated NULL() requires OPTIONAL or POINTER/ALLOCATABLE dummy"
    if actual_char_len == "DEFERRED" and actual_storage not in ("DESCRIPTOR", "POINTER_VAR", "POINTER_COMP"):
        return "F2018 C708: deferred-length CHARACTER (LEN=:) requires ALLOCATABLE or POINTER"
    if actual_char_len == "SUBSTRING" and actual_storage in ("NULL_SENTINEL", "PROC", "HOLLERITH", "CRAY_POINTEE"):
        return "Character substrings require a character data object"
    if actual_shape == "ASSUMED_RANK" and formal_passing != PassingKind.DESCRIPTOR.value:
        return "F2018 15.5.2.4: assumed-rank actual may only associate with an assumed-rank DESCRIPTOR dummy"
    return None


def build_m1_manifest() -> dict[str, object]:
    """Deterministically build the complete 4-bucket W2-M1 call-slot manifest."""
    entries: list[MatrixEntry] = []

    # 1. Curated supported baseline cells
    for cid, axes, rationale, test_ref in SUPPORTED_BASELINE_SPECS:
        na_reason = classify_na_reason(**axes)
        if na_reason is not None:
            raise ValueError(f"Supported cell {cid} violates N/A rules: {na_reason}")
        entries.append(
            MatrixEntry(
                cell_id=cid,
                bucket="supported",
                rationale=rationale,
                test_ref=test_ref,
                **axes,
            )
        )

    # 2. Empirically probed gap cells (graduated to supported once fixed)
    for cid, bucket, axes, rationale, test_ref in PROBE_GAP_SPECS:
        na_reason = classify_na_reason(**axes)
        if na_reason is not None:
            raise ValueError(f"Probe cell {cid} violates N/A rules: {na_reason}")
        entries.append(
            MatrixEntry(
                cell_id=cid,
                bucket=bucket,
                rationale=rationale,
                test_ref=test_ref,
                **axes,
            )
        )

    # 3. Negative diagnostic (invalid) cells
    for cid, axes, rationale, test_ref in INVALID_SPECS:
        entries.append(
            MatrixEntry(
                cell_id=cid,
                bucket="invalid",
                rationale=rationale,
                test_ref=test_ref,
                **axes,
            )
        )

    # 4. Deterministic N/A exclusion sample spanning every illegal rule family
    na_by_reason: dict[str, MatrixEntry] = {}
    for combo in itertools.product(
        ACTUAL_STORAGES,
        ACTUAL_SHAPES,
        ACTUAL_CONTIGUITIES,
        ACTUAL_PRESENCES,
        ACTUAL_CHAR_LENS,
        FORMAL_PASSING,
        FORMAL_PRESENCE,
        FORMAL_LINKAGE,
    ):
        (
            actual_storage,
            actual_shape,
            actual_contiguity,
            actual_presence,
            actual_char_len,
            formal_passing,
            formal_presence,
            formal_linkage,
        ) = combo
        reason = classify_na_reason(
            actual_storage=actual_storage,
            actual_shape=actual_shape,
            actual_contiguity=actual_contiguity,
            actual_presence=actual_presence,
            actual_char_len=actual_char_len,
            formal_passing=formal_passing,
            formal_presence=formal_presence,
            formal_linkage=formal_linkage,
        )
        if reason is not None and reason not in na_by_reason:
            idx = len(na_by_reason) + 1
            na_by_reason[reason] = MatrixEntry(
                cell_id=f"m1_na{idx:02d}",
                bucket="N/A",
                actual_storage=actual_storage,
                actual_shape=actual_shape,
                actual_contiguity=actual_contiguity,
                actual_presence=actual_presence,
                actual_char_len=actual_char_len,
                formal_passing=formal_passing,
                formal_presence=formal_presence,
                formal_linkage=formal_linkage,
                rationale=reason,
            )

    entries.extend(na_by_reason.values())

    counts = {b: sum(1 for e in entries if e.bucket == b) for b in sorted(VALID_BUCKETS)}
    return {
        "matrix": "W2-M1-call-slot",
        "buckets": sorted(VALID_BUCKETS),
        "axes": {
            "actual_storage": list(ACTUAL_STORAGES),
            "actual_shape": list(ACTUAL_SHAPES),
            "actual_contiguity": list(ACTUAL_CONTIGUITIES),
            "actual_presence": list(ACTUAL_PRESENCES),
            "actual_char_len": list(ACTUAL_CHAR_LENS),
            "formal_passing": list(FORMAL_PASSING),
            "formal_presence": list(FORMAL_PRESENCE),
            "formal_linkage": list(FORMAL_LINKAGE),
        },
        "counts": counts,
        "entries": [asdict(e) for e in entries],
    }


def write_manifest(path: Path) -> dict[str, object]:
    manifest = build_m1_manifest()
    path.write_text(json.dumps(manifest, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    out = Path(__file__).with_name("m1_call_slot_manifest.json")
    data = write_manifest(out)
    print(f"Wrote {out} with counts={data['counts']}")
