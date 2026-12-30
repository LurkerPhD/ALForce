"""
C++ type representation (IR layer).

Each ``CppType`` subclass represents a C++ type that can appear
in generated code.  The transformer maps ``FortranType`` → ``CppType``
using compiler flags (``-i8``, ``-r8``) as parameters.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Type, TypeGuard


# ── Base ────────────────────────────────────────────────────────────

@dataclass
class CppType:
    """Base class for all C++ type IR nodes."""
    pass


def is_void_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is void/None.

    CppArrayType, CppStringType etc. do NOT have a ``.name`` attribute.
    Only CppFundamentalType has ``.name``.  This helper handles both cases.
    """
    if t is None:
        return True
    if hasattr(t, 'name') and t.name in (None, 'void', ''):
        return True
    return False


def is_char_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is the C++ ``char`` scalar (CHARACTER storage slot).

    Fortran CHARACTER variables without an explicit length map to the
    fundamental ``char`` type (1 byte).  Structural predicate so lowering
    never compares rendered type-name text.
    """
    return isinstance(t, CppFundamentalType) and t.name == "char"


def is_auto_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is the ``auto`` placeholder type.

    EQUIVALENCE view aliases are declared as ``auto x = f2c::arr<...>(ptr,
    dims)`` — the actual view type is inferred from the initializer, so the
    declaration carries the ``auto`` fundamental placeholder.  Structural
    predicate so lowering never compares rendered type-name text.
    """
    return isinstance(t, CppFundamentalType) and t.name == "auto"


def is_i8_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is the explicit INTEGER*8 fundamental (``f2c_i8``).

    Cray-pointer variables are stored as ``f2c_i8`` regardless of the -i8
    flag.  A plain ``size == 8``
    check would also match REAL*8 / LOGICAL*8, so the identity is pinned
    here in the type layer.
    """
    return isinstance(t, CppFundamentalType) and t.name == "f2c_i8"


# Fortran integer kinds: every explicit
# INTEGER*N fundamental (N = 1/2/4/8/16).  The rendered names are the
# authoritative mapping from src/type_mapping.py; pinning them here (same
# layer as ``is_i8_cpp_type``) keeps integer-kind identity a structural
# predicate instead of a rendered-name substring judgment.
_INTEGER_FUNDAMENTAL_NAMES = frozenset({
    "f2c_i1", "f2c_i2", "f2c_i4", "f2c_i8", "f2c_i16",
})


def is_integer_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is a Fortran integer fundamental type.

    Covers every explicit integer kind the generator emits.
    Structural predicate (sibling of ``is_char_cpp_type`` / ``is_i8_cpp_type``)
    so lowering never compares rendered type-name text to decide integer-ness.
    """
    return isinstance(t, CppFundamentalType) and t.name in _INTEGER_FUNDAMENTAL_NAMES


_FLOAT_FUNDAMENTAL_NAMES = frozenset({
    "f2c_r4", "f2c_r8", "f2c_r16",
})


def is_float_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is a Fortran real/floating-point fundamental type.

    Covers the real kinds ``f2c_r4/r8/r16``.  Structural predicate (sibling of
    ``is_integer_cpp_type``) so lowering never compares rendered type-name
    text to decide float-ness.
    """
    return isinstance(t, CppFundamentalType) and t.name in _FLOAT_FUNDAMENTAL_NAMES


_LOGICAL_FUNDAMENTAL_NAMES = frozenset({
    "f2c_l1", "f2c_l2", "f2c_l4", "f2c_l8", "f2c_l16",
})

_COMPLEX_FUNDAMENTAL_NAMES = frozenset({
    "f2c_c8", "f2c_c16", "f2c_c32",
})


def is_logical_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is a Fortran logical fundamental type."""
    return isinstance(t, CppFundamentalType) and t.name in _LOGICAL_FUNDAMENTAL_NAMES


# LOGICAL kinds whose C++ storage type COLLIDES with an INTEGER kind:
# ``src/runtime/common.h`` defines ``f2c_l1 = int8_t = f2c_i1``,
# ``f2c_l2 = int16_t = f2c_i2`` and ``f2c_l16 = __int128 = f2c_i16``.  A
# value of one of these types carries no logical-ness the runtime could
# recover, so list-directed output printed " 1"/" 0" instead of " T"/" F"
# (f2c_l4 and f2c_l8 are distinct runtime
# types and were already correct).  The emitter tags exactly these kinds
# with ``f2c::as_logical`` (src/runtime/write.h) for list-directed WRITE.
_ALIASED_LOGICAL_FUNDAMENTAL_NAMES = frozenset({
    "f2c_l1", "f2c_l2", "f2c_l16",
})


def is_aliased_logical_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is a LOGICAL kind whose C++ type aliases an INTEGER.

    Structural predicate (sibling of ``is_logical_cpp_type``) so lowering
    never compares rendered type-name text to decide which logical kinds
    need tagging for list-directed output.
    """
    return isinstance(t, CppFundamentalType) \
        and t.name in _ALIASED_LOGICAL_FUNDAMENTAL_NAMES


def is_complex_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is a Fortran complex fundamental type."""
    return isinstance(t, CppFundamentalType) and t.name in _COMPLEX_FUNDAMENTAL_NAMES


_NUMERIC_FUNDAMENTAL_NAMES = (
    _INTEGER_FUNDAMENTAL_NAMES | _FLOAT_FUNDAMENTAL_NAMES
    | _LOGICAL_FUNDAMENTAL_NAMES | _COMPLEX_FUNDAMENTAL_NAMES
)


def is_numeric_fundamental_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is a Fortran arithmetic/logical fundamental type.

    Integer + real + complex + logical — the numeric fundamental vocabulary
    (mirrors the runtime's arithmetic storage set).  Structural predicate so
    lowering never recovers numeric-ness from rendered type-name text (which
    silently misses kinds like ``f2c_c32`` or over-matches prefixes like
    ``f2c_l`` catching ``f2c_len``).
    """
    return isinstance(t, CppFundamentalType) and t.name in _NUMERIC_FUNDAMENTAL_NAMES


# ── Fundamental types ───────────────────────────────────────────────

@dataclass
class CppFundamentalType(CppType):
    """A primitive C++ type (e.g. ``f2c_i4``, ``f2c_r8``).

    A ``name`` may carry a ``{w}`` placeholder — the default-kind ABI names
    in ``src/abi/names`` are spelled that way — which ``__post_init__``
    substitutes from ``size``.  Every construction site already passes the
    effective width as ``size``, so this is the single point where a "default
    kind" name becomes its explicit spelling: generated code never names a
    type whose width a build-time macro would have to decide.
    """
    name: str = ""
    size: int = 4  # bytes

    def __post_init__(self) -> None:
        if "{w}" in self.name:
            self.name = self.name.replace("{w}", str(self.size))


# NOTE: an earlier singleton registry (_FUNDAMENTAL_TYPE_MAP + _F2C_* globals)
# was never consumed by production code — every consumer constructs
# CppFundamentalType directly.  Removed (audit finding 22); the width-aware
# defaults live in src/type_mapping.py (fortran_to_cpp_type).


# ── Array types ─────────────────────────────────────────────────────

@dataclass
class CppArrayType(CppType):
    """Column-major array type (``f2c::arr<T, N>``).

    ``extents`` holds the dimension-size expressions as strings
    (e.g. ``["10", "n", "*"]``), ONE PER DIMENSION — its length IS the
    Fortran rank, and there is no producer that leaves it empty.  An
    assumed-size dummy (``REAL A(LDA,*)``) keeps its rank and carries the
    KNOWN extents with the last one written as the placeholder ``"0"``
    (``is_assumed_size=True``); the ABI binder emits that last dimension as
    a bounded ``1``.  The rank cannot be dropped: the source says ``A(i,j)``
    and ``arr::operator()`` requires ``sizeof...(I) == N``.

    Measured over the 6794-file corpus: ``type_to_string`` is called on an
    array type 10750 times, and NEVER with an empty ``extents`` nor with
    ``is_assumed_size=True``.

    ``lower_bounds`` holds per-dimension lower-bound expressions
    (e.g. ``["0", "1"]`` for Fortran ``dimension a(0:*, :)``).
    Default 1-based: all entries are ``"1"``.
    """
    element_type: CppType = field(default_factory=CppFundamentalType)
    extents: List[str] = field(default_factory=list)
    lower_bounds: List[str] = field(default_factory=list)
    is_c_array: bool = False  # raw C array syntax `T name[N]` (byte buffers, no runtime wrapper)
    is_assumed_size: bool = False
    is_assumed_shape: bool = False  # True → Fortran assumed-shape (:), extent unknown
    # True → this array IS a Cray pointee: its storage lives at the address
    # held in a separate pointer variable (``POINTER (p, x)``), so the
    # declaration is a non-owning container the fixup binds with ``set_ptr``,
    # never inline storage.  A DECLARATION property, not a shape one.
    is_cray_pointee: bool = False
    # True → the dummy is ASSUMED RANK (``x(..)``, F2018 R825).  ``extents`` is
    # then EMPTY — there is no compile-time rank — and the ABI is the sibling
    # of assumed-shape's: a pointer to the compiler's array descriptor, typed
    # ``f2c::array<T, 0, f2c::abi>`` whose accessors read rank/extents from
    # the descriptor header at run time.  An assumed-rank dummy is also
    # ``is_assumed_shape`` (same slot, same object); this flag is what says
    # the rank itself is a runtime fact.
    is_assumed_rank: bool = False
    # True → this ASSUMED-RANK dummy is a POINTER/ALLOCATABLE one, so it is
    # associated with the caller's own object and keeps its BOUNDS (F2018
    # 15.5.5.2), where an ordinary assumed-rank dummy's index space is fixed
    # at 1.  The descriptor the call site builds reads it from here, so the
    # declaration remains the one authority for the attribute.
    keeps_actual_bounds: bool = False
    # Non-empty → declare as a NON-OWNING view over externally-owned storage:
    # `arr<T> name((T*)::BASE, {extents})`.  BASE is the ABI symbol name
    # (e.g. "bigblk_" — the COMMON block base; the emitter adds the `::`
    # qualification).  The view carries the shape but allocates nothing;
    # storage lives in the referenced symbol.  C++-level semantics only —
    # the lowering layer decides when a declaration is a storage alias
    # (COMMON members) vs an owner (plain arrays).
    view_base: str = ""
    # True → the declaration initializes every element to zero via the
    # fill constructor (declaration = assignment).  Set by lowering ONLY
    # under --finit-local-zero, mirroring gfortran's opt-in flag; the
    # default (flag off) is gfortran's default — uninitialized locals.
    zero_init: bool = False
    # True → this is a BODY-LOCAL array whose shape is a compile-time fact
    # and whose every reference is a scalar element subscript, so the
    # declaration may take the inline-storage ``f2c::farrs`` instead of the
    # owning ``f2c::arr`` (no malloc per construction).  Set by
    # DeclResolutionPass from ``src/hir/array_use.py``; the authority for
    # whether a given declaration may be written that way is
    # ``type_mapping.module_array_is_farrs`` plus this flag.
    local_inline_storage: bool = False
    # True → this is a LOCAL ALLOCATABLE/POINTER (deferred-shape) array, whose
    # storage a compiler-layout descriptor owns.  Its C++ declaration is the
    # native-Fortran descriptor object (``f2c::array<T, N, f2c::abi>``), the
    # same object a module ALLOCATABLE array's linker symbol is and the same
    # one an assumed-shape dummy binds to.  That representation is what makes
    # ALLOCATE/DEALLOCATE from a CALLEE land on the CALLER's object when the
    # array is passed to an allocatable dummy: a descriptor IS the array's own
    # state, so there is no copy-in/copy-out to get wrong (and none to get
    # right — Fortran's descriptor rule has no copy-back).  Set by
    # DeclResolutionPass; never on a dummy (its ABI slot is already the
    # descriptor) and never for a SHAPE that has no deferred dimension.
    owning_descriptor: bool = False
    # True → genuine Fortran ALLOCATABLE descriptor (F2018 8.5.7 contiguous):
    # renders ``f2c::array<T, N, f2c::alloc>`` (layout-identical to ``f2c::abi``,
    # folding dim-0 stride to 1 and arithmetic span to sizeof(T)).  Never set
    # for POINTER, assumed-shape dummies, or packed CHARACTER descriptors.
    alloc_contiguous: bool = False


# ── String types ────────────────────────────────────────────────────

@dataclass
class CppStringType(CppType):
    """Fixed-length C++ string type (``f2c::string<N>``)."""
    length: int = 1  # CHARACTER length (1 by default)
    deferred: bool = False  # True for CHARACTER(LEN=:) — deferred-length
                            # allocatable/pointer; renders f2c::fstring_dyn
    allocatable: bool = False  # True for CHARACTER(:), ALLOCATABLE (or
                               # POINTER) — an OWNING deferred-length object,
                               # whose C++ form is the ``f2c::fortran_char``
                               # scalar descriptor (a compiler-layout object
                               # with ALLOCATED/DEALLOCATE state).  A
                               # deferred-length object WITHOUT the attribute
                               # is an automatic-length local: its length is
                               # a run-time value fixed at procedure entry and
                               # it owns nothing, so it stays ``fstring_dyn``.
                               # The distinction is a declared ATTRIBUTE, not
                               # a shape, which is why it rides on the type.
    char_kind: int = 0  # CHARACTER's KIND type parameter (F2018 7.4.4.2),
                        # independent of the LEN above.  0 = the default kind.
                        # A NON-default kind (ISO 10646 / UCS-4) selects a
                        # different character set, which is a different
                        # Fortran type — the only thing that tells two
                        # ``character(kind=...)`` type specs apart.
    pointer_view: bool = False  # True for a CHARACTER POINTER whose LEN is
                                # not a compile-time constant
                                # (``character(:), pointer`` and
                                # ``character(len=expr), pointer``).  The
                                # association carries the TARGET's address
                                # and length (F2018 7.4.4.2/9.7.2), which is
                                # exactly ``f2c::fstring_view`` — an owning
                                # string descriptor could only COPY the
                                # target, which is the opposite of what a
                                # pointer assignment means.
    component_storage: bool = False  # True for a deferred-length ALLOCATABLE
                                # CHARACTER that is a DERIVED-TYPE COMPONENT,
                                # not a standalone variable/dummy.  The
                                # reference compilers do NOT store such a
                                # component as a contiguous {data,len}
                                # descriptor: the DATA pointer sits at the
                                # component's declared position and the
                                # LENGTH is hoisted to a hidden word at the
                                # END of the record (gfortran) or the whole
                                # 48-byte rank-0 descriptor is inline (ifx).
                                # The C++ member is therefore
                                # ``f2c::char_component_storage`` and every
                                # access goes through the
                                # ``f2c::char_component_ref`` adapter, which
                                # binds the split fields back to the ordinary
                                # ``fortran_char`` surface.  The flag is what
                                # tells the struct emitter to place the
                                # trailing length word and the lowering to
                                # spell the adapter.


def is_packed_char_array(t: Any) -> bool:
    """Whether *t* is a PACKED deferred-length CHARACTER array.

    ``character(:), allocatable :: c(:)`` is ONE contiguous character
    buffer whose element length is a runtime value carried by the object's
    own descriptor — what the reference compilers build for the declaration
    (``-fdump-tree-original``:
    ``struct array01_character(kind=1) c; c.dtype = {.elem_len=..., .rank=1,
    .type=6}``).  Its C++ form is therefore ``f2c::array<f2c::fstring<0>, N,
    f2c::abi>``: the zero-width marker says only "the elements are
    CHARACTERs", and the descriptor states the width (``set_elem_len`` /
    ``elem_len_bytes``).

    The alternative representation — an array of OWNING dynamic strings
    (``fstring_dyn``, one ``std::string`` per element) — cannot be aliased
    at all: its characters live somewhere other than its element slots, so
    no ``character(:), pointer :: p(:)`` can associate with it and no
    ``LOC`` of it is the characters' address.  That is why the owning
    DESCRIPTOR selects the packed form: the object is a Fortran descriptor,
    whose whole purpose is to be the array another name associates with.

    ONE question, asked by every reader: the declaration renderer
    (``abi.types.type_to_string``), the module-symbol renderers
    (``cpp_ir.emitter``), and the call sites that must tell an
    already-packed actual from one whose characters have to be copied into
    a temporary (``lowering.expr_hir``, ``lowering.call_hir``).
    """
    if not isinstance(t, CppArrayType):
        return False
    if not (getattr(t, 'owning_descriptor', False)
            or getattr(t, 'is_assumed_shape', False)):
        return False
    elem = t.element_type
    return (isinstance(elem, CppStringType)
            and bool(getattr(elem, 'deferred', False))
            and not getattr(elem, 'allocatable', False)
            and not getattr(elem, 'pointer_view', False))


def fundamental_kind(cpp_type: Optional[CppType]) -> Optional[int]:
    """The Fortran KIND of a declared type, or ``None`` when not a fact.

    ONE authority for "what kind is this type", so ``KIND(x)`` and every
    kind selector that names a typed object agree with the declaration
    (F2018 16.9.100: the result is the kind of the argument's type).

    * an ARRAY's kind is its ELEMENT's — rank is part of a Fortran type
      (15.5.2.4 p2), not a different kind;
    * a rank-erased container (``ptr_array``/``fortran_array``) states its
      element inside the template;
    * a fundamental's kind is the TRAILING width of its ABI name
      (``f2c_i4``/``f2c_r8``/``f2c_l4``), the same convention
      ``param_expr`` reads for the same question;
    * a CHARACTER's kind is its ``char_kind``.

    ``None`` — never a guessed default — for a derived type, an
    unspelled name, or anything this rule does not model.
    """
    if cpp_type is None:
        return None
    if isinstance(cpp_type, CppArrayType):
        if cpp_type.element_type is cpp_type:
            return None
        return fundamental_kind(cpp_type.element_type)
    if isinstance(cpp_type, CppTemplateType):
        return fundamental_kind(cpp_type.element_type)
    if isinstance(cpp_type, CppStringType):
        return cpp_type.char_kind or 1
    if isinstance(cpp_type, CppFundamentalType):
        import re as _re
        m = _re.search(r"(\d+)$", cpp_type.name or "")
        return int(m.group(1)) if m else None
    return None


def char_kind_of(cpp_type: Optional[CppType]) -> int:
    """The CHARACTER KIND type parameter a type carries — the ONE accessor.

    Every pass that rebuilds a ``CppStringType`` for a reason unrelated to
    the KIND (a resolved length, a degraded assumed length, an imported
    signature) must carry the kind over, or the rebuilt type silently
    reverts to the default kind and stops matching the generic specific it
    belongs to.  That rule lives here rather than in each pass, so a future
    CHARACTER type parameter has one place to teach instead of five.

    A CHARACTER ARRAY carries its type parameters on the ELEMENT type (every
    element is a ``CppStringType``), so the array shape is looked through.
    A non-CHARACTER type has no kind and answers the default (0).
    """
    t = cpp_type
    if isinstance(t, CppArrayType):
        t = t.element_type
    if isinstance(t, CppStringType):
        return t.char_kind or 0
    return 0


def is_poly_cpp_type(t: Optional[CppType]) -> TypeGuard[CppTemplateType]:
    """True when *t* is the UNLIMITED POLYMORPHIC (``CLASS(*)``) descriptor.

    ``KIND_POLY`` rather than a name test: the type is a descriptor whose
    value carries its own DYNAMIC type (``runtime/f2c_class_desc.h``), and a
    consumer that asks this question is asking whether the dynamic type is
    not statically known — not how the type is spelled.
    """
    return isinstance(t, CppTemplateType) and t.kind == KIND_POLY


def is_poly_array_element(t: Optional[CppType]) -> TypeGuard[CppTemplateType]:
    """True when *t* is the ELEMENT of a POLYMORPHIC array.

    Both polymorphic forms are ONE C++ object, ``f2c::poly_array<N>``
    (``runtime/f2c_class_desc.h``): a dense buffer, ONE dynamic-type tag for
    the whole array (F2018 7.3.2.2 — every element of a polymorphic array has
    the array's dynamic type) and the run-time shape.  What differs between
    them is only how much the DECLARATION says about that tag:

    * ``KIND_POLY`` (``class(*)``) — no declared type at all;
    * ``KIND_CLASS_DESC`` (``class(t)``) — the declared type, so the element
      also states the type its components are read through.

    The predicate is about the C++ OBJECT, which is why it lives here in
    ``cpp_ir`` and not in a pass: the type spelling
    (``abi.types.type_to_string``), the declaration form (``emitter``) and
    the ABI's "this slot already IS the descriptor" question must agree about
    which object a polymorphic array is, or one of them spells a container
    of descriptor OBJECTS where the others see a descriptor.
    """
    if is_poly_cpp_type(t):
        return True
    return isinstance(t, CppTemplateType) and t.kind == KIND_CLASS_DESC


def is_poly_array_cpp_type(t: Optional[CppType]) -> bool:
    """True when *t* IS a polymorphic array (``f2c::poly_array<N>``)."""
    return (isinstance(t, CppArrayType)
            and is_poly_array_element(t.element_type))


def is_scalar_ptr_like(t: Optional[CppType]) -> bool:
    """True when *t* is a SCALAR descriptor of pointer/allocatable SHAPE.

    ``f2c::scalar_ptr<T>`` and its polymorphic counterpart
    ``f2c::class_desc<T>`` state the same object (one element, possibly
    absent) and the same operations — ALLOCATE / DEALLOCATE / nullify /
    pointer association / intrinsic assignment.  The two differ in ONE fact,
    the dynamic type the polymorphic one carries, so every consumer that asks
    "is this a scalar descriptor I may ALLOCATE / associate / assign?" must
    answer alike for both; only a SELECT TYPE guard asks the other question.
    """
    return isinstance(t, CppTemplateType) and t.kind in (
        KIND_SCALAR_PTR, KIND_CLASS_DESC)


def is_scalar_descriptor_type(t: Optional[CppType]) -> bool:
    """True when *t* is a SCALAR descriptor whose value IS the ABI object.

    The scalar POINTER/ALLOCATABLE descriptors — ``f2c::scalar_ptr<T>`` and
    the deferred-length CHARACTER form (``f2c::fortran_char``).  They pass
    across the ABI by ADDRESS OF THE DESCRIPTOR, never by their ``data()``
    field, which is why the runtime's ``is_abi_descriptor`` trait exists and
    why the call-argument classifier has a class for them.

    Distinct from the array containers: ``f2c::ptr_array<T>`` and
    ``f2c::fortran_array<T, N>`` hold a data pointer and a shape, and Fortran
    passes the STORAGE (sequence association) — every array path already
    spells that.

    Stated once here, on the type, because the classifier and the lowering
    wrappers both need it and may not import each other.
    """
    if is_scalar_ptr_like(t):
        return True
    if isinstance(t, CppStringType) and getattr(t, 'pointer_view', False):
        # A CHARACTER POINTER is the (address, length) object itself: its
        # ``void*`` slot receives THAT object (the association), never its
        # data field — handing over the field drops the length and makes the
        # callee bind somebody else's bytes as the pointer.
        return True
    return isinstance(t, CppStringType) and t.deferred and t.allocatable


def is_ptr_array_descriptor_type(t: Optional[CppType]) -> bool:
    """True when *t* is ``f2c::ptr_array<T>`` — a POINTER/allocatable array.

    Such a dummy is bound as a REFERENCE to the caller's ``ptr_array``
    object, so the ABI slot is the ADDRESS OF THE DESCRIPTOR.  A null slot
    therefore means "disassociated", which is a state the body can ask about
    (``ASSOCIATED``/``ALLOCATED``) — distinct from the storage a plain array
    dummy receives.
    """
    return isinstance(t, CppTemplateType) and t.kind == KIND_PTR_ARRAY


def is_native_array_descriptor_type(
        t: Optional[CppType]) -> TypeGuard[CppArrayType]:
    """True when *t*'s C++ object IS the native-Fortran array descriptor.

    ``abi.types.type_to_string`` renders ``f2c::array<T, N, f2c::abi>`` for
    exactly two declarations: an owning descriptor (a local ALLOCATABLE /
    POINTER deferred-shape array, ``owning_descriptor``) and an
    ASSUMED-shape array (a dummy, whose ABI slot is already the descriptor,
    ``is_assumed_shape``).  Both denote the same C++ object, and it has a
    ``data`` FIELD rather than a ``data()`` accessor — its element pointer is
    ``base()``.

    Stated once, here, because two readers need it and they may not import
    each other: the declaration renderer above, and every call-lowering site
    that must choose ``base()`` over ``.data()``.  Reading only ONE of the two
    flags is how a local ALLOCATABLE actual kept ``.data()`` and failed to
    compile against its own declaration (measured: twenty-two
    ``from_contiguous(<descriptor>.data(), ...)`` sites — ``.data`` is a
    field, so "expression cannot be used as a function").
    """
    if not isinstance(t, CppArrayType):
        return False
    return bool(getattr(t, 'owning_descriptor', False)
                or getattr(t, 'is_assumed_shape', False))


def is_fortran_character_cpp_type(t: Optional[CppType]) -> bool:
    """Check if a CppType is a Fortran CHARACTER type (scalar or array).

    A scalar ``CHARACTER*N`` is a ``CppStringType``; a ``CHARACTER*N arr(M)``
    is a ``CppArrayType`` wrapping ``CppStringType``.  Single shared
    predicate (audit round 4 B3): the two Hollerith passes had drifted
    copies — one scalar-only, one array-recursing.
    """
    if isinstance(t, CppStringType):
        return True
    if isinstance(t, CppArrayType):
        return is_fortran_character_cpp_type(t.element_type)
    return False


# ── Pointer types ───────────────────────────────────────────────────

@dataclass
class CppPointerType(CppType):
    """Pointer type (raw ``T*`` or function pointer).

    For function pointers (``is_function=True``), ``pointee_type``
    is unused and ``signature`` carries the full ``void (*)(void*)`` text.

    ``is_proc_designator`` marks the opaque ``void*`` that stands for a
    PROCEDURE (``type_mapping.procedure_designator_cpp_type``) — a name whose
    value is an entry point.  It is a distinct entity from the ISO_C_BINDING
    ``C_PTR`` that maps to the same rendered text, so the identity is carried
    as this explicit marker rather than inferred from the shape: a C_PTR
    actual must not compare equal to a procedure dummy.
    """
    pointee_type: CppType = field(default_factory=CppFundamentalType)
    is_function: bool = False
    signature: str = ""  # full text for function pointers
    is_proc_designator: bool = False


# ── Reference types ─────────────────────────────────────────────────

@dataclass
class CppReferenceType(CppType):
    """Reference type (``T&``).

    Sibling of ``CppPointerType``: EQUIVALENCE aliases and similar
    Fortran storage-sharing constructs lower to a C++ reference.  The
    ``&`` spelling is produced by the emitter — never embedded in a
    type name (architecture: C++ syntax decisions live in the emitter).
    """
    pointee_type: CppType = field(default_factory=CppFundamentalType)
    is_rvalue: bool = False


# ── Runtime template types ──────────────────────────────────────────

# Semantic kind identifiers for C++ runtime template instantiations
# (f2c::common_ref<T>, f2c::ptr_array<T>, f2c::scalar_ptr<T>,
# f2c::fortran_array<T, N>).  Code must branch on ``kind``, never on the
# rendered ``name`` text.
KIND_COMMON_REF = "common_ref"
KIND_PTR_ARRAY = "ptr_array"
KIND_SCALAR_PTR = "scalar_ptr"
# ``f2c::poly`` — the UNLIMITED POLYMORPHIC (``CLASS(*)``) scalar descriptor:
# the value's address, the token naming its DYNAMIC type, and its CHARACTER
# length (``runtime/f2c_class_desc.h``).  Its own kind, not a
# ``CppNamedType``, so it is never resolved as a derived type.
KIND_POLY = "poly"
# ``f2c::class_desc<T>`` — the FINITE POLYMORPHIC (``class(t)``) scalar
# descriptor: the object's address and the token naming its DYNAMIC type
# (``runtime/f2c_class_desc.h``).  Distinct from ``KIND_SCALAR_PTR`` because
# the two differ in exactly the fact a SELECT TYPE guard reads, and distinct
# from ``KIND_POLY`` because the declared type is part of the entity.
KIND_CLASS_DESC = "class_desc"
KIND_DESC_ARRAY = "desc_array"
# RAII ABI bridges converting between a local ``f2c::ptr_array<T, Rank>`` and
# a native Fortran array descriptor slot at call sites / procedure entry.
KIND_PTR_ARRAY_DUMMY_ARG = "ptr_array_dummy_arg"
KIND_PTR_ARRAY_DUMMY_SCOPE = "ptr_array_dummy_scope"
KIND_ALLOC_ARRAY_RESULT_SCOPE = "alloc_array_result_scope"


@dataclass
class CppTemplateType(CppType):
    """A C++ runtime template instantiation (e.g. ``f2c::common_ref<T>``).

    ``kind`` is the semantic identity (one of the KIND_* constants);
    ``name`` carries the full rendered template text for emission.
    The two never mix: semantic decisions read ``kind``, emission
    reads ``name``.

    ``element_type`` is the ELEMENT the instantiation wraps, when it wraps
    one — the ``T`` of ``f2c::common_ref<T>`` / ``ptr_array<T>`` /
    ``scalar_ptr<T>``, and the element type of ``fortran_array<T, N>``.  It
    is the STRUCTURED form of what the rendered ``name`` spells out, and it
    exists because a consumer that needs to follow a member chain
    (``error%stat`` through a descriptor's pointee, ``ep(1)%elem_val``
    through an array member) must not recover the element by parsing the
    rendered text (Invariant 6c/6d — no judgment on ``.render()``/``name`` output).
    ``None`` means the element is not modelled here, and every consumer
    treats that as "unknown" rather than guessing.
    """
    kind: str = ""
    name: str = ""
    element_type: Optional[CppType] = None
    # The RANK a rank-erased container was DECLARED with, when the Fortran
    # declaration stated one.  ``f2c::ptr_array<T>`` spells no rank (the
    # object records its shape at run time), so a Fortran-level question
    # about the DECLARED rank — ``RANK(p)``, ``SHAPE(p)``'s length, which
    # fixes RESHAPE's result rank — has no other structured answer.  ``0``
    # means "not modelled" (every other template), never "rank 0".
    rank: int = 0
    # Whether the CHARACTER element's LEN type parameter is DEFERRED
    # (``character(len=:), pointer``), as opposed to declared by a length
    # expression or assumed from the actual (``len=*``).  It matters at
    # exactly one place — the procedure prologue that fixes the association's
    # element width: only a DEFERRED LEN takes the target's on every
    # association (F2018 7.4.4.2), so only it must be left unset.
    char_len_deferred: bool = False

    def __post_init__(self) -> None:
        # A semantic kind without rendered text would silently emit an
        # empty type; a rendered name without a kind would silently evade
        # every KIND_* branch.  Keep the two halves consistent.
        if self.kind and not self.name:
            raise ValueError(
                f"CppTemplateType kind={self.kind!r} requires a rendered name")
        if self.name and not self.kind:
            raise ValueError(
                f"CppTemplateType name={self.name!r} requires a semantic kind")


# ── Named / struct types ────────────────────────────────────────────

@dataclass
class CppNamedType(CppType):
    """User-defined or library type referenced by name.

    Used for COMMON block structs, derived-type wrappers, etc.
    """
    name: str = ""
    size: int = 0  # bytes (0 = unknown / incomplete)


def collect_named_type_names(cpp_type: Optional[CppType], into: Set[str]) -> None:
    """Recursively collect derived-type (``CppNamedType``) names from a C++ type.

    A declaration's type may be a derived type directly (``TYPE(T) :: x``),
    an array thereof (``type(t), dimension(:) :: x``), or a runtime
    wrapper around one (``type(t), allocatable/pointer`` lowers to
    ``f2c::scalar_ptr<T>`` / ``f2c::fortran_array<T,N>``).  The C++ type
    decides the dependency, not the Fortran spelling, so every structured
    wrapper is descended into — ``type_decls`` (a converted module
    variable's declared type) and a struct's member types are both fed
    through here, and either may be wrapped.  The recursion reads each
    node's STRUCTURED element (``element_type`` / ``pointee_type``), never
    its rendered ``name``.
    """
    if isinstance(cpp_type, CppNamedType):
        if cpp_type.name:
            into.add(cpp_type.name.lower())
    elif isinstance(cpp_type, (CppArrayType, CppTemplateType)):
        collect_named_type_names(cpp_type.element_type, into)
    elif isinstance(cpp_type, (CppPointerType, CppReferenceType)):
        collect_named_type_names(cpp_type.pointee_type, into)


# ── Serialization ───────────────────────────────────────────────────

_TYPE_KIND_MAP: Dict[str, 'Type[CppType]'] = {
    "CppFundamentalType": CppFundamentalType,
    "CppArrayType": CppArrayType,
    "CppStringType": CppStringType,
    "CppPointerType": CppPointerType,
    "CppReferenceType": CppReferenceType,
    "CppTemplateType": CppTemplateType,
    "CppNamedType": CppNamedType,
}


def cpp_type_to_dict(t: Any) -> Any:
    """Serialize a ``CppType`` to a JSON-compatible dict."""
    if not isinstance(t, CppType):
        return t  # pass-through for strings
    kind = type(t).__name__
    # JSON-compatible dict: maps a dataclass field name to a serialized value
    # that may be a str, a number, a nested dict, or a list of those.
    d: Dict[str, Any] = {"__type__": kind}
    for f in t.__dataclass_fields__:
        v = getattr(t, f)
        if isinstance(v, CppType):
            d[f] = cpp_type_to_dict(v)
        elif isinstance(v, list):
            d[f] = [cpp_type_to_dict(x) if isinstance(x, CppType) else x for x in v]
        else:
            d[f] = v
    return d


def cpp_type_from_dict(d: Any) -> Any:
    """Deserialize a ``CppType`` from a dict."""
    if not isinstance(d, dict) or "__type__" not in d:
        return d  # pass-through
    cls = _TYPE_KIND_MAP.get(d["__type__"])
    if cls is None:
        return d
    kwargs = {}
    for f in cls.__dataclass_fields__:
        if f in d:
            v = d[f]
            if isinstance(v, dict) and "__type__" in v:
                kwargs[f] = cpp_type_from_dict(v)
            elif isinstance(v, list):
                kwargs[f] = [
                    cpp_type_from_dict(x) if isinstance(x, dict) and "__type__" in x else x
                    for x in v
                ]
            else:
                kwargs[f] = v
    return cls(**kwargs)


# ── Zero-init scope (--finit-local-zero) ────────────────────────────

def is_zero_fillable_local_element_type(t: Optional[CppType]) -> bool:
    """Can gfortran's -finit-local-zero initialize this element type?

    The flag's element-type scope is an ENUMERATED set — measured against
    gfortran 13.3.0, not assumed.  It initializes the numeric fundamentals
    (INTEGER / REAL / COMPLEX / LOGICAL) and CHARACTER; derived-type
    components are the separate -finit-derived switch.  For a routine
    whose only local is derived-typed, the assembly with the flag is
    byte-identical to the assembly without it:

        -S no flag  ==  -S -finit-local-zero      (identical)
        -S -finit-derived  !=  the same

    The partition is total: every concrete ``CppType`` subclass is either
    fillable or not, so a new type kind cannot silently default into — or
    out of — the zero-fill set.  The guard that derives the two sides by
    reflection over the hierarchy is
    ``tests/unit/test_local_array_init_policy.py::test_zero_fillable_element_types_are_a_guarded_partition``.

    ``CppStringType`` is Fortran CHARACTER (its element vocabulary is the
    types the flag sets to null bytes); ``CppArrayType`` never reaches
    here — the caller tests the element type, so element-ness is resolved
    one level up.
    """
    if isinstance(t, CppStringType):
        return True
    return is_numeric_fundamental_cpp_type(t)
