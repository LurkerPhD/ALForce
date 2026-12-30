"""C++ runtime ABI name constants — single source of truth.

``f2c_arg`` (argument wrapper) and ``f2c_integer`` / ``f2c_real`` (default
fundamental type names) come from the runtime ABI contract.  They are
shared by ``type_mapping`` (the Fortran→C++ type-name authority) and
``cpp_ir`` (expressions / emitter) without an import cycle — this module
is standalone and must not import ``src.type_mapping`` or ``src.cpp_ir``.
"""

from typing import Optional

F2C_ARG_WRAPPER = "f2c_arg"
# Default-kind ABI type names carry a ``{w}`` placeholder: every construction
# site already passes the effective width as the type's ``size``, so
# ``CppFundamentalType`` substitutes it and the emitted name is always
# explicit — f2c_i4/f2c_i8, f2c_r4/f2c_r8, f2c_l4/f2c_l8.  Nothing in
# generated code then depends on a build-time default-kind macro.
F2C_INTEGER_CTOR = "f2c_i{w}"   # TEMPLATE: only CppFundamentalType may
                                 # consume it — it substitutes {w} from the
                                 # type's ``size``.  For a name built as
                                 # TEXT, call default_int_type_name(width).
F2C_REAL_CTOR = "f2c_r{w}"      # TEMPLATE: see F2C_INTEGER_CTOR
F2C_DOUBLE_CTOR = "f2c_r8"       # DOUBLE PRECISION is 8 bytes in every config
F2C_LOGICAL_CTOR = "f2c_l{w}"   # TEMPLATE: see F2C_INTEGER_CTOR
F2C_PTR_INT = "f2c_ptr_int"  # intptr_t (Cray ptr / LOC)
ARRAY_AGGREGATE_PREFIXES = ("f2c::array<", "f2c::arr<")
RUNTIME_NAMESPACE_PREFIX = "f2c::"
MODULE_NAMESPACE_PREFIX = "f2c_mod"


def module_namespace_name(safe_mod_name: str) -> str:
    """Return the C++ namespace name for exported variables of a Fortran module."""
    return f"{MODULE_NAMESPACE_PREFIX}::{safe_mod_name}"


_COMMON_SCALAR_LAYOUT: dict[str, tuple[int, int]] = {
    "f2c_i1": (1, 1),
    "f2c_l1": (1, 1),
    "f2c_i2": (2, 2),
    "f2c_l2": (2, 2),
    "f2c_i4": (4, 4),
    "f2c_r4": (4, 4),
    "f2c_l4": (4, 4),
    "f2c_i8": (8, 8),
    "f2c_r8": (8, 8),
    "f2c_l8": (8, 8),
    "f2c_c8": (8, 4),
    "f2c_c16": (16, 8),
}


def common_scalar_layout(type_name: str) -> tuple[int, int] | None:
    """Return ``(byte_size, natural_align)`` for a scalar C++ ABI type name, or None."""
    return _COMMON_SCALAR_LAYOUT.get(type_name)


def int_cast_type_name(width: int) -> str:
    """C++ static_cast target for a kind-parameterized INTEGER intrinsic.

    ``INT(x, 8)`` → ``static_cast<f2c_i8>``.  The kind-suffixed ABI integer
    type name (``f2c_i<width>``) is owned here; lowering builds the cast
    call name from this single authority (Invariant 6c — never re-spell the
    f2c_i width naming in lowering).
    """
    return f"static_cast<f2c_i{width}>"


def real_cast_type_name(width: int) -> str:
    """C++ static_cast target for a kind-parameterized REAL intrinsic.

    ``FLOAT(x, 8)`` / ``REAL(x, 8)`` → ``static_cast<f2c_r8>``.  The
    kind-suffixed ABI real type names (``f2c_r<width>`` — ``f2c_r4`` /
    ``f2c_r8`` / ``f2c_r16`` in the runtime) are owned here; lowering builds
    the cast call name from this single authority (Invariant 6c — never
    re-spell the f2c_r width naming in lowering).
    """
    return f"static_cast<{default_real_type_name(width)}>"


def complex_ctor_name(component_width: int) -> str:
    """C++ runtime COMPLEX constructor name for a COMPLEX value of a width.

    ``(1.0, 2.0)`` under default REAL → ``f2c_c8``; the same literal under
    ``-r8`` → ``f2c_c16``; DOUBLE COMPLEX → ``f2c_c16``.  The parameter is
    the COMPONENT width in bytes, because that is the fact a Fortran COMPLEX
    type parameter states (F2018 7.4.4.2) and the fact this build's
    ``-r8`` promotes — the runtime object is twice that many bytes
    (``type_mapping``'s COMPLEX base map: ``f2c_c{w}`` with w = 2 *
    component).

    Taking a BOOLEAN ``is_double`` instead made a bare COMPLEX literal a
    hardcoded ``f2c_c8`` whatever the build width, while the very same
    expression's TYPE (``literal_cpp_type``) correctly said
    ``CppFundamentalType("f2c_c8", real_width * 2)``.  Under ``-i8`` the
    harness also turns REAL8 on (scripts_v2/flow/run.py — that config
    promotes REAL as well as INTEGER), so the emitted
    ``_ret_z1_ = f2c_c8(1.0, 2.0) * u`` multiplied a 4-byte-complex literal
    into a 16-byte complex operand and gfortran's `(3,4)*v` result came out
    wrong (measured: gap_dg_entry_6, i8 configs only — the same source is
    green on i4, where f2c_c8 IS the right answer).  Reading the width from
    the caller's own flags is what keeps the constructor and the type it is
    given from disagreeing.
    """
    # gfortran x86_64 extended precision (kind=10) has 32-byte COMPLEX storage
    # and maps to f2c_c32 (pair of long double) in runtime/common.h.
    storage_component_width = 16 if component_width == 10 else component_width
    return f"f2c_c{storage_component_width * 2}"


def default_int_type_name(int_width: int) -> str:
    """Explicit C++ name for a bare Fortran INTEGER at *int_width*.

    The width-free helpers below exist for sites that build a type name as
    TEXT (a ``f2c_arg(...)`` widening, a loop-variable declaration) rather
    than through ``CppFundamentalType``, whose ``size`` carries the width.
    Such a site must pass the width it is compiling under — the writer
    previously relied on the runtime's ``F2C_INTEGER_IS_I8`` macro to pick,
    which is exactly the build-time coupling this naming removes.
    """
    return f"f2c_i{int_width}"


def default_real_type_name(real_width: int) -> str:
    """Explicit C++ name for a bare Fortran REAL at *real_width*."""
    # gfortran x86_64 extended precision (kind=10) has 16-byte storage and
    # maps to f2c_r16 (long double) in runtime/common.h.
    storage_width = 16 if real_width == 10 else real_width
    return f"f2c_r{storage_width}"


def default_logical_type_name(int_width: int) -> str:
    """Explicit C++ name for a bare Fortran LOGICAL (follows INTEGER)."""
    return f"f2c_l{int_width}"


def array_extent_type_name(spec: str) -> str:
    """C++ marker for compile-time array extents followed by lower bounds."""
    return f"f2c::ext<{spec}>"


def farrs_view_type_name(elem_name: str, spec: str) -> str:
    """C++ name for a statically-shaped NON-OWNING array view.

    ``spec`` is the runtime type's whole template argument list, already
    spelled out (extents then lower bounds) — this helper exists so no
    caller hand-concatenates the array spelling.  Emitted as
    ``f2c::array<T, N, f2c::ext<...>>``: the declaration names the shape,
    never the storage family (see runtime/array_dispatch.h).
    """
    parts = [p.strip() for p in spec.split(",") if p.strip()]
    rank = len(parts) // 2
    return f"f2c::array<{elem_name}, {rank}, {array_extent_type_name(spec)}>"


def array_view_func_name(elem_name: str) -> str:
    """C++ factory call name for a 1-based non-owning dummy array view."""
    return f"f2c::view<{elem_name}>"


def array_view_lb_func_name(elem_name: str) -> str:
    """C++ factory call name for a non-1-lower-bound non-owning dummy array view."""
    return f"f2c::view_lb<{elem_name}>"


def array_dims_func_name() -> str:
    """C++ helper call name that packs array dimensions or lower bounds."""
    return "f2c::dims"


def farrs_type_name(elem_name: str, spec: str) -> str:
    """C++ name for a statically-shaped OWNING array (inline storage).

    The owning half of the ``farrs_view`` pair, and the type a module
    explicit-shape array is declared as: its ONLY member is ``T _buf[N]``,
    so the mangled ``F2C_ABI_MODULE`` symbol stays the flat column-major
    data a native Fortran object defines — byte-identical, which is what
    lets a converted unit and a native one share the symbol.  The element
    accessor folds the offset at compile time, so ``A(i, j)`` reads like
    Fortran at the cost of a flat index (measured 0.42 ms vs arr's 4.8).

    Emitted as ``f2c::array<T, N, f2c::ext<...>, f2c::own>`` — ``own`` is
    what selects inline storage, since a static extent alone cannot tell
    an owner from a view.
    """
    parts = [p.strip() for p in spec.split(",") if p.strip()]
    rank = len(parts) // 2
    return f"f2c::array<{elem_name}, {rank}, {array_extent_type_name(spec)}, f2c::own>"


def char_array_elems_fn_name() -> str:
    """C++ name of the helper that names a CHARACTER array's flat buffer as
    its element array.

    A CHARACTER array's elements have a RUNTIME length, so its contiguous
    storage is a flat character buffer whose element stride is that length —
    the buffer IS the element array, and this is where that identity is
    spelled.  Used by the caller building the assumed-shape descriptor for
    such a dummy (``call_lowering.descriptor_arg_parts``), so the runtime
    helper's name is owned here rather than hand-concatenated (Invariant 2).
    """
    return "f2c::char_array_elems"


def char_array_c_ptr_fn_name() -> str:
    """C++ name of the helper that exposes a CHARACTER object's contiguous
    storage as C ``char*`` across a ``BIND(C)`` boundary (F2018 18.3.1).

    The C-interoperable sibling of ``char_array_elems_fn_name``: returns
    ``char*`` instead of the Fortran-ABI ``f2c::fstring<0>*`` marker so
    ``BIND(C)`` call sites pass local ``array<fstring<1>>``, ``fstrs_view``,
    character descriptors, and character scalars uniformly to ``char*``
    parameters.  Owned here rather than hand-concatenated (Invariant 2).
    """
    return "f2c::char_array_c_ptr"


def write_substr_all_fn_name() -> str:
    """C++ name of the helper that writes one substring range into EVERY
    element of a CHARACTER array (``r(:)(i:i) = c``).

    The Fortran reference is a section of the array whose elements are then
    substring-designated; its C++ carrier is one runtime call over the
    container rather than a per-element loop in the generated code (Invariant 2:
    the name is owned here, not concatenated at the lowering site).
    """
    return "f2c::write_substr_all"


def concat_arrays_fn_name() -> str:
    """C++ name of the helper implementing Fortran ``//`` on ARRAYS.

    ``//`` is elemental (F2018 10.1.5): when an operand is an array the
    result is an array of that shape whose elements are the concatenations,
    a scalar operand being expanded.  Owned here, not concatenated at the
    lowering site (Invariant 2).
    """
    return "f2c::concat_arrays"


def char_array_flat_fn_name() -> str:
    """C++ name of the helper that flattens an array of OWNING dynamic
    strings into the contiguous character buffer a CHARACTER-array ABI wants.

    A ``fstring_dyn`` element is a ``std::string`` apiece, so such an array is
    not a flat buffer the way ``fstring<N>`` elements are; the ABI's copy-in
    temporary is produced by this helper.  Owned here so lowering never
    hand-concatenates the runtime helper's name (Invariant 2).
    """
    return "f2c::char_array_flat"


def char_array_unflat_fn_name() -> str:
    """C++ name of the COPY-OUT half of ``char_array_flat_fn_name``.

    A definable dummy bound to a flat copy-in temporary must hand the
    callee's characters back to the owning elements afterwards (F2018
    15.5.5.2), so the pairing is two helpers and both names live here.
    """
    return "f2c::char_array_unflat"


def as_char_array_fn_name() -> str:
    """C++ name of the helper that binds a CHARACTER array's descriptor as
    the element view a derived-shape dummy reads through.

    The callee side of the pairing whose caller side is
    ``char_array_elems_fn_name``: one binds the descriptor from the buffer,
    the other binds the view from the descriptor.  Owned here so the ABI
    layer never hand-concatenates the runtime helper's name (Invariant 2).
    """
    return "f2c::as_char_array"


def as_alloc_char_array_fn_name() -> str:
    """C++ name of the helper that binds a CHARACTER array's descriptor as
    the element view a derived-shape dummy reads through, for a dummy that
    also OWNS the array.

    ``as_char_array_fn_name`` for a non-ALLOCATABLE dummy, whose ABI slot is
    read-only as far as the callee is concerned; this one additionally keeps
    the descriptor, because the ALLOCATABLE attribute makes ALLOCATE /
    DEALLOCATE / ALLOCATED legal on that dummy and they must land on the
    CALLER's array (see ``fstrs_owner_ops``).  Owned here so the ABI layer
    never hand-concatenates the runtime helper's name (Invariant 2).
    """
    return "f2c::as_alloc_char_array"


def char_array_desc_fn_name() -> str:
    """C++ name of the helper returning the descriptor an OWNING CHARACTER
    array view is bound over.

    A ``len=*`` ALLOCATABLE CHARACTER array dummy is bound as
    ``f2c::fstrs_view`` (the runtime-length element view) which KEEPS the
    caller's descriptor — so when such a dummy is itself passed on to
    another assumed-shape dummy, the caller forwards that descriptor instead
    of rebuilding one from the buffer (a rebuilt one would be a temporary,
    and the callee's ALLOCATE would land on the temporary rather than on the
    array).  Owned here so lowering never hand-concatenates the runtime
    helper's name (Invariant 2).
    """
    return "f2c::char_array_desc"


def char_array_elem_len_fn_name() -> str:
    """C++ name of the helper returning a CHARACTER array's element LENGTH.

    The value its ABI hidden-length slot carries.  Used when the length is
    not a compile-time fact — a CHARACTER array forwarder, whose own binding
    carries the length the caller passed (``f2c::fstrs_view``).
    """
    return "f2c::char_array_elem_len"


def char_value_fn_name() -> str:
    """C++ name of the adapter giving a CHARACTER value in its VALUE form.

    ``f2c::char_value`` returns a ``std::string`` holding the operand's
    declared-length characters — the form a caller needs where several
    CHARACTER spellings (a literal, ``fstring<N>``, a view, a substring)
    must share ONE C++ type, e.g. the ``std::pair`` terms of the
    ``MIN``/``MAX`` optional-argument reduction.  Owned here so lowering
    never hand-concatenates the runtime helper's name (Invariant 2).
    """
    return "f2c::char_value"


def result_slot_name(elem_name: str, rank: int) -> str:
    """C++ name of the hidden result-slot builder for an array-valued function.

    ``f2c::result_slot<f2c_r8, 2>`` — the object whose ``abi_arg()`` is the
    opaque first argument a Fortran function returning an array expects.  The
    element type and rank are spelled by the caller rather than deduced, so no
    third place has to recognize array types by name (see
    fortran_descriptor.h's result_slot).  Owned here so lowering never
    hand-concatenates the spelling (Invariant 2).
    """
    return f"f2c::result_slot<{elem_name}, {rank}>"


def read_tuple_fn_name() -> str:
    """Pack READ targets and nested implied-DOs without exposing a Fortran intrinsic."""
    return "f2c::read_tuple"


def hollerith_format_text_fn_name() -> str:
    """C++ name of the helper that reads a FORMAT held in non-CHARACTER
    storage (the legacy Hollerith extension).

    An ``nH`` format may be carried by an integer/real item, and for an ARRAY
    ELEMENT its text runs from that element to the END of the array — the
    extent gfortran's own lowering computes.  Owned here so the emitter never
    hand-concatenates the spelling (Invariant 2).
    """
    return "f2c::hollerith_format_text"


def retbuf_name() -> str:
    """C++ name of the builder for a CHARACTER function's hidden result buffer.

    The runtime-length analogue of ``result_slot_name``: ``f2c::retbuf(<len>)``
    is the caller-side buffer a CHARACTER-valued function's hidden FIRST
    argument points at, when the result length is a run-time value (the result
    declaration inherits it from an assumed-length dummy — ``CHARACTER(LEN(s))``).
    Owned here so lowering never hand-concatenates the spelling (Invariant 2).
    """
    return "f2c::retbuf"


def char_length_fn_name() -> str:
    """C++ name of the runtime helper that normalises a CHARACTER length.

    A CHARACTER length type parameter shall be nonnegative (F2018 7.4.4.2),
    but a specification EXPRESSION is ordinary integer arithmetic: gfortran
    answers LEN == 0 for ``character(-huge(1)) :: c`` (gap_dg_pr85520), while
    the computed value is negative and would reach the runtime's resize as a
    huge size_t.  The lowering states the normalisation for every run-time
    length it materializes, through this one name (Invariant 2).
    """
    return "f2c::char_length"


def resize_like_fn_name() -> str:
    """C++ name of the runtime helper that sizes an ALLOCATE object from an
    operand.

    ``ALLOCATE(a, SOURCE=b)`` / ``MOLD=b`` gives ``a`` the shape of ``b``
    (F2018 9.7.1.2); that shape is the operand's run-time extent list, which
    has no expression lowering could spell, so the resize goes through the
    runtime — ``f2c::resize_like``, the ALLOCATE-side counterpart of the
    whole-array assignment.  Owned here so lowering never hand-concatenates
    the runtime function's name (Invariant 2).
    """
    return "f2c::resize_like"


def alloc_stat_scope_fn_name() -> str:
    """C++ name of the runtime guard that states an ALLOCATE statement's
    ``STAT=`` to the allocation entry points.

    ``ALLOCATE`` of an object that is already allocated is an error condition
    (F2018 7.5.6.3) that only the CONTAINER's own allocated state can detect
    — ``arr::resize`` / ``fortran_array::_resize_impl`` — while whether the
    statement CAN be told is a property of the ALLOCATE statement, whose
    authority is the HIR the lowering reads.  The lowering therefore states
    it once per allocation call, as the temporary ``(f2c::alloc_stat_scope(
    true), <resize>)``, and the entry point reads it while that call runs
    (runtime/array_v2.h).  Owned here so lowering never spells the runtime
    name by hand (Invariant 2).
    """
    return "f2c::alloc_stat_scope"


def alloc_stat_msg_fn_name() -> str:
    """C++ name of the runtime helper that answers an ALLOCATE/DEALLOCATE
    statement's ``ERRMSG=`` text for a status.

    ``ERRMSG=`` (F2018 R928 / R933) receives the explanatory message of the
    error condition the statement reported through ``STAT=``; the status
    VALUE is the runtime's (each container entry point returns it), so the
    text that goes with it is the runtime's too.  Lowering states only WHICH
    variable receives the message.  Owned here so lowering never spells the
    runtime name by hand (Invariant 2).
    """
    return "f2c::alloc_stat_message"


def target_object_fn_name() -> str:
    """C++ name of the runtime adapter that yields a descriptor actual's
    TARGET (its designated object).

    A POINTER/ALLOCATABLE actual has two objects — the descriptor and what
    it designates — and which one crosses the ``void*`` ABI is fixed by the
    CALLEE's dummy (F2018 15.5.2.4): an ALLOCATABLE/POINTER dummy receives
    the descriptor, EVERY other dummy (an implicit interface included)
    associates with the target.  This is the second answer;
    ``descriptor_object_fn_name`` is the first.  Owned here so lowering
    never hand-concatenates the runtime spelling (Invariant 2).
    """
    return "f2c::target_object"


def descriptor_object_fn_name() -> str:
    """C++ name of the runtime adapter that yields a descriptor actual's own
    ADDRESS (the object an ALLOCATABLE/POINTER dummy's ``void*`` receives).

    See ``target_object_fn_name``; this is the descriptor-dummy answer, and
    it also drops the ``const`` an INTENT(IN) dummy's descriptor carries —
    the same cv-stripping ``f2c_arg`` performs at the same boundary.
    """
    return "f2c::descriptor_object"


def elem_stride_of_fn_name(dim: Optional[int] = None) -> str:
    """C++ name of the runtime helper that answers an array object's ELEMENT
    STEP — dimension 0's, or the one *dim* names.

    The sibling of ``elem_ptr_of``: whether an assumed-shape dummy's
    elements are adjacent is a property of the ACTUAL's association, and a
    POINTER bound to a stepped section (``p => a(1:10:3)``) is not.  The
    CALLER-built descriptor states it (``fortran_array::from_view`` /
    ``from_strides``), so the callee's IS_CONTIGUOUS and every element walk
    read the truth instead of assuming adjacency.

    The PER-DIMENSION form exists because one flat stride cannot express a
    section that strides along a later axis: ``c => b(::1,::2)`` selects every
    element of a column and then every second column, so dimension 1's step is
    ``2 * extent(0)``, not ``extent(0)`` (F2018 9.7.1 R927, 15.5.2.4).  A
    dense object answers the running product for either form, so both spell
    the same helper family.  Owned here so no lowering site spells it by hand
    (Invariant 2).
    """
    return "f2c::elem_stride_of"


def elem_ptr_of_fn_name() -> str:
    """Runtime adapter for the first element of an array association."""
    return "f2c::elem_ptr_of"


def elem_extent_of_fn_name() -> str:
    """Runtime adapter for a section's retained dimension extent."""
    return "f2c::elem_extent_of"


def slice_span_1d_fn_name() -> str:
    """Runtime helper returning a lightweight 1-D strided slice span."""
    return "f2c::slice_span_1d"


def for_each_1d_fn_name() -> str:
    """Runtime helper dispatching a 1-D index loop with small-extent unrolling."""
    return "f2c::for_each_1d"


def sec_upto_fn_name() -> str:
    """Runtime tag constructor for an open-lower section bound (:hi)."""
    return "f2c::sec::upto"


def sec_from_fn_name() -> str:
    """Runtime tag constructor for an open-upper section bound (lo:)."""
    return "f2c::sec::from"


def char_array_pack_type_name() -> str:
    """Call-scoped contiguous byte storage for CHARACTER array actuals."""
    return "f2c::char_array_pack"


def copy_array_value_fn_name(rank: int) -> str:
    """Runtime value materializer for a rank-specific array actual."""
    return f"f2c::copy_array_value<{rank}>"


def value_of_fn_name(rank: int | None = None) -> str:
    """Runtime adapter that materializes a non-definable value."""
    if rank is not None and rank > 0:
        return f"f2c::value_of<{rank}>"
    return "f2c::value_of"


def matmul_operand_fn_name(rank: int) -> str:
    """Runtime adapter preserving compile-time rank for MATMUL operands."""
    return f"f2c::matmul_operand<{rank}>"


def null_descriptor_slot_fn_name() -> str:
    """C++ name of the runtime helper that spells the slot a ``NULL()``
    actual hands to a POINTER/ALLOCATABLE dummy.

    F2018 15.5.2.12's absence rule is written for a dummy that is NEITHER
    POINTER NOR ALLOCATABLE; for one that is, a supplied actual makes the
    dummy PRESENT whatever its association state, so ``NULL()`` denotes a
    PRESENT, disassociated dummy — which a null slot cannot say (``present_``
    reads the slot).  The reference compiler passes the address of a null
    object (``pp (&C.4693)``), which is what this helper yields.
    """
    return "f2c::null_descriptor_slot"


def desc_present_fn_name() -> str:
    """C++ name of the runtime helper that checks presence of an optional
    non-allocatable, non-pointer assumed-shape/assumed-rank descriptor dummy.

    Per F2018 15.5.2.12, an unallocated allocatable or disassociated pointer
    actual makes such a dummy NOT present.  gfortran passes a non-null
    descriptor whose data pointer is null; ifort passes nullptr.
    """
    return "f2c::desc_present"


def target_value_fn_name() -> str:
    """C++ name of the runtime adapter that yields a descriptor actual's
    designated VALUE (the pointee, copied out).

    A parenthesized actual ``(p)`` is an EXPRESSION (F2018 R1520), so what
    binds the dummy is the pointee's value in a temporary — not the target's
    address (that is ``target_object_fn_name``) and not the descriptor.  The
    third answer to "which object does a descriptor actual hand over".
    """
    return "f2c::target_value"


def logical_literal_name(int_width: int, value: bool) -> str:
    """Global constant for a bare Fortran ``.TRUE.``/``.FALSE.`` literal.

    Named by WIDTH because a 4-byte and an 8-byte LOGICAL are different ABI
    types — handing the 4-byte object to a callee that reads 8 bytes is the
    same width bug ``f2c_arg`` widening exists to prevent.  The runtime
    defines these from the target compiler's canonical ``.TRUE.`` pattern
    (see F2C_LOGICAL_TRUE_4/8 in abi_mangle.h), so the emitted name stays
    the same for every target.
    """
    return f"F2C_{'TRUE' if value else 'FALSE'}{int_width}"


# ── Resolved default-kind names ──────────────────────────────────────
# The CTOR constants above are TEMPLATES whose ``{w}`` only
# ``CppFundamentalType`` resolves (from the type's ``size``).  A site that
# builds a type name as plain TEXT has no ``size`` to read, so it uses these
# — the i4/r4 default the historical aliases resolved to when the width
# macro was undefined.  A site that does know its width must pass it to
# ``default_int_type_name(width)`` / ``default_real_type_name(width)``
# instead; these are the documented fallback for the width-free helpers that
# predate the explicit-width naming.
F2C_INTEGER_NAME = "f2c_i4"
F2C_REAL_NAME = "f2c_r4"
F2C_LOGICAL_NAME = "f2c_l4"


def poly_bind_ptr_section_fn_name() -> str:
    """The runtime entry point that binds a poly ARRAY POINTER to a SECTION.

    ``p => t(lo:hi:st)`` on ``class(t), pointer :: p(:)`` shares the section's
    elements and keeps its STEP (F2018 9.7.1 R927) — the fact IS_CONTIGUOUS
    reads.  Named here beside the ``ptr_array`` sibling so both association
    spellings come from one table.
    """
    return "f2c::poly_bind_ptr_section"


def sec_elided_name() -> str:
    """C++ sentinel for an ELIDED section bound (``f2c::sec_elided``).

    A descriptor section spells an open bound as this marker and lets the
    runtime resolve it against the object's own bounds.  Single authority for
    the spelling: the runtime defines the constant and lowering only names it.
    It is NOT 0 — 0 is an ordinary subscript (see the constant's own note).
    """
    return "f2c::sec_elided"


def range_type_name() -> str:
    """C++ runtime slice-range type (f2c::range).

    ``arr::slice()`` takes one ``range`` per sliced dimension; a scalar
    subscript is passed bare.  Single authority for the ``f2c::range``
    spelling — lowering builds structured CppSliceRange nodes, the emitter
    spells them via this helper.

    Lives here rather than in ``src.type_mapping`` because the CppIR
    expression nodes render it: importing it from ``type_mapping`` made
    ``cpp_ir`` ↔ ``type_mapping`` circular, and this module is the standalone
    name authority both may share.
    """
    return "f2c::range"


def section_arg_fn_name() -> str:
    """C++ runtime helper wrapping a SECTION actual in a copy-in temporary.

    F2018 15.5.2.4: an array section bound to a dummy that needs a plain
    element pointer crosses through a contiguous temporary, and the callee's
    writes are copied BACK to the parent's elements after the call.
    ``section_arg`` is that temporary — its constructor is the copy-in and its
    destructor the copy-back, so the two halves cannot get out of step
    (``runtime/array_v2.h``).
    """
    return "f2c::arg_section"


def contiguous_descriptor_arg_type_name() -> str:
    return "f2c::contiguous_descriptor_arg"


def open_section_arg(lo: Optional[str], hi: Optional[str]) -> str:
    """C++ spelling of ONE dimension of an array section.

    Fortran's subscript-triplet allows either bound to be omitted, and an
    omitted bound is NOT a value: it is the array's OWN lbound/ubound, which
    only the array knows — a deferred-shape array's bound is whatever
    ``ALLOCATE`` last set.  So an elided bound becomes a TAG the runtime
    resolves, and the tag REPLACES the brace pair rather than sitting in it:
    a braced-init-list carries ``int``s only, so no tag type can ride in one.

    The four forms are exactly the four runtime overloads:

        A(:)    -> f2c::sec::all           A(:hi) -> f2c::sec::upto(hi)
        A(lo:)  -> f2c::sec::from(lo)      A(l:h) -> {lo, hi}

    Living here (rather than in the renderer) for the same reason as
    ``range_type_name``: the runtime overload set IS the naming contract, so
    the spelling and the overloads stay one decision in one place.
    """
    if lo is None and hi is None:
        return "f2c::sec::all"
    if lo is None:
        return f"f2c::sec::upto({hi})"
    if hi is None:
        return f"f2c::sec::from({lo})"
    return f"{{{lo}, {hi}}}"


def as_logical_fn_name() -> str:
    """C++ runtime helper tagging a list-directed LOGICAL item (write.h).

    LOGICAL*1 / LOGICAL*2 / LOGICAL*16 alias their INTEGER storage types in
    the runtime (int8_t / int16_t / __int128), so list-directed output
    printed " 1"/" 0" for them.  Lowering marks exactly those items with
    ``CppAsLogical``; this helper is the single authority for the runtime
    name that implements the tag.  See ``range_type_name`` for why it lives
    in this module.
    """
    return "f2c::as_logical"


def class_descriptor_make_fn_name() -> str:
    """C++ runtime helper building a native-Fortran CLASS descriptor.

    An actual bound to a polymorphic (``class(t)``) dummy of a NATIVE module
    procedure crosses as the compiler's ``{data, type_info}`` descriptor, not
    as the object's address; ``f2c::make_class_desc`` builds it.  Single
    authority for the spelling (see ``range_type_name`` for why the runtime
    name lives in this module).  See ``abi/arg_classes.py``'s
    ``class_descriptor`` and ``runtime/f2c_class_desc.h``.
    """
    return "f2c::make_class_desc"


def class_descriptor_make_tagged_fn_name() -> str:
    """The same builder for a CONVERTED callee.

    A converted callee's ``class(t)`` dummy is ``f2c::class_desc<T>`` — the
    descriptor whose tag word its SELECT TYPE guard reads — so the actual is
    tagged with its own declared type.  The untagged form above leaves that
    word null, because to a NATIVE callee it is the compiler's vtype slot.
    Single authority for the spelling, beside the other one.
    """
    return "f2c::make_class_desc_tagged"


def class_descriptor_make_parent_fn_name() -> str:
    """The builder for a descriptor whose ADDRESS is a PARENT part.

    F2018 15.5.2.4: the dummy is associated with the whole actual, so its
    dynamic type is the actual's even when the address designates the
    inherited parent part — the case an INHERITED type-bound binding creates.
    One spelling, beside the other two builders.
    """
    return "f2c::make_class_desc_parent"


def class_move_alloc_fn_name() -> str:
    """C++ runtime helper for ``MOVE_ALLOC`` into a ``class(t)`` target.

    The allocation AND its dynamic type transfer together (F2018 16.9.137):
    a polymorphic source states the type in its own descriptor, a concrete
    one is its declared type — the token the caller passes.  Single authority
    for the spelling (see ``range_type_name``).
    """
    return "f2c::class_move_alloc"


def class_descriptor_tag_of_fn_name() -> str:
    """The DYNAMIC-TYPE TOKEN of a declared type, as the runtime spells it.

    ``f2c::tag_of<T>()`` is the token ``ALLOCATE(t :: x)`` stores: the
    type-spec's own type (F2018 9.7.1.2 p4).  Single authority for the
    spelling (see ``range_type_name``).
    """
    return "f2c::tag_of"


def class_descriptor_mould_from_poly_fn_name() -> str:
    """C++ runtime helper for ``ALLOCATE(x, MOLD=y)`` where *y* is ``class(*)``.

    An unlimited polymorphic operand supplies its DYNAMIC type from its own
    descriptor (F2018 9.7.1.2), which a plain tag argument cannot state, so
    the transfer names this helper.  Single authority for the spelling (see
    ``range_type_name``).
    """
    return "f2c::class_desc_mould_from_poly"


def poly_type_is_fn_name() -> str:
    """C++ runtime predicate answering a ``TYPE IS`` guard (F2018 11.1.3.3).

    The guard's answer is the value's DYNAMIC type, which the
    ``class(*)`` descriptor carries as a token
    (``runtime/f2c_class_desc.h``); lowering emits this call rather than C++
    syntax.  Single authority for the spelling (see ``range_type_name``).
    """
    return "f2c::poly_type_is"


POLY_OPT_OUT_MACRO = "F2C_NO_POLY"

_POLY_RUNTIME_TOKENS = (
    "class_desc", "poly_array", "poly_type", "poly_alloc", "poly_dealloc",
    "poly_assign", "poly_assoc", "poly_move_alloc", "poly_bind_ptr_section", "poly_type_is",
    "poly_cast", "poly_scalar", "poly_copy", "poly_final", "f2c::poly",
    "same_type_as", "extends_type_of", "dynamic_type_token",
    "target_object", "make_class_desc", "elem_ptr_of", "elem_extent_of",
    "elem_stride_of", "make_poly", "tag_of", "class_move_alloc",
)
_NAMELIST_RUNTIME_TOKENS = (
    "namelist", "Namelist", "f2c::nml", "read_namelist", "write_namelist",
)
_IO_RUNTIME_TOKENS = (
    "f2c::read", "read_builder", "f2c::sscanf", "sscanf_builder",
    "f2c::open", "f2c::close", "f2c::inquire", "f2c::rewind",
    "f2c::backspace", "f2c::endfile", "f2c::flush", "f2c::wait",
    "f2c::get_unit", "f2c::io_", "f2c::set_io", "f2c::find_unit",
    "f2c::is_iostat", "f2c::internal_read", "f2c::fortran_isatty",
    "f2c::fortran_fstat",
)
_WRITE_RUNTIME_TOKENS = (
    "f2c::write", "write_builder", "f2c::sprintf", "sprintf_builder",
    "f2c::print", "f2c::fmt_", "f2c::format_", "f2c::write_logical",
    "f2c::logical_arg", "f2c::as_logical",
)


def runtime_opt_out_macros(scan_text: str, has_ext_inc: bool) -> list[str]:
    """Return ``F2C_NO_*`` macro names safe to define before ``runtime/common.h``."""
    opt_outs: list[str] = []
    if not has_ext_inc and not any(tok in scan_text for tok in _POLY_RUNTIME_TOKENS):
        opt_outs.append(POLY_OPT_OUT_MACRO)
    no_nml = not any(tok in scan_text for tok in _NAMELIST_RUNTIME_TOKENS)
    if no_nml:
        opt_outs.append("F2C_NO_NAMELIST")
    no_io = no_nml and not any(tok in scan_text for tok in _IO_RUNTIME_TOKENS)
    if no_io:
        opt_outs.append("F2C_NO_IO")
    no_write = no_io and not any(tok in scan_text for tok in _WRITE_RUNTIME_TOKENS)
    if no_write:
        opt_outs.append("F2C_NO_WRITE")
    return opt_outs


def poly_class_is_fn_name() -> str:
    """C++ runtime predicate answering a ``CLASS IS`` guard (F2018 11.1.3.3).

    ``CLASS IS`` matches the guard's type or any extension of it, which is
    the token chain's answer; see ``poly_type_is_fn_name``.
    """
    return "f2c::poly_class_is"


def poly_assoc_fn_name() -> str:
    """C++ runtime helper establishing a construct association (F2018 19.5.1.6).

    In ``SELECT TYPE`` and ``ASSOCIATE``, a polymorphic selector with the
    ``POINTER`` or ``ALLOCATABLE`` attribute associates the associate name
    with the target data object designated at construct entry rather than the
    selector descriptor slot itself (``runtime/f2c_class_desc.h``).
    """
    return "f2c::poly_assoc"


def poly_pack_fn_name() -> str:
    """C++ runtime helper building the ``class(*)`` descriptor of an actual.

    A concrete actual bound to a ``class(*)`` dummy crosses as the
    tag-carrying descriptor (``runtime/f2c_class_desc.h``), so the call site
    needs the value's declared type's token; the helper builds the
    descriptor without the lowering naming any C++ syntax.
    """
    return "f2c::make_poly"


def poly_array_pack_fn_name() -> str:
    """The array form of ``poly_pack_fn_name`` — ``f2c::make_poly_array``."""
    return "f2c::make_poly_array"


def poly_scalar_assumed_rank_fn_name() -> str:
    """A SCALAR actual bound to an ASSUMED-RANK ``class(*)`` dummy.

    The slot is the rank-erased ARRAY descriptor (``poly_array<0>``), because
    that is what the dummy binds, and a scalar's rank is 0 (F2018 15.5.5.2).
    ``poly_pack_fn_name``'s ``f2c::make_poly`` produces the SCALAR ``poly``,
    which is a different object — handing it over made the callee read a
    ``poly`` as a descriptor (measured: gap_dg_assumed_rank_21).
    """
    return "f2c::make_poly_scalar"


def poly_scalar_assoc_fn_name() -> str:
    """An ALLOCATABLE scalar actual bound to an assumed-rank dummy.

    F2018 15.5.5.2 p3 associates the dummy with the CALLER's object, so the
    callee's INTENT(OUT) deallocation and any later ALLOCATE must land on it.
    The descriptor crosses by value and is synced back after the call — see
    ``f2c::poly_scalar_assoc`` / ``f2c::poly_scalar_sync``.
    """
    return "f2c::poly_scalar_assoc"


def poly_scalar_sync_fn_name() -> str:
    """Copy the callee's associate-rank descriptor back into the caller's
    scalar object (the partner of ``poly_scalar_assoc_fn_name``)."""
    return "f2c::poly_scalar_sync"


def poly_class_assoc_fn_name() -> str:
    """A FINITE polymorphic (``class(t)``) ALLOCATABLE scalar actual bound to
    an assumed-rank dummy — the ``class_desc<T>`` partner of
    ``poly_scalar_assoc_fn_name``."""
    return "f2c::poly_class_assoc"


def poly_class_sync_fn_name() -> str:
    """Copy the callee's assumed-rank descriptor back into the caller's
    ``class_desc<T>`` object (the partner of ``poly_class_assoc_fn_name``)."""
    return "f2c::poly_class_sync"


def poly_rank0_sync_fn_name() -> str:
    """Copy a ``RANK (0)`` case's element descriptor back into the selector.

    F2018 11.1.10 makes the associate name that element, and the element
    descriptor is a value — see ``f2c::poly_rank0_sync``.
    """
    return "f2c::poly_rank0_sync"


def poly_move_alloc_fn_name() -> str:
    """MOVE_ALLOC into a ``CLASS(*)`` target — see ``poly_assign_fn_name``.

    ``TO`` takes ``FROM``'s value and allocation, and its dynamic type is
    ``FROM``'s declared type, which the lowering passes as a token.
    """
    return "f2c::poly_move_alloc"


def poly_assign_fn_name() -> str:
    """C++ runtime helper storing a typed value into a ``CLASS(*)`` entity.

    The stored value's DYNAMIC TYPE is its declared type, and the runtime
    cannot derive that from the C++ type alone (``integer(1)`` and
    ``logical(1)`` are the same C++ type), so the lowering passes the token
    ``f2c::poly_assign`` records alongside the value.
    """
    return "f2c::poly_assign"


def poly_array_type_name(rank: int, elem_type: str = "") -> str:
    """C++ descriptor type spelling for ``CLASS(*)`` / ``CLASS(T)`` arrays."""
    return f"f2c::poly_array<{rank}, {elem_type}>" if elem_type else f"f2c::poly_array<{rank}>"


def poly_array_view_fn_name() -> str:
    """A NON-OWNING ``class(*)`` array descriptor over an actual's storage.

    An assumed-shape dummy denotes the actual's elements (F2018 15.5.2.4),
    so the descriptor built at the call site must point at that storage
    rather than at a copy; ``f2c::poly_array_view`` is that builder.
    """
    return "f2c::poly_array_view"


def poly_array_shaped_fn_name() -> str:
    """Re-shape a ``poly_array`` with an explicit-shape dummy's extents/bounds."""
    return "f2c::poly_array_shaped"


def poly_finalize_fn_name() -> str:
    """Dynamic-type F2018 finalization dispatcher for polymorphic descriptors."""
    return "f2c::poly_finalize"


def poly_reset_default_fn_name() -> str:
    """Dynamic-type F2018 default-initialization reset for INTENT(OUT) polymorphic dummies."""
    return "f2c::poly_reset_default"


def proc_address_fn_name() -> str:
    """C++ runtime helper turning a C++ callable into the ABI's code address.

    A CONTAINS (internal) procedure is lowered to a C++ lambda, and the
    Fortran ABI hands a procedure to a ``procedure(iface)`` dummy as an
    opaque code address (``void*``).  The closure captures its host's locals
    (host association, F2018 19.5.4), so its own address cannot carry the
    binding; ``f2c::proc_address`` is where the bound address is produced, so
    lowering emits a call rather than C++ syntax.  Single authority for the
    spelling (see ``range_type_name`` for why the runtime name lives in this
    module).  See ``abi/arg_classes.py``'s ``contained_proc`` and
    ``runtime/abi_mangle.h``.
    """
    return "f2c::proc_address"


def proc_scope_type_name() -> str:
    """C++ runtime type of a host activation's handed-out-procedure scope.

    The counterpart of ``proc_address_fn_name``: an internal procedure's
    bound address is valid only while its host activation is live, so a
    procedure that hands one out declares ``f2c::proc_scope`` at its entry
    and the runtime releases the activation's bindings at exit
    (``runtime/abi_mangle.h``).  Lowering asks for the type name here
    instead of spelling the runtime class in generated code.
    """
    return "f2c::proc_scope"


def recursive_proc_type_name(ret: str, params: str) -> str:
    """C++ type of a RECURSIVE internal procedure (a CONTAINS child).

    An internal procedure is emitted as a lambda, but a ``std::function``
    object is the only C++ representation of one that can name itself: a
    lambda body referring to its own name needs the type ``auto`` is still
    deducing, so ``auto f = [&]() { f(); };`` never compiles.  A child that
    is a member of a call cycle (it reaches itself through its siblings) is
    therefore DECLARED with this type and ASSIGNED the lambda.  The
    spelling lives here, next to ``proc_scope_type_name``, so lowering
    states the intent ("this procedure is recursive") and never spells the
    standard-library type itself.

    ``ret`` is the rendered return type (``"void"`` for a subroutine) and
    ``params`` the already-rendered parameter list, both supplied by the
    emitter — the only layer that owns C++ syntax.
    """
    return f"std::function<{ret}({params})>"


def hoisted_param_name(unit_name: str, name: str) -> str:
    """Identifier a program-unit PARAMETER is PUBLISHED under at file scope.

    A named constant declared inside a procedure is scoped to that unit
    (F2018 19.3.1) and is normally emitted as a function-local ``static``.
    A CHARACTER function's result LENGTH is a specification expression
    written in the CALLEE's scope (F2018 7.5.2 / 8.5.8.2) and evaluated at
    the CALL SITE, so when such a specifier names one of the callee's own
    constants, exactly one entity must be nameable from both places — and a
    function-local ``static`` is not.  That constant is published at file
    scope under this name and emitted ONCE (``_build_param_globals``), so the
    callee's body and the caller's specifier read the same object instead of
    two objects that merely share a spelling.

    Both the qualified SCOPE and the constant identify the entity: one file
    may hold two procedures declaring the same spelling with different values
    (this is the shape of the defect — gfortran hoists such a constant too,
    under its own ``__module_MOD__proc_PROC__...`` name), and two modules of
    one file may each declare a procedure of the same name.  *unit_name* is
    therefore the qualified scope (``<enclosing-unit>_<unit>``), which the
    caller supplies from its own host chain.  Internal linkage: Fortran emits
    no link-time symbol for a named constant, so the spelling must never go
    through ``F2C_ABI_MODULE``.
    """
    return f"_f2c_pconst_{unit_name}_{name}"


def is_internal_temp_name(name: str) -> bool:
    """Return True if *name* uses the internal ``_f2c_`` ABI temporary prefix."""
    return name.startswith("_f2c_")


def raw_byte_buffer_type_name(byte_count: int) -> str:
    """Return the C++ ``std::array<char, N>`` type spelling for raw storage buffers."""
    return f"std::array<char, {max(1, byte_count)}>"


def make_char_out_slot_fn_name() -> str:
    """Return the C++ helper wrapping a present CHARACTER output actual for intrinsic subroutines."""
    return "f2c::make_char_out_slot"


def absent_char_out_fn_name() -> str:
    """Return the C++ helper representing an absent CHARACTER output actual for intrinsic subroutines."""
    return "f2c::absent_char_out"


def do_trip_fn_name() -> str:
    """Return the C++ helper computing overflow-safe Fortran DO trip counts."""
    return "f2c::do_trip"


def do_add_fn_name() -> str:
    """Return the C++ helper advancing an integer Fortran DO loop index safely."""
    return "f2c::do_add"


def omp_array_reduction_pack_fn_name() -> str:
    """C++ helper packing an array's elements into a flat reduction buffer."""
    return "f2c::omp_array_reduction_pack"


def omp_array_reduction_unpack_fn_name() -> str:
    """C++ helper writing a flat reduction buffer back into an array."""
    return "f2c::omp_array_reduction_unpack"


def omp_array_reduction_view_fn_name() -> str:
    """C++ helper viewing a flat reduction buffer with an array's shape."""
    return "f2c::omp_array_reduction_view"


def omp_private_array_type_name(elem_name: str, rank: int) -> str:
    """C++ helper type for an OpenMP-private allocatable array's per-thread copy."""
    return f"f2c::omp_private_array<{elem_name}, {rank}>"


def omp_private_auto_array_type_name(elem_name: str, rank: int) -> str:
    """C++ helper type for an OpenMP-private automatic array's per-thread copy."""
    return f"f2c::omp_private_auto_array<{elem_name}, {rank}>"


def ext_fn_name() -> str:
    """Return the C++ helper clamping dynamic array bounds to [0, INT32_MAX]."""
    return "f2c::clamp_ext"


def alias_fn_name() -> str:
    """Return the C++ helper reinterpreting storage-associated memory as common_ref<T>."""
    return "f2c::alias"


def alias_load_fn_name(elem_name: str) -> str:
    """Return the C++ helper loading a scalar from void* via TBAA/alignment-safe memcpy."""
    return f"f2c::alias_load<{elem_name}>"


ALIAS_VIEW_TEMPLATE = "f2c::alias_view"


def alias_view_type_name(elem_name: str, rank: int) -> str:
    """Return the C++ strict-aliasing-safe non-owning array view type ``f2c::alias_view<T, R>``."""
    return f"f2c::alias_view<{elem_name}, {rank}>"


def alias_arr_fn_name() -> str:
    """Return the C++ helper reinterpreting storage-associated memory as an aliasing array view."""
    return "f2c::alias_arr"


def call_char_ret_fn_name() -> str:
    """Return the C++ helper invoking CHARACTER-buffer-returning Fortran ABI functions."""
    return "f2c::call_char_ret"


def call_arr_ret_fn_name() -> str:
    """Return the C++ helper invoking ARRAY-buffer-returning Fortran ABI functions."""
    return "f2c::call_arr_ret"


def abi_call_fn_name() -> str:
    """Return the C++ variadic ABI call adapter forwarding arguments and char lengths."""
    return "f2c::abi_call"


def intent_out_fn_name() -> str:
    """Return the C++ adapter marking an ALLOCATABLE, INTENT(OUT) actual argument."""
    return "f2c::intent_out"


def abi_ref_fn_name() -> str:
    """Return the C++ adapter marking a by-reference scalar argument (e.g. C_PTR)."""
    return "f2c::abi_ref"


def alloc_char_res_params_macro_name() -> str:
    """Return the ABI macro declaring deferred-length ALLOCATABLE CHARACTER result params."""
    return "F2C_ABI_ALLOC_CHAR_RES_PARAMS"


def alloc_char_res_args_macro_name() -> str:
    """Return the ABI macro forwarding deferred-length ALLOCATABLE CHARACTER result args."""
    return "F2C_ABI_ALLOC_CHAR_RES_ARGS"


def alloc_char_res_types_macro_name() -> str:
    """Return the ABI macro spelling deferred-length ALLOCATABLE CHARACTER result types."""
    return "F2C_ABI_ALLOC_CHAR_RES_TYPES"


def alloc_char_result_scope_type_name() -> str:
    """Return the C++ RAII scope binding a scalar deferred-length ALLOCATABLE CHARACTER result."""
    return "f2c::alloc_char_result_scope"


def call_alloc_char_ret_fn_name() -> str:
    """Return the C++ helper invoking deferred-length ALLOCATABLE CHARACTER ABI functions."""
    return "f2c::call_alloc_char_ret"


def alloc_array_result_scope_type_name() -> str:
    """Return the C++ RAII scope template binding an ALLOCATABLE array result descriptor."""
    return "f2c::alloc_array_result_scope"


def call_alloc_array_ret_fn_name() -> str:
    """Return the C++ helper template invoking ALLOCATABLE array-returning Fortran ABI functions."""
    return "f2c::call_alloc_array_ret"


def alloc_char_dummy_params_macro_name() -> str:
    """Return the ABI macro declaring deferred-length ALLOCATABLE CHARACTER dummy params."""
    return "F2C_ABI_ALLOC_CHAR_DUMMY_PARAMS"


def alloc_char_dummy_types_macro_name() -> str:
    """Return the ABI macro spelling deferred-length ALLOCATABLE CHARACTER dummy types."""
    return "F2C_ABI_ALLOC_CHAR_DUMMY_TYPES"


def alloc_char_dummy_args_macro_name() -> str:
    """Return the ABI macro forwarding deferred-length ALLOCATABLE CHARACTER dummy args."""
    return "F2C_ABI_ALLOC_CHAR_DUMMY_ARGS"


def alloc_char_dummy_arg_macro_name() -> str:
    """Return the ABI macro spreading a caller-side deferred-length dummy adapter into args."""
    return "F2C_ABI_ALLOC_CHAR_DUMMY_ARG"


def alloc_char_dummy_ptr_arg_macro_name() -> str:
    """Return the ABI macro extracting the data/descriptor pointer slot from a dummy adapter."""
    return "F2C_ABI_ALLOC_CHAR_DUMMY_PTR_ARG"


def alloc_char_dummy_len_type_tail_macro_name() -> str:
    """Return the ABI macro appending a trailing hidden length-pointer type on gfortran."""
    return "F2C_ABI_ALLOC_CHAR_DUMMY_LEN_TYPE_TAIL"


def abi_len_type_name() -> str:
    """Return the C++ ABI hidden character-length type (``std::size_t``)."""
    return "f2c::f2c_len_t"


def alloc_char_dummy_arg_type_name() -> str:
    """Return the C++ RAII adapter type passing a deferred-length ALLOCATABLE CHARACTER actual."""
    return "f2c::alloc_char_dummy_arg"


def alloc_char_dummy_scope_type_name() -> str:
    """Return the C++ RAII scope binding a deferred-length ALLOCATABLE CHARACTER dummy."""
    return "f2c::alloc_char_dummy_scope"


def ptr_char_dummy_scope_type_name() -> str:
    """Return the C++ RAII scope binding a deferred-length POINTER CHARACTER dummy."""
    return "f2c::ptr_char_dummy_scope"


def ptr_array_dummy_arg_type_name() -> str:
    """Return the C++ RAII adapter type passing a POINTER array actual via native descriptor ABI."""
    return "f2c::ptr_array_dummy_arg"


def ptr_array_dummy_scope_type_name() -> str:
    """Return the C++ RAII scope binding a POINTER array dummy from a native descriptor ABI slot."""
    return "f2c::ptr_array_dummy_scope"


def direct_1based_view_fn_name() -> str:
    """Return the C++ runtime helper producing a 1-based read-only array view."""
    return "f2c::direct_1based_view"


def ew_map_fn_name(rank: int) -> str:
    """Return the C++ runtime helper building a lazy elementwise map expression."""
    return f"f2c::ew_map<{rank}>"


def as_rank_fn_name(rank: int) -> str:
    """Return the C++ runtime helper stamping a known compile-time rank onto a lazy/section expr."""
    return f"f2c::as_rank<{rank}>"


def dtio_child_begin_fn_name() -> str:
    """Return the C++ runtime helper entering an external defined-I/O child transfer."""
    return "f2c::dtio_child_begin"


def dtio_child_end_fn_name() -> str:
    """Return the C++ runtime helper leaving an external defined-I/O child transfer."""
    return "f2c::dtio_child_end"
