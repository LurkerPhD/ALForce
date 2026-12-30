// ═══════════════════════════════════════════════════════════════
// alforce runtime — native-Fortran array descriptor binding
//
// When a MODULE that DEFINES an ALLOCATABLE (or POINTER) deferred-shape
// array stays native Fortran in a mixed build, the module's linker symbol
// is a compiler-specific *array descriptor* ("dope vector") — NOT a flat
// data buffer.  A whole-array / subscript reference to that variable must
// therefore go through the descriptor's base address, per-dimension lower
// bounds and strides.
//
// This POD struct mirrors the descriptor memory layout byte-for-byte for
// the two supported compilers, so a generated
//   ``extern f2c::fortran_array<f2c_r8, 2> F2C_ABI_MODULE(mod, me);``
// aliases the very object the native Fortran module defines.  It exposes
// Fortran-style 1-based ``operator()`` and a contiguous ``fill``, keeping
// the generated C++ as close to the original Fortran as possible:
//   Fortran:  me(i, j) = x;      me(:,:) = 0.0d0
//   C++:      me(i, j) = x;      me.fill(0.0e0);
//
// Layouts (verified against gfortran 13 / ifx 2021 emitted objects):
//   gfortran : {void* data; ptrdiff_t offset; dtype(16B); ptrdiff_t span;
//               {ptrdiff_t stride, lbound, ubound}[rank]}   header = 40B
//   ifx      : {void* base_addr; size_t elem_len; 4×ptrdiff_t header;
//               {ptrdiff_t extent, stride_bytes, lower_bound}[rank]}
//               header = 48B
//   dim entry = 24B either way; element access in BOTH is
//     data[ Σ_k (idx_k - lbound_k) * stride_elems_k ]   (1-based idx_k)
//
// ── Relationship to f2c::arr (array_v2.h) — intentional, not redundancy ──
// ``f2c::arr`` is the contiguous owning/static array type used for converted
// arrays; ``fortran_array`` here is the byte-exact descriptor mirror whose
// ONLY job is to alias a native-Fortran descriptor symbol in a mixed build.
// The two deliberately do NOT share an implementation: ``fortran_array`` is
// a POD whose layout is dictated by the native compiler (no base class /
// virtuals / members allowed), and its index math is stride/lbound-based
// while ``arr`` is contiguous column-major — unifying them would silently
// break descriptor slices.  When adding a new intrinsic/operation, mirror it
// on BOTH sides and add a test on the other side too (audit 3.14/3.14a):
// the two implementations drift loudly on purpose, never silently.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <algorithm>
#include <cstddef>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <new>
#include <string>
#include <type_traits>
#include <vector>
// slice() returns f2c::arr<T,1> views for arithmetic expressions — the
// unified array type must be visible before the descriptor header is used.
#include "array_v2.h"
#include "f2c_scalar_alloc.h"

#include "f2c_implied_do.h"

namespace f2c {

// Forward declaration for derived-type part references (defined in part_ref.h,
// which is included after this header).
template<typename Base, typename Acc> struct part_ref_view;

// ── Forward declarations of the CHARACTER-length helper used below ──
// ``_slen`` / ``_sptr`` are defined in fortran_string.h (included after this
// header) and route directly through ``char_scalar_traits<remove_cvref_t<S>>``.
// Forward-declaring the unified templates here keeps dependent calls in
// ``fortran_array`` templates visible during phase-1 lookup (including for
// string literals ``const char (&)[N]``, which have no associated namespace).
template<typename S, std::enable_if_t<is_char_scalar_v<S>, int> = 0>
inline size_t _slen(const S& s);
template<typename S, std::enable_if_t<is_char_scalar_v<S>, int> = 0>
inline const char* _sptr(const S& s);

// The RESULT of MAXLOC/MINLOC when DIM is ABSENT (F2018 16.9.123 / 16.9.135):
// a rank-one INTEGER array holding the SUBSCRIPTS of the extreme, one per
// dimension of ARRAY — so it is ALWAYS rank one, and its LENGTH is
// RANK(ARRAY).  For a rank-one ARRAY that is a one-element vector, which is
// NOT the same object as the scalar position the DIM forms return:
// ``integer, allocatable :: m(:)`` / ``m = maxloc(a)`` is legal Fortran and
// assigning a scalar to a rank-one array is not.  Every DIM-less overload
// (here and in array_intrinsics_v2.h) builds its result through this one
// helper, and the DIM forms keep returning the scalar ``R``.
template <typename R>
inline arr<R, 1> _index_vector(R pos) {
    arr<R, 1> r(std::array<int, 1>{1});
    r.data()[0] = pos;
    return r;
}

// Forward declaration of the fixed-length Fortran string element type — the
// CHARACTER-array LEN overload below parameterizes fortran_array by
// fstring<N> but needs only its (compile-time) length N, not its definition;
// the full type is always visible at instantiation (common.h includes
// fortran_descriptor.h before fortran_string.h, and generated code includes
// common.h).
template <size_t N> class fstring;
class fstring_dyn;
template <typename SA, typename SB> struct _fstr_concat;

// The CHARACTER scalar shapes.  Needed by the ac-value trait below: the
// array-shape accept (``is_array_like``: data() + capacity()) is documented to
// include them — a character of length N IS N bytes — which is right for a
// size-in-bytes question and wrong for "is this ac-value an ARRAY".  Declared
// here (the definitions come later in fortran_string.h); a trait
// specialisation only needs the declaration.
class fstring_view;
class fstring_dyn;
template <typename SA, typename SB> struct _fstr_concat;
class fortran_char;
// A derived type's deferred-length ALLOCATABLE CHARACTER COMPONENT access
// (fortran_string.h).  It DERIVES from ``fortran_char`` and carries the same
// ``data()``/``capacity()`` pair for the same reason, so it is a CHARACTER
// SCALAR in every ac-value / array-constructor question — declared here so
// the trait below can name it (a specialisation needs only the declaration).
class char_component_ref;
template <typename S> class substr_proxy;
// A CHARACTER ARRAY view (``character(len=*) :: a(:)``).  Declared here for
// the ac-value trait below: it is an ARRAY, yet it carries the container
// SHAPE — ``data()`` + ``capacity()`` — for an unrelated meaning (its
// ``capacity()`` is the ELEMENT LENGTH, not the element count), so the shape
// test alone classifies it as a container and the generic accessors walk its
// CHARACTERS as elements.
class fstrs_view;

// ── An ac-value that is an ARRAY contributes its ELEMENTS ──────────
// F2018 R769/R771: an ac-value may be an array, and then it contributes all
// of that array's elements in array element order, not one value.  The
// distinction is the CONTAINER shape (data()/capacity()) minus the CHARACTER
// scalars, which share that shape for an unrelated reason.
template <typename T> struct is_ac_char_scalar : std::false_type {};
template <size_t N> struct is_ac_char_scalar<fstring<N>> : std::true_type {};
// ``std::string`` is the type several CHARACTER intrinsics return
// (``trim``, ``repeat``), so it reaches an array constructor as an ac-value.
// It has ``data()``/``capacity()`` like a container — the shape test below
// cannot tell it apart — so it must be named here or its BYTES are walked as
// array elements (measured: gap_dg_array_constructor_36's
// ``(/ trim(q), 'ae' /)`` produced sixteen two-character elements).
template <> struct is_ac_char_scalar<std::string> : std::true_type {};
template <> struct is_ac_char_scalar<fstring_view> : std::true_type {};
template <> struct is_ac_char_scalar<fstring_dyn> : std::true_type {};
template <> struct is_ac_char_scalar<fortran_char> : std::true_type {};
// A deferred-length CHARACTER COMPONENT's access adapter IS a CHARACTER
// scalar: it derives from ``fortran_char`` and exposes the same
// ``data()``/``capacity()`` pair, so without this an array constructor's
// ``[x%c]`` walked its CHARACTERS as elements — ``size([x%c])`` came back as
// the string's length (5) instead of 1, and the one element held one
// character (measured: size=5/len=1 vs the reference's size=1/len=5).
template <> struct is_ac_char_scalar<char_component_ref> : std::true_type {};
template <typename S> struct is_ac_char_scalar<substr_proxy<S>> : std::true_type {};
template <typename SA, typename SB>
struct is_ac_char_scalar<_fstr_concat<SA, SB>> : std::true_type {};

// A native-Fortran DESCRIPTOR is an array too, and it does NOT expose
// data()/capacity() (its ``data`` is the gfortran layout FIELD).  Leaving it
// out of the array half sent a descriptor ac-value down the SCALAR path, which
// asked ``ac_char_len`` for a length the descriptor has no answer for
// (measured: gap_dg_string_array_constructor_4's
// ``ac_char_len(const fortran_array<fstring_dyn, 1>&)``).  The two accessors
// below are how a descriptor contributes its elements, beside the container
// ones, so the constructor walk has ONE body for every representation.
// The DESCRIPTOR half of that shape answer is stated as its own trait, not
// as ``is_abi_descriptor``: that trait also marks the SCALAR descriptors
// (``scalar_ptr<T>``, the class descriptors, ``fortran_char``), which are
// values, not element sequences — counting them made the accessors below
// ask a scalar for its ``capacity()`` (measured:
// gap_dg_realloc_on_assign_23's ``f2c::allocated`` on a ``scalar_ptr<int>``).
// Only the ARRAY descriptors specialize it.
template <typename T>
struct is_array_descriptor : std::false_type {};

template <typename X, typename = void>
struct _is_desc_slice_view : std::false_type {};
template <typename X>
struct _is_desc_slice_view<
    X, std::void_t<decltype(std::decay_t<X>::_f2c_is_desc_slice_view)>>
    : std::true_type {};

// Runtime array operand for slice_view arithmetic and fortran_array::fill:
// keyed on the closed array_traits<A> registry rather than duck-typing
// data()/capacity() (which falsely matches CHARACTER scalars and hides
// non-contiguous sections whose data() is not a flat logical buffer).
// Descriptor objects (fortran_array) and descriptor slice_views stay
// excluded so fill() keeps its shape-taking _assign_arr(v.to_arr()) path
// and slice_view keeps its own same-type / common-rank operators.
template <typename A, typename = void>
struct _is_arr_operand : std::false_type {};
template <typename A>
struct _is_arr_operand<
    A,
    std::enable_if_t<
        is_f2c_array_v<A>
        && !is_array_descriptor<std::decay_t<A>>::value
        && !_is_desc_slice_view<std::decay_t<A>>::value
        && !_is_ew_expr<std::decay_t<A>>::value
        && (is_f2c_has_data_v<A>
            || (is_f2c_section_v<A>
                && !is_f2c_char_scalar_v<f2c_elem_t<A>>))>>
    : std::true_type {};

// Operand filter for fortran_array::fill() / constructor paths.

// An ARRAY whose ``data()``/``capacity()`` pair is NOT its element
// pointer/count, so the generic accessors below cannot walk it: it must
// materialize through ``to_arr()``, the runtime's one element-materialization
// hook, before it contributes elements.  ``fstrs_view`` is the case —
// its ``data()`` is the flat character buffer and its ``capacity()`` is the
// element LENGTH, both for the same reason a CHARACTER scalar has them
// (which is why naming it a SCALAR would be the other wrong answer: it is an
// array, and its elements must all be contributed).  Measured:
// ``res = [a, b]`` in gap_dg_deferred_character_8, where ``a`` is a
// ``character(len=*) :: a(:)`` dummy — the walk read TWO CHARACTERS of
// ``a`` as two one-character elements, so ``res`` came back as
// ``[' ', ' ', 'e', 'g']`` where gfortran makes ``['ab','cd','ef','gh']``.
template <typename T, typename...>
struct ac_materializes_first : std::false_type {};
template <typename... Rest>
struct ac_materializes_first<fstrs_view, Rest...> : std::true_type {};

//: Does *T* declare the section marker ``_f2c_is_array_section``?  Such an
//: operand is an array VALUE whose ``data()`` is only the flat buffer when
//: the section is UNIT-STRIDE — the container asserts exactly that, because a
//: strided section's elements are not one contiguous run.  A REVERSED section
//: (``c(3:2:-1,:)``, negative step) therefore aborted inside ``data()``:
//: measured on gap_dg_array_initializer_2's
//: ``d = reshape((/c(3:2:-1,:)/),(/2,3/))``.  It must go through
//: ``to_arr()``, the runtime's one element-materialization hook, so it is
//: excluded below exactly as ``ac_materializes_first`` excludes its members.
template <typename T, typename = void>
struct ac_is_section_shape : std::false_type {};
template <typename T>
struct ac_is_section_shape<T, std::void_t<decltype(
    std::decay_t<T>::_f2c_is_array_section)>> : std::true_type {};

template <typename V>
inline constexpr bool is_ac_array_value_v =
    (is_f2c_array_v<V> && is_f2c_has_data_v<V>) &&
    !is_ac_char_scalar<std::decay_t<V>>::value &&
    !ac_materializes_first<std::decay_t<V>>::value &&
    !ac_is_section_shape<std::decay_t<V>>::value;

// ``ac_value_data`` / ``ac_value_count`` are declared in f2c_implied_do.h —
// the header whose dispatcher asks the question — so that a container knows
// only one place to specialize.  The ``fortran_array`` form is below, beside
// the class it reads (``base()`` is the typed pointer; ``data()`` is not).
// ``fortran_array`` is declared below, so its two accessors are stated where
// it is complete (beside ``ac_values``).

// Forward declarations for the MASKL/MASKR descriptor mirrors below: their
// definitions in array_intrinsics_v2.h are always visible at instantiation
// (common.h includes fortran_descriptor.h before array_intrinsics.h).
template <typename T, int N> arr<T, N> maskl(const arr<T, N>&);
template <typename T, int N> arr<T, N> maskr(const arr<T, N>&);
// ...and for the LOGICAL element trait, which says whether a reduction is
// the ARITHMETIC one or the LOGICAL one (DOT_PRODUCT below).
template <typename T> struct is_logical_elem;

// Forward declaration of the NaN-aware extreme comparators.  The MAXVAL /
// MINVAL / MAXLOC / MINLOC mirrors below are the descriptor half of the pair
// whose other half is in array_intrinsics_v2.h, and the file's own rule is
// that the two halves are written in terms of ONE statement of each
// operation — the comparison is that statement for these four, so it is
// forward-declared here rather than spelled again (same visibility rule as
// the arr ABS forward above).
template <typename T> bool reduce_gt(T cand, T cur);
template <typename T> bool reduce_lt(T cand, T cur);
// The reduction IDENTITIES (what an empty array's MAXVAL/MINVAL answers) —
// the same one-statement rule, so the descriptor mirror cannot answer
// ``-HUGE`` where the v2 form answers two's complement's lowest value.
template <typename T> T reduce_ident_maxval();
template <typename T> T reduce_ident_minval();

// The subscript-vector decode of the DIM-less index reductions is stated once,
// in array_intrinsics_v2.h, for every array representation (it reads only the
// accessors all of them share).  The mirrors below reach it for rank two and
// above, so it is forward-declared here for the same reason the comparators
// above are.
template <typename R, typename A, typename GT, typename Sel>
arr<R, 1> reduce_extreme_subscripts(const A& a, GT wins, Sel selected,
                                   bool back = false);

// Fortran's maximum array rank (F2018 5.4.5.2: RANK shall not exceed 15).
// A rank-erased descriptor (``fortran_array<T, 0>``, what an assumed-rank
// dummy binds) has no compile-time rank and no compile-time dim storage, so
// the shapes it handles are *runtime* vectors and need a bound.  Stated here,
// in the header that owns the descriptor, and reused by ``fstrs_view`` so the
// cap has one statement.
inline constexpr int f2c_max_rank = 15;

// Forward declaration of lazy element-wise leaf for fortran_array<T, Rank>.
template <typename T, int R>
struct _ew_fa;

template<typename V, typename = void>
struct _is_desc_slice_view_t : std::false_type {};
template<typename V>
struct _is_desc_slice_view_t<V, std::void_t<decltype(V::_f2c_is_descriptor_slice)>>
    : std::true_type {};

template<typename U>
inline constexpr bool _fast_desc_1d_elem_v =
    std::is_arithmetic_v<U> && !std::is_same_v<U, bool>;

template<typename... Ts>
struct _is_fast_desc_1d_slice {
    static constexpr int n_all =
        (static_cast<int>(std::is_same_v<std::decay_t<Ts>, all_bound>) + ... + 0);
    static constexpr bool all_ok =
        ((std::is_same_v<std::decay_t<Ts>, all_bound>
          || std::is_integral_v<std::decay_t<Ts>>) && ...);
    static constexpr bool value = (sizeof...(Ts) >= 2) && (n_all == 1) && all_ok;
};

template <typename T, int Rank>
struct fortran_array {
    // The descriptor's RANK, mirroring ``f2c::arr``'s constant so a helper
    // that must answer "what rank is this array-shaped operand" has one
    // spelling for every representation.
    static constexpr int _f2c_rank = Rank;
    // Non-owning ABI descriptor view marker: copying ``fortran_array`` copies
    // only the descriptor header pointing at the caller's buffer, so
    // ``section_arg`` may alias ``flat_elem(0)`` directly when contiguous.
    static constexpr bool _f2c_is_descriptor_view = true;
    // The element type, as a standard container typedef — the same member
    // ``f2c::arr`` states, so a generic helper that only needs "the element
    // of this array-shaped operand" reads one spelling for every
    // representation (``f2c::huge`` does exactly that).
    using value_type = T;
    // ── PACKED deferred-length CHARACTER array ──────────────────
    // ``character(len=:), allocatable :: c(:)`` is ONE contiguous character
    // buffer with the element length in this descriptor (the layout the
    // reference compilers emit: ``c.dtype = {.elem_len=..., .rank=1,
    // .type=6}``).  Its element type is therefore the ZERO-WIDTH MARKER
    // ``fstring<0>`` — "a CHARACTER whose length is a run-time value" — and
    // every element operation below reads the width from
    // ``elem_len_bytes()`` instead of from a type parameter.
    //
    // The alternative (an array of OWNING strings, ``fstring_dyn``) has no
    // flat character buffer at all, so a ``character(:), pointer :: p(:)``
    // could not associate with it and ``LOC`` of it is not the characters'
    // address.  See ``cpp_types.is_packed_char_array`` for the declaration
    // side of the same fact.
    static constexpr bool _is_char_marker = std::is_same_v<T, fstring<0>>;
    // The ELEMENT TYPE OF A VALUE: what a materialization (``to_arr()``, a
    // section's ``to_arr``) stores.  A packed CHARACTER array's element is
    // a (address, length) VIEW, not an object, so its value form is the
    // owning dynamic string every CHARACTER-array operation speaks —
    // comparison, an array constructor, an intrinsic.  Every other element
    // type materializes as itself.
    using _value_elem_t = std::conditional_t<_is_char_marker, fstring_dyn, T>;
#ifdef F2C_ABI_IFORT
    // ── Intel ifort/ifx descriptor ──────────────────────────────
    void*      base_addr = nullptr;
    size_t     elem_len = 0;
    ptrdiff_t  _reserved0 = 0;
    ptrdiff_t  _flags = 0;
    // The rank field STATES the template parameter for a fixed-rank form,
    // and it must do so from CONSTRUCTION: a caller's own descriptor for
    // ``allocatable :: a(:)`` is value-initialized at its declaration, long
    // before any ALLOCATE writes this header, and a rank-erased dummy that
    // binds it (``x(..)``) answers RANK() from this field.  Leaving it 0
    // made RANK() of every such actual 0 (measured: gap_dg_PR100103's
    // SELECT RANK over an unallocated ``allocatable :: b(:)``, STOP 8).
    // Rank is a property of the DECLARATION (F2018 8.5.8.5), so it is not
    // allocation state and DEALLOCATE does not clear it either.
    ptrdiff_t  _rank = Rank;
    ptrdiff_t  _type = 0;
    struct dim_t { ptrdiff_t extent = 0, stride_bytes = 0, lower_bound = 0; } dim[Rank > 0 ? Rank : 1];
#else
    // ── gfortran descriptor ─────────────────────────────────────
    void*      data = nullptr;
    ptrdiff_t  offset = 0;
    struct dtype_t {
        size_t elem_len = 0;
        int version = 0;
        signed char rank = static_cast<signed char>(Rank);  // see _rank above
        signed char type = 0;
        signed short attribute = 0;
    } dtype;
    ptrdiff_t  span = 0;
    struct dim_t { ptrdiff_t stride = 0, lbound = 0, ubound = 0; } dim[Rank > 0 ? Rank : 1];
#endif

    // ── The dim entries as a base pointer ────────────────────────
    // ``Rank == 0`` is the RANK-ERASED form an assumed-rank dummy binds
    // (``x(..)``): its rank is a runtime property of the descriptor header,
    // and the entries it addresses are the caller's — a native Fortran
    // descriptor's trailing ``dim[]``, or the fixed-rank temporary the call
    // site built.  Every accessor therefore goes through this pointer
    // instead of naming ``dim[k]`` on a compile-time-sized array; for
    // ``Rank > 0`` it is exactly ``&dim[0]`` (identical code).
    const dim_t* _dims() const { return &dim[0]; }
    dim_t* _dims() { return &dim[0]; }

    // ── Compiler-specific field access (single unified formula below) ──
    // Assumed-rank (Rank == 0) and assumed-type TYPE(*) (T == char) dummies
    // receive descriptors constructed with a different <U, R> template
    // instantiation via void* (e.g. fortran_array<double, 1> ->
    // fortran_array<char, 0>).  Reading header fields via raw_memcpy in those
    // two paths only is 100% strict-aliasing safe under -O3 -fstrict-aliasing
    // with zero codegen impact on ordinary Rank >= 1 numeric descriptors.
    static constexpr bool _alias_header = (Rank == 0 || std::is_same_v<T, char>);

    template <typename F>
    __attribute__((always_inline)) static F _load_hdr_field(const F* p) noexcept {
        if constexpr (_alias_header) {
            F v;
            detail::raw_memcpy(&v, p, sizeof(F));
            return v;
        } else {
            return *p;
        }
    }

    void* _data_ptr() const noexcept {
#ifdef F2C_ABI_IFORT
        return _load_hdr_field(&base_addr);
#else
        return _load_hdr_field(&data);
#endif
    }
    bool is_allocated() const noexcept { return _data_ptr() != nullptr; }
    bool is_associated() const noexcept { return _data_ptr() != nullptr; }
    ptrdiff_t desc_offset() const noexcept {
#ifdef F2C_ABI_IFORT
        return 0;
#else
        return _load_hdr_field(&offset);
#endif
    }
    size_t elem_storage_size() const noexcept {
#ifdef F2C_ABI_IFORT
        return _load_hdr_field(&elem_len);
#else
        return _load_hdr_field(&dtype.elem_len);
#endif
    }
    ptrdiff_t _lbound(int k) const noexcept {
#ifdef F2C_ABI_IFORT
        return _load_hdr_field(&_dims()[k].lower_bound);
#else
        return _load_hdr_field(&_dims()[k].lbound);
#endif
    }
    __attribute__((always_inline)) ptrdiff_t _extent(int k) const noexcept {
#ifdef F2C_ABI_IFORT
        return _load_hdr_field(&_dims()[k].extent);
#else
        return _load_hdr_field(&_dims()[k].ubound) - _load_hdr_field(&_dims()[k].lbound) + 1;
#endif
    }
    ptrdiff_t _stride_bytes(int k) const noexcept {
#ifdef F2C_ABI_IFORT
        return _load_hdr_field(&_dims()[k].stride_bytes);
#else
        return _load_hdr_field(&_dims()[k].stride) * _elem_span();
#endif
    }
    ptrdiff_t _stride_elems(int k) const noexcept {
#ifdef F2C_ABI_IFORT
        // The recorded stride is in BYTES and the unit here is ELEMENTS, so
        // the conversion is this one division.  ifx records ``elem_len`` 0
        // for a zero-length element — ``character(0) :: a(3)`` is legal
        // Fortran (F2018 7.4.4.2 permits LEN 0) — and dividing by it is
        // undefined, which a section over such an array executed as SIGFPE
        // (measured: gap_dg_zero_sized_15's ``cc(1:0)``).  A zero-size
        // element has no bytes to step over, so every element sits at the
        // same address and the offset contributed by an index is 0.
        const size_t el = _load_hdr_field(&elem_len);
        if (el == 0) return 0;
        return _load_hdr_field(&_dims()[k].stride_bytes) / (ptrdiff_t)el;
#else
        return _load_hdr_field(&_dims()[k].stride);
#endif
    }

    // ── Typed accessors ─────────────────────────────────────────
    T* base() const noexcept { return static_cast<T*>(_data_ptr()); }
    ptrdiff_t elem_stride(int dim) const noexcept { return _stride_elems(dim); }
    ptrdiff_t stride_bytes(int dim) const noexcept { return _stride_bytes(dim); }

    // THE OBJECT A RANK-0 ASSOCIATION DENOTES — the one element this
    // descriptor describes (F2018 11.1.10: in a ``RANK (0)`` case of a
    // SELECT RANK the associate name is a SCALAR, not an array; the same
    // rule 15.5.5.2 states for a rank-0 actual, which is how a caller here
    // builds the descriptor — ``from_contiguous(&scalar, {}, {})``).
    //
    // A rank-0 object has no subscript to name it with, so the descriptor's
    // own element addresses are the only way to reach it.  Stated HERE, on
    // the object, so a lowering site does not have to spell an element
    // offset over a descriptor it did not build.  The packed-CHARACTER form
    // answers its element view, exactly like every other element accessor on
    // this descriptor (``_marker_elem`` reads the recorded width).
    decltype(auto) scalar() const {
        if constexpr (_is_char_marker) {
            return _marker_elem(0);
        } else {
            return *_elem_ptr(0);
        }
    }

    // ── Rank ────────────────────────────────────────────────────
    // For a fixed-rank form the template parameter IS the answer (and it
    // stays authoritative even for a zero-initialized descriptor, whose
    // header rank field has not been written yet).  The rank-erased form
    // (``Rank == 0``, an assumed-rank dummy) has no template rank, so it
    // reads the header field the native compiler writes — ``dtype.rank``
    // for gfortran, ``_rank`` for ifx.
    int rank() const {
        if constexpr (Rank > 0) {
            return Rank;
        } else {
#ifdef F2C_ABI_IFORT
            return static_cast<int>(_load_hdr_field(&_rank));
#else
            return static_cast<int>(_load_hdr_field(&dtype.rank));
#endif
        }
    }

    // IS_CONTIGUOUS's answer for THIS object (F2018 16.9.96): each
    // dimension's element stride must be the running product of the extents
    // before it.  Answered from the descriptor's OWN recorded strides —
    // never assumed — because a native module's array may be a view whose
    // storage is not one dense run, and because an ASSUMED-SHAPE dummy's
    // descriptor is the caller's.
    //
    // The dimension count is ``rank()``, never the template parameter: the
    // RANK-ERASED form (``Rank == 0``, an assumed-rank dummy) has no template
    // rank, so a loop to ``Rank`` executed zero iterations and answered TRUE
    // for EVERY actual — including a strided section, which is the one case
    // the inquiry exists to refuse (measured: gap_dg_is_contiguous_2, whose
    // ``fail_ar (b(::2,::1), .false.)`` saw .true. and stopped).  For a
    // fixed-rank form ``rank()`` IS the template parameter, so this is the
    // same statement it always was.
    bool contiguous() const noexcept {
        const int _r = rank();
        if (_r <= 0) return true;
#ifdef F2C_ABI_IFORT
        const ptrdiff_t es = _elem_span();
        if (es == 0) return true;
        long long run_bytes = static_cast<long long>(es);
        for (int k = 0; k < _r; ++k) {
            if (static_cast<long long>(_load_hdr_field(&_dims()[k].stride_bytes)) != run_bytes) return false;
            run_bytes *= static_cast<long long>(_extent(k));
        }
        return true;
#else
        long long run = 1;
        for (int k = 0; k < _r; ++k) {
            if (static_cast<long long>(_load_hdr_field(&_dims()[k].stride)) != run) return false;
            run *= static_cast<long long>(_extent(k));
        }
        return true;
#endif
    }

    // ── Element addressing ──────────────────────────────────────
    // A native-Fortran descriptor records its element byte size in the
    // ``span`` (gfortran) / ``elem_len`` (ifx) field — the ONLY authority
    // for the element stride.  ``sizeof(T)`` is the size of the C++ view
    // struct and can DIFFER from the native span: a derived type whose
    // components include ALLOCATABLE/POINTER descriptors has
    // ``sizeof(T) = 296`` while gfortran's span is 440 (each component
    // descriptor is 72 bytes vs f2c::arr's 32), so every element address
    // must be computed in bytes off the recorded span, never with
    // ``sizeof(T)`` pointer arithmetic.
    //
    // Under gfortran, assigning a library call result (e.g. ``pack()``) to
    // an intrinsic-typed ``intent(out)`` allocatable dummy can leave
    // ``span`` at 0 while ``dtype.elem_len`` holds the element byte size
    // (verified with gfortran 15 ``-fdump-tree-original``: ``dtype.elem_len``
    // is written and ``data``/``dim``/``offset`` are copied back without
    // setting ``span``).  Fall back to ``dtype.elem_len`` when ``span == 0``;
    // zero-length ``character(0)`` arrays and unallocated descriptors
    // legitimately have both fields at 0 and still yield 0.
    __attribute__((always_inline)) ptrdiff_t _elem_span() const noexcept {
#ifdef F2C_ABI_IFORT
        return static_cast<ptrdiff_t>(_load_hdr_field(&elem_len));
#else
        const ptrdiff_t sp = _load_hdr_field(&span);
        if constexpr (!std::is_void_v<T> && !_is_char_marker && std::is_arithmetic_v<T>) {
            if (__builtin_expect(sp == static_cast<ptrdiff_t>(sizeof(T)), 1))
                return static_cast<ptrdiff_t>(sizeof(T));
        }
        return sp != 0 ? sp : static_cast<ptrdiff_t>(_load_hdr_field(&dtype.elem_len));
#endif
    }
    // Byte-correct element pointer: data + byte_off (or flat_off * span).
    T* _elem_ptr_bytes(ptrdiff_t byte_off) const noexcept {
        void* p = _data_ptr();
        if (!p || byte_off == 0) return static_cast<T*>(p);
        return reinterpret_cast<T*>(static_cast<char*>(p) + byte_off);
    }
    T* _elem_ptr_bytes_unchecked(ptrdiff_t byte_off) const noexcept {
        return reinterpret_cast<T*>(static_cast<char*>(_data_ptr()) + byte_off);
    }
    T* _elem_ptr(ptrdiff_t flat_off) const noexcept {
        return _elem_ptr_bytes(flat_off * _elem_span());
    }

    // The descriptor's MEMORY offset (in bytes or elements) for a 0-based
    // column-major FLAT index.
    ptrdiff_t _flat_byte_off(ptrdiff_t i) const noexcept {
        if (!is_allocated()) return 0;
        if (contiguous()) return i * _elem_span();
        ptrdiff_t off = 0;
        ptrdiff_t rem = i;
        const int _r = rank();
        for (int k = 0; k < _r; ++k) {
            const ptrdiff_t e = _extent(k);
            if (e <= 0) return 0;
            off += (rem % e) * _stride_bytes(k);
            rem /= e;
        }
        return off;
    }
    ptrdiff_t _flat_off(ptrdiff_t i) const noexcept {
        if (!is_allocated()) return 0;
        if (contiguous()) return i;
        ptrdiff_t off = 0;
        ptrdiff_t rem = i;
        const int _r = rank();
        for (int k = 0; k < _r; ++k) {
            const ptrdiff_t e = _extent(k);
            if (e <= 0) return 0;
            off += (rem % e) * _stride_elems(k);
            rem /= e;
        }
        return off;
    }

    // The ELEMENT a flat index names — the one address every array-shaped
    // walk here uses (``fill``, ``flat_elem``), so no walk can re-derive the
    // fold and disagree with the descriptor's own strides.
    T* _flat_elem_ptr(ptrdiff_t i) const noexcept {
        return _elem_ptr_bytes(_flat_byte_off(i));
    }

    void _write_dims(int r, const ptrdiff_t* extents, const ptrdiff_t* lbs,
                     const ptrdiff_t* elem_steps, size_t esz,
                     bool clamp_negative = false) noexcept {
#ifdef F2C_ABI_IFORT
        ptrdiff_t st = 1;
        for (int k = 0; k < r; ++k) {
            const ptrdiff_t e = (clamp_negative && extents[k] < 0) ? 0 : extents[k];
            const ptrdiff_t st_e = e > 0 ? e : 0;
            const ptrdiff_t lb = lbs ? lbs[k] : 1;
            const ptrdiff_t step = elem_steps ? elem_steps[k] : st;
            _dims()[k].extent = e;
            _dims()[k].stride_bytes = step * static_cast<ptrdiff_t>(esz);
            _dims()[k].lower_bound = lb;
            st *= st_e;
        }
#else
        (void)esz;
        ptrdiff_t st = 1;
        ptrdiff_t offset_base = 0;
        for (int k = 0; k < r; ++k) {
            const ptrdiff_t e = (clamp_negative && extents[k] < 0) ? 0 : extents[k];
            const ptrdiff_t st_e = e > 0 ? e : 0;
            const ptrdiff_t lb = lbs ? lbs[k] : 1;
            const ptrdiff_t step = elem_steps ? elem_steps[k] : st;
            _dims()[k].stride = step;
            _dims()[k].lbound = lb;
            _dims()[k].ubound = lb + e - 1;
            offset_base += step * lb;
            st *= st_e;
        }
        offset = -offset_base;
#endif
    }

public:
    // ── Runtime element size ────────────────────────────────────
    // The recorded element stride, in bytes — the same field the element
    // addressing above reads.  Public because it is sometimes the only place
    // a fact lives: a CHARACTER array whose element length is a runtime value
    // records that length HERE (there is no ``fstring<N>`` N to read it
    // from), which is exactly what a native gfortran caller writes into
    // ``span`` for such a dummy.
    ptrdiff_t elem_len_bytes() const { return _elem_span(); }

    // Record a RUNTIME element size, for the descriptor this unit builds
    // itself over such an array.  ``from_contiguous`` can only know
    // ``sizeof(T)``, and for a runtime-length CHARACTER array that is the
    // size of the zero-length marker (1 byte) rather than the element's real
    // stride: a native callee addresses elements off this field, so a
    // descriptor claiming 1-byte elements reads one character per element
    // where the caller passed many.  Writing both fields the two compilers
    // read keeps the mirror consistent (gfortran: ``span`` AND
    // ``dtype.elem_len``; ifx: ``elem_len``).
    void set_elem_len(size_t n) {
#ifdef F2C_ABI_IFORT
        elem_len = n;
#else
        dtype.elem_len = n;
        span = static_cast<ptrdiff_t>(n);
#endif
    }

    // The same descriptor for a POLYMORPHIC array's storage, whose elements
    // are ``span_bytes`` apart rather than ``sizeof(T)``.
    //
    // A ``class(t)`` array stores objects of the array's DYNAMIC type
    // (F2018 7.3.2.2), which may be an EXTENSION of ``t`` and therefore
    // larger.  The declared type's bytes sit at the head of each object, so
    // a monomorphic ``type(t)`` dummy associates with them through a step of
    // the dynamic type's size — the fact the SENDING descriptor states and
    // the one this factory exists to carry.  Building a plain
    // ``from_contiguous`` descriptor instead told the callee the elements
    // were ``sizeof(T)`` apart and every write after the first landed inside
    // the wrong object (measured: gap_dg_class_to_type_2's ``subpr_array``).
    static fortran_array from_span(T* elems, const ptrdiff_t (&extents)[Rank > 0 ? Rank : 1],
                                   const ptrdiff_t (&lbs)[Rank > 0 ? Rank : 1],
                                   ptrdiff_t span_bytes) {
        fortran_array d = from_contiguous(elems, extents, lbs);
        if (span_bytes <= 0
            || span_bytes == static_cast<ptrdiff_t>(sizeof(T))) return d;
        d.set_elem_len(static_cast<size_t>(span_bytes));
        d._write_dims(Rank, extents, lbs, nullptr, static_cast<size_t>(span_bytes));
        return d;
    }

    // Element kind → gfortran dtype.type code (libgfortran BT_* enum:
    // BT_UNKNOWN=0, BT_INTEGER=1, BT_LOGICAL=2, BT_REAL=3, BT_COMPLEX=4).
    // gfortran writes this code into dtype.type on ALLOCATE, and libgfortran
    // reads it in type-sensitive paths such as list_formatted_write().
    // allocated(), size(), element access and deallocate use data/dims instead.
    // fstring<N> and derived structs are indistinguishable via traits here, so
    // other class types keep 0.  ifx does NOT use a type slot: _flags is the
    // allocation marker (0x40000080 unallocated → 0x40000085 allocated,
    // independent of element type) and _type stays 0 — both verified.
    static ptrdiff_t _dtype_type_code() {
        using U = std::remove_cv_t<T>;
        if constexpr (std::is_same<U, bool>::value) return 2;            // logical
        else if constexpr (std::is_integral<U>::value) return 1;         // integer
        else if constexpr (std::is_floating_point<U>::value) return 3;   // real
        else if constexpr (std::is_same<U, f2c_c8>::value
                           || std::is_same<U, f2c_c16>::value
                           || std::is_same<U, f2c_c32>::value) return 4; // complex
        else return 0;                                                   // fstring/derived
    }

    ptrdiff_t size() const noexcept {
        ptrdiff_t n = 1;
        // Rank-erased: walk the descriptor's own rank.  For ``Rank > 0`` the
        // loop bound is the template parameter, so this is the same code it
        // always was.
        const int r = rank();
        for (int k = 0; k < r; ++k) n *= _extent(k);
        return n;
    }
    bool is_empty() const noexcept { return !is_allocated() || size() <= 0; }

    // ── Caller-side descriptor factory ──────────────────────────────
    // Build a fully-populated descriptor for a CONTIGUOUS column-major
    // buffer, for passing to an assumed-shape dummy (the unified
    // assumed-shape ABI: every callee — native Fortran or converted —
    // receives ``fortran_array<T, Rank>*``).  Writes the same field layout
    // _resize_impl writes for a freshly ALLOCATEd array (data at the first
    // element, offset folding lbound·stride per _resize_impl, stride in
    // elements), so a native callee addresses elements identically whether
    // the actual is a real array or this temporary.  Per-dimension lower
    // bounds default to 1; a non-1 lower bound (e.g. arr(0:)) must be
    // passed explicitly — the descriptor's lbound feeds the callee's
    // index math (data[offset + Σ(idx−lbound)·stride]).  Non-contiguous
    // actuals must NOT use this path — they pack into a contiguous
    // temporary first (Fortran copy-in semantics).
    static T* _zero_size_sentinel() noexcept {
        alignas(std::max_align_t) static unsigned char sentinel[1] = {};
        return static_cast<T*>(static_cast<void*>(sentinel));
    }

    static fortran_array from_contiguous(T* elems, const ptrdiff_t (&extents)[Rank > 0 ? Rank : 1],
                                         const ptrdiff_t (&lbs)[Rank > 0 ? Rank : 1]) {
        // In gfortran/ifort ABI, a non-null data pointer distinguishes a
        // present/allocated zero-sized array from an unallocated/disassociated
        // descriptor (cf. _resize_impl).  Empty backing buffers (e.g. from
        // reshape(..., {0}) or empty array constructors) may pass nullptr.
        if (elems == nullptr) {
            if constexpr (Rank > 0) {
                for (int k = 0; k < Rank; ++k) {
                    if (extents[k] <= 0) {
                        elems = _zero_size_sentinel();
                        break;
                    }
                }
            }
        }
        fortran_array d{};
#ifdef F2C_ABI_IFORT
        d.base_addr = elems;
        d.elem_len = sizeof(T);
        d._reserved0 = 0;
        d._flags = 0x40000085;
        d._rank = Rank;
        d._type = 0;
#else
        d.data = elems;
        d.dtype.elem_len = sizeof(T);
        d.dtype.version = 0;
        d.dtype.rank = static_cast<signed char>(Rank);
        d.dtype.type = static_cast<signed char>(_dtype_type_code());
        d.dtype.attribute = 0;
        d.span = static_cast<ptrdiff_t>(sizeof(T));
#endif
        d._write_dims(Rank, extents, lbs, nullptr, sizeof(T));
        return d;
    }

    static fortran_array from_scalar(T* elem) {
        fortran_array d{};
#ifdef F2C_ABI_IFORT
        d.base_addr = elem;
        d.elem_len = sizeof(T);
        d._reserved0 = 0;
        d._flags = 0x40000085;
        d._rank = 0;
        d._type = 0;
#else
        d.data = elem;
        d.dtype.elem_len = sizeof(T);
        d.dtype.version = 1;
        d.dtype.rank = 0;
        d.dtype.type = static_cast<signed char>(_dtype_type_code());
        d.dtype.attribute = 0;
        d.span = static_cast<ptrdiff_t>(sizeof(T));
#endif
        return d;
    }

    // The same factory for an association whose elements are NOT adjacent —
    // a pointer bound to a stepped section (``p => a(1:10:3)``), which
    // F2018 9.7.1 R927 allows and which Fortran associates with an
    // assumed-shape dummy DIRECTLY (15.5.2.4: no copy).  The descriptor the
    // caller builds therefore has to state the actual's stride; building a
    // "contiguous" one over a strided association told the callee the
    // elements were adjacent, so its IS_CONTIGUOUS answered TRUE and every
    // element walk read the elements BETWEEN them (measured:
    // gap_dg_is_contiguous_4's ``p => m(1::3)``; gfortran's own caller
    // records the stride in ``dim[0].stride`` and its callee reads it back).
    //
    // ``elem_stride`` is the step in ELEMENTS from one element to the next
    // along dimension 0; every later dimension follows the running product
    // exactly as the contiguous form states.  A stride of 1 IS the
    // contiguous form, so this delegates rather than duplicating it.
    static fortran_array from_view(T* elems, const ptrdiff_t (&extents)[Rank > 0 ? Rank : 1],
                                   const ptrdiff_t (&lbs)[Rank > 0 ? Rank : 1],
                                   ptrdiff_t elem_stride) {
        fortran_array d = from_contiguous(elems, extents, lbs);
        if (elem_stride == 1) return d;
        ptrdiff_t steps[Rank > 0 ? Rank : 1];
        ptrdiff_t st = elem_stride;
        for (int k = 0; k < Rank; ++k) {
            steps[k] = st;
            st *= extents[k] > 0 ? extents[k] : 0;
        }
        d._write_dims(Rank, extents, lbs, steps, static_cast<size_t>(d._elem_span()));
        return d;
    }

    // The general form of ``from_view``: EVERY dimension's element step, as
    // a runtime array.  ``from_view`` states only dimension 0 and derives the
    // rest from the running product — right for a section that strides along
    // one axis (``a(::2)``, ``a(::3,:)``) and WRONG for one that strides
    // along a LATER axis: ``b(::1,::2)`` selects every element of column 1
    // then every other column, so the step of dimension 1 is 2 * extent(0)
    // elements, not ``extent(0)``.
    //
    // F2018 9.7.1 R927 lets a pointer designate exactly such a section, and
    // 15.5.2.4 associates an assumed-shape/assumed-rank dummy with it
    // DIRECTLY (no copy) — so the descriptor the caller builds must carry the
    // association's own strides, or the callee's IS_CONTIGUOUS answers for a
    // dense array it was never given (measured: gap_dg_is_contiguous_2's
    // ``fail_ar (b(::1,::2), .false.)``, where the call site densified the
    // section first and the callee answered TRUE for the copy).
    //
    // A step of 1 in every dimension IS the contiguous form, so this
    // delegates rather than restating it.
    __attribute__((always_inline)) static fortran_array from_strides(T* elems, const ptrdiff_t (&extents)[Rank > 0 ? Rank : 1],
                                      const ptrdiff_t (&lbs)[Rank > 0 ? Rank : 1],
                                      const ptrdiff_t (&steps)[Rank > 0 ? Rank : 1]) {
        if (elems == nullptr) {
            if constexpr (Rank > 0) {
                for (int k = 0; k < Rank; ++k) {
                    if (extents[k] <= 0) {
                        elems = _zero_size_sentinel();
                        break;
                    }
                }
            }
        }
        fortran_array d{};
#ifdef F2C_ABI_IFORT
        d.base_addr = elems;
        d.elem_len = sizeof(T);
        d._reserved0 = 0;
        d._flags = 0x40000085;
        d._rank = Rank;
        d._type = 0;
#else
        d.data = elems;
        d.dtype.elem_len = sizeof(T);
        d.dtype.version = 0;
        d.dtype.rank = static_cast<signed char>(Rank);
        d.dtype.type = static_cast<signed char>(_dtype_type_code());
        d.dtype.attribute = 0;
        d.span = static_cast<ptrdiff_t>(sizeof(T));
#endif
        d._write_dims(Rank, extents, lbs, steps, sizeof(T));
        return d;
    }
    __attribute__((always_inline)) static fortran_array from_strides(const T* elems, const ptrdiff_t (&extents)[Rank > 0 ? Rank : 1],
                                      const ptrdiff_t (&lbs)[Rank > 0 ? Rank : 1],
                                      const ptrdiff_t (&steps)[Rank > 0 ? Rank : 1]) {
        return from_strides(const_cast<T*>(elems), extents, lbs, steps);
    }

    // A runtime-length CHARACTER marker needs its byte span and strides
    // derived from the same element length, including for strided views.
    static fortran_array from_strides(T* elems, const ptrdiff_t (&extents)[Rank > 0 ? Rank : 1],
                                      const ptrdiff_t (&lbs)[Rank > 0 ? Rank : 1],
                                      const ptrdiff_t (&steps)[Rank > 0 ? Rank : 1], size_t elem_len) {
        if (elems == nullptr && elem_len == 0) elems = _zero_size_sentinel();
        fortran_array d = from_contiguous(elems, extents, lbs);
        d.set_elem_len(elem_len);
        d._write_dims(Rank, extents, lbs, steps, elem_len);
        return d;
    }
    static fortran_array from_strides(const T* elems, const ptrdiff_t (&extents)[Rank > 0 ? Rank : 1],
                                      const ptrdiff_t (&lbs)[Rank > 0 ? Rank : 1],
                                      const ptrdiff_t (&steps)[Rank > 0 ? Rank : 1], size_t elem_len) {
        return from_strides(const_cast<T*>(elems), extents, lbs, steps, elem_len);
    }

    // a CHARACTER array, whose element length is not a compile-time property
    // of the descriptor's element type (that type is the zero-length marker
    // ``fstring<0>``, so the three-argument form records 1).  Fortran's own
    // caller writes the length into the descriptor it passes
    // (-fdump-tree-original: ``parm.7.span = 7; show (&parm.7, &n, 7)`` for
    // ``character(len=7) :: a(3)`` reaching ``character(len=*), dimension(:)``),
    // and every element access this header offers goes through
    // ``_elem_ptr``/``flat_elem``, which read exactly that recorded span.  So
    // a caller-built descriptor that leaves it at ``sizeof(T)`` addresses one
    // character per element where the callee reads many — measured:
    // ``b(2)`` of a rank-1 result of 9-character elements came back as the
    // first two characters of elements 1 and 2.
    //
    // Kept as an overload rather than a fourth defaulted parameter so every
    // existing three-argument call site (the non-CHARACTER paths) keeps the
    // statically sized behaviour it was written for.
    static fortran_array from_contiguous(T* elems, const ptrdiff_t (&extents)[Rank > 0 ? Rank : 1],
                                         const ptrdiff_t (&lbs)[Rank > 0 ? Rank : 1],
                                         size_t elem_len) {
        if (elems == nullptr && elem_len == 0) elems = _zero_size_sentinel();
        fortran_array d = from_contiguous(elems, extents, lbs);
        d.set_elem_len(elem_len);
        d._write_dims(Rank, extents, lbs, nullptr, elem_len);
        return d;
    }

    // ── The SHAPE of an association whose rank is a RUN-TIME fact ──
    //
    // A rank-erased descriptor (``Rank == 0``, an assumed-rank dummy) has no
    // template rank to loop over, so every shape statement elsewhere in this
    // class writes NOTHING for it: ``bind_to(arr<T,N>&)`` loops to ``Rank``
    // (zero iterations) and ``_rebind_from`` copies ``Rank`` dims (none).
    // A POINTER association through such a dummy — ``p(..)``, whose body does
    // ``that => a`` — then left the descriptor pointing at the right storage
    // with extent 0, so the caller's ``ASSOCIATED(p, a)`` answered FALSE on
    // the zero-sized guard (measured: gap_dg_PR100094, after the association
    // itself had already been carried back correctly).
    //
    // ``rank_in`` is the rank the ASSOCIATED OBJECT has, which for an
    // assumed-rank entity is a run-time property (the actual's rank), so the
    // caller states it.  Writes the same header fields the same way the
    // factories above do — one place that knows the two ABI layouts.
    // The BASE ADDRESS of an association, stated without a compile-time
    // rank: the one operation the rank-erased path needs and no factory
    // provides (each factory takes ``(&e)[Rank]``, a zero-length array when
    // ``Rank == 0``).  The storage field is named differently by the two
    // ABIs, and this is the place that knows it — the same ``#ifdef`` the
    // factories above use.
    void set_base_runtime(T* elems) {
#ifdef F2C_ABI_IFORT
        base_addr = elems;
#else
        data = elems;
#endif
        set_elem_len(static_cast<size_t>(sizeof(T)));
    }

    void set_shape_runtime(int rank_in, const ptrdiff_t* extents,
                           const ptrdiff_t* lbs = nullptr) {
        const int r = (rank_in > 0 && rank_in <= 7) ? rank_in : 0;
#ifdef F2C_ABI_IFORT
        _rank = static_cast<int8_t>(r);
#else
        dtype.rank = static_cast<signed char>(r);
#endif
        _write_dims(r, extents, lbs, nullptr, sizeof(T));
    }

    // Whole-array assignment: me(:,:) = v  →  me.fill(v).
    // A directly-allocated module array is contiguous column-major storage,
    // so element i is at flat offset i — addressed in bytes off the
    // descriptor's own span (never sizeof(T)) so derived-type elements
    // whose native size differs from the C++ view stride are still hit.
    //
    // The flat index goes through ``_flat_elem_ptr``, NOT straight to
    // ``_elem_ptr``: a descriptor built by ``from_view`` carries the
    // ASSOCIATION's strides, and for one of those flat index i is not memory
    // offset i.  Writing through the raw offset corrupted the neighbouring
    // component of every element but the first (measured:
    // gap_dg_subref_array_pointer_2's ``call foo(ptr)``, where ``arg = arg -
    // 1`` over a stride-3 component association rewrote ``tar1%r`` instead
    // of ``tar1%i``, STOP 6).
    void fill(const T& v) {
        const ptrdiff_t n = size();
        if (n <= 0 || !is_allocated()) return;
        const T val_copy = v;
        if constexpr (!_is_char_marker && !std::is_same_v<T, fstring_dyn>) {
            if (contiguous()) {
                char* p = static_cast<char*>(_data_ptr());
                const ptrdiff_t es = _elem_span();
                if (es == static_cast<ptrdiff_t>(sizeof(T))) {
                    T* __restrict dst = reinterpret_cast<T*>(p);
                    if constexpr (std::is_trivially_copyable_v<T>) {
                        static const unsigned char _zero_bytes[sizeof(T)] = {};
                        if (std::memcmp(&val_copy, _zero_bytes, sizeof(T)) == 0) {
                            std::memset(dst, 0, static_cast<size_t>(n) * sizeof(T));
                            return;
                        }
                    }
                    for (ptrdiff_t i = 0; i < n; ++i) dst[i] = val_copy;
                } else {
                    for (ptrdiff_t i = 0; i < n; ++i)
                        *reinterpret_cast<T*>(p + i * es) = val_copy;
                }
                return;
            }
        }
        for (ptrdiff_t i = 0; i < n; ++i) *_flat_elem_ptr(i) = val_copy;
    }

    // Whole-array assignment from an ARRAY RHS: me(:,:) = arr → me.fill(arr).
    // Fortran whole-array assignment copies element-wise in column-major
    // order; the RHS is any registered non-descriptor runtime array operand
    // (_is_arr_operand).  Only operands that are contiguous at runtime use
    // data()[i]; strided views and sections walk array_traits::flat_elem(v, i)
    // in column-major order.
    template <typename A,
              typename std::enable_if_t<_is_arr_operand<A>::value, int> = 0>
    void fill(const A& v) {
        using _AT = array_traits<std::decay_t<A>>;
        ptrdiff_t n = size();
        // The operand's OWN element type, not the target's: a whole-array
        // assignment CONVERTS element by element (Fortran intrinsic
        // assignment, F2018 10.2.1.3 — ``real :: x(3); x = [1,2,3]`` takes
        // an INTEGER constructor), so the source type is the operand's and
        // the conversion happens in the store below.  Naming ``const T*``
        // here instead refuses every operand whose element type differs.
        if constexpr (_AT::is_contiguous_static && _AT::has_data) {
            const auto* src = _AT::data(v);
            for (ptrdiff_t i = 0; i < n; ++i) *_flat_elem_ptr(i) = src[i];
        } else if constexpr (_AT::has_data) {
            if (_AT::runtime_contiguous(v)) {
                const auto* src = _AT::data(v);
                for (ptrdiff_t i = 0; i < n; ++i) *_flat_elem_ptr(i) = src[i];
            } else {
                for (ptrdiff_t i = 0; i < n; ++i)
                    *_flat_elem_ptr(i) = _AT::flat_elem(v, static_cast<std::size_t>(i));
            }
        } else {
            for (ptrdiff_t i = 0; i < n; ++i)
                *_flat_elem_ptr(i) = _AT::flat_elem(v, static_cast<std::size_t>(i));
        }
    }

    // The same whole-array fill from an operand that is ITSELF a descriptor (a
    // module ALLOCATABLE array, or a local one — declared as this type): it has
    // no ``data()``/``capacity()``, so it is materialized through ``to_arr()``
    // in column-major order, exactly like the ``operator=`` overload below.
    // ``module_arr = local_arr``, ``module_arr = module_arr2`` and
    // ``g = h`` between two module arrays are the statements this covers.
    //
    // This TAKES THE SOURCE'S SHAPE, as every allocatable intrinsic assignment
    // does: the previous version wrote ``min(target, source)`` elements and
    // left the target's shape alone, so an unallocated target (whose ``size()``
    // is 1 with a null base) wrote through a null pointer — a crash where the
    // statement used to be a loud build error.
    template <typename A,
              typename std::enable_if_t<_has_to_arr<std::decay_t<A>>::value
                  && !_is_arr_operand<std::decay_t<A>>::value, int> = 0>
    void fill(const A& v) {
        _assign_arr(v.to_arr());
    }

    // Whole-array assignment from an ARRAY CONSTRUCTOR: ``bgrid = (/2,3,1/)``
    // lowers to ``bgrid.fill({2, 3, 1})``.  Element-wise in the target's own
    // storage order, the same rule the scalar and array-operand fills above
    // follow, and the same thing f2c::arr's ``operator=(initializer_list)``
    // does — the constructor is just an array value whose length the
    // statement already guarantees matches.
    void fill(std::initializer_list<T> il) {
        ptrdiff_t n = size();
        ptrdiff_t k = 0;
        for (const T& v : il) {
            if (k >= n) break;
            *_flat_elem_ptr(k++) = v;
        }
    }

    // Whole-array assignment from an ARRAY CONSTRUCTOR with an implied-do:
    // ``a = (/(i, i = 1, 9)/)`` lowers to ``a = f2c::ido_ref(1, 9, i)``.
    // f2c::arr has carried this operator for the same statement; without it
    // here the lowering had no whole-array route for a descriptor and fell
    // back to element-wise assignment, which put the WHOLE implied-do into
    // each element (mod_array_desc_read).  Element order and addressing are
    // the same as the fills above.
    // The lowering routes a descriptor whole-array assignment through
    // ``.fill(val)`` (see _lower_module_array_whole_assign), so the
    // implied-do case must be a fill overload as well — operator= alone
    // would leave ``a = (/(i, i=1,9)/)`` unmatched.
    template<typename ValT>
    void fill(const implied_do_ref<ValT>& ido) {
        ptrdiff_t n = size();
        ptrdiff_t k = 0;
        ido.for_each([&](auto val) {
            if (k >= n) return;
            *_flat_elem_ptr(k++) = static_cast<T>(val);
        });
    }

    template<typename ValT>
    fortran_array& operator=(const implied_do_ref<ValT>& ido) {
        ptrdiff_t n = size();
        ptrdiff_t k = 0;
        ido.for_each([&](auto val) {
            if (k >= n) return;
            *_flat_elem_ptr(k++) = static_cast<T>(val);
        });
        return *this;
    }

    // Whole-array assignment from an ELEMENTAL EXPANSION — ``a = REAL(b)`` /
    // ``a = SQRT(ABS(b))``.  An elemental intrinsic applied to array operands
    // lowers to the ``f2c::ido`` generator (the runtime has scalar overloads
    // only, and elemental semantics are the authority — see
    // ``lowering/expr_hir._lower_intrinsic_elemental_call``).  ``f2c::arr``
    // accepts that generator through its own ``operator=(const implied_do<Func>&)``
    // (array_v2.h); this is the descriptor's counterpart, and without it a
    // deferred-shape LOCAL array — declared as THIS type — had no whole-array
    // route for the statement and fell through to the scalar broadcast below,
    // which static_casts the whole generator to a single element
    // (gap_whole_array_conversion_assign / _variant).
    //
    // The SHAPE rule is the intrinsic-assignment one, not the ``implied_do_ref``
    // fill's above: that one is only ever written onto an already-sized target
    // (``a = (/(i, i=1,9)/)`` after its ALLOCATE), while this one is the RHS of
    // ``a = <array expression>``, where an allocatable target takes the
    // expression's shape (F2018 10.2.1.3) — ``DST = REAL(SRC,8)`` onto an
    // unallocated ``DST`` must allocate it.  ``to_array`` is the existing
    // single-walk materializer for a generator (an ac-value may call a
    // function, so a second pass to count would invoke it twice where Fortran
    // invokes it once) and ``_realloc_like`` is the single place the shape rule
    // is applied, so neither is re-derived here.
    //
    // A generator is a FLAT column-major sequence, and the descriptor's own
    // element addressing (``_elem_ptr``) is the same flat order — so the
    // assignment fills the target's existing storage position by position,
    // exactly as ``f2c::arr``'s ``operator=(const implied_do&)`` does.  It
    // must NOT reallocate: ``_realloc_like`` would take the source's SHAPE,
    // and a flat generator has none (``extent(k)`` is 0 above k == 0), so a
    // rank-2 target would be resized to (n, 0).  Conformance is the caller's
    // obligation as it is for ``arr`` (F2018 10.2.2 requires the shapes to
    // conform), and the fill stops at the target's own element count.
    //
    // Measured: ``a = int(2*n*r-n)`` over a rank-2 INTENT(OUT) dummy — the
    // one shape whose target is a descriptor and whose RHS is an elemental
    // expansion (gap_dg_cshift_2's ``fill``).
    template<typename Func, typename R>
    void fill(const implied_do<Func, R>& ido) {
        if constexpr (Rank == 1) {
            // RANK ONE is the case where a generator's shape IS its element
            // count, so the statement here is full intrinsic assignment
            // (F2018 10.2.1.3): the target takes the expression's shape —
            // reallocating when it differs, or when the target is
            // unallocated — and, being a deferred-length CHARACTER object,
            // the expression's length type parameter with it.
            //
            // One walk, then the rule every OTHER array-valued operand of
            // this descriptor already takes (``_assign_arr``: shape from the
            // value, then ``_store_packed_char_values`` / element-wise
            // conversion).  Materializing first is not a choice: an ac-value
            // may call a function, so counting the elements to decide the
            // shape and then walking again would invoke it twice where
            // Fortran invokes it once (measured: gap_dg_elemental_function_3
            // asserts the call count exactly).
            //
            // Filling the target's EXISTING storage is what this used to do,
            // and it was wrong for every target whose shape or element width
            // did not already match: the surplus generator values were
            // dropped and a packed CHARACTER element was stored through
            // ``fstring<0>``'s one-byte view instead of at the recorded
            // width (measured: the same stem's ``c = my_adjustl([" uv ",
            // " xy "])`` left ``c`` at its old ten 20-wide elements, so
            // ``trim(c(2))`` was not "xy").
            _assign_arr(f2c::to_array(ido));
            return;
        }
        // RANK TWO AND ABOVE: a flat generator states values in column-major
        // order but no SHAPE (``extent(k)`` is 0 above k == 0), so
        // reallocating from it would resize a rank-2 target to (n, 0).
        // Conformance is the caller's obligation here (F2018 10.2.2
        // requires it), and the fill stops at the target's own element count.
        ptrdiff_t k = 0;
        const ptrdiff_t n = size();
        ido.for_each([&](auto val) {
            if (k >= n) return;
            *_flat_elem_ptr(k++) = static_cast<T>(val);
        });
    }

    template<typename Func, typename R>
    fortran_array& operator=(const implied_do<Func, R>& ido) {
        fill(ido);
        return *this;
    }

    // ── Whole-array assignment, mirroring f2c::arr's operator family ──
    // A LOCAL ALLOCATABLE/POINTER array is declared as THIS descriptor (see
    // CppArrayType.owning_descriptor), so the whole-array statements a
    // program writes on it — ``a = 0`` (broadcast), ``a = (/1,2,3/)``
    // (constructor), ``a = b`` / ``a = b + c`` (array operand) — land here
    // and must spell exactly what they spell on the ``f2c::arr`` the same
    // source produced before.  That is the same requirement the section
    // overloads above already meet, and the same reason: one Fortran
    // statement must lower to one C++ statement whichever container the
    // declaration selected (a body-local ALLOCATABLE versus a module one,
    // which was always this type).
    //
    // Element addressing is the descriptor's own (``_elem_ptr``:
    // data + flat*span, in column-major flat order), i.e. the order
    // ``f2c::arr``'s storage-order loops use, so the pairing a whole-array
    // copy produces is identical.

    // Scalar assignment — broadcast to every element (``a = 0``).  Constrained
    // away from array-shaped operands, which bind the to_arr() overload below
    // (the same split f2c::arr makes).
    template <typename U = T,
              typename std::enable_if_t<!_has_to_arr<std::decay_t<U>>::value, int> = 0>
    fortran_array& operator=(const U& val) {
        const ptrdiff_t n = size();
        if (n <= 0 || !is_allocated()) return *this;
        if constexpr (!_is_char_marker && !std::is_same_v<T, fstring_dyn>) {
            const T val_copy = static_cast<T>(val);
            if (contiguous()) {
                char* p = static_cast<char*>(_data_ptr());
                const ptrdiff_t es = _elem_span();
                if (es == static_cast<ptrdiff_t>(sizeof(T))) {
                    T* __restrict dst = reinterpret_cast<T*>(p);
                    if constexpr (std::is_trivially_copyable_v<T>) {
                        static const unsigned char _zero_bytes[sizeof(T)] = {};
                        if (std::memcmp(&val_copy, _zero_bytes, sizeof(T)) == 0) {
                            std::memset(dst, 0, static_cast<size_t>(n) * sizeof(T));
                            return *this;
                        }
                    }
                    for (ptrdiff_t i = 0; i < n; ++i) dst[i] = val_copy;
                } else {
                    for (ptrdiff_t i = 0; i < n; ++i)
                        *reinterpret_cast<T*>(p + i * es) = val_copy;
                }
                return *this;
            }
            for (ptrdiff_t i = 0; i < n; ++i) *_flat_elem_ptr(i) = val_copy;
            return *this;
        } else {
        // A SCALAR source does not touch the elements' length type
        // parameter: the array's length was fixed by its ALLOCATE (or by the
        // last array-valued assignment) and every element is padded or
        // truncated to it (F2018 10.2.1.3).  Re-deriving the width from the
        // value here SHRANK an array allocated CHARACTER(LEN=20) to the
        // length of the literal assigned to it (measured:
        // gap_dg_elemental_function_3's ``c = "  ab  "``, after which LEN(c)
        // answered 6 against gfortran's 20).  The array-valued assignment
        // below does take the source's length, because there the length
        // type parameter comes from expr; a broadcast has only a scalar.
        // The elements therefore take the value's CHARACTERS at their own
        // width — ``assign`` pads/truncates — rather than being replaced by
        // a string object of the value's width, which would re-length them.
        for (ptrdiff_t i = 0; i < n; ++i) {
            if constexpr (_is_char_marker) {
                // PACKED CHARACTER: the element is (address, length) at the
                // object's own width, and the assignment pads/truncates —
                // the ``,assign`` rule the ``fstring_dyn`` arm below states,
                // without a per-element width.
                _marker_elem_bytes(_flat_byte_off(i)) = val;
            } else {
                _flat_elem_ptr(i)->assign(_sptr(val), _slen(val));
            }
        }
        return *this;
        }
    }

    // A STRUCTURE CONSTRUCTOR's NULL() for an ALLOCATABLE component
    // (``vehicle_t1(NULL())``): the component it initializes holds NO
    // storage, which is this descriptor's deallocated state — not a VALUE
    // broadcast to every element.  NULL() denotes a disassociated pointer
    // (F2018 16.9.141), and its one meaning as a component initializer is
    // "unallocated".  Taken by its own type so it outranks the scalar
    // broadcast template above, which would otherwise convert the sentinel
    // to the ELEMENT type (measured: gap_dg_transfer_null_1, whose
    // ``static_cast<f2c_i4>(null_ptr_t)`` was the whole failure).
    fortran_array& operator=(null_ptr_t) { deallocate(); return *this; }

    // Whole-array assignment from an ARRAY CONSTRUCTOR — the mirror of
    // ``fill(std::initializer_list)`` above, for the ``=`` spelling.  A
    // rank-1 ALLOCATABLE whose shape differs from the constructor's is
    // REALLOCATED (F2018 10.2.1.3 intrinsic assignment: an allocated
    // allocatable variable takes the expression's shape), which is what
    // ``f2c::arr``'s initializer-list assignment does and what a native
    // compiler does — ``allocate(a(11)); a = (/1,2,3,4,5/); print*, a``
    // prints FIVE values, not eleven.
    fortran_array& operator=(std::initializer_list<T> il) {
        ptrdiff_t isz = static_cast<ptrdiff_t>(il.size());
        if (Rank == 1 && (!is_allocated() || size() != isz)) resize(isz);
        ptrdiff_t n = size();
        ptrdiff_t k = 0;
        for (const T& v : il) {
            if (k >= n) break;
            *_flat_elem_ptr(k++) = v;
        }
        return *this;
    }

    // Whole-array assignment from an ARRAY OPERAND (an ``f2c::arr``, a
    // section, an array-valued intrinsic result, or another descriptor):
    // materialize the operand in column-major order and take its shape,
    // exactly as the intrinsic assignment of an allocatable variable does.
    // ``to_arr()`` is what makes a section view (which has no data())
    // acceptable here.
    //
    // ``fortran_array`` itself is handled by the copy assignment above, which
    // is more specialized and therefore preferred; this template covers every
    // OTHER array-shaped operand.
    template <typename S, typename = void>
    struct _has_extent_lbound : std::false_type {};
    template <typename S>
    struct _has_extent_lbound<S, std::void_t<
        decltype(std::declval<const S&>().extent(0)),
        decltype(std::declval<const S&>().lbound(0))>> : std::true_type {};

    template <typename A>
    __attribute__((noinline)) fortran_array& _assign_from_to_arr(const A& other) {
        auto av = other.to_arr();
        if constexpr (_has_extent_lbound<std::decay_t<A>>::value) {
            _assign_arr_like(other, av);
        } else {
            _assign_arr_like(av, av);
        }
        return *this;
    }

    template <typename A>
    __attribute__((noinline)) fortran_array& _assign_conforming_from_to_arr(const A& other) {
        auto av = other.to_arr();
        _store_arr_values(av, /*conform=*/true);
        return *this;
    }

    template <typename E>
    __attribute__((always_inline)) bool _assign_ew(const E& e0, bool conform) {
        if constexpr (_is_char_marker || Rank <= 0 || !_is_ew_elem_v<T>) {
            (void)e0;
            (void)conform;
            return false;
        } else {
            const E e = e0;
            if (!e._lin()) return false;
            const int en = e._n();
            if (!is_allocated()) {
                if (conform) return false;
                if (array_traits<E>::runtime_rank(e) != Rank) return false;
                ptrdiff_t edims[Rank];
                for (int k = 0; k < Rank; ++k)
                    edims[k] = static_cast<ptrdiff_t>(array_traits<E>::extent(e, k));
                _resize_impl(edims, Rank);
                T* __restrict dst = reinterpret_cast<T*>(_data_ptr());
                const int m = static_cast<int>(size());
                const int cnt = m < en ? m : en;
                if (e._unit()) {
                    F2C_IVDEP
                    for (int i = 0; i < cnt; ++i) dst[i] = static_cast<T>(e._at_u(i));
                } else {
                    F2C_IVDEP
                    for (int i = 0; i < cnt; ++i) dst[i] = static_cast<T>(e._at(i));
                }
                return true;
            }
            if (!conform) {
                if (array_traits<E>::runtime_rank(e) != Rank) return false;
                for (int k = 0; k < Rank; ++k) {
                    if (_extent(k) != static_cast<ptrdiff_t>(array_traits<E>::extent(e, k)))
                        return false;
                }
            }
            if (!contiguous() || _elem_span() != static_cast<ptrdiff_t>(sizeof(T)))
                return false;
            const int m = static_cast<int>(size());
            if (m <= 0) return true;
            const int cnt = m < en ? m : en;
            T* dst = reinterpret_cast<T*>(_data_ptr());
            const std::uintptr_t first = reinterpret_cast<std::uintptr_t>(dst);
            const std::uintptr_t last = reinterpret_cast<std::uintptr_t>(dst + (cnt - 1))
                                      + static_cast<std::uintptr_t>(sizeof(T) - 1);
            if (e._clash(first, last, first, 1)) return false;
            if (e._unit()) {
                F2C_IVDEP
                for (int i = 0; i < cnt; ++i) dst[i] = static_cast<T>(e._at_u(i));
            } else {
                F2C_IVDEP
                for (int i = 0; i < cnt; ++i) dst[i] = static_cast<T>(e._at(i));
            }
            return true;
        }
    }

    template <typename U = T,
              std::enable_if_t<(Rank > 0) && _is_ew_elem_v<U>, int> = 0>
    __attribute__((always_inline)) _ew_fa<T, Rank> _ew_leaf() const;

    template <typename A,
              typename std::enable_if_t<_has_to_arr<std::decay_t<A>>::value
                  && !std::is_base_of_v<fortran_array, std::decay_t<A>>, int> = 0>
    __attribute__((always_inline)) fortran_array& operator=(const A& other) {
        if constexpr (_is_ew_expr<std::decay_t<A>>::value) {
            if (_assign_ew(other, /*conform=*/false)) return *this;
        }
        return _assign_from_to_arr(other);
    }

    // ── CONFORMING intrinsic assignment (F2018 10.2.2) ──
    //
    // The same statement where the target is NOT an allocatable variable, so
    // 10.2.1.3's re-establishing rule does not apply: the target keeps its
    // own shape AND its length type parameter, and the value is copied into
    // it position by position.  The ALLOCATABLE attribute — not the target's
    // type — is what decides, which is why this is a separate entry point
    // rather than a branch inside ``operator=``: an associate name has the
    // selector's TYPE and none of its attributes (F2018 11.1.3.2), and an
    // assumed-shape dummy is the same class.
    //
    // Measured against both reference compilers: ``associate (y => x);
    // y = ['abcd']`` over a len-3 ``x`` leaves LEN(x) 3 and the value 'abc'
    // (gap_dg_deferred_character_21).  Every other array shape reaches the
    // same store the re-establishing form uses once the shape rule is
    // skipped, so nothing else about the copy diverges.
    template <typename A,
              typename std::enable_if_t<_has_to_arr<std::decay_t<A>>::value,
                                        int> = 0>
    __attribute__((always_inline)) fortran_array& assign_conforming(const A& other) {
        if constexpr (_is_ew_expr<std::decay_t<A>>::value) {
            if (_assign_ew(other, /*conform=*/true)) return *this;
        }
        return _assign_conforming_from_to_arr(other);
    }

    // Intrinsic assignment to a pointer object (mirror of
    // ``ptr_array<T>::assign_elements``): when the pointer is already
    // associated and holds the same number of elements as the source, write
    // into the target's existing storage in place (preserving association,
    // bounds, and strides).  Otherwise allocate fresh storage and copy the
    // source's shape and values.
    template <typename A,
              typename std::enable_if_t<_has_to_arr<std::decay_t<A>>::value,
                                        int> = 0>
    void assign_elements(const A& other) {
        auto av = other.to_arr();
        if (is_allocated()
            && size() == static_cast<ptrdiff_t>(av.capacity())) {
            _store_arr_values(av, /*conform=*/true);
        } else if constexpr (_has_extent_lbound<std::decay_t<A>>::value) {
            _assign_arr_like(other, av);
        } else {
            _assign_arr_like(av, av);
        }
    }

    // Copy assignment for a DESCRIPTOR source.  The compiler-generated one
    // would be a memberwise copy of the descriptor FIELDS — i.e. the two
    // objects would share one buffer, so ``b = a`` then ``a = 0`` would
    // change ``b`` and a later DEALLOCATE would free the same block twice.
    // Fortran says otherwise: assignment to an allocatable variable is
    // INTRINSIC assignment — the target takes the source's shape and its
    // element VALUES, with independent storage (F2018 10.2.1.3).  So this is
    // a deep copy, and it reallocates when the shape differs or the target is
    // unallocated.  (A module ALLOCATABLE array never reached here before:
    // its ``g = h`` lowered to ``.fill(h)``, which had no descriptor overload
    // — a build error.  ``fill`` takes the same route now.)
    fortran_array() = default;
    fortran_array(const fortran_array&) = default;
    fortran_array& operator=(const fortran_array& other) {
        if (this == &other) return *this;
        if (!other.is_allocated()) {
            // A valid zero-sized descriptor (e.g. from_strides(nullptr, {0}, {1}, {1}))
            // has data == nullptr yet valid zero-extent bounds: keep the target
            // allocated with the same zero-sized shape instead of deallocating it
            // (which would reset gfortran lbound/ubound to 0/0, making size() == 1).
            bool zero_sized = false;
            const int _r = Rank > 0 ? Rank : other.rank();
            for (int k = 0; k < _r; ++k) {
                if (other._extent(k) == 0
                    && (other._lbound(k) != 0 || other._stride_elems(k) != 0)) {
                    zero_sized = true;
                    break;
                }
            }
            if (zero_sized) {
                _realloc_like(other);
                return *this;
            }
            // An unallocated source leaves the target unallocated.
            deallocate();
            return *this;
        }
        if (is_allocated() && other.is_allocated()) {
            std::uintptr_t dst_lo = 0, dst_hi = 0, src_lo = 0, src_hi = 0;
            if (_this_byte_bounds(dst_lo, dst_hi)
                && other._this_byte_bounds(src_lo, src_hi)
                && dst_lo < src_hi && src_lo < dst_hi) {
                auto owned = other.to_arr();
                _realloc_like(other);
                _store_arr_values(owned);
                return *this;
            }
        }
        _realloc_like(other);
        if constexpr (_is_char_marker) {
            // PACKED CHARACTER: copy the BYTES at the source's element
            // width, not the marker objects one byte apiece.
            const ptrdiff_t cur_span = _elem_span();
            const size_t w = static_cast<size_t>(other._elem_span());
            if (cur_span != static_cast<ptrdiff_t>(w)) _restripe(w);
            else set_elem_len(w);
            const ptrdiff_t total = size();
            if (total > 0 && w > 0) {
                if (contiguous() && other.contiguous()) {
                    std::memcpy(static_cast<void*>(_data_ptr()),
                                static_cast<const void*>(other._data_ptr()),
                                static_cast<size_t>(total) * w);
                } else {
                    for (ptrdiff_t i = 0; i < total; ++i)
                        std::memcpy(static_cast<char*>(_data_ptr()) + _flat_byte_off(i),
                                    static_cast<const char*>(other._data_ptr()) + other._flat_byte_off(i),
                                    w);
                }
            }
            return *this;
        } else {
            ptrdiff_t n = size();
            if (contiguous() && other.contiguous()) {
                for (ptrdiff_t i = 0; i < n; ++i)
                    *_elem_ptr(i) = *other._elem_ptr(i);
            } else {
                for (ptrdiff_t i = 0; i < n; ++i)
                    *_flat_elem_ptr(i) = *other._flat_elem_ptr(i);
            }
            return *this;
        }
    }

    // ── Whole-array materialization into a contiguous f2c::arr ──
    // Bridge from the descriptor mirror into the unified array type for
    // array EXPRESSIONS (e.g. unary ``-a`` → ``-a.to_arr()``, mirror of
    // f2c::arr's unary operator-, audit 3.14/3.14a).  The result is a
    // 1-based owning arr in column-major element order; iteration goes
    // through the descriptor's own lbound/stride fields so any valid
    // descriptor (incl. one ALLOCATEd by native Fortran) maps to the same
    // element order a contiguous Fortran temporary would have.

    // ── F90 POINTER array binding: p => target → p.bind_to(target) ──
    // A module ALLOCATABLE/POINTER (deferred-shape) array's linker symbol is
    // a compiler descriptor, and its C++ view is this mirror.  Fortran
    // pointer assignment re-points the descriptor at the target's storage:
    // the descriptor is rebuilt from the target's contiguous data exactly
    // like from_contiguous (same field layout / ABI), so a native-Fortran
    // consumer addresses elements identically after the bind.  The target is
    // either an ``f2c::arr<T, N>`` (local / converted array) or a flat C
    // array (a module explicit-shape array — ``T name[N]``, no ``.data()``);
    // both provide their element count structurally, never by name.
    template <int N>
    void bind_to(arr<T, N>& target) {
        if constexpr (Rank == 0) {
            // An ASSUMED-RANK descriptor: the association's rank is the
            // TARGET's, a run-time value this class has no template
            // parameter for.  Stating it is what makes ``that => a`` inside a
            // ``SELECT RANK`` branch give the caller a descriptor with a
            // SHAPE, not just a base address (see ``set_shape_runtime``).
            //
            ptrdiff_t _e[7] = {0, 0, 0, 0, 0, 0, 0};
            const int _r = (N > 0 && N <= 7) ? N : 0;
            for (int k = 0; k < _r; ++k) _e[k] = target.extent(k);
            set_base_runtime(target.data());
            set_shape_runtime(_r, _e);
            return;
        }
        ptrdiff_t extents[Rank];
        ptrdiff_t lbs[Rank];
        for (int k = 0; k < Rank; ++k) {
            extents[k] = target.extent(k);
            lbs[k] = 1;
        }
        _rebind_from(from_contiguous(target.data(), extents, lbs));
    }
    template <int N>
    void bind_to(T (&target)[N]) {
        static_assert(Rank == 1,
                      "flat C array bind_to only defined for rank-1 targets");
        ptrdiff_t extents[Rank] = {N};
        ptrdiff_t lbs[Rank] = {1};
        _rebind_from(from_contiguous(target, extents, lbs));
    }
    // Any array-shaped target that carries its own extent (an
    // ``f2c::farrs`` module array — a class, so it neither is an
    // ``f2c::arr`` nor decays like a flat C array) binds through the same
    // structural route as the two overloads above: read the extent off the
    // target, rebuild the descriptor from its contiguous data.  Constrained
    // on the operations actually used, so it cannot capture a scalar.
    template <typename Arr,
              typename = decltype(std::declval<Arr&>().data()),
              typename = decltype(std::declval<const Arr&>().extent(0)),
              std::enable_if_t<!std::is_same_v<std::decay_t<Arr>, fstrs_view>, int> = 0>
    void bind_to(Arr& target) {
        ptrdiff_t extents[Rank];
        ptrdiff_t lbs[Rank];
        for (int k = 0; k < Rank; ++k) {
            extents[k] = target.extent(k);
            lbs[k] = 1;
        }
        _rebind_from(from_contiguous(target.data(), extents, lbs));
    }
    // Derived-type component part reference (``p => a%comp``): the projected
    // elements sit at a constant stride inside the base array, and the view
    // is commonly passed as an rvalue from ``f2c::part_ref(...)``.  Defined in
    // part_ref.h where ``part_ref_view`` is complete.
    template <typename Base, typename Acc>
    void bind_to(const part_ref_view<Base, Acc>& target);
    // Pointer array target (including rvalue returns from pointer-valued
    // functions): preserves lower bounds and per-dimension strides.
    template <int R2>
    void bind_to(const ptr_array<T, R2>& target) {
        if (!target.assoc_) {
            _rebind_from(fortran_array{});
            return;
        }
        ptrdiff_t extents[Rank];
        ptrdiff_t lbs[Rank];
        ptrdiff_t steps[Rank];
        for (int k = 0; k < Rank; ++k) {
            extents[k] = target.extent(k);
            lbs[k] = target.lbound(k);
            steps[k] = target.elem_stride(k);
        }
        _rebind_from(from_strides(
            const_cast<T*>(target.data()), extents, lbs, steps));
    }
    template <int R2>
    void bind_to(ptr_array<T, R2>& target) {
        bind_to(static_cast<const ptr_array<T, R2>&>(target));
    }
    // Raw [first, last) non-owning rank-1 binding (mirrors ptr_array::bind_to).
    template <int R = Rank, std::enable_if_t<R == 1, int> = 0>
    void bind_to(T* first, T* last) {
        if (first == nullptr) {
            nullify();
            return;
        }
        const ptrdiff_t n = (last > first) ? (last - first) : 0;
        ptrdiff_t extents[1] = {n};
        ptrdiff_t lbs[1] = {1};
        _rebind_from(from_contiguous(first, extents, lbs));
    }
    // Assumed-length CHARACTER array view and substring section bindings
    // (mirrors ptr_array::bind_to; defined in fortran_string.h once complete).
    template <typename U = T,
              std::enable_if_t<std::is_same_v<U, fstring<0>>, int> = 0>
    void bind_to(const fstrs_view& target);
    template <typename S>
    void bind_to(const elem_substr_view<S>& target);

    // Fortran NULLIFY(p) / p => NULL(): disassociate without releasing the
    // target's storage (F2018 9.7.2).  Preserves the runtime rank field on
    // rank-erased descriptors (Rank == 0) just as deallocate() does.
    void nullify() {
        if constexpr (Rank > 0) {
            _rebind_from(fortran_array{});
        } else {
#ifdef F2C_ABI_IFORT
            base_addr = nullptr;
            elem_len = 0;
            _reserved0 = 0;
            _flags = 0;
            _type = 0;
#else
            data = nullptr;
            offset = 0;
            dtype.elem_len = 0;
            dtype.version = 0;
            dtype.type = 0;
            dtype.attribute = 0;
            span = 0;
#endif
        }
    }
    void bind_to(null_ptr_t) { nullify(); }

    // Associate this native-ABI pointer descriptor with a contiguous C storage
    // block from ISO_C_BINDING C_F_POINTER(CPTR, FPTR[, SHAPE]) (F2018 18.2.3.3).
    // Preserves a null CPTR as a disassociated descriptor while setting 1-based
    // lower bounds and contiguous column-major strides for the given extents.
    void bind_c_ptr(void* cptr, const ptrdiff_t* extents, int n_extents) {
        if constexpr (Rank > 0) {
            if (cptr == nullptr) {
                nullify();
                return;
            }
            ptrdiff_t ext[Rank] = {};
            ptrdiff_t lbs[Rank];
            for (int k = 0; k < Rank; ++k) {
                lbs[k] = 1;
                if (k < n_extents && extents != nullptr) {
                    ext[k] = extents[k] < 0 ? 0 : extents[k];
                }
            }
            fortran_array d{};
#ifdef F2C_ABI_IFORT
            d.base_addr = cptr;
            d.elem_len = sizeof(T);
            d._reserved0 = 0;
            d._flags = 0x40000085;
            d._rank = Rank;
            d._type = 0;
#else
            d.data = cptr;
            d.dtype.elem_len = sizeof(T);
            d.dtype.version = 0;
            d.dtype.rank = static_cast<signed char>(Rank);
            d.dtype.type = static_cast<signed char>(_dtype_type_code());
            d.dtype.attribute = 0;
            d.span = static_cast<ptrdiff_t>(sizeof(T));
#endif
            d._write_dims(Rank, ext, lbs, nullptr, sizeof(T),
                          /*clamp_negative=*/true);
            _rebind_from(d);
        } else {
            (void)extents;
            (void)n_extents;
            if (cptr == nullptr) {
                nullify();
                return;
            }
            set_base_runtime(static_cast<T*>(cptr));
#ifdef F2C_ABI_IFORT
            _flags = 0x40000085;
#endif
        }
    }
    // Native Fortran descriptor target of the same rank: rebind directly to
    // the target's storage, preserving lower bounds, strides, and element
    // length.  A packed CHARACTER pointer (fstring<0>) also binds to any
    // fixed-length CHARACTER descriptor (fstring<M>) of the same rank.
    void bind_to(const fortran_array& target) {
        _rebind_from(target);
    }
    void bind_to(fortran_array& target) {
        _rebind_from(target);
    }
    template <size_t M,
              typename Self = fortran_array,
              std::enable_if_t<Self::_is_char_marker && (M > 0), int> = 0>
    void bind_to(const fortran_array<fstring<M>, Rank>& target) {
        if (!target.is_allocated()) {
            _rebind_from(fortran_array{});
            return;
        }
        ptrdiff_t extents[Rank];
        ptrdiff_t lbs[Rank];
        ptrdiff_t steps[Rank];
        for (int k = 0; k < Rank; ++k) {
            extents[k] = target.extent(k);
            lbs[k] = target.lbound(k);
            steps[k] = target.elem_stride(k);
        }
        const size_t w = static_cast<size_t>(target.elem_len_bytes());
        _rebind_from(from_strides(
            reinterpret_cast<T*>(const_cast<void*>(target._data_ptr())),
            extents, lbs, steps, w));
    }

    auto to_arr() const {
        // PACKED CHARACTER: an element is not a stored object, so the value
        // form of the array is a container of the OWNING dynamic strings a
        // CHARACTER-array operation speaks (comparison, a constructor, an
        // intrinsic) — the same materialization ``fstrs_view::to_arr``
        // states for an assumed-length view.  Every other element type
        // materializes as itself.
        using _Out = _value_elem_t;
        if (!is_allocated()) return arr<_Out, Rank>{};
        std::array<int, Rank> dims;
        for (int k = 0; k < Rank; ++k) dims[k] = static_cast<int>(_extent(k));
        ptrdiff_t ntot = 1;
        for (int k = 0; k < Rank; ++k) ntot *= dims[k];
        if constexpr (!_is_char_marker && std::is_trivially_copyable_v<_Out>) {
            arr<_Out, Rank> r(typename arr<_Out, Rank>::_uninit_tag{}, dims);
            if (ntot <= 0) return r;
            _Out* dst = r.data();
            if (contiguous() && _elem_span() == static_cast<ptrdiff_t>(sizeof(T))) {
                std::memcpy(dst, _data_ptr(), static_cast<size_t>(ntot) * sizeof(T));
                return r;
            }
            ptrdiff_t n = 0;
            ptrdiff_t idx[Rank];
            for (int k = 0; k < Rank; ++k) idx[k] = _lbound(k);
            while (true) {
                ptrdiff_t byte_off = 0;
                for (int k = 0; k < Rank; ++k)
                    byte_off += (idx[k] - _lbound(k)) * _stride_bytes(k);
                dst[n++] = *_elem_ptr_bytes(byte_off);
                int k = 0;
                while (k < Rank) {
                    if (++idx[k] < _lbound(k) + _extent(k)) break;
                    idx[k] = _lbound(k);
                    ++k;
                }
                if (k == Rank) break;
            }
            return r;
        }
        arr<_Out, Rank> r(dims);
        // A ZERO-SIZE array has no elements to copy: the walk below is a
        // do-while (it reads one element before it can decide to stop), so it
        // would read element 0 of a buffer that holds none — measured as the
        // SIGSEGV in gap_dg_zero_sized_3's ``mm = 0`` on an ``ALLOCATE(mm(-2))``.
        if (ntot <= 0) return r;
        _Out* dst = r.data();
        ptrdiff_t n = 0;
        ptrdiff_t idx[Rank];
        for (int k = 0; k < Rank; ++k) idx[k] = _lbound(k);
        while (true) {
            ptrdiff_t byte_off = 0;
            for (int k = 0; k < Rank; ++k)
                byte_off += (idx[k] - _lbound(k)) * _stride_bytes(k);
            if constexpr (_is_char_marker) {
                // The element is a VIEW at the object's width, and a fresh
                // dynamic string is zero wide — the definition (in
                // fortran_string.h, where the view is complete) gives it the
                // width before the conforming assignment copies the
                // characters.
                _copy_marker_elem_bytes(dst + n, byte_off);
                ++n;
            } else {
                dst[n++] = *_elem_ptr_bytes(byte_off);
            }
            int k = 0;
            while (k < Rank) {
                idx[k] += 1;
                if (idx[k] <= _lbound(k) + _extent(k) - 1) break;
                idx[k] = _lbound(k);
                ++k;
            }
            if (k >= Rank) break;
        }
        return r;
    }

    // ── Array-section (triplet) slices ─────────────────────────
    // A section of a native-Fortran descriptor (``a(i, :)``) lowers to
    // ``.slice({i, i}, {0, 0})`` — the same range syntax as ``f2c::arr``'s
    // ``slice``.  A deferred-shape array's extents / lower bounds exist only
    // at runtime, so the generated C++ cannot expand ':' to compile-time
    // literals the way ``f2c::arr`` does; instead a 0 bound means "run to
    // the runtime bound" (end==0 → ubound, start==0 → lbound).  A
    // deferred-shape array's legal indices are ≥ lbound (1 by default), so
    // 0 is never a real index.  The returned view is writeable (operator=
    // broadcasts / copies element-wise in column-major order) and usable in
    // arithmetic expressions (returns arr<T,1>).
    template <int R>
    struct slice_view {
        using value_type = T;
        // This view is an ARRAY OPERAND — a section of a native descriptor is
        // a value of its own shape (F2018 9.5.3.2).  It carries no
        // ``data()``/``capacity()`` (its elements are strided, so a flat data
        // pointer would be a fiction) and it is not an ABI descriptor (it is a
        // lowering-side value, never the object a native callee receives), so
        // neither existing "is this an array" test reaches it.  Without this
        // marker ``is_array_operand_v`` said NO and every intrinsic applied to
        // such a section fell through to the SCALAR overload — measured:
        // ``SIZE(a(1,1,:))`` answered 1 on a 3-element section, so an
        // elementized call over it wrote one element per array
        // (gap_dg_maxloc_with_mask_1's ``CALL set(a(1,1,:), maxloc(...))``).
        static constexpr bool _f2c_is_array_section = true;
        static constexpr bool _f2c_is_desc_slice_view = true;
        fortran_array* _arr;
        int _dim[R];              // descriptor dim index of each range dim
        ptrdiff_t _base_byte_off; // byte offset from fixed (scalar) subscripts
        int _start[R], _end[R], _step[R];

        // All-range constructor (every subscript is a range): the range
        // dims map 1:1 onto the leading descriptor dims and there is no
        // fixed-subscript offset.  0-bound markers (start==0 → lbound,
        // end==0 → ubound) are resolved against the runtime descriptor
        // bounds — the same contract f2c::arr's slice uses.
        slice_view(fortran_array* arr, const range (&rs)[R])
            : _arr(arr), _base_byte_off(0) {
            for (int k = 0; k < R; ++k) {
                _dim[k] = k;
                ptrdiff_t lb = arr->_lbound(k);
                ptrdiff_t ub = lb + arr->_extent(k) - 1;
                _start[k] = rs[k].start == sec_elided ? (int)lb : rs[k].start;
                _end[k]   = rs[k].end   == sec_elided ? (int)ub : rs[k].end;
                _step[k]  = rs[k].step;
            }
        }

        // Mixed constructor: a section mixing fixed (scalar) subscripts
        // with ranges (``a(i, :)`` / ``a(:, j)`` / ``a(i, :, k)``).  Each
        // range dim carries its descriptor dim index (not necessarily the
        // leading dims) and the fixed subscripts' byte contribution is
        // folded into ``_base_byte_off``.  All values are pre-resolved (no 0
        // markers — 0 is a legal fixed subscript only with a 0 lower
        // bound, which the caller resolves first).
        __attribute__((always_inline)) slice_view(fortran_array* arr, ptrdiff_t base_byte_off,
                   const int (&dims)[R], const int (&starts)[R],
                   const int (&ends)[R], const int (&steps)[R])
            : _arr(arr), _base_byte_off(base_byte_off) {
            for (int k = 0; k < R; ++k) {
                _dim[k] = dims[k];
                _start[k] = starts[k];
                _end[k] = ends[k];
                _step[k] = steps[k];
            }
        }

        // The per-dimension element count of this SECTION (F2018 9.5.3.2).
        __attribute__((always_inline)) static ptrdiff_t _triplet_count(int start, int end, int step) noexcept {
            if (step == 1) return end >= start ? static_cast<ptrdiff_t>(end - start) + 1 : 0;
            if (step > 0) return end >= start ? (end - start) / step + 1 : 0;
            if (step < 0) return start >= end ? (start - end) / (-step) + 1 : 0;
            return 0;
        }
        __attribute__((always_inline)) ptrdiff_t _count(int k) const noexcept {
            return _triplet_count(_start[k], _end[k], _step[k]);
        }
        __attribute__((always_inline)) bool _empty() const {
            for (int k = 0; k < R; ++k)
                if (_count(k) <= 0) return true;
            return false;
        }

        __attribute__((always_inline)) ptrdiff_t size() const {
            if (_empty()) return 0;
            ptrdiff_t n = 1;
            for (int k = 0; k < R; ++k) n *= _count(k);
            return n;
        }

        // The section's own RANK, so the array-shaped interface
        // (``lbound``/``ubound``/``extent``) serves a descriptor section
        // exactly as it serves the container.  A SECTION is a value of its
        // own shape (F2018 9.5.3.2): its bounds are the simple (1 : count)
        // pair, NOT the parent's subscripts — ``LBOUND(s(i:j))`` is 1 and
        // ``UBOUND`` is the element count, which is what the reference
        // compiler answers (measured on gap_dg_bound_7).
        static constexpr bool _f2c_is_descriptor_slice = true;
        static constexpr bool _f2c_is_char_marker = _is_char_marker;
        static constexpr int _f2c_rank = R;
        int extent(int k) const { return static_cast<int>(_count(k)); }
        int lbound(int) const { return 1; }
        size_t char_elem_len() const {
            return char_array_elem_len(*_arr);
        }

        // IS_CONTIGUOUS's answer for THIS section (F2018 16.9.96): walking
        // the section in array element order, each dimension's step — its
        // subscript step times the descriptor's element stride for that
        // dimension — must be the running product of the counts before it.
        // Stated here because it is the only place the fact survives: a
        // materialized section (``to_arr``) is a dense temporary whose own
        // contiguity says nothing about the section's.
        bool contiguous() const noexcept {
#ifdef F2C_ABI_IFORT
            const ptrdiff_t es = _arr->_elem_span();
            if (es == 0) return true;
            long long run_bytes = static_cast<long long>(es);
            for (int k = 0; k < R; ++k) {
                if (_step[k] == 0) continue;   // a scalar subscript
                if (static_cast<long long>(_step[k])
                        * _arr->_dims()[_dim[k]].stride_bytes != run_bytes)
                    return false;
                run_bytes *= _count(k);
            }
            return true;
#else
            long long run = 1;
            for (int k = 0; k < R; ++k) {
                if (_step[k] == 0) continue;
                if (static_cast<long long>(_step[k])
                        * _arr->_dims()[_dim[k]].stride != run)
                    return false;
                run *= _count(k);
            }
            return true;
#endif
        }

        // ── This SECTION, stated as an ASSOCIATION ──
        T* assoc_base_nonempty() const noexcept {
            ptrdiff_t byte_off = _base_byte_off;
            for (int k = 0; k < R; ++k) {
                const int d = _dim[k];
                byte_off += (_start[k] - _arr->_lbound(d))
                            * _arr->_stride_bytes(d);
            }
            return _arr->_elem_ptr_bytes(byte_off);
        }
        T* assoc_base() const noexcept {
            if (_empty()) {
                return _arr->is_allocated()
                    ? _arr->base()
                    : fortran_array::_zero_size_sentinel();
            }
            return assoc_base_nonempty();
        }
        static constexpr int assoc_rank() { return R; }
        // The section's own index space is (1 : count) per dimension
        // (F2018 9.5.3.2) — the parent's subscripts are NOT its bounds.
        ptrdiff_t assoc_extent(int k) const noexcept { return _count(k); }
        ptrdiff_t assoc_lbound(int) const noexcept { return 1; }
        // The step, in ELEMENTS (or BYTES), between consecutive elements of
        // dimension *k* of the SECTION.
        ptrdiff_t assoc_step(int k) const noexcept {
            if (_step[k] == 0) return 0;      // a scalar subscript
            return static_cast<ptrdiff_t>(_step[k])
                   * _arr->_stride_elems(_dim[k]);
        }
        ptrdiff_t assoc_stride_bytes(int k) const noexcept {
            if (_step[k] == 0) return 0;
            return static_cast<ptrdiff_t>(_step[k])
                   * _arr->_stride_bytes(_dim[k]);
        }
        ptrdiff_t assoc_elem_span() const noexcept { return _arr->_elem_span(); }

        // ── This SECTION, as the descriptor a callee binds ──
        fortran_array<T, R> to_descriptor() const {
            ptrdiff_t ext[R], lbs[R], steps[R];
            for (int k = 0; k < R; ++k) {
                ext[k] = assoc_extent(k);
                lbs[k] = assoc_lbound(k);
                steps[k] = assoc_step(k);
            }
            return fortran_array<T, R>::from_strides(
                assoc_base(), ext, lbs, steps,
                static_cast<size_t>(assoc_elem_span()));
        }

        // Flat (0-based, column-major) element access — the same member
        // ``f2c::arr``'s section proxies expose.
        decltype(auto) flat_elem(int i) const {
            ptrdiff_t rem = i;
#ifdef F2C_ABI_IFORT
            ptrdiff_t byte_off = _base_byte_off;
            for (int k = 0; k < R; ++k) {
                int d = _dim[k];
                ptrdiff_t cnt = _count(k);
                ptrdiff_t rel = rem % cnt;
                rem /= cnt;
                byte_off += (_start[k] + rel * _step[k]
                             - _arr->_lbound(d)) * _arr->_dims()[d].stride_bytes;
            }
#else
            ptrdiff_t elem_off = 0;
            for (int k = 0; k < R; ++k) {
                int d = _dim[k];
                ptrdiff_t cnt = _count(k);
                ptrdiff_t rel = rem % cnt;
                rem /= cnt;
                elem_off += (_start[k] + rel * _step[k]
                             - _arr->_lbound(d)) * _arr->_dims()[d].stride;
            }
            ptrdiff_t byte_off = _base_byte_off + elem_off * _arr->_elem_span();
#endif
            if constexpr (_is_char_marker) {
                return _arr->_marker_elem_bytes(byte_off);
            } else {
                return *_arr->_elem_ptr_bytes_unchecked(byte_off);
            }
        }

        // The ELEMENT WIDTH this section's elements have, in bytes — the
        // PARENT's recorded span, because a section's elements ARE the
        // parent's elements (F2018 9.5.3.2: a section denotes a set of the
        // parent's elements, not a copy).  Needed wherever the element TYPE
        // cannot state the width: a CHARACTER array whose LEN is a runtime
        // value carries the zero-length marker ``fstring<0>`` as its element
        // type, so ``flat_elem(i).len()`` is 0 for every element and a
        // consumer that asked it produced empty strings from a section that
        // reads correctly through the parent (measured:
        // gap_dg_deferred_type_component_3's ``this%vc(2:)(2:3)``).
        ptrdiff_t elem_len_bytes() const { return _arr->elem_len_bytes(); }

        // The 1-based Fortran element accessor, mirroring ``flat_elem``.
        // A SECTION is an array VALUE of its own rank (F2018 9.5.3.2), and
        // every other array type in this runtime answers ``v(i, ...)`` —
        // ``arr``, ``arrs_section``, the descriptor itself and the
        // whole-array part reference.  Without it an element of a section
        // could not be named at all, which is what an associate name bound
        // to a section selector needs (F2018 11.1.3: inside the construct
        // the name denotes that array; measured: gap_dg_select_type_42's
        // ``associate_name(2)`` over ``bag%component_array(1,:)``).
        template<int K, typename A0, typename... An>
        __attribute__((always_inline)) ptrdiff_t _sv_off(A0 a0, An... an) const {
            const int d = _dim[K];
#ifdef F2C_ABI_IFORT
            const ptrdiff_t cur = (_start[K] + (static_cast<ptrdiff_t>(a0) - 1) * _step[K]
                                   - _arr->_lbound(d)) * _arr->_dims()[d].stride_bytes;
#else
            const ptrdiff_t cur = (_start[K] + (static_cast<ptrdiff_t>(a0) - 1) * _step[K]
                                   - _arr->_lbound(d)) * _arr->_dims()[d].stride;
#endif
            if constexpr (sizeof...(An) == 0) return cur;
            else return cur + _sv_off<K + 1>(an...);
        }

        template<typename... I,
                 std::enable_if_t<(sizeof...(I) >= 1)
                     && ((sizeof...(I) == R) || sizeof...(I) == 1)
                     && (std::is_convertible_v<std::decay_t<I>, int> && ...),
                     int> = 0>
        __attribute__((always_inline)) decltype(auto) operator()(I... idx) const {
            if constexpr (sizeof...(I) == 1) {
                return flat_elem((static_cast<int>(idx) + ...) - 1);
            } else {
#ifdef F2C_ABI_IFORT
                const ptrdiff_t byte_off = _base_byte_off + _sv_off<0>(idx...);
#else
                const ptrdiff_t byte_off = _base_byte_off + _sv_off<0>(idx...) * _arr->_elem_span();
#endif
                if constexpr (_is_char_marker) {
                    return _arr->_marker_elem_bytes(byte_off);
                } else {
                    return *_arr->_elem_ptr_bytes_unchecked(byte_off);
                }
            }
        }

        // Column-major element-wise traversal (innermost dim varies fastest),
        // addressing through the descriptor's own strides so non-contiguous
        // views are covered too.  Each range dim traverses its own
        // descriptor dim; the fixed subscripts' contribution rides in
        // ``_base_off``.
        // This section as a single contiguous column-major run, given as its
        // element COUNT (0 = not contiguous).  The count is the section's own
        // ``size()``, which is the one statement of ``_count(k)`` above — not
        // the source's ``capacity()``: a source with a larger extent must not
        // make the copy run past the section's own last element.
        //
        // The condition is that every dim iterates a whole descriptor
        // dimension in order at unit stride, so the elements are adjacent.
        // That is exactly the ``b(1:6,1:6*elgp)`` shape.
        ptrdiff_t _contiguous_count() const noexcept {
            if (!_arr->is_allocated() || !_arr->contiguous()) return 0;
            if (_arr->_elem_span() != (ptrdiff_t)sizeof(T)) return 0;
            for (int k = 0; k < R; ++k) {
                if (_dim[k] != k || _step[k] != 1) return 0;
                ptrdiff_t lb = _arr->_lbound(k);
                if (_start[k] != lb) return 0;
                if (_end[k] != lb + _arr->_extent(k) - 1) return 0;
            }
            return size();
        }

        // This section as ONE arithmetic run of elements — ``a(1, :)``,
        // ``a(:, j)``, a dense block — as (first element, element stride,
        // count).  False when it is not (several strided dimensions) or when
        // the descriptor's elements are wider than T.  The lazy
        // element-wise expressions walk such a run with a single counter.
        __attribute__((always_inline)) bool _linear_span(const T*& p0, std::ptrdiff_t& stride, int& cnt) const {
            return _linear(p0, stride, cnt);
        }
        template<std::size_t... Ks>
        __attribute__((always_inline)) bool _linear_unrolled(
            const T*& p0, std::ptrdiff_t& stride, int& cnt,
            std::index_sequence<Ks...>) const {
            if constexpr (R == 1) {
                const ptrdiff_t c = _count(0);
                if (c <= 0) { cnt = 0; p0 = nullptr; stride = 1; return true; }
                if (!_arr->is_allocated()) { cnt = 0; p0 = nullptr; stride = 1; return false; }
                constexpr ptrdiff_t es = static_cast<ptrdiff_t>(sizeof(T));
                if (_arr->_elem_span() != es) { cnt = 0; p0 = nullptr; stride = 1; return false; }
                const int d = _dim[0];
#ifdef F2C_ABI_IFORT
                const ptrdiff_t sb = _arr->_dims()[d].stride_bytes;
                const ptrdiff_t st_bytes = static_cast<ptrdiff_t>(_step[0]) * sb;
                if (c > 1 && (st_bytes % es) != 0) { cnt = 0; p0 = nullptr; stride = 1; return false; }
                const ptrdiff_t byte_off = _base_byte_off + (_start[0] - _arr->_lbound(d)) * sb;
                p0 = _arr->_elem_ptr_bytes_unchecked(byte_off);
                stride = (c > 1) ? (st_bytes / es) : 1;
#else
                const ptrdiff_t sm = _arr->_dims()[d].stride;
                const ptrdiff_t elem_off = (_start[0] - _arr->_lbound(d)) * sm;
                p0 = _arr->_elem_ptr_bytes_unchecked(_base_byte_off + elem_off * es);
                stride = (c > 1) ? static_cast<ptrdiff_t>(_step[0]) * sm : 1;
#endif
                cnt = static_cast<int>(c);
                return true;
            }
            cnt = 0; p0 = nullptr; stride = 1;
            if (_empty()) return true;
            if (!_arr->is_allocated()) return false;
            constexpr ptrdiff_t es = static_cast<ptrdiff_t>(sizeof(T));
            if (_arr->_elem_span() != es) return false;
#ifdef F2C_ABI_IFORT
            ptrdiff_t byte_off = _base_byte_off;
            ptrdiff_t run_bytes = es, active_step_bytes = es;
            long long n = 1;
            int active = 0;
            bool dense = true;
            auto step_k = [&](int k) __attribute__((always_inline)) {
                const int d = _dim[k];
                const ptrdiff_t sb = _arr->_dims()[d].stride_bytes;
                const ptrdiff_t c = _count(k);
                const ptrdiff_t st_bytes = static_cast<ptrdiff_t>(_step[k]) * sb;
                byte_off += (_start[k] - _arr->_lbound(d)) * sb;
                n *= c;
                if (c > 1) {
                    ++active; active_step_bytes = st_bytes;
                    if (st_bytes != run_bytes) dense = false;
                    run_bytes *= c;
                }
            };
            (step_k(static_cast<int>(Ks)), ...);
            p0 = _arr->_elem_ptr_bytes_unchecked(byte_off);
            cnt = static_cast<int>(n);
            if (active <= 1) {
                if (active == 0) { stride = 1; return true; }
                if (active_step_bytes % es != 0) return false;
                stride = active_step_bytes / es;
                return true;
            }
            if (dense) return true;
            return false;
#else
            ptrdiff_t elem_off = 0;
            ptrdiff_t run = 1, active_step = 1;
            long long n = 1;
            int active = 0;
            bool dense = true;
            auto step_k = [&](int k) __attribute__((always_inline)) {
                const int d = _dim[k];
                const ptrdiff_t sd = _arr->_dims()[d].stride;
                const ptrdiff_t c = _count(k);
                const ptrdiff_t st = static_cast<ptrdiff_t>(_step[k]) * sd;
                elem_off += (_start[k] - _arr->_lbound(d)) * sd;
                n *= c;
                if (c > 1) {
                    ++active; active_step = st;
                    if (st != run) dense = false;
                    run *= c;
                }
            };
            (step_k(static_cast<int>(Ks)), ...);
            p0 = _arr->_elem_ptr_bytes_unchecked(_base_byte_off + elem_off * es);
            cnt = static_cast<int>(n);
            if (active <= 1) { stride = active ? active_step : 1; return true; }
            if (dense) return true;
            return false;
#endif
        }
        __attribute__((always_inline)) bool _linear(const T*& p0, std::ptrdiff_t& stride, int& cnt) const {
            return _linear_unrolled(p0, stride, cnt, std::make_index_sequence<R>{});
        }

        __attribute__((always_inline)) bool _plane2d(
            T*& base, int& c0, std::ptrdiff_t& s0, int& c1, std::ptrdiff_t& s1) const {
            if constexpr (R != 2 || _is_char_marker || std::is_void_v<T>) {
                (void)base; (void)c0; (void)s0; (void)c1; (void)s1;
                return false;
            } else {
                if (!_arr->is_allocated()) return false;
                const ptrdiff_t es = _arr->_elem_span();
                if (es != static_cast<ptrdiff_t>(sizeof(T))) return false;
                const ptrdiff_t n0 = _triplet_count(_start[0], _end[0], _step[0]);
                const ptrdiff_t n1 = _triplet_count(_start[1], _end[1], _step[1]);
                c0 = static_cast<int>(n0);
                c1 = static_cast<int>(n1);
                if (n0 <= 0 || n1 <= 0) {
                    base = nullptr;
                    s0 = 1;
                    s1 = 1;
                    return true;
                }
                const int d0 = _dim[0], d1 = _dim[1];
#ifdef F2C_ABI_IFORT
                const ptrdiff_t sb0 = _arr->_dims()[d0].stride_bytes;
                const ptrdiff_t sb1 = _arr->_dims()[d1].stride_bytes;
                if ((sb0 % es) != 0 || (sb1 % es) != 0) return false;
                const ptrdiff_t st0 = (sb0 / es) * static_cast<ptrdiff_t>(_step[0]);
                const ptrdiff_t st1 = (sb1 / es) * static_cast<ptrdiff_t>(_step[1]);
                const ptrdiff_t boff = _base_byte_off
                    + (static_cast<ptrdiff_t>(_start[0]) - _arr->_lbound(d0)) * sb0
                    + (static_cast<ptrdiff_t>(_start[1]) - _arr->_lbound(d1)) * sb1;
#else
                const ptrdiff_t st0 = _arr->_dims()[d0].stride * static_cast<ptrdiff_t>(_step[0]);
                const ptrdiff_t st1 = _arr->_dims()[d1].stride * static_cast<ptrdiff_t>(_step[1]);
                const ptrdiff_t boff = _base_byte_off
                    + ((static_cast<ptrdiff_t>(_start[0]) - _arr->_lbound(d0)) * _arr->_dims()[d0].stride
                     + (static_cast<ptrdiff_t>(_start[1]) - _arr->_lbound(d1)) * _arr->_dims()[d1].stride) * es;
#endif
                base = _arr->_elem_ptr_bytes_unchecked(boff);
                s0 = st0;
                s1 = st1;
                return true;
            }
        }

        // The section as a leaf of a lazy element-wise expression (see the
        // ``_ew_*`` family in array_v2.h).  Arithmetic elements only: the
        // other element types keep their eager operators.
        // Stores the lightweight slice geometry BY VALUE (never a pointer to
        // the enclosing ``slice_view``), so temporary slices in expressions
        // like ``a(:, 1) + a(:, 2)`` stay valid if captured in an ``auto``
        // variable (Probe E / Probe I 't').
        struct _ew_leaf_t {
            using _f2c_ew_tag = void;
            using value_type = T;
            static constexpr int _f2c_rank = R;
            const fortran_array* _arr = nullptr;
            ptrdiff_t _base_byte_off = 0;
            int _dim[R] = {};
            int _start[R] = {};
            int _end[R] = {};
            int _step[R] = {};
            const T* _p0 = nullptr;
            std::ptrdiff_t _stride = 1;
            int _cnt = 0;
            bool _ln = false;
            const T* _p2 = nullptr;
            std::ptrdiff_t _s0 = 1;
            std::ptrdiff_t _s1 = 1;
            int _c0 = 0;
            int _c1 = 0;
            bool _is2d = false;
            __attribute__((always_inline)) explicit _ew_leaf_t(const slice_view& sv)
                : _arr(sv._arr), _base_byte_off(sv._base_byte_off) {
                for (int k = 0; k < R; ++k) {
                    _dim[k] = sv._dim[k];
                    _start[k] = sv._start[k];
                    _end[k] = sv._end[k];
                    _step[k] = sv._step[k];
                }
                _ln = sv._linear(_p0, _stride, _cnt);
                if (!_ln) _cnt = static_cast<int>(sv.size());
                if constexpr (R == 2) {
                    T* b2 = nullptr;
                    if (sv._plane2d(b2, _c0, _s0, _c1, _s1)) {
                        _p2 = b2;
                        _is2d = true;
                    }
                }
            }
            __attribute__((always_inline)) bool _lin() const { return _ln; }
            __attribute__((always_inline)) bool _unit() const { return _ln && _stride == 1; }
            __attribute__((always_inline)) int _n() const { return _cnt; }
            __attribute__((always_inline)) int size() const { return _cnt; }
            __attribute__((always_inline)) int _parent_extent(int k) const {
                if (k < 0 || k >= R) return 0;
                return static_cast<int>(_triplet_count(_start[k], _end[k], _step[k]));
            }
            __attribute__((always_inline)) bool _can_at2(int c0, int c1) const {
                if constexpr (R == 2) return _is2d && _c0 == c0 && _c1 == c1;
                else { (void)c0; (void)c1; return false; }
            }
            __attribute__((always_inline)) T _at(int i) const { return _p0[static_cast<std::ptrdiff_t>(i) * _stride]; }
            __attribute__((always_inline)) T _at_u(int i) const { return _p0[i]; }
            __attribute__((always_inline)) T _at2(int i0, int i1) const {
                return _p2[static_cast<std::ptrdiff_t>(i0) * _s0
                         + static_cast<std::ptrdiff_t>(i1) * _s1];
            }
            T _atg(int i) const {
                ptrdiff_t rem = i;
#ifdef F2C_ABI_IFORT
                ptrdiff_t byte_off = _base_byte_off;
                for (int k = 0; k < R; ++k) {
                    int d = _dim[k];
                    ptrdiff_t cnt = _triplet_count(_start[k], _end[k], _step[k]);
                    ptrdiff_t rel = rem % cnt;
                    rem /= cnt;
                    byte_off += (_start[k] + rel * _step[k]
                                 - _arr->_lbound(d)) * _arr->_dims()[d].stride_bytes;
                }
                return *_arr->_elem_ptr_bytes_unchecked(byte_off);
#else
                ptrdiff_t elem_off = 0;
                for (int k = 0; k < R; ++k) {
                    int d = _dim[k];
                    ptrdiff_t cnt = _triplet_count(_start[k], _end[k], _step[k]);
                    ptrdiff_t rel = rem % cnt;
                    rem /= cnt;
                    elem_off += (_start[k] + rel * _step[k]
                                 - _arr->_lbound(d)) * _arr->_dims()[d].stride;
                }
                return *_arr->_elem_ptr_bytes_unchecked(
                    _base_byte_off + elem_off * _arr->_elem_span());
#endif
            }
            __attribute__((always_inline)) T flat_elem(int i) const {
                return _ln ? _at(i) : _atg(i);
            }
            void _byte_span_local(std::uintptr_t& lo, std::uintptr_t& hi) const {
                if (_cnt <= 0 || !_arr->is_allocated()) { lo = 0; hi = 0; return; }
                ptrdiff_t omin = _base_byte_off, omax = _base_byte_off;
                for (int k = 0; k < R; ++k) {
                    int d = _dim[k];
                    ptrdiff_t sb = _arr->_stride_bytes(d);
                    ptrdiff_t cnt = _triplet_count(_start[k], _end[k], _step[k]);
                    ptrdiff_t e = cnt > 0 ? sb * _step[k] * (cnt - 1) : 0;
                    ptrdiff_t a = (_start[k] - _arr->_lbound(d)) * sb;
                    omin += a + (e < 0 ? e : 0);
                    omax += a + (e > 0 ? e : 0);
                }
                lo = reinterpret_cast<std::uintptr_t>(_arr->_elem_ptr_bytes(omin));
                hi = reinterpret_cast<std::uintptr_t>(_arr->_elem_ptr_bytes(omax));
            }
            __attribute__((always_inline)) bool _clash(std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
                        std::ptrdiff_t stride) const {
                if (_cnt <= 0) return false;
                std::uintptr_t l = 0, h = 0;
                if (_ln) {
                    const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_p0);
                    const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(
                        _p0 + static_cast<std::ptrdiff_t>(_cnt - 1) * _stride);
                    l = a < b ? a : b;
                    h = (a < b ? b : a) + static_cast<std::uintptr_t>(sizeof(T) - 1);
                } else {
                    _byte_span_local(l, h);
                    h += static_cast<std::uintptr_t>(sizeof(T) - 1);
                }
                if (h < lo || l > hi) return false;
                if (_ln && _stride == stride) {
                    const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_p0);
                    if (a == base) return false;
                    const std::ptrdiff_t abs_st = stride < 0 ? -stride : stride;
                    if (abs_st > 1) {
                        const std::uintptr_t step_b = static_cast<std::uintptr_t>(abs_st) * sizeof(T);
                        const std::uintptr_t diff = a > base ? (a - base) : (base - a);
                        const std::uintptr_t rem = diff % step_b;
                        if (rem >= sizeof(T) && rem <= step_b - sizeof(T)) return false;
                    }
                }
                return true;
            }
            __attribute__((always_inline)) bool _clash2d(
                std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
                int c0, int s0, int c1, int s1) const {
                if (_cnt <= 0) return false;
                std::uintptr_t l = 0, h = 0;
                if (_ln) {
                    const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_p0);
                    const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(
                        _p0 + static_cast<std::ptrdiff_t>(_cnt - 1) * _stride);
                    l = a < b ? a : b;
                    h = (a < b ? b : a) + static_cast<std::uintptr_t>(sizeof(T) - 1);
                } else {
                    _byte_span_local(l, h);
                    h += static_cast<std::uintptr_t>(sizeof(T) - 1);
                }
                if (h < lo || l > hi) return false;
                if constexpr (R == 2) {
                    if (_is2d
                        && reinterpret_cast<std::uintptr_t>(_p2) == base
                        && _c0 == c0 && _c1 == c1
                        && _s0 == static_cast<std::ptrdiff_t>(s0)
                        && _s1 == static_cast<std::ptrdiff_t>(s1))
                        return false;
                } else {
                    (void)base; (void)c0; (void)s0; (void)c1; (void)s1;
                }
                return true;
            }
            arr<T, R> to_arr() const {
                std::array<int, R> dims{};
                for (int k = 0; k < R; ++k)
                    dims[k] = static_cast<int>(_triplet_count(_start[k], _end[k], _step[k]));
                arr<T, R> r(typename arr<T, R>::_uninit_tag{}, dims);
                T* o = r.data();
                if (_ln) {
                    if (_stride == 1) { for (int i = 0; i < _cnt; ++i) o[i] = _p0[i]; }
                    else              { for (int i = 0; i < _cnt; ++i) o[i] = _at(i); }
                } else {
                    for (int i = 0; i < _cnt; ++i) o[i] = _atg(i);
                }
                return r;
            }
            template<int SR = R>
            arr<T, SR> to_arr_ranked() const {
                static_assert(SR == R, "a slice_view _ew_leaf_t materializes at its own rank");
                return to_arr();
            }
            operator arr<T, R>() const { return to_arr(); }

            struct _f2c_nested_array_traits {
                static constexpr bool is_array = true;
                using value_type = T;
                static constexpr int static_parent_rank = R;
                static constexpr int static_result_rank = R;
                static constexpr bool is_contiguous_static = false;
                static constexpr bool has_data = false;
                static constexpr bool is_writable = false;
                static constexpr bool is_section = false;
                static constexpr bool is_lazy_expr = true;
                static constexpr array_value_policy value_policy = array_value_policy::materialize_at_rank;
                static int runtime_rank(const _ew_leaf_t&) { return R; }
                static std::size_t size(const _ew_leaf_t& a) {
                    return a._cnt > 0 ? static_cast<std::size_t>(a._cnt) : 0;
                }
                static std::ptrdiff_t extent(const _ew_leaf_t& a, int d) {
                    return static_cast<std::ptrdiff_t>(a._parent_extent(d));
                }
                static std::ptrdiff_t lbound(const _ew_leaf_t&, int) { return 1; }
                static bool runtime_contiguous(const _ew_leaf_t&) { return false; }
                static T flat_elem(const _ew_leaf_t& a, std::size_t i) {
                    return a.flat_elem(static_cast<int>(i));
                }
                static arr<T, 1> copy_owned_flat(const _ew_leaf_t& a) { return a.to_arr(); }
            };
        };
        template <typename U = T,
                  std::enable_if_t<R == 1 && _is_ew_elem_v<U>
                                   && !_is_char_marker, int> = 0>
        __attribute__((always_inline)) _ew_flat<T, 1> _ew_leaf() const {
            const T* p0 = nullptr;
            std::ptrdiff_t st = 1;
            int cnt = 0;
            if (!_linear(p0, st, cnt)) return {nullptr, 1, 0, {0}};
            return {p0, st, cnt, {cnt}};
        }
        template <typename U = T,
                  std::enable_if_t<(R >= 2) && _is_ew_elem_v<U>
                                   && !_is_char_marker, int> = 0>
        __attribute__((always_inline)) _ew_leaf_t _ew_leaf() const {
            return _ew_leaf_t(*this);
        }

        // The byte span this section's elements occupy, as a CONSERVATIVE
        // bound (a strided section's span includes its gaps).  Fortran's
        // intrinsic assignment evaluates the right-hand side in full before
        // the left-hand side defines any element (F2018 10.2.1.3 with
        // 7.2.1.3), so whether the two designators may share storage decides
        // between a direct store and a store through a temporary — see
        // ``_assign_run_at``.  Computed from the per-dimension extents, not
        // by walking the elements.
        void _byte_span(uintptr_t& lo, uintptr_t& hi) const noexcept {
            if (_empty() || !_arr->is_allocated()) { lo = 0; hi = 0; return; }
            ptrdiff_t omin = _base_byte_off, omax = _base_byte_off;
            for (int k = 0; k < R; ++k) {
                int d = _dim[k];
                ptrdiff_t sb = _arr->_stride_bytes(d);
                ptrdiff_t cnt = _count(k);
                ptrdiff_t e = cnt > 0 ? sb * _step[k] * (cnt - 1) : 0;
                ptrdiff_t a = (_start[k] - _arr->_lbound(d)) * sb;
                omin += a + (e < 0 ? e : 0);
                omax += a + (e > 0 ? e : 0);
            }
            lo = reinterpret_cast<uintptr_t>(_arr->_elem_ptr_bytes(omin));
            hi = reinterpret_cast<uintptr_t>(_arr->_elem_ptr_bytes(omax));
        }

        // Store a flat, column-major source run into THIS section, with the
        // RHS-first ordering the standard requires (see ``_byte_span`` and
        // ``_assign_run_at``).  One implementation for every source that
        // materializes to a flat run — an ``arr``, another section, a local
        // ``slice_proxy`` — because the ordering rule is a property of the
        // assignment, not of the source's representation.
        template<typename S>
        void _store_flat(const S* src, int n) {
            if (n <= 0 || _empty()) return;
            const ptrdiff_t m = size();
            const int cnt = static_cast<int>(n < m ? n : m);
            // A CHARACTER element whose LEN is a RUNTIME value is spelled
            // ``fstring<0>`` — the zero-width MARKER — so neither its length
            // nor its assignment operator carries the width: ``*p = src[i]``
            // stores nothing and the destination keeps the blanks it was
            // sized to.  Measured: gap_dg_deferred_character_28's
            // ``temp(:n_elements) = this%keywords_`` — the copy MOVE_ALLOC is
            // built from — left every element empty at width 255, and the
            // following ``trim(keywords_(1)) .ne. 'Hello World'`` failed.
            //
            // The source is the materialized array ``to_arr()`` built, whose
            // elements DO state their width; the destination's is the
            // PARENT's recorded span (F2018 9.5.3.2: a section denotes a set
            // of the parent's elements).  Both are characters, so the store
            // is the character ASSIGN — the same operation the I/O list's
            // element arm performs — rather than an object assignment.
            if constexpr (_is_char_marker) {
                const std::size_t w =
                    static_cast<std::size_t>(_arr->_elem_span());
                std::vector<std::string> tmp;
                tmp.reserve(static_cast<std::size_t>(cnt));
                for (int i = 0; i < cnt; ++i) tmp.emplace_back(src[i].data(),
                                                               _slen(src[i]));
                int i = 0;
                _each([&](T* p) {
                    if (i >= cnt) { ++i; return; }
                    const std::string& s = tmp[static_cast<std::size_t>(i)];
                    const std::size_t len = s.size() < w ? s.size() : w;
                    if (len) std::memcpy(p->data(), s.data(), len);
                    if (len < w)
                        std::memset(p->data() + len, ' ', w - len);
                    ++i;
                });
                return;
            }
            uintptr_t lo, hi;
            _byte_span(lo, hi);
            if (!_run_hits(lo, hi, src, cnt)) {
                if constexpr (R == 1) {
                    const ptrdiff_t sb = _arr->_stride_bytes(_dim[0]);
                    if (_step[0] == 1 && sb == static_cast<ptrdiff_t>(sizeof(T))) {
                        const ptrdiff_t off = _base_byte_off
                            + (_start[0] - _arr->_lbound(_dim[0])) * sb;
                        T* __restrict dst = _arr->_elem_ptr_bytes_unchecked(off);
                        if constexpr (std::is_same_v<std::decay_t<S>, T>
                                      && std::is_trivially_copyable_v<T>) {
                            detail::raw_memcpy(static_cast<void*>(dst),
                                               static_cast<const void*>(src),
                                               static_cast<std::size_t>(cnt) * sizeof(T));
                        } else {
                            for (int i = 0; i < cnt; ++i) dst[i] = src[i];
                        }
                        return;
                    }
                } else if constexpr (R == 2 || R == 3) {
                    if (_arr->is_allocated()
                        && _arr->_elem_span() == static_cast<ptrdiff_t>(sizeof(T))
                        && _step[0] == 1
                        && _arr->_stride_bytes(_dim[0]) == static_cast<ptrdiff_t>(sizeof(T))
                        && cnt == static_cast<int>(m)) {
                        char* db = reinterpret_cast<char*>(assoc_base_nonempty());
                        const ptrdiff_t n0 = _count(0);
                        const ptrdiff_t n1 = _count(1);
                        const ptrdiff_t ds1 = assoc_stride_bytes(1);
                        if constexpr (R == 2) {
                            const S* sp = src;
                            for (ptrdiff_t j = 0; j < n1; ++j, sp += n0) {
                                T* __restrict dp = reinterpret_cast<T*>(db + j * ds1);
                                if constexpr (std::is_same_v<std::decay_t<S>, T>
                                              && std::is_trivially_copyable_v<T>) {
                                    detail::raw_memcpy(dp, sp, static_cast<std::size_t>(n0) * sizeof(T));
                                } else {
                                    for (ptrdiff_t i = 0; i < n0; ++i) dp[i] = sp[i];
                                }
                            }
                            return;
                        } else {
                            const ptrdiff_t n2 = _count(2);
                            const ptrdiff_t ds2 = assoc_stride_bytes(2);
                            const S* sp = src;
                            for (ptrdiff_t k = 0; k < n2; ++k) {
                                char* dbk = db + k * ds2;
                                for (ptrdiff_t j = 0; j < n1; ++j, sp += n0) {
                                    T* __restrict dp = reinterpret_cast<T*>(dbk + j * ds1);
                                    if constexpr (std::is_same_v<std::decay_t<S>, T>
                                                  && std::is_trivially_copyable_v<T>) {
                                        detail::raw_memcpy(dp, sp, static_cast<std::size_t>(n0) * sizeof(T));
                                    } else {
                                        for (ptrdiff_t i = 0; i < n0; ++i) dp[i] = sp[i];
                                    }
                                }
                            }
                            return;
                        }
                    }
                }
                int i = 0;
                _each([&](T* p) { if (i < cnt) *p = src[i]; ++i; });
                return;
            }
            std::vector<S> tmp(src, src + cnt);
            int i = 0;
            _each([&](T* p) { if (i < cnt) *p = tmp[(std::size_t)i]; ++i; });
        }

        template <typename Fn>
        void _each(Fn&& fn) const {
            // A section with a ZERO-EXTENT dimension has no elements: the
            // odometer below must not execute its body once before noticing.
            // Without this the store ran product-of-the-other-extents times
            // and wrote past a zero-element buffer (measured: gap_dg_maxloc_8
            // check_int_alloc_empty_4, ``a(9,3,0,7) = RESHAPE(...)``).
            if (_empty()) return;
            // The carry is driven by each dim's element COUNT, not by
            // ``idx <= _end``: a triplet may run DOWNWARD (``a(5:4:-1)``),
            // where the index starts above ``_end`` and the sign-blind test
            // was true on every iteration — the walk never terminated and
            // wrote past the destination (measured: gap_dg_bound_6,
            // ``dda(2:3,1:3:2,5:4:-1,nf2,nf5:nf2:mf2)`` overflowed a
            // 16-element result).
            // ``idx`` is indexed by a DESCRIPTOR dim, so it is sized by the
            // descriptor's rank.  The rank-erased form (``Rank == 0``, an
            // assumed-rank dummy) states no bound; Fortran caps the rank at
            // 15 (F2018 5.4.6), which is the bound the descriptor itself
            // uses for its own maximum-rank arrays.
            ptrdiff_t idx[Rank > 0 ? Rank : 15] = {0};
            int cnt[R], seen[R] = {0};
            for (int k = 0; k < R; ++k) {
                idx[_dim[k]] = _start[k];
                cnt[k] = static_cast<int>(_count(k));
            }
            while (true) {
#ifdef F2C_ABI_IFORT
                ptrdiff_t byte_off = _base_byte_off;
                for (int k = 0; k < R; ++k) {
                    int d = _dim[k];
                    byte_off += (idx[d] - _arr->_lbound(d)) * _arr->_dims()[d].stride_bytes;
                }
                fn(_arr->_elem_ptr_bytes_unchecked(byte_off));
#else
                ptrdiff_t elem_off = 0;
                for (int k = 0; k < R; ++k) {
                    int d = _dim[k];
                    elem_off += (idx[d] - _arr->_lbound(d)) * _arr->_dims()[d].stride;
                }
                fn(_arr->_elem_ptr_bytes_unchecked(
                    _base_byte_off + elem_off * _arr->_elem_span()));
#endif
                int k = 0;
                while (k < R) {
                    idx[_dim[k]] += _step[k];
                    if (++seen[k] < cnt[k]) break;
                    idx[_dim[k]] = _start[k];
                    seen[k] = 0;
                    ++k;
                }
                if (k >= R) break;
            }
        }

        // Element-wise write-back (column-major; src is a 1-based arr).
        // A rank-1 source (rank-reducing RHS slice, e.g. a(i,:) = vec)
        // writes in linear column-major order — the view's own order.
        slice_view& operator=(const arr<T, 1>& src) {
            _store_flat(src.data(), static_cast<int>(src.size()));
            return *this;
        }
        // A section-to-section write (``a(i, :) = b(j, :)`` — both sides
        // lower to slice_view).  Writes src's elements into this view's
        // storage in column-major order; without this overload the
        // compiler-generated copy assignment would shallow-copy the view
        // fields into the temporary and silently drop every write.
        // Direct non-overlapping store from another descriptor slice_view for
        // trivially copyable numeric elements: bypasses to_arr() heap
        // allocation and generic _each odometer while strictly upholding
        // F2018 10.2.1.3 RHS-first overlap semantics (falls back on any
        // overlap other than exact byte-identical self-assignment).
        template <typename SrcView>
        __attribute__((always_inline)) bool _try_assign_direct(const SrcView& src) {
            if constexpr (_is_char_marker || std::is_void_v<T> || std::is_const_v<T>
                          || !_is_array_elem_v<T> || std::is_same_v<T, bool>
                          || !std::is_trivially_copyable_v<T>) {
                (void)src;
                return false;
            } else {
                using SV = std::decay_t<SrcView>;
                if constexpr (!_is_desc_slice_view_t<SV>::value) {
                    (void)src;
                    return false;
                } else {
                    using S = typename SV::value_type;
                    if constexpr (SV::_f2c_is_char_marker || std::is_void_v<S>
                                  || !_is_array_elem_v<S> || std::is_same_v<S, bool>
                                  || !std::is_trivially_copyable_v<S>) {
                        (void)src;
                        return false;
                    } else {
                        if (_empty() || src._empty()) return true;
                        const T* dp0 = nullptr;
                        std::ptrdiff_t dstep = 1;
                        int dn = 0;
                        const S* sp0 = nullptr;
                        std::ptrdiff_t sstep = 1;
                        int sn = 0;
                        if (_linear(dp0, dstep, dn) && src._linear(sp0, sstep, sn)) {
                            const int cnt = dn < sn ? dn : sn;
                            if (cnt <= 0) return true;
                            const std::uintptr_t da = reinterpret_cast<std::uintptr_t>(dp0);
                            const std::uintptr_t db_end = reinterpret_cast<std::uintptr_t>(
                                dp0 + static_cast<std::ptrdiff_t>(cnt - 1) * dstep);
                            const std::uintptr_t dlo = da < db_end ? da : db_end;
                            const std::uintptr_t dhi = (da < db_end ? db_end : da)
                                                     + static_cast<std::uintptr_t>(sizeof(T) - 1);
                            const std::uintptr_t sa = reinterpret_cast<std::uintptr_t>(sp0);
                            const std::uintptr_t sb_end = reinterpret_cast<std::uintptr_t>(
                                sp0 + static_cast<std::ptrdiff_t>(cnt - 1) * sstep);
                            const std::uintptr_t slo = sa < sb_end ? sa : sb_end;
                            const std::uintptr_t shi = (sa < sb_end ? sb_end : sa)
                                                     + static_cast<std::uintptr_t>(sizeof(S) - 1);
                            if constexpr (std::is_same_v<T, S>) {
                                if (dn == sn && da == sa
                                    && dstep * static_cast<std::ptrdiff_t>(sizeof(T))
                                       == sstep * static_cast<std::ptrdiff_t>(sizeof(S))) {
                                    return true;
                                }
                            }
                            if (dhi < slo || shi < dlo) {
                                T* __restrict dst = const_cast<T*>(dp0);
                                if (dstep == 1 && sstep == 1) {
                                    if constexpr (std::is_same_v<T, S>) {
                                        detail::raw_memcpy(dst, sp0,
                                                           static_cast<std::size_t>(cnt) * sizeof(T));
                                    } else {
                                        for (int i = 0; i < cnt; ++i)
                                            dst[i] = static_cast<T>(sp0[i]);
                                    }
                                } else {
                                    for (int i = 0; i < cnt; ++i)
                                        dst[static_cast<std::ptrdiff_t>(i) * dstep] =
                                            static_cast<T>(sp0[static_cast<std::ptrdiff_t>(i) * sstep]);
                                }
                                return true;
                            }
                            return false;
                        }
                        if constexpr (SV::_f2c_rank == R && (R == 2 || R == 3)) {
                            if (!_arr->is_allocated() || !src._arr->is_allocated())
                                return false;
                            if (assoc_elem_span() != static_cast<ptrdiff_t>(sizeof(T))
                                || src.assoc_elem_span() != static_cast<ptrdiff_t>(sizeof(S)))
                                return false;
                            const ptrdiff_t n0 = assoc_extent(0);
                            const ptrdiff_t n1 = assoc_extent(1);
                            if (n0 != src.assoc_extent(0) || n1 != src.assoc_extent(1))
                                return false;
                            if constexpr (R == 3) {
                                if (assoc_extent(2) != src.assoc_extent(2)) return false;
                            }
                            const ptrdiff_t ds0 = assoc_stride_bytes(0);
                            const ptrdiff_t ss0 = src.assoc_stride_bytes(0);
                            uintptr_t dlo, dhi, slo, shi;
                            _byte_span(dlo, dhi);
                            src._byte_span(slo, shi);
                            dhi += static_cast<uintptr_t>(sizeof(T) - 1);
                            shi += static_cast<uintptr_t>(sizeof(S) - 1);
                            char* db = reinterpret_cast<char*>(assoc_base_nonempty());
                            const char* sb = reinterpret_cast<const char*>(src.assoc_base_nonempty());
                            const ptrdiff_t ds1 = assoc_stride_bytes(1);
                            const ptrdiff_t ss1 = src.assoc_stride_bytes(1);
                            if constexpr (std::is_same_v<T, S>) {
                                bool exact_self = (db == sb && ds0 == ss0 && ds1 == ss1);
                                if constexpr (R == 3) {
                                    exact_self = exact_self
                                        && (assoc_stride_bytes(2) == src.assoc_stride_bytes(2));
                                }
                                if (exact_self) return true;
                            }
                            if (dhi < slo || shi < dlo) {
                                const bool unit0 = (ds0 == static_cast<ptrdiff_t>(sizeof(T))
                                                    && ss0 == static_cast<ptrdiff_t>(sizeof(S)));
                                if constexpr (R == 2) {
                                    if (unit0) {
                                        for (ptrdiff_t j = 0; j < n1; ++j) {
                                            T* __restrict dp = reinterpret_cast<T*>(db + j * ds1);
                                            const S* __restrict sp = reinterpret_cast<const S*>(sb + j * ss1);
                                            if constexpr (std::is_same_v<T, S>) {
                                                detail::raw_memcpy(dp, sp,
                                                                   static_cast<std::size_t>(n0) * sizeof(T));
                                            } else {
                                                for (ptrdiff_t i = 0; i < n0; ++i)
                                                    dp[i] = static_cast<T>(sp[i]);
                                            }
                                        }
                                    } else {
                                        for (ptrdiff_t j = 0; j < n1; ++j) {
                                            char* dp = db + j * ds1;
                                            const char* sp = sb + j * ss1;
                                            for (ptrdiff_t i = 0; i < n0; ++i)
                                                *reinterpret_cast<T*>(dp + i * ds0) =
                                                    static_cast<T>(*reinterpret_cast<const S*>(sp + i * ss0));
                                        }
                                    }
                                    return true;
                                } else {
                                    const ptrdiff_t n2 = assoc_extent(2);
                                    const ptrdiff_t ds2 = assoc_stride_bytes(2);
                                    const ptrdiff_t ss2 = src.assoc_stride_bytes(2);
                                    if (unit0) {
                                        for (ptrdiff_t k = 0; k < n2; ++k) {
                                            char* dbk = db + k * ds2;
                                            const char* sbk = sb + k * ss2;
                                            for (ptrdiff_t j = 0; j < n1; ++j) {
                                                T* __restrict dp = reinterpret_cast<T*>(dbk + j * ds1);
                                                const S* __restrict sp = reinterpret_cast<const S*>(sbk + j * ss1);
                                                if constexpr (std::is_same_v<T, S>) {
                                                    std::memcpy(dp, sp,
                                                                static_cast<std::size_t>(n0) * sizeof(T));
                                                } else {
                                                    for (ptrdiff_t i = 0; i < n0; ++i)
                                                        dp[i] = static_cast<T>(sp[i]);
                                                }
                                            }
                                        }
                                    } else {
                                        for (ptrdiff_t k = 0; k < n2; ++k) {
                                            char* dbk = db + k * ds2;
                                            const char* sbk = sb + k * ss2;
                                            for (ptrdiff_t j = 0; j < n1; ++j) {
                                                char* dp = dbk + j * ds1;
                                                const char* sp = sbk + j * ss1;
                                                for (ptrdiff_t i = 0; i < n0; ++i)
                                                    *reinterpret_cast<T*>(dp + i * ds0) =
                                                        static_cast<T>(*reinterpret_cast<const S*>(sp + i * ss0));
                                            }
                                        }
                                    }
                                    return true;
                                }
                            }
                        }
                        return false;
                    }
                }
            }
        }

        slice_view(const slice_view&) = default;
        slice_view& operator=(const slice_view& src) {
            if (_try_assign_direct(src)) return *this;
            // ``src.to_arr()`` is a NON-OWNING view when the source section
            // is a contiguous run, so the two sections may be two designators
            // of one storage — the store goes through the RHS-first rule in
            // ``_store_flat``.
            auto av = src.to_arr();
            _store_flat(av.data(), static_cast<int>(av.capacity()));
            return *this;
        }
        // A rank-R source (whole-section arithmetic, e.g. a(:,:) = b(:,:)+c)
        // writes shape-for-shape in column-major order.  Distinct from the
        // rank-1 overload only when R > 1 (a rank-1 view has no separate
        // shaped form).
        template <int R2, std::enable_if_t<R2 == R && (R != 1), int> = 0>
        slice_view& operator=(const arr<T, R2>& src) {
            // Contiguous fast path: a full-dimension, stride-1 section of a
            // contiguous descriptor (``b(1:6,1:6*elgp) = local``) is a flat
            // memcpy.  Without it the element walk dominated the routine --
            // MITC_TRANSFORM_B ran 1362 instructions against the Fortran
            // reference's 161, and the copy is 6*ELGP*6 doubles.
            if (ptrdiff_t n = _contiguous_count(); n > 0) {
                ptrdiff_t first_bytes = _base_byte_off;
                for (int k = 0; k < R; ++k)
                    first_bytes += (_start[k] - _arr->_lbound(k))
                                 * _arr->_stride_bytes(k);
                _assign_run(_arr->_elem_ptr_bytes(first_bytes), src.data(),
                            static_cast<int>(n));
                return *this;
            }
            _store_flat(src.data(), static_cast<int>(src.capacity()));
            return *this;
        }
        slice_view& operator=(T val) {
            if constexpr (!_is_char_marker && !std::is_void_v<T> && !std::is_const_v<T>
                          && _is_array_elem_v<T> && !std::is_same_v<T, bool>) {
                if (_empty()) return *this;
                const T* p0 = nullptr;
                std::ptrdiff_t st = 1;
                int cnt = 0;
                if (_linear(p0, st, cnt)) {
                    T* dst = const_cast<T*>(p0);
                    if (st == 1) {
                        std::fill_n(dst, cnt, val);
                    } else {
                        for (int i = 0; i < cnt; ++i)
                            dst[static_cast<std::ptrdiff_t>(i) * st] = val;
                    }
                    return *this;
                }
                if constexpr (R == 2 || R == 3) {
                    if (_arr->is_allocated()
                        && assoc_elem_span() == static_cast<ptrdiff_t>(sizeof(T))
                        && assoc_stride_bytes(0) == static_cast<ptrdiff_t>(sizeof(T))) {
                        char* db = reinterpret_cast<char*>(assoc_base_nonempty());
                        const ptrdiff_t n0 = assoc_extent(0);
                        const ptrdiff_t n1 = assoc_extent(1);
                        const ptrdiff_t ds1 = assoc_stride_bytes(1);
                        if constexpr (R == 2) {
                            for (ptrdiff_t j = 0; j < n1; ++j)
                                std::fill_n(reinterpret_cast<T*>(db + j * ds1), n0, val);
                            return *this;
                        } else {
                            const ptrdiff_t n2 = assoc_extent(2);
                            const ptrdiff_t ds2 = assoc_stride_bytes(2);
                            for (ptrdiff_t k = 0; k < n2; ++k) {
                                char* dbk = db + k * ds2;
                                for (ptrdiff_t j = 0; j < n1; ++j)
                                    std::fill_n(reinterpret_cast<T*>(dbk + j * ds1), n0, val);
                            }
                            return *this;
                        }
                    }
                }
            }
            _each([&](T* p) { *p = val; });
            return *this;
        }
        template <typename U,
                  std::enable_if_t<_is_char_marker
                      && !_has_to_arr<std::decay_t<U>>::value
                      && !std::is_same_v<std::decay_t<U>, slice_view>
                      && !std::is_same_v<std::decay_t<U>, std::initializer_list<T>>
                      && !std::is_same_v<std::decay_t<U>, T>, int> = 0>
        slice_view& operator=(const U& val) {
            const std::size_t w = static_cast<std::size_t>(_arr->_elem_span());
            if constexpr (std::is_same_v<std::decay_t<U>, char>) {
                const char ch = val;
                _each([&](T* p) {
                    char* dst = reinterpret_cast<char*>(p);
                    if (w > 0) {
                        std::memset(dst, ' ', w);
                        dst[0] = ch;
                    }
                });
            } else {
                const char* s = _sptr(val);
                const std::size_t sl = _slen(val);
                const std::size_t cp = sl < w ? sl : w;
                _each([&](T* p) {
                    char* dst = reinterpret_cast<char*>(p);
                    if (cp) std::memcpy(dst, s, cp);
                    if (cp < w) std::memset(dst + cp, ' ', w - cp);
                });
            }
            return *this;
        }
        slice_view& operator=(std::initializer_list<T> il) {
            ptrdiff_t n = 0;
            _each([&](T* p) {
                if (n < (ptrdiff_t)il.size()) *p = il.begin()[n];
                ++n;
            });
            return *this;
        }
        // Assign from a slice-like source (e.g. arr<T,1>::slice_proxy — a
        // local f2c::arr section, ``r(lo:hi) = x(lo:hi)``).  The source
        // exposes to_arr() returning a 1-based arr<T,1> in column-major
        // element order — the mirror of the arr-overload above, so a
        // section-to-section copy works in both directions.  Template:
        // this header cannot name slice_proxy (fortran_descriptor.h is
        // included AFTER array_v2.h); the non-template overloads above
        // still win for arr / slice_view / scalar / initializer-list
        // operands, the rank-R arr overload below is more specialized, and
        // the class-type constraint keeps scalar operands (``r(1:2) = 133``
        // with an int literal on i8 builds) on the T overload.
        //
        // "Is this an ARRAY operand" is ``_has_to_arr`` — the runtime's ONE
        // statement of that question, which every array-shaped operand
        // (arr, slice_proxy, fortran_array, fstrs_view, poly_array)
        // satisfies and no scalar does.  Being a CLASS is not that
        // question: a CHARACTER VALUE is a class too, and Fortran assigns a
        // scalar CHARACTER to a section by BROADCASTING it to every element
        // (F2018 10.2.1.3) — the ``operator=(T val)`` arm above.  Left on
        // the class test alone, this arm claimed ``chars(lo:) = str`` and
        // then required ``fstring_view::to_arr()``, which does not exist
        // (measured: gap_dg_alloc_comp_assign_6's
        // ``concat_string%chars(len+1:) = string_b``).
        // Fused store of a lazy element-wise expression (``_ew_*`` family):
        // one pass, no temporary, mirroring ``arr::_assign_ew`` and
        // ``arrs_section::_assign_ew``.  Declines (false) when this section
        // is not one arithmetic run or when an operand's storage may overlap
        // it other than element-for-element, so the caller falls back to
        // materializing the right-hand side first (F2018 10.2.1.3).
        template <typename V>
        __attribute__((always_inline)) bool _assign_ew(const V& e) {
            if constexpr (_is_char_marker || std::is_void_v<T> || std::is_const_v<T>) {
                (void)e;
                return false;
            } else {
                const T* p0 = nullptr;
                std::ptrdiff_t dstep = 1;
                int n = 0;
                if (!_linear(p0, dstep, n)) {
                    if constexpr (R == 2
                                  && _ew_node_has_at2<V>::value
                                  && _ew_node_has_can_at2<V>::value) {
                        T* d0 = nullptr;
                        int c0 = 0, c1 = 0;
                        std::ptrdiff_t s0 = 1, s1 = 1;
                        if (!_plane2d(d0, c0, s0, c1, s1)) return false;
                        if (c0 <= 0 || c1 <= 0) return true;
                        if (!e._can_at2(c0, c1)) return false;
                        if (s0 != static_cast<int>(s0) || s1 != static_cast<int>(s1))
                            return false;
                        const std::ptrdiff_t sp0 = static_cast<std::ptrdiff_t>(c0 - 1) * s0;
                        const std::ptrdiff_t sp1 = static_cast<std::ptrdiff_t>(c1 - 1) * s1;
                        const std::ptrdiff_t mn = (sp0 < 0 ? sp0 : 0) + (sp1 < 0 ? sp1 : 0);
                        const std::ptrdiff_t mx = (sp0 > 0 ? sp0 : 0) + (sp1 > 0 ? sp1 : 0);
                        const std::uintptr_t lo = reinterpret_cast<std::uintptr_t>(d0 + mn);
                        const std::uintptr_t hi = reinterpret_cast<std::uintptr_t>(d0 + mx)
                                                + static_cast<std::uintptr_t>(sizeof(T) - 1);
                        if (_ew_clash2d_of(e, lo, hi, reinterpret_cast<std::uintptr_t>(d0),
                                           c0, static_cast<int>(s0), c1, static_cast<int>(s1)))
                            return false;
                        if (s0 == 1) {
                            for (int j = 0; j < c1; ++j) {
                                T* col = d0 + static_cast<std::ptrdiff_t>(j) * s1;
                                for (int i = 0; i < c0; ++i)
                                    col[i] = static_cast<T>(e._at2(i, j));
                            }
                        } else {
                            for (int j = 0; j < c1; ++j) {
                                T* col = d0 + static_cast<std::ptrdiff_t>(j) * s1;
                                for (int i = 0; i < c0; ++i)
                                    col[static_cast<std::ptrdiff_t>(i) * s0] =
                                        static_cast<T>(e._at2(i, j));
                            }
                        }
                        return true;
                    }
                    return false;
                }
                if (n <= 0) return true;
                const int en = e._n();
                const int m = n < en ? n : en;
                if (m <= 0) return true;
                T* d = const_cast<T*>(p0);
                const std::uintptr_t first = reinterpret_cast<std::uintptr_t>(d);
                const std::uintptr_t last = reinterpret_cast<std::uintptr_t>(
                    d + static_cast<std::ptrdiff_t>(m - 1) * dstep);
                const std::uintptr_t lo = first < last ? first : last;
                const std::uintptr_t hi = (first < last ? last : first)
                                        + static_cast<std::uintptr_t>(sizeof(T) - 1);
                if (e._clash(lo, hi, first, dstep)) return false;
                if (e._lin()) {
                    if constexpr (std::is_arithmetic_v<T>) {
                        if (dstep == 1) {
                            if (e._unit()) {
                                F2C_IVDEP
                                for (int i = 0; i < m; ++i)
                                    d[i] = static_cast<T>(e._at_u(i));
                            } else {
                                F2C_IVDEP
                                for (int i = 0; i < m; ++i)
                                    d[i] = static_cast<T>(e._at(i));
                            }
                        } else {
                            F2C_IVDEP
                            for (int i = 0; i < m; ++i)
                                d[static_cast<std::ptrdiff_t>(i) * dstep] =
                                    static_cast<T>(e._at(i));
                        }
                    } else {
                        if (dstep == 1) {
                            if (e._unit()) {
                                for (int i = 0; i < m; ++i)
                                    d[i] = static_cast<T>(e._at_u(i));
                            } else {
                                for (int i = 0; i < m; ++i)
                                    d[i] = static_cast<T>(e._at(i));
                            }
                        } else {
                            for (int i = 0; i < m; ++i)
                                d[static_cast<std::ptrdiff_t>(i) * dstep] =
                                    static_cast<T>(e._at(i));
                        }
                    }
                } else {
                    for (int i = 0; i < m; ++i)
                        d[static_cast<std::ptrdiff_t>(i) * dstep] =
                            static_cast<T>(e._atg(i));
                }
                return true;
            }
        }

        template <typename SliceLike>
        __attribute__((noinline)) slice_view& _assign_from_to_arr(const SliceLike& src) {
            auto av = src.to_arr();
            _store_flat(av.data(), static_cast<int>(av.capacity()));
            return *this;
        }

        template <typename SliceLike,
                  std::enable_if_t<std::is_class_v<std::decay_t<SliceLike>>
                      && _has_to_arr<std::decay_t<SliceLike>>::value
                      && !std::is_same_v<std::decay_t<SliceLike>,
                                         std::initializer_list<T>>, int> = 0>
        __attribute__((always_inline)) slice_view& operator=(const SliceLike& src) {
            if constexpr (_is_ew_expr<std::decay_t<SliceLike>>::value) {
                if (_assign_ew(src)) return *this;
            }
            if constexpr (_is_desc_slice_view_t<std::decay_t<SliceLike>>::value) {
                if (_try_assign_direct(src)) return *this;
            }
            return _assign_from_to_arr(src);
        }

        // Mirror of ``arrs_section::assign_elements`` and
        // ``fortran_array::assign_elements``: pointer-component section
        // assignments lower through ``.assign_elements(rhs)``, and this
        // view's ``operator=`` writes in place with overlap safety.
        template <typename Src>
        void assign_elements(const Src& src) { *this = src; }

        // Read as a 1-based arr<T,R> in column-major element order — the
        // rank-R mirror of fortran_array::to_arr() (audit 3.14/3.14a: both
        // array types materialize shape-preserving).  A rank-1 slice
        // behaves exactly as the previous flat form; a rank-2 slice
        // (a(i:j,k:l)) keeps its shape so rank-aware intrinsics (matmul)
        // and arithmetic see a proper matrix, not a flattened vector.
        // A section that is a single contiguous column-major run (range
        // dims on the leading dims, stride-1, hole-free flat span) returns
        // a NON-OWNING view so write-through actuals (e.g. a(:,j) passed
        // INTENT(OUT), mirror of f2c::arr's contiguous slice view) reach
        // the caller's storage; a discontiguous section copies (compiler
        // pack of a discontiguous section).
        // The RANK-PRESERVING materialization hook (F2018 9.5.3.2: a section
        // is an array of its own rank).  ``to_arr()`` above already keeps the
        // section's rank — unlike ``arrs_section``, whose ``to_arr()`` is the
        // flat rank-1 form the value-reading intrinsics want — so the two
        // names state the same walk here.  It exists because the lowering
        // spells the hook by NAME (``_section_value_expr``, and the pointer
        // assignment's explicit ``to_arr_ranked<N>``), and one spelling must
        // work on every representation a section can take.  ``SR`` is the
        // requested rank; the copy above states the section's own, so any
        // other value is a rank the emitter would have had to invent.
        template<int SR = R>
        arr<_value_elem_t, SR> to_arr_ranked() const {
            static_assert(SR == R,
                          "a section materializes at its own rank");
            return to_arr();
        }

        arr<_value_elem_t, R> to_arr() const {
            std::array<int, R> dims;
            for (int k = 0; k < R; ++k)
                dims[k] = static_cast<int>(_count(k));
            if (_empty() || !_arr->is_allocated())
                return arr<_value_elem_t, R>(dims);
            const ptrdiff_t es = _arr->_elem_span();
            if constexpr (!_is_char_marker) {
                if (es == static_cast<ptrdiff_t>(sizeof(T))) {
                    bool contig = true;
                    long long run_bytes = static_cast<long long>(es);
                    for (int k = 0; k < R; ++k) {
                        if (_dim[k] != k || _step[k] != 1) { contig = false; break; }
                        if (dims[k] > 1 && _arr->_stride_bytes(k) != run_bytes) {
                            contig = false;
                            break;
                        }
                        run_bytes *= dims[k];
                    }
                    if (contig) {
                        ptrdiff_t first_bytes = _base_byte_off;
                        for (int k = 0; k < R; ++k)
                            first_bytes += (_start[k] - _arr->_lbound(k))
                                         * _arr->_stride_bytes(k);
                        std::array<int, R> lbs;
                        for (int k = 0; k < R; ++k) lbs[k] = 1;
                        return arr<_value_elem_t, R>(
                            _arr->_elem_ptr_bytes(first_bytes), dims, lbs);
                    }
                }
            }
            if constexpr (_is_char_marker) {
                arr<_value_elem_t, R> result(dims);
                ptrdiff_t n = 1;
                // A packed CHARACTER element is a VIEW over the section's
                // own characters (``_elem_ptr`` already applies the
                // descriptor's byte stride), so the value is that view
                // copied into an owning string of the same width.
                const size_t w = static_cast<size_t>(_arr->_elem_span());
                _each([&](T* p) {
                    using _fstr_view_t = std::conditional_t<std::is_void_v<T>, void, fstring_view>;
                    _fstr_view_t v(reinterpret_cast<char*>(p), w);
                    result(n).resize(w);
                    result(n) = v;
                    ++n;
                });
                return result;
            } else {
                arr<_value_elem_t, R> result(
                    typename arr<_value_elem_t, R>::_uninit_tag{}, dims);
                if constexpr ((R == 2 || R == 3) && _is_array_elem_v<T>
                              && !std::is_same_v<T, bool>
                              && std::is_trivially_copyable_v<T>) {
                    if (es == static_cast<ptrdiff_t>(sizeof(T))
                        && assoc_stride_bytes(0) == static_cast<ptrdiff_t>(sizeof(T))) {
                        const char* sb = reinterpret_cast<const char*>(assoc_base_nonempty());
                        const ptrdiff_t n0 = dims[0];
                        const ptrdiff_t n1 = dims[1];
                        const ptrdiff_t ss1 = assoc_stride_bytes(1);
                        T* __restrict dst = result.data();
                        if constexpr (R == 2) {
                            for (ptrdiff_t j = 0; j < n1; ++j, dst += n0) {
                                detail::raw_memcpy(dst, sb + j * ss1,
                                                   static_cast<std::size_t>(n0) * sizeof(T));
                            }
                            return result;
                        } else {
                            const ptrdiff_t n2 = dims[2];
                            const ptrdiff_t ss2 = assoc_stride_bytes(2);
                            for (ptrdiff_t k = 0; k < n2; ++k) {
                                const char* sbk = sb + k * ss2;
                                for (ptrdiff_t j = 0; j < n1; ++j, dst += n0) {
                                    detail::raw_memcpy(dst, sbk + j * ss1,
                                                       static_cast<std::size_t>(n0) * sizeof(T));
                                }
                            }
                            return result;
                        }
                    }
                }
                T* dst = result.data();
                ptrdiff_t n = 0;
                _each([&](T* p) { dst[n++] = *p; });
                return result;
            }
        }

        // Binary arithmetic, scalar-mixed, comparison, and logical operators
        // for slice_view route through the unified array_traits + lazy _ew_*
        // operator layer in array_v2.h using f2c::fortran_common_type_t.

        struct _f2c_nested_array_traits {
            static constexpr bool is_array = true;
            using value_type = _value_elem_t;
            static constexpr int static_parent_rank = (Rank > 0 ? Rank : dynamic_rank);
            static constexpr int static_result_rank = R;
            static constexpr bool is_contiguous_static = false;
            static constexpr bool has_data = false;
            static constexpr bool is_writable = !_is_char_marker;
            static constexpr bool is_section = true;
            static constexpr bool is_lazy_expr = false;
            static int runtime_rank(const slice_view&) { return R; }
            static std::size_t size(const slice_view& a) {
                const ptrdiff_t n = a.size();
                return n > 0 ? static_cast<std::size_t>(n) : 0;
            }
            static std::ptrdiff_t extent(const slice_view& a, int d) {
                return static_cast<std::ptrdiff_t>(a.extent(d));
            }
            static std::ptrdiff_t lbound(const slice_view&, int) { return 1; }
            static bool runtime_contiguous(const slice_view& a) { return a.contiguous(); }
            static decltype(auto) flat_elem(const slice_view& a, std::size_t i) {
                return a.flat_elem(static_cast<int>(i));
            }
            template<bool W = !_is_char_marker, std::enable_if_t<W, int> = 0>
            static decltype(auto) flat_elem_mut(slice_view& a, std::size_t i) {
                return a.flat_elem(static_cast<int>(i));
            }
            static arr<_value_elem_t, 1> copy_owned_flat(const slice_view& a) {
                const auto n = size(a);
                arr<_value_elem_t, 1> r(std::array<int, 1>{static_cast<int>(n)});
                for (std::size_t i = 0; i < n; ++i) r.data()[i] = a.flat_elem(static_cast<int>(i));
                return r;
            }
        };
    };

    // ── 1-D slice: fixed range parameter (mirror of f2c::arr::slice) ──
    // A rank-1 section ``a(lo:hi)`` lowers to ``a.slice({lo, hi})`` — a
    // brace-init-list, exactly the call shape f2c::arr's 1-D slice takes.
    // The variadic all-range template below cannot deduce its R... from a
    // braced list, so the fixed parameter binds it implicitly (range is an
    // aggregate with range(int, int)); ``slice(f2c::range{...})`` still
    // prefers this non-template overload with identical behavior.  This
    // keeps the descriptor's slice call convention identical to arr's, so
    // one mixed expression (``ke(1:n) + v1(1:n)``) compiles on both sides.
    template <int M = Rank, std::enable_if_t<M == 1 || M == 0, int> = 0>
    slice_view<1> slice(range r) {
        range rs[1] = {r};
        return slice_view<1>(this, rs);
    }
    template <int M = Rank, std::enable_if_t<M == 1 || M == 0, int> = 0>
    slice_view<1> slice(range r) const {
        range rs[1] = {r};
        return slice_view<1>(const_cast<fortran_array*>(this), rs);
    }

    // The STEPPED spelling of the same section — ``a(2:1:-1)``.  The
    // lowering picks between the two by ``is_one_literal(step)``: a unit step
    // is the contiguous view above, anything else is the descending or
    // strided walk.  ``f2c::arr`` states BOTH spellings (``slice`` and
    // ``slice_stride``), so a descriptor that stated only the first had no
    // candidate at all for a reversed section — measured:
    // gap_dg_associate_47's ``associate (y => [x%d(2:1:-1)])``,
    // "'f2c::array<f2c::fstring<0>, 1, f2c::abi>' has no member named
    // 'slice_stride'".  The section itself is one view either way: its
    // ``_step`` is what the walk reads, so the stepped form is the same
    // construction.
    template <int M = Rank, std::enable_if_t<M == 1 || M == 0, int> = 0>
    slice_view<1> slice_stride(range r) {
        range rs[1] = {r};
        return slice_view<1>(this, rs);
    }

    // ── All-range slice: one variadic template (any rank up to Rank) ──
    template<typename... R,
             std::enable_if_t<(sizeof...(R) >= 1) && (Rank == 0 || sizeof...(R) <= Rank)
                 && (std::is_same_v<std::decay_t<R>, range> && ...), int> = 0>
    slice_view<sizeof...(R)> slice(R... rs) {
        range rs_arr[sizeof...(R)] = {rs...};
        return slice_view<sizeof...(R)>(this, rs_arr);
    }
    template<typename... R,
             std::enable_if_t<(sizeof...(R) >= 1) && (Rank == 0 || sizeof...(R) <= Rank)
                 && (std::is_same_v<std::decay_t<R>, range> && ...), int> = 0>
    slice_view<sizeof...(R)> slice(R... rs) const {
        range rs_arr[sizeof...(R)] = {rs...};
        return slice_view<sizeof...(R)>(const_cast<fortran_array*>(this), rs_arr);
    }

    // ── Mixed scalar+range slice (rank reduction): one variadic template ──
    // A scalar (non-range) subscript is a fixed index, not a slice, and
    // expr_hir emits it as a bare index: ``a(k, :)`` → ``.slice(k, {0, 0})``
    // (``{0, 0}`` = runtime full range).  Output rank = number of range
    // arguments; fixed ints fold into the view's flat offset via the
    // descriptor's own strides (mirror of the arr variadic slice; audit
    // 3.14/3.14a requires every operation mirrored on BOTH array types).
    // The result is a writeable slice_view — a section is a writeable
    // reference in Fortran (``a(i, :) = rhs`` must reach the caller's
    // storage), the rank-R mirror of f2c::arr's 1-D ``slice(range)``
    // returning a writeable slice_proxy (gap_dot_product_module_slice /
    // gap_module_alloc_array_slice_bare: a non-contiguous row section
    // returned as a value copy lost every LHS write).  Read paths consume
    // it through to_arr() (contiguous sections → non-owning view, otherwise
    // a copy in column-major order).
    // A SECTION-TAG subscript: the brace notations and the elided bounds.
    // One predicate, read by the count of remaining dimensions and by the
    // accessor's "this is a section, not an element" clause — the two halves
    // of the same rule, so they cannot disagree about what a tag is.
    template<typename A>
    static constexpr bool is_section_tag_v =
        std::is_same_v<std::decay_t<A>, range>
        || std::is_same_v<std::decay_t<A>, std::initializer_list<int>>
        || std::is_same_v<std::decay_t<A>, upto_bound>
        || std::is_same_v<std::decay_t<A>, from_bound>
        || std::is_same_v<std::decay_t<A>, all_bound>;

    template<typename... Args>
    static constexpr int _slice_range_count =
        (0 + ... + (is_section_tag_v<Args> ? 1 : 0));

    template<typename... Args,
             std::enable_if_t<(sizeof...(Args) >= 2) && (Rank == 0 || sizeof...(Args) == Rank)
                 && ((is_section_tag_v<std::decay_t<Args>>
                      || std::is_convertible_v<std::decay_t<Args>, int>) && ...)
                 && (is_section_tag_v<std::decay_t<Args>> || ...)
                 && (!std::is_same_v<std::decay_t<Args>, range> || ...), int> = 0>
    auto slice(Args... args) -> slice_view<_slice_range_count<Args...>> {
        return _slice_desc_impl(std::index_sequence_for<Args...>{}, args...);
    }
    template<typename... Args,
             std::enable_if_t<(sizeof...(Args) >= 2) && (Rank == 0 || sizeof...(Args) == Rank)
                 && ((is_section_tag_v<std::decay_t<Args>>
                      || std::is_convertible_v<std::decay_t<Args>, int>) && ...)
                 && (is_section_tag_v<std::decay_t<Args>> || ...)
                 && (!std::is_same_v<std::decay_t<Args>, range> || ...), int> = 0>
    auto slice(Args... args) const -> slice_view<_slice_range_count<Args...>> {
        return const_cast<fortran_array*>(this)->_slice_desc_impl(
            std::index_sequence_for<Args...>{}, args...);
    }

    // ── Fortran section notation on the descriptor too ───────────────
    // The element accessor above mirrors f2c::arr's spelling, so the
    // SECTION accessor must as well: a module ALLOCATABLE array's section
    // is written ``aa(1, {2,4})`` in the source, and emitting the brace
    // notation while only the other array type accepts it makes the same
    // Fortran compile under one declaration and not the other (audit
    // 3.14/3.14a: every operation mirrored on BOTH array types).
    //
    // Same conversion as arr's family: a brace becomes a ``range``, a fixed
    // subscript stays an ``int`` and folds into the view's flat offset,
    // dropping that dimension — what ``.slice(2, f2c::range{1,5})`` did
    // before braces existed.  The result is the writeable ``slice_view``
    // (see slice() above), so a LHS section still reaches the storage.
    //
    // The arity must be spelled out because a braced-init-list is not
    // deduced, and each overload is guarded to ``Rank`` so a section can
    // never select a different number of dimensions than the array has.
#define F2C_DESC_SEC_R std::initializer_list<int>
#define F2C_DESC_SEC_I int
    static int _sec_arg(int v) { return v; }
    static range _sec_arg(F2C_DESC_SEC_R il) {
        auto it = il.begin();
        switch (il.size()) {
            case 0:  return range(1, 0);                  // empty section
            case 1:  return range(*it, *it);
            case 2:  return range(it[0], it[1]);          // {lo, hi}
            default: return range(it[0], it[1], it[2]);   // {lo, hi, step}
        }
    }
    // An OPEN-BOUND tag (``A(:hi)`` / ``A(lo:)`` / ``A(:)``) is a bound the
    // ARRAY resolves against its own lower/upper bound — the tag carries only
    // the written half (``abi.names.open_section_arg`` is the spelling).  The
    // descriptor's ``_bound_of`` already owns that resolution for the row/
    // column section API, so the section operator asks it here rather than
    // restating the rule; the DIMENSION is which subscript position the tag
    // sits at.
    range _sec_arg(int dim, upto_bound t) const {
        int lo, hi; _bound_of(t, dim, lo, hi); return range(lo, hi);
    }
    range _sec_arg(int dim, from_bound t) const {
        int lo, hi; _bound_of(t, dim, lo, hi); return range(lo, hi);
    }
    range _sec_arg(int dim, all_bound t) const {
        int lo, hi; _bound_of(t, dim, lo, hi); return range(lo, hi);
    }
    template<typename U>
    static constexpr bool _is_desc_sec_tag_v =
        std::is_same_v<std::decay_t<U>, upto_bound>
        || std::is_same_v<std::decay_t<U>, from_bound>
        || std::is_same_v<std::decay_t<U>, all_bound>;
    template<typename U>
    static constexpr bool _is_desc_sec_nb_v =
        std::is_integral_v<std::decay_t<U>> || _is_desc_sec_tag_v<U>;

    template<typename I, std::enable_if_t<std::is_integral_v<std::decay_t<I>>, int> = 0>
    int _sec_arg(int, I v) const { return static_cast<int>(v); }
    range _sec_arg(int _d, F2C_DESC_SEC_R il) const {
        // A brace's ELIDED end is the DIMENSION's own bound (F2018
        // 9.5.3.2/9.5.3.3 R918): ``a(1, 1, :)`` and ``a(1, 1, :3)`` spell the
        // missing half with the sentinel, and only the dimension knows it.
        // The DIMENSION-aware overload therefore took the shape at face
        // value, and ``a(1,1,{elided,elided})`` became a section from
        // INT_MIN to INT_MIN — one element of garbage (measured:
        // gap_dg_maxloc_with_mask_1's ``check_dependencies``, a write through
        // that section blamed on the maxloc assignment).
        range r = _sec_arg(il);
        int lo, hi;
        if (r.start == sec_elided) {
            _bound_of(all_bound{}, _d, lo, hi);
            r.start = lo;
        }
        if (r.end == sec_elided) {
            _bound_of(all_bound{}, _d, lo, hi);
            r.end = hi;
        }
        return r;
    }
    range _sec_arg(int, range r) const { return r; }
#define F2C_DESC_SEC_OP1(T1)                                                \
    template<int _R = Rank, std::enable_if_t<_R == 1 || _R == 0, int> = 0>   \
    auto operator()(T1 x1) {\
        return this->slice(_sec_arg(0, x1));                              \
    }                                                                        \
    template<int _R = Rank, std::enable_if_t<_R == 1 || _R == 0, int> = 0>   \
    auto operator()(T1 x1) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1));  \
    }
#define F2C_DESC_SEC_OP2(T1, T2)                                            \
    template<int _R = Rank, std::enable_if_t<_R == 2 || _R == 0, int> = 0>   \
    auto operator()(T1 x1, T2 x2) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2));             \
    }                                                                        \
    template<int _R = Rank, std::enable_if_t<_R == 2 || _R == 0, int> = 0>   \
    auto operator()(T1 x1, T2 x2) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2)); \
    }
#define F2C_DESC_SEC_OP2_RU(T1)                                             \
    template<typename U2, int _R = Rank,                                    \
             std::enable_if_t<(_R == 2 || _R == 0) && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(T1 x1, U2 x2) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2));             \
    }                                                                        \
    template<typename U2, int _R = Rank,                                    \
             std::enable_if_t<(_R == 2 || _R == 0) && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(T1 x1, U2 x2) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2)); \
    }
#define F2C_DESC_SEC_OP2_UR(T2)                                             \
    template<typename U1, int _R = Rank,                                    \
             std::enable_if_t<(_R == 2 || _R == 0) && _is_desc_sec_nb_v<U1>, int> = 0> \
    auto operator()(U1 x1, T2 x2) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2));             \
    }                                                                        \
    template<typename U1, int _R = Rank,                                    \
             std::enable_if_t<(_R == 2 || _R == 0) && _is_desc_sec_nb_v<U1>, int> = 0> \
    auto operator()(U1 x1, T2 x2) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2)); \
    }
#define F2C_DESC_SEC_OP3(T1, T2, T3)                                        \
    template<int _R = Rank, std::enable_if_t<_R == 3 || _R == 0, int> = 0>   \
    auto operator()(T1 x1, T2 x2, T3 x3) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3));                              \
    }                                                                        \
    template<int _R = Rank, std::enable_if_t<_R == 3 || _R == 0, int> = 0>   \
    auto operator()(T1 x1, T2 x2, T3 x3) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3));                              \
    }
#define F2C_DESC_SEC_OP3_RRU(T1, T2)                                        \
    template<typename U3, int _R = Rank,                                    \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(T1 x1, T2 x2, U3 x3) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }                                                                        \
    template<typename U3, int _R = Rank,                                    \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(T1 x1, T2 x2, U3 x3) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }
#define F2C_DESC_SEC_OP3_RUR(T1, T3)                                        \
    template<typename U2, int _R = Rank,                                    \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(T1 x1, U2 x2, T3 x3) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }                                                                        \
    template<typename U2, int _R = Rank,                                    \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(T1 x1, U2 x2, T3 x3) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }
#define F2C_DESC_SEC_OP3_URR(T2, T3)                                        \
    template<typename U1, int _R = Rank,                                    \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U1>, int> = 0> \
    auto operator()(U1 x1, T2 x2, T3 x3) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }                                                                        \
    template<typename U1, int _R = Rank,                                    \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U1>, int> = 0> \
    auto operator()(U1 x1, T2 x2, T3 x3) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }
#define F2C_DESC_SEC_OP3_RUU(T1)                                            \
    template<typename U2, typename U3, int _R = Rank,                       \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U2> && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(T1 x1, U2 x2, U3 x3) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }                                                                        \
    template<typename U2, typename U3, int _R = Rank,                       \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U2> && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(T1 x1, U2 x2, U3 x3) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }
#define F2C_DESC_SEC_OP3_URU(T2)                                            \
    template<typename U1, typename U3, int _R = Rank,                       \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(U1 x1, T2 x2, U3 x3) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }                                                                        \
    template<typename U1, typename U3, int _R = Rank,                       \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(U1 x1, T2 x2, U3 x3) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }
#define F2C_DESC_SEC_OP3_UUR(T3)                                            \
    template<typename U1, typename U2, int _R = Rank,                       \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(U1 x1, U2 x2, T3 x3) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }                                                                        \
    template<typename U1, typename U2, int _R = Rank,                       \
             std::enable_if_t<(_R == 3 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(U1 x1, U2 x2, T3 x3) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), _sec_arg(2, x3)); \
    }
#define F2C_DESC_SEC_OP4(T1, T2, T3, T4)                                    \
    template<int _R = Rank, std::enable_if_t<_R == 4 || _R == 0, int> = 0>   \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3), _sec_arg(3, x4));             \
    }                                                                        \
    template<int _R = Rank, std::enable_if_t<_R == 4 || _R == 0, int> = 0>   \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3), _sec_arg(3, x4));             \
    }
#define F2C_DESC_SEC_OP4_3R(T1, T2, T3, T4)                                 \
    template<typename U, int _R = Rank,                                     \
             std::enable_if_t<(_R == 4 || _R == 0) && _is_desc_sec_nb_v<U>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3), _sec_arg(3, x4));             \
    }                                                                        \
    template<typename U, int _R = Rank,                                     \
             std::enable_if_t<(_R == 4 || _R == 0) && _is_desc_sec_nb_v<U>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3), _sec_arg(3, x4));             \
    }
#define F2C_DESC_SEC_OP4_2R(T1, T2, T3, T4)                                 \
    template<typename U1, typename U2, int _R = Rank,                       \
             std::enable_if_t<(_R == 4 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3), _sec_arg(3, x4));             \
    }                                                                        \
    template<typename U1, typename U2, int _R = Rank,                       \
             std::enable_if_t<(_R == 4 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3), _sec_arg(3, x4));             \
    }
#define F2C_DESC_SEC_OP4_1R(T1, T2, T3, T4)                                 \
    template<typename U1, typename U2, typename U3, int _R = Rank,          \
             std::enable_if_t<(_R == 4 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2> && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3), _sec_arg(3, x4));             \
    }                                                                        \
    template<typename U1, typename U2, typename U3, int _R = Rank,          \
             std::enable_if_t<(_R == 4 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2> && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3), _sec_arg(3, x4));             \
    }
#define F2C_DESC_SEC_OP5(T1, T2, T3, T4, T5)                                \
    template<int _R = Rank, std::enable_if_t<_R == 5 || _R == 0, int> = 0>   \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3), _sec_arg(3, x4),              \
                           _sec_arg(4, x5));                              \
    }                                                                        \
    template<int _R = Rank, std::enable_if_t<_R == 5 || _R == 0, int> = 0>   \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3), _sec_arg(3, x4),              \
                           _sec_arg(4, x5));                              \
    }
#define F2C_DESC_SEC_OP5_4R(T1, T2, T3, T4, T5)                             \
    template<typename U, int _R = Rank,                                     \
             std::enable_if_t<(_R == 5 || _R == 0) && _is_desc_sec_nb_v<U>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3), _sec_arg(3, x4), _sec_arg(4, x5)); \
    }                                                                        \
    template<typename U, int _R = Rank,                                     \
             std::enable_if_t<(_R == 5 || _R == 0) && _is_desc_sec_nb_v<U>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3), _sec_arg(3, x4), _sec_arg(4, x5)); \
    }
#define F2C_DESC_SEC_OP5_3R(T1, T2, T3, T4, T5)                             \
    template<typename U1, typename U2, int _R = Rank,                       \
             std::enable_if_t<(_R == 5 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3), _sec_arg(3, x4), _sec_arg(4, x5)); \
    }                                                                        \
    template<typename U1, typename U2, int _R = Rank,                       \
             std::enable_if_t<(_R == 5 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3), _sec_arg(3, x4), _sec_arg(4, x5)); \
    }
#define F2C_DESC_SEC_OP5_2R(T1, T2, T3, T4, T5)                             \
    template<typename U1, typename U2, typename U3, int _R = Rank,          \
             std::enable_if_t<(_R == 5 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2> && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3), _sec_arg(3, x4), _sec_arg(4, x5)); \
    }                                                                        \
    template<typename U1, typename U2, typename U3, int _R = Rank,          \
             std::enable_if_t<(_R == 5 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2> && _is_desc_sec_nb_v<U3>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3), _sec_arg(3, x4), _sec_arg(4, x5)); \
    }
#define F2C_DESC_SEC_OP5_1R(T1, T2, T3, T4, T5)                             \
    template<typename U1, typename U2, typename U3, typename U4, int _R = Rank, \
             std::enable_if_t<(_R == 5 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2> && _is_desc_sec_nb_v<U3> && _is_desc_sec_nb_v<U4>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) {\
        return this->slice(_sec_arg(0, x1), _sec_arg(1, x2),              \
                           _sec_arg(2, x3), _sec_arg(3, x4), _sec_arg(4, x5)); \
    }                                                                        \
    template<typename U1, typename U2, typename U3, typename U4, int _R = Rank, \
             std::enable_if_t<(_R == 5 || _R == 0) && _is_desc_sec_nb_v<U1> && _is_desc_sec_nb_v<U2> && _is_desc_sec_nb_v<U3> && _is_desc_sec_nb_v<U4>, int> = 0> \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) const {\
        return const_cast<fortran_array*>(this)->slice(_sec_arg(0, x1), _sec_arg(1, x2), \
                           _sec_arg(2, x3), _sec_arg(3, x4), _sec_arg(4, x5)); \
    }

    // One overload per (brace, fixed/open-bound) combination in use.
    F2C_DESC_SEC_OP1(F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP2(F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP2_RU(F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP2_UR(F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP3(F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP3_RRU(F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP3_RUR(F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP3_URR(F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP3_RUU(F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP3_URU(F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP3_UUR(F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP4(F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP4_3R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U)
    F2C_DESC_SEC_OP4_3R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, U, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP4_2R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, U1, U2)
    F2C_DESC_SEC_OP4_3R(F2C_DESC_SEC_R, U, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP4_2R(F2C_DESC_SEC_R, U1, F2C_DESC_SEC_R, U2)
    F2C_DESC_SEC_OP4_2R(F2C_DESC_SEC_R, U1, U2, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP4_1R(F2C_DESC_SEC_R, U1, U2, U3)
    F2C_DESC_SEC_OP4_3R(U, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP4_2R(U1, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U2)
    F2C_DESC_SEC_OP4_2R(U1, F2C_DESC_SEC_R, U2, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP4_1R(U1, F2C_DESC_SEC_R, U2, U3)
    F2C_DESC_SEC_OP4_2R(U1, U2, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP4_1R(U1, U2, F2C_DESC_SEC_R, U3)
    F2C_DESC_SEC_OP4_1R(U1, U2, U3, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5(F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_4R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U)
    F2C_DESC_SEC_OP5_4R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_3R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U1, U2)
    F2C_DESC_SEC_OP5_4R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, U, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_3R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, U1, F2C_DESC_SEC_R, U2)
    F2C_DESC_SEC_OP5_3R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, U1, U2, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_2R(F2C_DESC_SEC_R, F2C_DESC_SEC_R, U1, U2, U3)
    F2C_DESC_SEC_OP5_4R(F2C_DESC_SEC_R, U, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_3R(F2C_DESC_SEC_R, U1, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U2)
    F2C_DESC_SEC_OP5_3R(F2C_DESC_SEC_R, U1, F2C_DESC_SEC_R, U2, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_2R(F2C_DESC_SEC_R, U1, F2C_DESC_SEC_R, U2, U3)
    F2C_DESC_SEC_OP5_3R(F2C_DESC_SEC_R, U1, U2, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_2R(F2C_DESC_SEC_R, U1, U2, F2C_DESC_SEC_R, U3)
    F2C_DESC_SEC_OP5_2R(F2C_DESC_SEC_R, U1, U2, U3, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_1R(F2C_DESC_SEC_R, U1, U2, U3, U4)
    F2C_DESC_SEC_OP5_4R(U, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_3R(U1, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U2)
    F2C_DESC_SEC_OP5_3R(U1, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U2, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_2R(U1, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U2, U3)
    F2C_DESC_SEC_OP5_3R(U1, F2C_DESC_SEC_R, U2, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_2R(U1, F2C_DESC_SEC_R, U2, F2C_DESC_SEC_R, U3)
    F2C_DESC_SEC_OP5_2R(U1, F2C_DESC_SEC_R, U2, U3, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_1R(U1, F2C_DESC_SEC_R, U2, U3, U4)
    F2C_DESC_SEC_OP5_3R(U1, U2, F2C_DESC_SEC_R, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_2R(U1, U2, F2C_DESC_SEC_R, F2C_DESC_SEC_R, U3)
    F2C_DESC_SEC_OP5_2R(U1, U2, F2C_DESC_SEC_R, U3, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_1R(U1, U2, F2C_DESC_SEC_R, U3, U4)
    F2C_DESC_SEC_OP5_2R(U1, U2, U3, F2C_DESC_SEC_R, F2C_DESC_SEC_R)
    F2C_DESC_SEC_OP5_1R(U1, U2, U3, F2C_DESC_SEC_R, U4)
    F2C_DESC_SEC_OP5_1R(U1, U2, U3, U4, F2C_DESC_SEC_R)

    // ... and one form for every subscript that DEDUCES: the typed section
    // tags (``:``, ``lo:``, ``:hi``) and fixed indices, in any mixture.
    //
    // The brace spellings above are enumerated only because C++ cannot
    // deduce a parameter from a braced-init-list — that is a property of the
    // language, not of the Fortran rule.  The rule itself is stated ONCE:
    // each subscript is either a section tag or a fixed index, its position
    // is its dimension, and the count is the base's rank.  Enumerating
    // (tag, fixed) COMBINATIONS instead stated a second, narrower rule, and
    // the two disagreed wherever a combination had not been written down:
    // ``bag%component_array(1, :)`` — a fixed first subscript beside an
    // elided second — had no candidate at all, so a whole section of a
    // native descriptor failed to compile (gap_dg_select_type_42).
    // Fast 1-D column/row views for rank-2 arithmetic descriptors (e.g.
    // ``xyz(:, kat)``, ``trans(:, ktr)``).  Returns a 24-byte section_view_1d
    // directly instead of an 88-byte slice_view<1>.  Restricted to arithmetic
    // T (where sizeof(T) == alignof(T) on x86_64) so byte-stride / sizeof(T)
    // is exact even for derived-type component array descriptors.
    __attribute__((always_inline)) ptrdiff_t _fast_elem_stride(int k) const noexcept {
#ifdef F2C_ABI_IFORT
        return _dims()[k].stride_bytes / static_cast<ptrdiff_t>(sizeof(T));
#else
        const ptrdiff_t es = _elem_span();
        if (es == static_cast<ptrdiff_t>(sizeof(T)) || es == 0)
            return _dims()[k].stride;
        return (_dims()[k].stride * es) / static_cast<ptrdiff_t>(sizeof(T));
#endif
    }

    template<typename... Ts, size_t... Is>
    __attribute__((always_inline)) section_view_1d<T, Rank, false> _fast_1d_slice_impl(
        std::index_sequence<Is...>, Ts... args) {
        ptrdiff_t off = 0;
        ptrdiff_t cnt_raw = 0;
        ptrdiff_t st = 1;
        auto step_dim = [&](auto arg, int dim) __attribute__((always_inline)) {
            using AT = std::decay_t<decltype(arg)>;
            if constexpr (std::is_same_v<AT, all_bound>) {
                cnt_raw = _extent(dim);
                st = _fast_elem_stride(dim);
            } else {
                off += (static_cast<ptrdiff_t>(arg) - _lbound(dim)) * _fast_elem_stride(dim);
            }
        };
        int _unused[] = {0, (step_dim(args, static_cast<int>(Is)), 0)...};
        (void)_unused;
        const int cnt = cnt_raw > 0 ? static_cast<int>(cnt_raw) : 0;
        T* p0 = (cnt > 0 && is_allocated()) ? (base() + off) : nullptr;
        return section_view_1d<T, Rank, false>(p0, cnt, static_cast<int>(st));
    }

    template<typename... Ts, int _R = Rank, typename _U = T,
             std::enable_if_t<(_R >= 2) && (static_cast<int>(sizeof...(Ts)) == _R)
                 && _fast_desc_1d_elem_v<_U>
                 && _is_fast_desc_1d_slice<Ts...>::value, int> = 0>
    __attribute__((always_inline)) section_view_1d<T, Rank, false> operator()(Ts... args) {
        return _fast_1d_slice_impl(std::index_sequence_for<Ts...>{}, args...);
    }
    template<typename... Ts, int _R = Rank, typename _U = T,
             std::enable_if_t<(_R >= 2) && (static_cast<int>(sizeof...(Ts)) == _R)
                 && _fast_desc_1d_elem_v<_U>
                 && _is_fast_desc_1d_slice<Ts...>::value, int> = 0>
    __attribute__((always_inline)) section_view_1d<T, Rank, false> operator()(Ts... args) const {
        return const_cast<fortran_array*>(this)->_fast_1d_slice_impl(
            std::index_sequence_for<Ts...>{}, args...);
    }

    template<typename... Ts>
    __attribute__((always_inline)) auto operator()(Ts... args)
        -> std::enable_if_t<(Rank == 0 || static_cast<int>(sizeof...(Ts)) == Rank)
                                && ((std::is_convertible_v<std::decay_t<Ts>, int>
                                     || is_section_tag_v<std::decay_t<Ts>>)
                                    && ...)
                                && (is_section_tag_v<std::decay_t<Ts>> || ...)
                                && !(Rank >= 2 && _fast_desc_1d_elem_v<T>
                                     && _is_fast_desc_1d_slice<std::decay_t<Ts>...>::value),
                            slice_view<_slice_range_count<Ts...>>> {
        return _slice_desc_impl(std::index_sequence_for<Ts...>{}, args...);
    }
    template<typename... Ts>
    __attribute__((always_inline)) auto operator()(Ts... args) const
        -> std::enable_if_t<(Rank == 0 || static_cast<int>(sizeof...(Ts)) == Rank)
                                && ((std::is_convertible_v<std::decay_t<Ts>, int>
                                     || is_section_tag_v<std::decay_t<Ts>>)
                                    && ...)
                                && (is_section_tag_v<std::decay_t<Ts>> || ...)
                                && !(Rank >= 2 && _fast_desc_1d_elem_v<T>
                                     && _is_fast_desc_1d_slice<std::decay_t<Ts>...>::value),
                            slice_view<_slice_range_count<Ts...>>> {
        return const_cast<fortran_array*>(this)->_slice_desc_impl(
            std::index_sequence_for<Ts...>{}, args...);
    }

    template<typename... Args, size_t... Is>
    __attribute__((always_inline)) slice_view<_slice_range_count<Args...>> _slice_desc_impl(
        std::index_sequence<Is...>, Args... args) {
        constexpr int R = _slice_range_count<Args...>;
        int starts[R] = {}, ends[R] = {}, steps[R] = {};
        int dims[R] = {};
        ptrdiff_t base_off = 0;
        int r_idx = 0;
        auto norm = [&](auto arg, int dim) __attribute__((always_inline)) {
            using AT = std::decay_t<decltype(arg)>;
            if constexpr (is_section_tag_v<AT>) {
                // Every tag resolves through the ONE bound authority, which
                // is also what the row/column section API above reads: a
                // brace states its own two ends, an elided one takes the
                // dimension's own bounds, and ``all_bound`` is the whole
                // dimension (F2018 9.5.3.3 R918).
                range r = _sec_arg(dim, arg);
                starts[r_idx] = r.start;
                ends[r_idx]   = r.end;
                steps[r_idx]  = r.step;
                dims[r_idx]   = dim;
                ++r_idx;
            } else {
                // Fixed subscript: fold into the base offset only.
#ifdef F2C_ABI_IFORT
                base_off += (arg - _lbound(dim)) * _dims()[dim].stride_bytes;
#else
                base_off += (arg - _lbound(dim)) * _dims()[dim].stride;
#endif
            }
        };
        int _unused[] = {0, (norm(args, Is), 0)...};
        (void)_unused;
#ifdef F2C_ABI_IFORT
        return slice_view<R>(this, base_off, dims, starts, ends, steps);
#else
        return slice_view<R>(this, base_off * _elem_span(), dims, starts, ends, steps);
#endif
    }

    // ── ALLOCATE / DEALLOCATE on a native-Fortran descriptor ──
    // Generated C++ lowers ``ALLOCATE me(d1, ..., dn)`` (where the defining
    // module stays native Fortran) to ``me.resize(d1, ..., dn)`` and
    // ``DEALLOCATE me`` to ``me.deallocate()``.  The descriptor fields are
    // written to match what the native compiler's own ALLOCATE produces
    // (verified against gfortran 13 / ifx 2021 emitted objects and native
    // ``allocated()`` + element access through the C++-built descriptor):
    //   gfortran : {data; offset; dtype{elem_len,0,rank,type,0}; span;
    //               {stride,1,ubound}[rank]}, dim[0].stride = 1 (column-major)
    //   ifx      : {base_addr; elem_len; 0; flags; rank; type;
    //               {extent,stride_bytes,1}[rank]}
    // Return 0 on success, nonzero on failure — the ``STAT=`` slot of ALLOCATE.

    // Resize: variadic dimension list (any rank up to Rank) — the single
    // implementation replaces per-rank overloads; the runtime rank is the
    // argument count (column-major).
    //
    // The RANK-ERASED form (``Rank == 0``, an assumed-rank dummy) has no
    // template rank to bound the list, so its bound is the standard's maximum
    // rank: ``ALLOCATE(x(d1,...,dn))`` on such a dummy sizes the CALLER's
    // descriptor, whose own rank the statement must match (F2018 9.7.1.2).
    // Without this arm that statement had no candidate at all (measured:
    // gap_dg_select_rank_1's ``allocate(x(1,1))`` inside ``rank (2)``).
    template<typename... D,
             std::enable_if_t<(sizeof...(D) >= 1)
                 && (sizeof...(D) <= (Rank > 0 ? Rank : f2c_max_rank))
                 && (std::is_convertible_v<D, ptrdiff_t> && ...), int> = 0>
    int resize(D... ds) {
        ptrdiff_t dims[sizeof...(D)] = {static_cast<ptrdiff_t>(ds)...};
        return _resize_impl(dims, static_cast<int>(sizeof...(D)));
    }

    // Zero-initialized ALLOCATE (calloc): fused ALLOCATE(a(...)) + a = 0 so
    // large zero-initialized buffers stay demand-paged in the OS (matching
    // gfortran's malloc+memset -> calloc fusion) with 0 page faults for
    // untouched pages.
    template<typename... D,
             std::enable_if_t<(sizeof...(D) >= 1)
                 && (sizeof...(D) <= (Rank > 0 ? Rank : f2c_max_rank))
                 && (std::is_convertible_v<D, ptrdiff_t> && ...), int> = 0>
    int resize_zero(D... ds) {
        ptrdiff_t dims[sizeof...(D)] = {static_cast<ptrdiff_t>(ds)...};
        return _resize_impl(dims, static_cast<int>(sizeof...(D)),
                            static_cast<size_t>(sizeof(T)), true);
    }

    // ALLOCATE of a SCALAR object with no shape.  A scalar ALLOCATABLE of a
    // derived type is represented by this descriptor at rank one (one
    // element), so its ``allocate(obj)`` statement — which states no extent
    // — is the sizing call with the one element the object IS (F2018
    // 9.7.1.2: a scalar has extent one).  Without it the statement had no
    // candidate at all (measured: gap_dg_class_48's ``class(t),
    // allocatable :: a``).
    template<int R = Rank, std::enable_if_t<R == 1, int> = 0>
    int resize() {
        const ptrdiff_t one[1] = {1};
        return _resize_impl(one, 1);
    }

    // ALLOCATE with the element size stated by the caller — the shape comes
    // as a rank-erased list (the ALLOCATABLE assumed-length CHARACTER array
    // dummy's own rank is a template parameter, but its binder holds the
    // descriptor through ``fstrs_view``'s type-erased owning face, where the
    // rank is a run-time number).  See ``_resize_impl(dims, rank, esz)`` for
    // why the element size is not always ``sizeof(T)``.
    int resize_with_elem(const ptrdiff_t* dims, int rank, size_t esz) {
        if (rank < 1 || rank > Rank) return 1;
        return _resize_impl(dims, rank, esz);
    }

    // ALLOCATE me(.., SOURCE=x / MOLD=x): size this descriptor to *a*'s
    // extents.  The member ``f2c::resize_like`` forwards to, declared here
    // because it is the type's own sizing operation; the operand set is any
    // array-shaped type (``f2c::arr``, a section view, a native descriptor),
    // i.e. exactly the ``_has_to_arr`` set the whole-array assignment accepts.
    //
    // The extents come from the operand's MATERIALIZATION — the one hook that
    // set shares — for the same reason ``f2c::arr::resize_like`` does.
    //
    // The materialization is DEDUCED, not declared as ``arr<T, Rank>``: only
    // the SHAPE is asked for here, and the operand's element type need not be
    // this descriptor's.  A deferred-length CHARACTER array allocated with
    // ``ALLOCATE(z, SOURCE=["xyz"])`` takes its element COUNT from a
    // fixed-length source (``arr<fstring<3>, 1>``) while its own element type
    // is ``fstring_dyn`` — there is no conversion between those containers,
    // and none is needed to read ``dims()``.
    template<typename A,
             typename std::enable_if_t<_has_to_arr<std::decay_t<A>>::value, int> = 0>
    int resize_like(const A& a) {
        // Only the EXTENTS are read, so the materialization is left in the
        // operand's own element type (``auto``): forcing it into ``arr<T,Rank>``
        // asked for an element conversion this operation never uses, and the
        // one legal pair of a different element type — an
        // ``ALLOCATE(character(:) :: z, source=[''])`` whose SOURCE elements
        // are fixed-length — had no such conversion (measured:
        // gap_dg_allocate_with_source_32).
        const auto av = a.to_arr();
        static_assert(std::tuple_size<std::decay_t<decltype(av.dims())>>::value
                          == Rank,
                      "ALLOCATE SOURCE=/MOLD= operand must have the object's rank");
        ptrdiff_t dims[Rank];
        for (int k = 0; k < Rank; ++k) dims[k] = av.dims()[k];
        if constexpr (_is_char_marker) {
            size_t w = 0;
            if (av.capacity() > 0) w = _slen(av.data()[0]);
            return _resize_impl(dims, Rank, w);
        }
        return _resize_impl(dims, Rank);
    }

    // ── ALLOCATE(CHARACTER(LEN=<n>) :: A(m)) — set every element's length ──
    // A deferred-length CHARACTER array is allocated with an element length
    // (``allocate(character(len=3) :: vec(2))``); the generated code lowers
    // that to ``vec.resize(2); vec.resize_each(3);``.  ``resize`` sizes the
    // storage, ``resize_each`` applies the run-time length to each element
    // (the element type provides ``resize(n)``, e.g. ``f2c::fstring_dyn``).
    // Mirrors ``arr<T,N>::resize_each`` for the ABI descriptor form, whose
    // element storage is the descriptor's own (``base()``) and whose element
    // count is ``size()``.  The template body is instantiated only where
    // called, so arithmetic element types are unaffected.
    //
    // AN OBJECT WITH NO ELEMENTS STILL HAS A LENGTH.  F2018 9.7.1.2 makes the
    // element length of a deferred-length CHARACTER object a property of the
    // ALLOCATABLE object, established by the ALLOCATE type-spec — it is not a
    // fact about any element.  So when there is nothing to walk, the length is
    // RECORDED in the descriptor's own element-length field instead
    // (``set_elem_len``: ``dtype.elem_len`` + ``span`` for gfortran,
    // ``elem_len`` for ifx) — the same field ``f2c::len`` answers from for a
    // zero-size array and a native caller reads as the element stride.
    //
    // Both halves of "no elements" occur and neither may poke ``base()``:
    // an UNALLOCATED descriptor has a null base while gfortran's all-zero dim
    // pair still answers extent 1 (``ubound - lbound + 1``), and a zero-size
    // ALLOCATE (``allocate(character(n) :: a(0))``) has an allocated block
    // with no element in it.  Walking either one dereferenced a null base —
    // measured: ``gap_dg_deferred_character_8``'s caller-side result buffer,
    // ``resize_each`` on a zero-initialized descriptor, exit 139.
    void resize_each(size_t n) {
        if constexpr (_is_char_marker) {
            // PACKED CHARACTER array: there are no per-element widths to
            // set — the object has ONE length (F2018 9.7.1.2), carried by
            // this descriptor.  The shape was already sized by ``resize``,
            // which could only stride by ``sizeof(fstring<0>)`` (one byte,
            // the marker's C++ footprint); this is the call that knows the
            // real width, so it RE-STRIDES the block to it.  An object with
            // no elements keeps the length in the descriptor alone.
            if (!is_allocated() || size() <= 0) {
                set_elem_len(n);
                return;
            }
            _restripe(n);
            return;
        } else {
            if (!is_allocated() || size() <= 0) {
                set_elem_len(n);
                return;
            }
            T* p = base();
            for (ptrdiff_t i = 0, c = size(); i < c; ++i) p[i].resize(n);
        }
    }

    // Give this descriptor's storage the element stride *esz*, keeping its
    // shape and bounds.  ALLOCATE's storage is uninitialized (F2018
    // 9.7.1.2), so reallocating is the correct operation — nothing is
    // preserved.  ``_resize_impl`` is the one place the descriptor fields
    // (data/offset/stride/lbound and their ifx twins) are written, so the
    // re-strided object is byte-identical to what a direct
    // ``resize_with_elem`` would have produced.
    void _restripe(size_t esz) {
        ptrdiff_t dims[Rank > 0 ? Rank : 1];
        ptrdiff_t lbs[Rank > 0 ? Rank : 1];
        for (int k = 0; k < Rank; ++k) {
            dims[k] = _extent(k);
            lbs[k] = _lbound(k);
        }
        _resize_impl(dims, Rank, esz);
        for (int k = 0; k < Rank; ++k)
            set_lbound(k, static_cast<int>(lbs[k]));
    }

    // ── ALLOCATE(v(lo:hi)) — set one dimension's lower bound ────────
    // ``resize`` sizes the storage and leaves every lower bound at 1;
    // generated code lowers an explicit non-unity bound to
    // ``v.set_lbound(dim, lo)`` (see stmt_hir._bound_stmts).  The bound
    // lives in the descriptor's dim record, and for gfortran it is ALSO
    // folded into ``offset``: native code addresses element (k1..kn) as
    // data[offset + k1*stride0 + ...], so ``offset = -SUM(lbound(k)*stride(k))``
    // (verified against gfortran 13: ALLOCATE(a(-1:2)) sets offset=+1).  A
    // native callee reading this descriptor must see exactly that, so both
    // are written.  ifx keeps the lower bound in dim[k].lower_bound alone.
    //
    // The caller passes the dimension's bound pair (0-based dim, new lbound);
    // the old bound is subtracted out of ``offset`` and the new one added, so
    // repeated or multi-dimensional calls accumulate correctly.
    void set_lbound(int dim_idx, int val) {
        if (dim_idx < 0 || dim_idx >= Rank) return;
        // An EMPTY dimension reports the reference compiler's bounds, LBOUND
        // 1 and UBOUND 0, and stores the declared bound nowhere: the shape
        // has no elements for a bound to describe (F2018 8.5.8.3's MAX rule
        // gives the extent; the bound PAIR of an empty dimension is 1:0).
        // This is the same rule ``arr::set_lbound`` states for the container
        // form — one rule, both representations.  Shifting the pair here
        // made ``ALLOCATE(a(3:0))`` report LBOUND 3 / UBOUND 2, so SHAPE's
        // zero-extent inquiry answered a non-empty range (measured:
        // gap_dg_shape_12's ``lbound(a) /= [1]``).
        if (_extent(dim_idx) <= 0) return;
#ifdef F2C_ABI_IFORT
        // ifx carries the bound in the dim record alone — there is no
        // separate offset field to keep in step.
        dim[dim_idx].lower_bound = val;
#else
        // ``_extent`` IS ``ubound - lbound + 1``, and the extent is what
        // ALLOCATE fixed — so the upper bound has to move by the same delta
        // as the lower one.  Moving ``lbound`` alone changes the extent by
        // the size of the shift: ``ALLOCATE(x(0:9))`` (resize(10) leaves
        // lbound/ubound at 1/10, then set_lbound(0, 0)) would report
        // SIZE(x) == 11 over a 10-element block and the whole-array
        // assignment would write element 11 off the end.
        dim[dim_idx].ubound += val - dim[dim_idx].lbound;
        offset += (dim[dim_idx].lbound - val) * dim[dim_idx].stride;
        dim[dim_idx].lbound = val;
#endif
    }

    // F2018 10.2.2.3 (bounds-remapping-list): ``p(lo1:hi1, ...) => target``.
    // Mirrors ``ptr_array::remap_bounds`` for a native-Fortran pointer array
    // descriptor: the binding has already established the storage base,
    // element length, and leading element step, so this replaces each
    // dimension's lower bound, extent, and column-major stride without
    // changing the descriptor's ABI layout.
    void remap_bounds(std::initializer_list<int> lbs,
                      std::initializer_list<int> ubs) {
        if constexpr (Rank > 0) {
            const ptrdiff_t base_step =
                (_stride_elems(0) != 0) ? _stride_elems(0) : 1;
            auto li = lbs.begin();
            auto ui = ubs.begin();
            ptrdiff_t st = base_step;
#ifdef F2C_ABI_IFORT
            const ptrdiff_t el_len = _elem_span();
            for (int k = 0; k < Rank; ++k) {
                const ptrdiff_t lo = (li != lbs.end()) ? static_cast<ptrdiff_t>(*li++) : 1;
                const ptrdiff_t hi = (ui != ubs.end()) ? static_cast<ptrdiff_t>(*ui++) : lo;
                const ptrdiff_t ext = hi >= lo ? (hi - lo + 1) : 0;
                dim[k].extent = ext;
                dim[k].stride_bytes = st * el_len;
                dim[k].lower_bound = ext > 0 ? lo : 1;
                st *= ext;
            }
#else
            ptrdiff_t offset_base = 0;
            for (int k = 0; k < Rank; ++k) {
                const ptrdiff_t lo = (li != lbs.end()) ? static_cast<ptrdiff_t>(*li++) : 1;
                const ptrdiff_t hi = (ui != ubs.end()) ? static_cast<ptrdiff_t>(*ui++) : lo;
                const ptrdiff_t ext = hi >= lo ? (hi - lo + 1) : 0;
                dim[k].stride = st;
                const ptrdiff_t eff_lo = ext > 0 ? lo : 1;
                dim[k].lbound = eff_lo;
                dim[k].ubound = eff_lo + ext - 1;
                offset_base += st * eff_lo;
                st *= ext;
            }
            offset = -offset_base;
#endif
        } else {
            (void)lbs;
            (void)ubs;
        }
    }

    // DEALLOCATE me → me.deallocate(): release storage and reset to the
    // unallocated state so native ``allocated()`` reports false.  Elements
    // that _resize_impl value-constructed are destroyed first (see
    // _destroy_elems) so their component storage is released, mirroring the
    // native DEALLOCATE's per-element finalization.
    //
    // Returns the Fortran status the DEALLOCATE statement reports through
    // ``STAT=`` (F2018 9.7.3.3): nonzero when the object held no storage to
    // release, which the reference compilers report as 1 — the same answer
    // the pointer containers give (``ptr_array::deallocate`` /
    // ``scalar_ptr::deallocate``).  A void entry point does not compile once
    // the statement assigns its result.
    int deallocate() {
        const bool was = is_allocated();
#ifdef F2C_ABI_IFORT
        if (base_addr) {
            _destroy_elems();
            detail::ifort_free_block(base_addr);
        }
        base_addr = nullptr;
        _flags = 0x40000080;      // unallocated marker (verified native value)
        for (int k = 0; k < Rank; ++k) { dim[k].extent = 0; dim[k].stride_bytes = 0; dim[k].lower_bound = 0; }
#else
        if (data) {
            _destroy_elems();
            std::free(data);
        }
        data = nullptr;
        offset = 0;
        // The RANK is NOT allocation state: DEALLOCATE changes the allocation
        // status (F2018 9.7.3.3), never the rank of the object, and native
        // gfortran keeps the descriptor's rank field across it (measured:
        // ``integer, allocatable :: that(..)`` reports RANK 1 before and
        // after the callee's own DEALLOCATE).  Clearing it here is read by
        // the rank-erased ``rank()`` — the one form whose answer comes from
        // this header field rather than the template parameter — so a
        // SELECT RANK over a dummy that the callee had just deallocated took
        // the RANK DEFAULT branch (measured: gap_dg_PR100103's ``stop 8``).
        dtype.elem_len = 0; dtype.version = 0; dtype.type = 0; dtype.attribute = 0;
        span = 0;
        for (int k = 0; k < Rank; ++k) { dim[k].stride = 0; dim[k].lbound = 0; dim[k].ubound = 0; }
#endif
        return was ? 0 : 1;
    }

    // Single-index access on any rank: 1-based flat access through the
    // descriptor's own stride-0 (the historical dedicated 1-arg overload's
    // semantics) — runtime-internal fill idiom ``result(++out)``.
    //
    // Contiguous fast path (non-arithmetic element types only): a derived-type
    // descriptor whose element span equals sizeof(T) and whose stride-0 is 1
    // addresses element i1 at ``base()[i1 - lb]`` using compile-time sizeof(T)
    // instead of two runtime multiplies on a serial linked-list chain (MYSTRAN
    // esp_ STF3(IS)%COL_2: removing this regresses perf_stf.f +57% and MYSTRAN
    // Raasch hook +3.5% even under -fstrict-aliasing).  For arithmetic T,
    // _elem_span() already folds sizeof(T) when span == sizeof(T), whereas a
    // per-access _contig_fast_ok() branch hurts LICM and codegen across cold
    // calls and tight loops (restricting to !std::is_arithmetic_v<T> improves
    // perf_desc_2d_col_vec3_loop -47.7%, perf_desc_multidim_aliasing_loop
    // -7.6%, NJOY2016 Test76 -1.39s, and MYSTRAN Raasch hook -0.4%).
    __attribute__((always_inline)) bool _contig_fast_ok() const noexcept {
#ifdef F2C_ABI_IFORT
        return static_cast<ptrdiff_t>(elem_len) == static_cast<ptrdiff_t>(sizeof(T))
            && _dims()[0].stride_bytes == static_cast<ptrdiff_t>(sizeof(T));
#else
        return _elem_span() == static_cast<ptrdiff_t>(sizeof(T))
            && _dims()[0].stride == 1;
#endif
    }
    __attribute__((always_inline)) decltype(auto) operator()(int i1) {
        if constexpr (_is_char_marker) {
#ifdef F2C_ABI_IFORT
            return _marker_elem_bytes((i1 - _lbound(0)) * _dims()[0].stride_bytes);
#else
            return _marker_elem_bytes((i1 - _lbound(0)) * _dims()[0].stride * _elem_span());
#endif
        } else {
            if constexpr (!std::is_arithmetic_v<T>) {
                if (_contig_fast_ok()) return base()[i1 - _lbound(0)];
            }
#ifdef F2C_ABI_IFORT
            return *_elem_ptr_bytes_unchecked((i1 - _lbound(0)) * _dims()[0].stride_bytes);
#else
            return *_elem_ptr_bytes_unchecked((i1 - _lbound(0)) * _dims()[0].stride * _elem_span());
#endif
        }
    }
    __attribute__((always_inline)) decltype(auto) operator()(int i1) const {
        if constexpr (_is_char_marker) {
#ifdef F2C_ABI_IFORT
            return _marker_elem_bytes((i1 - _lbound(0)) * _dims()[0].stride_bytes);
#else
            return _marker_elem_bytes((i1 - _lbound(0)) * _dims()[0].stride * _elem_span());
#endif
        } else {
            if constexpr (!std::is_arithmetic_v<T>) {
                if (_contig_fast_ok()) return base()[i1 - _lbound(0)];
            }
#ifdef F2C_ABI_IFORT
            return *_elem_ptr_bytes_unchecked((i1 - _lbound(0)) * _dims()[0].stride_bytes);
#else
            return *_elem_ptr_bytes_unchecked((i1 - _lbound(0)) * _dims()[0].stride * _elem_span());
#endif
        }
    }

    // Fortran-style 1-based element access: one variadic template replaces
    // the per-rank overloads (Fortran allows up to 7 dimensions); the byte
    // offset sums (index - lbound) * stride_bytes over the argument dimensions.
    template<int D, typename A0, typename... An>
    __attribute__((always_inline)) ptrdiff_t _desc_off(A0 a0, An... an) const {
#ifdef F2C_ABI_IFORT
        const ptrdiff_t cur = (static_cast<ptrdiff_t>(a0) - _lbound(D)) * _dims()[D].stride_bytes;
#else
        const ptrdiff_t cur = (static_cast<ptrdiff_t>(a0) - _lbound(D)) * _dims()[D].stride;
#endif
        if constexpr (sizeof...(An) == 0) return cur;
        else return cur + _desc_off<D + 1>(an...);
    }

    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (Rank == 0 || sizeof...(I) == Rank)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) decltype(auto) operator()(I... idx) {
#ifdef F2C_ABI_IFORT
        const ptrdiff_t byte_off = _desc_off<0>(idx...);
#else
        const ptrdiff_t byte_off = _desc_off<0>(idx...) * _elem_span();
#endif
        if constexpr (_is_char_marker) return _marker_elem_bytes(byte_off);
        else return *_elem_ptr_bytes_unchecked(byte_off);
    }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (Rank == 0 || sizeof...(I) == Rank)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) decltype(auto) operator()(I... idx) const {
#ifdef F2C_ABI_IFORT
        const ptrdiff_t byte_off = _desc_off<0>(idx...);
#else
        const ptrdiff_t byte_off = _desc_off<0>(idx...) * _elem_span();
#endif
        if constexpr (_is_char_marker) return _marker_elem_bytes(byte_off);
        else return *_elem_ptr_bytes_unchecked(byte_off);
    }

    // ── Public accessors mirroring f2c::arr's spelling ──────────────
    // Assumed-shape dummy bodies are lowered against the same member names
    // as f2c::arr (extent()/lbound()), so an argument bound to a descriptor
    // view needs these spellings.  ``data()`` cannot be mirrored: the
    // gfortran layout already has a ``data`` FIELD — use base() for the
    // element pointer.
    int extent(int dim) const { return static_cast<int>(_extent(dim)); }
    int lbound(int dim) const { return static_cast<int>(_lbound(dim)); }

    // Flat (0-based, column-major) element access — the runtime's ONE spelling
    // for an ARRAY-SHAPED OPERAND's elements, ``size()`` + ``flat_elem(i)``.
    // It is what write.h's has_size_and_bracket classifies an operand by, what
    // ``f2c::arr`` and this header's own slice_view expose, and therefore the
    // member an intrinsic that walks a whole array reads.  Without it a caller
    // that recognizes array shapes by that contract cannot see this container
    // at all, and a descriptor-bound actual (an ALLOCATABLE local, an
    // assumed-shape dummy, an ALLOCATABLE module array) falls through to the
    // SCALAR path and fails to build.
    //
    // ``data()`` cannot mirror this: the gfortran layout already has a ``data``
    // FIELD, and a bare ``T*`` would be wrong anyway — the descriptor addresses
    // elements through its recorded span (never sizeof(T)), which is the very
    // fact it exists to carry.  Element i therefore goes through ``_elem_ptr``,
    // the SAME flat walk ``fill`` uses, so this accessor and the whole-array
    // assignment cannot disagree about which element index i names.
    decltype(auto) flat_elem(ptrdiff_t i) {
        if constexpr (_is_char_marker) return _marker_elem_bytes(_flat_byte_off(i));
        else return *_flat_elem_ptr(i);
    }
    decltype(auto) flat_elem(ptrdiff_t i) const {
        if constexpr (_is_char_marker) return _marker_elem_bytes(_flat_byte_off(i));
        else return *_flat_elem_ptr(i);
    }

    // A packed CHARACTER element as the (address, length) view every
    // CHARACTER operation in this runtime speaks — the same view
    // ``fstrs_view::operator()`` hands out for a runtime-length element.
    // Declared here and DEFINED in fortran_string.h, where ``fstring_view``
    // is complete (the same arrangement ``bind_to(const fstrs_view&)``
    // uses).  ``flat_off`` is the column-major flat element index;
    // ``_marker_elem_bytes`` accepts a direct byte offset.
    fstring_view _marker_elem(ptrdiff_t flat_off) const;
    fstring_view _marker_elem_bytes(ptrdiff_t byte_off) const;

    // The same element copied into a materialized dynamic string, whose
    // width a fresh value does not have (see ``to_arr``'s marker arm).
    // Declared here, defined in fortran_string.h for the same reason.
    void _copy_marker_elem(fstring_dyn* dst, ptrdiff_t flat_off) const;
    void _copy_marker_elem_bytes(fstring_dyn* dst, ptrdiff_t byte_off) const;

    // ── Row / column sections, mirroring f2c::arr's spelling ────────
    // ``a(i, :)`` on a 2-D array lowers to ``a.row(i)`` (and a partial
    // section to ``a.row(i, tag)``), the same member ``f2c::arr`` provides.
    // A 2-D ALLOCATABLE local is declared as THIS descriptor now, so the
    // spelling must exist here too — the same "one Fortran statement, one C++
    // statement" rule the element accessor and the section accessor already
    // follow.  The bound resolution is the descriptor's OWN (lbound/extent
    // per dimension), never ``f2c::arr``'s, so a non-1 lower bound set by
    // ALLOCATE resolves correctly.
    //
    // The returned proxies are the same ``section_view_1d`` specializations
    // ``f2c::arr`` aliases (``row_proxy``/``col_proxy`` for the whole
    // row/column, ``range_proxy`` for a partial section).  Alias them
    // directly here rather than via ``typename arr<T, Rank>::...``: naming a
    // nested type of ``arr<T, Rank>`` in a member declaration eagerly
    // instantiates ``arr<T, Rank>`` (which evaluates ``sizeof(T)`` and
    // ``std::is_trivially_copyable_v<T>`` for SBO), breaking recursive
    // derived types that hold a self-referential array pointer/allocatable
    // component (F2018 C744) while ``T`` is still incomplete.
    using row_proxy   = section_view_1d<T, Rank, false>;
    using col_proxy   = section_view_1d<T, Rank, true>;
    using range_proxy = section_view_1d<T, Rank, false>;

    template<int M = Rank, std::enable_if_t<M == 2, int> = 0>
    row_proxy row(int i) {
        return row_proxy(
            _elem_ptr_bytes((i - _lbound(0)) * _stride_bytes(0)),
            static_cast<int>(_extent(1)), static_cast<int>(_stride_elems(1)));
    }
    template<int M = Rank, std::enable_if_t<M == 2, int> = 0>
    col_proxy col(int j) {
        return col_proxy(
            _elem_ptr_bytes((j - _lbound(1)) * _stride_bytes(1)),
            static_cast<int>(_extent(0)));
    }
    // Partial row/column section: ``a(i, lo:hi)`` / ``a(lo:hi, j)``.  Shared
    // by the range and open-bound-tag entry points so the two cannot disagree
    // about where the section starts or how many elements it spans.
    range_proxy _row_section(int i, int lo, int hi, int st) {
        const ptrdiff_t cnt = st > 0 ? (hi >= lo ? (hi - lo) / st + 1 : 0)
                            : (st < 0 && lo >= hi ? (lo - hi) / (-st) + 1 : 0);
        T* start = cnt > 0
            ? _elem_ptr_bytes((i - _lbound(0)) * _stride_bytes(0)
                              + (lo - _lbound(1)) * _stride_bytes(1))
            : base();
        return range_proxy(
            start, static_cast<int>(cnt), static_cast<int>(_stride_elems(1)) * st);
    }
    range_proxy _col_section(int j, int lo, int hi, int st) {
        const ptrdiff_t cnt = st > 0 ? (hi >= lo ? (hi - lo) / st + 1 : 0)
                            : (st < 0 && lo >= hi ? (lo - hi) / (-st) + 1 : 0);
        T* start = cnt > 0
            ? _elem_ptr_bytes((j - _lbound(1)) * _stride_bytes(1)
                              + (lo - _lbound(0)) * _stride_bytes(0))
            : base();
        return range_proxy(
            start, static_cast<int>(cnt), static_cast<int>(_stride_elems(0)) * st);
    }
    void _bound_of(const range& r, int, int& lo, int& hi) const {
        lo = r.start; hi = r.end;
    }
    void _bound_of(all_bound, int dim, int& lo, int& hi) const {
        lo = (int)_lbound(dim); hi = (int)(_lbound(dim) + _extent(dim) - 1);
    }
    void _bound_of(upto_bound t, int dim, int& lo, int& hi) const {
        lo = (int)_lbound(dim); hi = t.hi;
    }
    void _bound_of(from_bound t, int dim, int& lo, int& hi) const {
        lo = t.lo; hi = (int)(_lbound(dim) + _extent(dim) - 1);
    }
    template<int M = Rank, std::enable_if_t<M == 2, int> = 0>
    range_proxy row(int i, range r) {
        int lo, hi; _bound_of(r, 1, lo, hi);
        return _row_section(i, lo, hi, r.step);
    }
    template<int M = Rank, typename Tag,
             std::enable_if_t<M == 2
                              && _is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    range_proxy row(int i, Tag t) {
        int lo, hi; _bound_of(t, 1, lo, hi);
        return _row_section(i, lo, hi, 1);
    }
    template<int M = Rank, std::enable_if_t<M == 2, int> = 0>
    range_proxy col(int j, range r) {
        int lo, hi; _bound_of(r, 0, lo, hi);
        return _col_section(j, lo, hi, r.step);
    }
    template<int M = Rank, typename Tag,
             std::enable_if_t<M == 2
                              && _is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    range_proxy col(int j, Tag t) {
        int lo, hi; _bound_of(t, 0, lo, hi);
        return _col_section(j, lo, hi, 1);
    }

private:

    // REBIND this descriptor to *src*'s storage — the descriptor fields are
    // copied wholesale, so afterwards the two denote the same buffer.  This is
    // Fortran POINTER ASSOCIATION (``p => target``), NOT assignment: the
    // pointer is made to refer to the target, no element is copied, and the
    // target keeps ownership.  ``bind_to`` is the only user, which is why the
    // operation has a NAME: a copy-assignment operator spells ``=``, and ``=``
    // between two descriptors is intrinsic assignment (deep copy, below).
    // Collapsing the two was a real defect — ``p => t; p(2) = 99`` stopped
    // reaching ``t``.
    void _rebind_from(const fortran_array& src) {
#ifdef F2C_ABI_IFORT
        base_addr = src.base_addr;
        elem_len = src.elem_len;
        _reserved0 = src._reserved0;
        _flags = src._flags;
        _rank = src._rank;
        _type = src._type;
#else
        data = src.data;
        offset = src.offset;
        dtype = src.dtype;
        span = src.span;
#endif
        for (int k = 0; k < Rank; ++k) dim[k] = src.dim[k];
    }

public:
    // Public pointer-association rebind used by free-function pointer binders
    // (e.g. ptr_array_bind_section).  Separate from operator= (deep copy).
    void rebind_from(const fortran_array& src) { _rebind_from(src); }
private:

    // Deep-copy an operand that was already materialized into a contiguous
    // 1-based ``arr`` (column-major): take its SHAPE, then its element
    // values.  Shape-taking is the allocatable intrinsic-assignment rule —
    // the target takes the expression's shape, reallocating when it differs
    // (or when the target is unallocated) — and this is the single place
    // that rule is applied, so the copy-assignment and the operand
    // assignment cannot drift.
    // Element-wise in the TARGET's element type (see the ``fill`` above for
    // why the source's type is the operand's and where the conversion
    // happens): a whole-array assignment of an array value whose element type
    // differs is a per-element CONVERSION, which is exactly what Fortran's
    // intrinsic assignment states.  Fixing this parameter at ``arr<T, Rank>``
    // refuses such an operand outright — which is the shape a materialized
    // array constructor has when the constructor's own type is not the
    // assignment's (F2018 7.4.4.2 gives ``[1,2,3]`` the ac-values' type).
    bool _this_byte_bounds(std::uintptr_t& lo, std::uintptr_t& hi) const {
        if (!is_allocated()) return false;
        const char* base_b = static_cast<const char*>(_data_ptr());
        if (!base_b) return false;
        const int nr = Rank > 0 ? Rank : rank();
        if (nr <= 0) return false;
        ptrdiff_t min_off = 0;
        ptrdiff_t max_off = 0;
        for (int k = 0; k < nr; ++k) {
            const ptrdiff_t ext = _extent(k);
            if (ext <= 0) return false;
            const ptrdiff_t span = (ext - 1) * _stride_bytes(k);
            if (span >= 0) max_off += span;
            else min_off += span;
        }
        ptrdiff_t elem_b = _elem_span();
        if (elem_b <= 0) elem_b = static_cast<ptrdiff_t>(sizeof(T));
        lo = reinterpret_cast<std::uintptr_t>(base_b + min_off);
        hi = reinterpret_cast<std::uintptr_t>(base_b + max_off + elem_b);
        return true;
    }

    template <typename U, int RS>
    bool _av_overlaps_this(const arr<U, RS>& av) const {
        if (!av._is_view()) return false;
        const int n = av.capacity();
        if (n <= 0 || av.data() == nullptr) return false;
        std::uintptr_t dst_lo = 0, dst_hi = 0;
        if (!_this_byte_bounds(dst_lo, dst_hi)) return false;
        const std::uintptr_t first = reinterpret_cast<std::uintptr_t>(av.data());
        const ptrdiff_t step = av._step != 0 ? static_cast<ptrdiff_t>(av._step) : 1;
        const ptrdiff_t span_bytes = static_cast<ptrdiff_t>(n - 1) * step * static_cast<ptrdiff_t>(sizeof(U));
        const std::uintptr_t last = static_cast<std::uintptr_t>(
            static_cast<std::intptr_t>(first) + span_bytes);
        const std::uintptr_t src_lo = first < last ? first : last;
        const std::uintptr_t src_hi = (first < last ? last : first)
                                    + static_cast<std::uintptr_t>(sizeof(U));
        return dst_lo < src_hi && src_lo < dst_hi;
    }

    template <typename U, int RS>
    static arr<U, RS> _materialize_owned(const arr<U, RS>& av) {
        arr<U, RS> owned(av._dims);
        owned._lb = av._lb;
        const int n = av.capacity();
        const U* src = av.data();
        U* dst = owned.data();
        if (av._step == 1) {
            for (int i = 0; i < n; ++i) dst[i] = src[i];
        } else {
            const ptrdiff_t step = static_cast<ptrdiff_t>(av._step);
            for (int i = 0; i < n; ++i) dst[i] = src[static_cast<ptrdiff_t>(i) * step];
        }
        return owned;
    }

    template <typename U, int RS>
    void _assign_arr(const arr<U, RS>& av) {
        if (_av_overlaps_this(av)) {
            auto owned = _materialize_owned(av);
            _realloc_like(owned);
            _store_arr_values(owned);
            return;
        }
        _realloc_like(av);
        _store_arr_values(av);
    }

    // The VALUE half of the assignment: the target is already shaped, so this
    // writes each element in column-major order, converting to ``T``.  The
    // operand's OWN rank, not this descriptor's: a rank-erased target
    // (``Rank == 0``) has no compile-time rank to match, and the walk itself
    // is linear — every array representation materializes to the same
    // column-major element order.
    template <typename U, int RS>
    void _store_arr_values(const arr<U, RS>& av, bool conform = false) {
        if (_av_overlaps_this(av)) {
            auto owned = _materialize_owned(av);
            _store_arr_values(owned, conform);
            return;
        }
        if constexpr (_is_char_marker) {
            _store_packed_char_values(av, conform);
        } else {
            ptrdiff_t n = size();
            const U* src = av.data();
            // A DEFERRED-length CHARACTER element (``fstring_dyn``) has a
            // RUNTIME width, and intrinsic assignment gives an unallocated
            // allocatable the SOURCE's length type parameter (F2018
            // 10.2.1.3: "the length type parameter ... is taken from the
            // source").  The fresh storage arrives zero wide, whose
            // assignment stores nothing — so each element takes the width of
            // the value it receives first.
            constexpr bool kDynChar = std::is_same_v<T, fstring_dyn>;
            // Element i is ``_flat_elem_ptr(i)``, never ``base()[i]``: this
            // descriptor's strides are the ASSOCIATION's, and a
            // ``from_view`` descriptor over a derived-type COMPONENT steps
            // one element every ``sizeof(t)/sizeof(T)`` of them.  Writing at
            // the raw flat offset clobbered the element's neighbours —
            // measured: gap_dg_subref_array_pointer_2's ``arg = arg - 1``
            // over ``tar1%i`` rewrote ``tar1%r`` and read back the old
            // integers, STOP 6.
            for (ptrdiff_t i = 0; i < n; ++i) {
                T* dst = _flat_elem_ptr(i);
                if constexpr (kDynChar) dst->resize(_slen(src[i]));
                *dst = src[i];
            }
        }
    }

    // PACKED CHARACTER target: the object's element length is ONE value
    // (F2018 9.7.1.2) taken from the source — the value's own length type
    // parameter, which every element of a CHARACTER array shares — and the
    // characters are then copied element by element at that width, padded
    // with blanks / truncated by the conforming assignment (F2018
    // 10.2.1.3).  The shape is already this object's (``_realloc_like``
    // ran), so only the stride can still be wrong: ``resize`` sized it by
    // the marker's one byte.
    template <typename U, int RS>
    void _store_packed_char_values(const arr<U, RS>& av, bool conform = false) {
        const ptrdiff_t n = size();
        // The stride the block CURRENTLY has, read BEFORE the new length is
        // recorded: ``set_elem_len`` overwrites the ifx ``elem_len`` field
        // that ``_elem_span`` answers from, so asking afterwards would claim
        // the block was already restriped.
        const ptrdiff_t cur_span = _elem_span();
        size_t w = 0;
        if (av.capacity() > 0) w = _slen(av.data()[0]);
        // A CONFORMING assignment (``conform``) does NOT re-establish the
        // length: the target keeps its own and the value is padded or
        // truncated to it (F2018 10.2.2 — shapes and lengths must conform;
        // 10.2.1.3's re-establishing rule is stated only for an allocatable
        // VARIABLE, and F2018 11.1.3.2 gives an associate name no ALLOCATABLE
        // attribute however its selector is declared).  Measured against both
        // reference compilers: ``associate (y => x); y = ['abcd']`` on a
        // len-3 ``x`` leaves LEN 3 and the value 'abc'
        // (gap_dg_deferred_character_16/21), where this restriped to 4.
        if (conform && is_allocated()) w = cur_span;
        if (!is_allocated()) {
            ptrdiff_t dims[Rank > 0 ? Rank : 1];
            for (int k = 0; k < Rank; ++k) dims[k] = _extent(k);
            _resize_impl(dims, Rank, w);
        } else if (cur_span != static_cast<ptrdiff_t>(w)) {
            _restripe(w);
        } else {
            set_elem_len(w);
        }
        char* dstb = static_cast<char*>(_data_ptr());
        const U* src = av.data();
        const ptrdiff_t m = n < static_cast<ptrdiff_t>(av.capacity())
            ? n : static_cast<ptrdiff_t>(av.capacity());
        for (ptrdiff_t i = 0; i < m; ++i) {
            const char* s = _sptr(src[i]);
            const size_t sl = _slen(src[i]);
            const size_t cp = sl < w ? sl : w;
            // The element's own byte offset, through the descriptor's strides.
            char* dstb_i = dstb + _flat_byte_off(i);
            if (cp) std::memcpy(dstb_i, s, cp);
            for (size_t j = cp; j < w; ++j) dstb_i[j] = ' ';
        }
    }

    // ``_assign_arr`` where the SHAPE comes from a DIFFERENT operand than the
    // values: an intrinsic assignment takes the source's bounds (10.2.1.3),
    // and the materialized value ``to_arr()`` hands back is 1-based, so a
    // source whose own bounds are not 1 needs its shape read from ITSELF.
    template <typename SrcShape, typename U, int RS>
    void _assign_arr_like(const SrcShape& shape, const arr<U, RS>& av) {
        if (_av_overlaps_this(av)) {
            auto owned = _materialize_owned(av);
            _realloc_like(shape);
            _store_arr_values(owned);
            return;
        }
        _realloc_like(shape);
        _store_arr_values(av);
    }

public:
    // INTRINSIC ASSIGNMENT TO AN ALLOCATABLE **COMPONENT** (F2018 10.2.1.3
    // p2), which is a different rule from the one a whole allocatable
    // VARIABLE takes above: the component is DEALLOCATED unconditionally and
    // re-allocated "with the same bounds" as the corresponding component of
    // expr — a conformable assignment does NOT keep the old bounds.
    // ``_realloc_like`` applies the variable's rule (reallocate only when the
    // extents differ), so the structure constructor — whose body IS this
    // rule, one statement per component (F2018 7.4.4.1 + C.10.3) — calls this
    // entry point instead of ``operator=``.
    //
    // Measured: gap_dg_alloc_comp_bounds_1 rebuilds ``x`` from
    // ``struct(ia(:))`` with ``x%ib`` allocated ``-1:2``; gfortran answers
    // ``1:4`` (the value's bounds) and the extents alone could not tell the
    // two assignments apart.
    template <typename A,
              typename std::enable_if_t<_has_to_arr<std::decay_t<A>>::value,
                                        int> = 0>
    fortran_array& assign_component(const A& other) {
        // An IDENTITY assignment (``y = y``) must not deallocate anything
        // (F2018 10.2.1.3 p2 is stated for a distinct expr; gfortran's own
        // test asserts it) — the unconditional re-allocation below would
        // free the very storage being copied.  An UNALLOCATED source leaves
        // the component unallocated (same paragraph: step 2 happens only "if
        // the component of the value of expr is allocated"), and there is no
        // value to materialize.
        if constexpr (std::is_base_of_v<fortran_array, std::decay_t<A>>) {
            if (static_cast<const void*>(&other)
                    == static_cast<const void*>(this)) return *this;
            if (!other.is_allocated()) { deallocate(); return *this; }
        }
        auto av = other.to_arr();
        if (_av_overlaps_this(av)) {
            auto owned = _materialize_owned(av);
            _realloc_from(other);
            _store_arr_values(owned);
            return *this;
        }
        _realloc_from(other);
        _store_arr_values(av);
        return *this;
    }
    template <typename U>
    fortran_array& assign_component(const arr<U, Rank>& other) {
        if (_av_overlaps_this(other)) {
            auto owned = _materialize_owned(other);
            _realloc_from(owned);
            _store_arr_values(owned);
            return *this;
        }
        _realloc_from(other);
        _assign_arr(other);
        return *this;
    }
    // The structure-constructor NULL() case, in its ``assign_component``
    // spelling.  The same statement ``operator=(null_ptr_t)`` above answers
    // for a whole ALLOCATABLE variable is reached here as a COMPONENT
    // initializer, and the constructor's body calls this entry point for
    // every component (F2018 10.2.1.3 p2).  Without the arm the call had no
    // candidate at all — the two ``_has_to_arr`` overloads above require an
    // array operand — so the constructor itself failed to compile
    // (measured: gap_dg_transfer_null_1's ``vehicle_t1(NULL())``,
    // "no matching function for call to
    // 'fortran_array<int, 1>::assign_component(f2c::null_ptr_t&)'").
    //
    // The state it states is the one ``operator=`` documents: NULL() denotes
    // a disassociated pointer (F2018 16.9.141), so the component holds NO
    // storage — deallocated, never a value broadcast to every element.
    fortran_array& assign_component(null_ptr_t) {
        deallocate();
        return *this;
    }
private:
    // Re-allocate this descriptor with the operand's extents AND bounds,
    // unconditionally — the component rule's shape half.  Extents and bounds
    // are read from the operand's own metadata (`extent`/`lbound`), so a
    // section or descriptor operand is asked the same question a
    // container is.
    template <typename S, typename = void>
    struct _has_static_f2c_rank : std::false_type {};
    template <typename S>
    struct _has_static_f2c_rank<S, std::void_t<decltype(S::_f2c_rank)>> : std::true_type {};

    template <typename S>
    static auto _src_rank_impl(const S& s, int) -> decltype(static_cast<int>(s.rank())) {
        if constexpr (_has_static_f2c_rank<S>::value) {
            if constexpr (S::_f2c_rank > 0) return static_cast<int>(S::_f2c_rank);
        }
        return static_cast<int>(s.rank());
    }
    template <typename S>
    static auto _src_rank_impl(const S& /*s*/, long) -> decltype(static_cast<int>(S::_f2c_rank)) {
        return static_cast<int>(S::_f2c_rank);
    }
    template <typename S>
    static int _src_rank_impl(const S& s, ...) {
        return static_cast<int>(s.dims().size());
    }

    template <typename Src>
    void _realloc_from(const Src& other) {
        int _r = Rank;
        if constexpr (Rank <= 0) _r = _src_rank_impl(other, 0);
        ptrdiff_t dims[f2c_max_rank]{};
        ptrdiff_t lbs[f2c_max_rank]{};
        for (int k = 0; k < _r && k < f2c_max_rank; ++k) {
            dims[k] = other.extent(k);
            lbs[k] = other.lbound(k);
        }
        _resize_impl(dims, _r);
        for (int k = 0; k < _r && k < f2c_max_rank; ++k) set_lbound(k, static_cast<int>(lbs[k]));
    }

public:

    // Make this descriptor's shape match *other* (same rank, so the extents
    // map dimension-for-dimension), reusing the storage when it already has
    // exactly that shape.
    //
    // F2018 10.2.1.3 p3: an ALLOCATED allocatable variable is DEALLOCATED
    // only "if it has a shape that differs from the shape of expr", and only
    // a variable that is then unallocated takes the expression's bounds.  A
    // variable's SHAPE is its extents (F2018 7.4.2.2 — lower bounds are not
    // part of it), so a conformable assignment writes in place and KEEPS the
    // target's own bounds even when the expression's differ:
    // ``allocate(a(7:9))`` then ``a = reshape(b, [size(b)])`` leaves
    // ``lbound(a) == 7`` (measured: gap_dg_realloc_on_assign_11's STOP 1).
    // Comparing the bounds here re-based a conformable target on every
    // assignment — the reallocation the standard forbids.
    //
    // An ALLOCATABLE COMPONENT follows a different rule (§10.2.1.3 p2: it is
    // ALWAYS deallocated and re-allocated "with the same bounds" as the
    // component of expr), which is ``assign_component`` below — the two
    // cannot share this test.
    template <typename Src>
    void _realloc_like(const Src& other) {
        const int _r = Rank > 0 ? Rank : _src_rank_impl(other, 0);
        bool same = is_allocated() && (Rank > 0 || rank() == _r);
        for (int k = 0; same && k < _r; ++k)
            same = _extent(k) == other.extent(k);
        if (same) return;
        ptrdiff_t dims[f2c_max_rank]{};
        ptrdiff_t lbs[f2c_max_rank]{};
        for (int k = 0; k < _r && k < f2c_max_rank; ++k) {
            dims[k] = other.extent(k);
            lbs[k] = other.lbound(k);
        }
        _resize_impl(dims, _r);
        for (int k = 0; k < _r && k < f2c_max_rank; ++k) set_lbound(k, static_cast<int>(lbs[k]));
    }

    // Pair of _resize_impl's element construction: destroy every element
    // before the block is freed, releasing component storage (f2c::arr
    // members, etc.) exactly as the native DEALLOCATE finalizes each
    // element.  A no-op for trivially destructible element types.  Elements
    // are addressed byte-offset off the descriptor span (_elem_ptr), never
    // sizeof(T) pointer arithmetic — a derived type whose native span
    // differs from sizeof(T) must still hit each element.
    void _destroy_elems() {
        if constexpr (!std::is_trivially_destructible_v<T>) {
            ptrdiff_t n = size();
            for (ptrdiff_t i = 0; i < n; ++i) _elem_ptr(i)->~T();
        }
    }

    // Shared ALLOCATE implementation: allocate Rank-dim column-major storage
    // of extents *dims*, then write every descriptor field exactly as the
    // native compiler's ALLOCATE would.  Returns 0 on success, 1 on failure
    // (the ``STAT=`` slot of ALLOCATE).
    int _resize_impl(const ptrdiff_t* dims, int rank) {
        return _resize_impl(dims, rank, static_cast<size_t>(sizeof(T)));
    }

    // The same ALLOCATE with the ELEMENT SIZE stated by the caller.
    //
    // ``sizeof(T)`` is the element size for every ordinary element type, but
    // the CHARACTER marker ``T = fstring<0>`` is the one type whose C++
    // footprint is NOT its element size: its whole meaning is "a CHARACTER
    // whose length is a run-time value", and that length lives in the
    // descriptor's own ``elem_len``/``span`` field (``set_elem_len`` —
    // written by the ABI binding of an assumed-length CHARACTER array dummy,
    // ``as_char_array``).  Sizing the block by ``sizeof(fstring<0>)`` (one
    // byte) would under-allocate every element past the first, so an ALLOCATE
    // through such a descriptor passes the recorded element size in.
    //
    // Only the owning face of ``fstrs_view`` (fortran_string.h) calls this;
    // every other ALLOCATE goes through the one-argument form above and is
    // byte-identical to what it was.
    int _resize_impl(const ptrdiff_t* dims, int rank, size_t esz, bool zero_init = false) {
        // ALLOCATE of an object that is ALREADY ALLOCATED is an error
        // condition (F2018 7.5.6.3): under a STAT= statement it is REPORTED
        // and NOTHING ELSE CHANGES — the descriptor keeps its data pointer,
        // its bounds and its elements, so the variable the caller holds is
        // left exactly as it was.  This is one of the entry points behind
        // ``resize``/``resize_like``/``resize_with_elem``, so the rule is
        // decided once for the descriptor form; ``arr::resize`` is the
        // equivalent single point for the container form.  The allocated test
        // is the descriptor's own (``data`` for gfortran, ``base_addr`` for
        // ifx) — the same one ``allocated(fortran_array)`` below makes.  See
        // ``alloc_stat_scope`` (array_v2.h) for how the ALLOCATE statement's
        // STAT= reaches here.
        if (alloc_stat_has_stat && is_allocated())
            return alloc_stat_already_allocated;
        // A NEGATIVE extent is a constraint violation (F2018 9.7.1.2), which
        // the reference compiler accepts as a ZERO-SIZE allocation: measured
        // on gfortran 15.2 with this project's flags, ``allocate(mm(-2),
        // stat=st)`` answers st=0, ALLOCATED() true and SIZE() 0 — the same
        // object a zero extent produces.  Returning an error here instead
        // left the descriptor in its PREVIOUS state, so the caller's next
        // whole-array assignment wrote through a stale shape and the fixture
        // crashed (gap_dg_zero_sized_3).  The extent is therefore clamped,
        // not rejected: the shape recorded in the dim records is the one the
        // native compiler records too.
        // How many dim records this descriptor has, and how many of them this
        // allocation WRITES.
        //
        // A fixed-rank descriptor records ``Rank`` of them and the two counts
        // are the same.  The RANK-ERASED form (``Rank == 0``, an assumed-rank
        // dummy ``x(..)``) has no compile-time count at all: it addresses the
        // CALLER's descriptor through ``_dims()``, so what it may write is the
        // rank the statement allocates — and F2018 9.7.1.2 requires exactly
        // that ("the rank of the allocate-object shall be the same as the rank
        // of its shape"), so ``rank`` IS the caller's own rank.  The buffer
        // the clamp below reads is sized for the standard's maximum rank
        // (``f2c_max_rank``), which bounds every legal shape.
        constexpr int _rec_max = Rank > 0 ? Rank : f2c_max_rank;
        const int _nrec = Rank > 0 ? Rank : rank;
        ptrdiff_t cdims[_rec_max];
        const int ncd = rank < _rec_max ? rank : _rec_max;
        for (int k = 0; k < ncd; ++k) cdims[k] = dims[k] > 0 ? dims[k] : 0;
        dims = cdims;
        ptrdiff_t total = 1;
        for (int k = 0; k < rank; ++k) total *= dims[k];
        // A zero-size ALLOCATE (e.g. ALLOCATE(a(0))) is legal Fortran: it
        // succeeds (STAT=0) and leaves the array ALLOCATED with SIZE()==0
        // (native gfortran writes data!=null, offset=-1, dim[0]={1,1,0} for
        // a(0) — verified against gfortran 13).  malloc(0) may return null,
        // which native ALLOCATED() would read as "not allocated", so always
        // materialize at least one byte.
        size_t bytes = static_cast<size_t>(total) * esz;
        if (bytes == 0) bytes = esz ? esz : sizeof(T);
        // Release the block this descriptor already owns before replacing it,
        // exactly as a re-ALLOCATE of an allocated variable does.  Without
        // this, every resize that CHANGES the size leaked the old block —
        // reachable from a reallocating intrinsic assignment (``a = b`` with
        // a different shape).  An ALLOCATE on an already-allocated array never
        // gets here: with STAT= the error condition above returns first, and
        // without STAT= the re-ALLOCATE is an error the standard does not
        // define.  ``deallocate`` is idempotent (it no-ops on a null data
        // pointer) and leaves the descriptor unallocated, which the field
        // writes below then overwrite.
        deallocate();
#ifdef F2C_ABI_IFORT
        void* mem = zero_init ? detail::ifort_calloc_block(bytes)
                              : detail::ifort_alloc_block(bytes);
#else
        void* mem = zero_init ? std::calloc(1, bytes)
                              : std::malloc(bytes);
#endif
        if (!mem) return 1;
        // Fortran ALLOCATE of a derived-type/CHARACTER array default-
        // constructs every element, so each element's ALLOCATABLE/POINTER
        // component descriptor is left in the UNALLOCATED state (native
        // gfortran writes data=NULL into every component).  std::malloc
        // leaves the reused heap block's dirty bytes; a garbage non-NULL
        // component pointer makes native ALLOCATED() report TRUE and a
        // later DEALLOCATE free() garbage — SIGSEGV
        // (gap_derived_alloc_component_uninit: the 1320-byte EIG_PARAMS
        // block is larger than glibc's 1032-byte tcache limit, so the
        // smallbin path reuses the dirty block verbatim).  Value-init the
        // elements: zeroes POD components (fortran_array descriptor fields)
        // and default-constructs f2c::arr members — the same unallocated
        // state native code produces.  Intrinsic element values (including
        // COMPLEX f2c_c8 / f2c_c16, for which std::is_arithmetic_v is false)
        // are undefined by Fortran (F2018 19.6.6), so intrinsic numeric types
        // keep malloc's untouched pages without faulting virtual memory.
        if constexpr (!std::is_arithmetic_v<T>
                      && !std::is_same_v<T, f2c_c8>
                      && !std::is_same_v<T, f2c_c16>) {
            if (esz == sizeof(T)) {
                T* first = static_cast<T*>(mem);
                for (ptrdiff_t i = 0; i < total; ++i)
                    ::new (static_cast<void*>(first + i)) T();
            }
        }
#ifdef F2C_ABI_IFORT
        base_addr = mem;
        elem_len = esz;
        _reserved0 = 0;
        _flags = 0x40000085;              // allocated marker (type-independent)
        _rank = rank;
        _type = 0;                        // ifx leaves this slot unused
        for (int k = 0; k < _nrec; ++k) {
            _dims()[k].extent = (k < rank) ? dims[k] : 0;
            ptrdiff_t stride_elems = 1;
            for (int j = 0; j < k; ++j) stride_elems *= dims[j];
            _dims()[k].stride_bytes = stride_elems * static_cast<ptrdiff_t>(esz);
            _dims()[k].lower_bound = 1;
        }
#else
        data = mem;
        dtype.elem_len = esz;
        dtype.version = 0;
        dtype.rank = static_cast<signed char>(rank);
        dtype.type = static_cast<signed char>(_dtype_type_code());
        dtype.attribute = 0;
        span = static_cast<ptrdiff_t>(esz);
        // gfortran convention: data points at the first element and the
        // descriptor offset is the negative of SUM(lbound(k)*stride(k)) over
        // the allocated dimensions — native gfortran addresses element
        // (k1..kn) as data[offset + k1*stride0 + ... + kn*stride(n-1)], so
        // the lower bounds are folded into offset and data[offset + flat] is
        // the first element (verified against gfortran 13 emitted code:
        // ALLOCATE(a(4)) sets offset=-1, ALLOCATE(g(3,2)) -4,
        // ALLOCATE(g(2,3,4)) -9, ALLOCATE(a(-1:2)) +1).  With the default
        // lbound == 1 this is offset = -(1 + e0 + e0*e1 + ...) over the rank
        // extents; the earlier -(total-1) formula coincided with the true
        // value only for shapes like 2x2 where 1+e0+... == total-1 and
        // shifted every other descriptor — the rank-1 descriptor-diff bug
        // (and the historical grid(1,1)=40 bug, when offset was 0, are the
        // same class: a native reader always sees data[offset + flat]).
        ptrdiff_t offset_base = 0;
        for (int k = 0; k < _nrec; ++k) {
            _dims()[k].stride = (k == 0) ? 1
                : _dims()[k - 1].stride * ((k - 1 < rank) ? dims[k - 1] : 1);
            _dims()[k].lbound = 1;
            _dims()[k].ubound = (k < rank) ? dims[k] : 0;
            if (k < rank) offset_base += _dims()[k].stride;  // lbound == 1
        }
        offset = -offset_base;
#endif
        return 0;
    }
};

// ── Contiguous ALLOCATABLE descriptor mirror (F2018 8.5.7) ──────────
// Fortran guarantees every ALLOCATABLE array is simply contiguous: dim 0
// always has element stride 1 and, for intrinsic arithmetic element types,
// byte span == sizeof(T).  Inheriting from fortran_array<T, Rank> with ZERO
// extra members preserves identical sizeof, alignof, standard-layout ABI,
// and standard C++ implicit derived-to-base conversion to
// ``fortran_array<T, Rank>&`` with zero strict-aliasing UB, while letting
// GCC/Clang eliminate the runtime _elem_span() branch and dim-0 stride
// multiply on every element access and 1-D slice.
template<typename T, int Rank = 1>
struct fortran_array_alloc : fortran_array<T, Rank> {
    using Base = fortran_array<T, Rank>;
    using value_type = typename Base::value_type;
    static constexpr int _f2c_rank = Rank;
    static constexpr bool _is_char_marker = Base::_is_char_marker;
    static constexpr bool _alloc_fast_arith =
        !std::is_void_v<T> && !_is_char_marker && std::is_arithmetic_v<T>;

    fortran_array_alloc() = default;
    fortran_array_alloc(const fortran_array_alloc&) = default;
    fortran_array_alloc& operator=(const fortran_array_alloc& other) {
        Base::operator=(other);
        return *this;
    }
    using Base::operator=;
    using Base::operator();

    __attribute__((always_inline)) constexpr bool contiguous() const noexcept { return true; }

    __attribute__((always_inline)) ptrdiff_t _elem_span() const noexcept {
        if constexpr (_alloc_fast_arith) return static_cast<ptrdiff_t>(sizeof(T));
        else return Base::_elem_span();
    }

    __attribute__((always_inline)) ptrdiff_t _fast_elem_stride(int k) const noexcept {
        if constexpr (_alloc_fast_arith) {
            if (k == 0) return 1;
#ifdef F2C_ABI_IFORT
            return this->_dims()[k].stride_bytes / static_cast<ptrdiff_t>(sizeof(T));
#else
            return this->_dims()[k].stride;
#endif
        } else {
            return Base::_fast_elem_stride(k);
        }
    }

    __attribute__((always_inline)) decltype(auto) operator()(int i1) {
        if constexpr (_alloc_fast_arith) {
            return this->base()[static_cast<ptrdiff_t>(i1) - this->_lbound(0)];
        } else {
            return Base::operator()(i1);
        }
    }
    __attribute__((always_inline)) decltype(auto) operator()(int i1) const {
        if constexpr (_alloc_fast_arith) {
            return this->base()[static_cast<ptrdiff_t>(i1) - this->_lbound(0)];
        } else {
            return Base::operator()(i1);
        }
    }

    template<int D, typename A0, typename... An>
    __attribute__((always_inline)) ptrdiff_t _desc_off_alloc(A0 a0, An... an) const noexcept {
#ifdef F2C_ABI_IFORT
        const ptrdiff_t cur = (D == 0)
            ? (static_cast<ptrdiff_t>(a0) - this->_lbound(0)) * static_cast<ptrdiff_t>(sizeof(T))
            : (static_cast<ptrdiff_t>(a0) - this->_lbound(D)) * this->_dims()[D].stride_bytes;
#else
        const ptrdiff_t cur = (D == 0)
            ? (static_cast<ptrdiff_t>(a0) - this->_lbound(0))
            : (static_cast<ptrdiff_t>(a0) - this->_lbound(D)) * this->_dims()[D].stride;
#endif
        if constexpr (sizeof...(An) == 0) return cur;
        else return cur + _desc_off_alloc<D + 1>(an...);
    }

    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (Rank == 0 || sizeof...(I) == Rank)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) decltype(auto) operator()(I... idx) {
        if constexpr (_alloc_fast_arith) {
#ifdef F2C_ABI_IFORT
            return *this->_elem_ptr_bytes_unchecked(_desc_off_alloc<0>(idx...));
#else
            return this->base()[_desc_off_alloc<0>(idx...)];
#endif
        } else {
            return Base::operator()(idx...);
        }
    }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (Rank == 0 || sizeof...(I) == Rank)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) decltype(auto) operator()(I... idx) const {
        if constexpr (_alloc_fast_arith) {
#ifdef F2C_ABI_IFORT
            return *this->_elem_ptr_bytes_unchecked(_desc_off_alloc<0>(idx...));
#else
            return this->base()[_desc_off_alloc<0>(idx...)];
#endif
        } else {
            return Base::operator()(idx...);
        }
    }

    template<bool IsContig, typename... Ts, size_t... Is>
    __attribute__((always_inline)) section_view_1d<T, Rank, IsContig> _fast_1d_slice_alloc_impl(
        std::index_sequence<Is...>, Ts... args) {
        ptrdiff_t off = 0;
        ptrdiff_t cnt_raw = 0;
        ptrdiff_t st = 1;
        auto step_dim = [&](auto arg, int dim) __attribute__((always_inline)) {
            using AT = std::decay_t<decltype(arg)>;
            if constexpr (std::is_same_v<AT, all_bound>) {
                cnt_raw = this->_extent(dim);
                if constexpr (!IsContig) st = _fast_elem_stride(dim);
            } else {
                off += (static_cast<ptrdiff_t>(arg) - this->_lbound(dim)) * _fast_elem_stride(dim);
            }
        };
        int _unused[] = {0, (step_dim(args, static_cast<int>(Is)), 0)...};
        (void)_unused;
        const int cnt = cnt_raw > 0 ? static_cast<int>(cnt_raw) : 0;
        T* p0 = (cnt > 0 && this->is_allocated()) ? (this->base() + off) : nullptr;
        if constexpr (IsContig) {
            return section_view_1d<T, Rank, true>(p0, cnt);
        } else {
            return section_view_1d<T, Rank, false>(p0, cnt, static_cast<int>(st));
        }
    }

    // Specialized dim-0 all_bound slice on contiguous ALLOCATABLE descriptor:
    // strictly more specialized than (Ts...) so overload resolution picks it
    // cleanly over Base::operator()(Ts...) and returns Contiguous=true.
    template<typename... Rest, int _R = Rank, typename _U = T,
             std::enable_if_t<(_R >= 2) && (static_cast<int>(sizeof...(Rest)) + 1 == _R)
                 && _fast_desc_1d_elem_v<_U>
                 && (std::is_convertible_v<std::decay_t<Rest>, int> && ...), int> = 0>
    __attribute__((always_inline))
    section_view_1d<T, Rank, true> operator()(all_bound a0, Rest... rest) {
        return _fast_1d_slice_alloc_impl<true>(
            std::make_index_sequence<sizeof...(Rest) + 1>{}, a0, rest...);
    }
    template<typename... Rest, int _R = Rank, typename _U = T,
             std::enable_if_t<(_R >= 2) && (static_cast<int>(sizeof...(Rest)) + 1 == _R)
                 && _fast_desc_1d_elem_v<_U>
                 && (std::is_convertible_v<std::decay_t<Rest>, int> && ...), int> = 0>
    __attribute__((always_inline))
    section_view_1d<T, Rank, true> operator()(all_bound a0, Rest... rest) const {
        return const_cast<fortran_array_alloc*>(this)->template _fast_1d_slice_alloc_impl<true>(
            std::make_index_sequence<sizeof...(Rest) + 1>{}, a0, rest...);
    }

    template<typename... Ts, int _R = Rank, typename _U = T,
             std::enable_if_t<(_R >= 2) && (static_cast<int>(sizeof...(Ts)) == _R)
                 && _fast_desc_1d_elem_v<_U>
                 && _is_fast_desc_1d_slice<Ts...>::value, int> = 0>
    __attribute__((always_inline))
    section_view_1d<T, Rank, false> operator()(Ts... args) {
        return _fast_1d_slice_alloc_impl<false>(std::index_sequence_for<Ts...>{}, args...);
    }
    template<typename... Ts, int _R = Rank, typename _U = T,
             std::enable_if_t<(_R >= 2) && (static_cast<int>(sizeof...(Ts)) == _R)
                 && _fast_desc_1d_elem_v<_U>
                 && _is_fast_desc_1d_slice<Ts...>::value, int> = 0>
    __attribute__((always_inline))
    section_view_1d<T, Rank, false> operator()(Ts... args) const {
        return const_cast<fortran_array_alloc*>(this)->template _fast_1d_slice_alloc_impl<false>(
            std::index_sequence_for<Ts...>{}, args...);
    }
};

// Borrow a dense descriptor or own a temporary for a strided descriptor.
// The caller schedules copy-back immediately after the call.
template <typename Descriptor>
class contiguous_descriptor_arg {
    using T = typename Descriptor::value_type;
    static constexpr int rank = Descriptor::_f2c_rank;
    static_assert(rank > 0, "packing requires a fixed-rank descriptor");

    const Descriptor* source_ = nullptr;
    Descriptor packed_{};

    contiguous_descriptor_arg() = default;

    static void copy_elements(Descriptor& dst, const Descriptor& src) {
        const ptrdiff_t n = src.size();
        for (ptrdiff_t i = 0; i < n; ++i) {
            if constexpr (Descriptor::_is_char_marker) {
                auto from = src.flat_elem(i);
                auto to = dst.flat_elem(i);
                if (from.size() > 0) std::memcpy(to.data(), from.data(), from.size());
            } else if constexpr (std::is_trivially_copyable_v<T>) {
                // A write-only destination may define just part of the
                // buffer. Transfer its bytes without reading a T value.
                std::memcpy(std::addressof(dst.flat_elem(i)),
                            std::addressof(src.flat_elem(i)), sizeof(T));
            } else {
                dst.flat_elem(i) = src.flat_elem(i);
            }
        }
    }

public:
    contiguous_descriptor_arg(const void* source, bool copy_in)
        : contiguous_descriptor_arg() {
        source_ = static_cast<const Descriptor*>(source);
        if (!source_ || !source_->is_allocated() || source_->contiguous()) return;

        ptrdiff_t extents[rank];
        const auto elem_size = Descriptor::_is_char_marker
            ? static_cast<size_t>(source_->elem_len_bytes()) : sizeof(T);
        for (int dim = 0; dim < rank; ++dim) extents[dim] = source_->extent(dim);
        if (packed_.resize_with_elem(extents, rank, elem_size) != 0)
            throw std::bad_alloc();
        if (copy_in) copy_elements(packed_, *source_);
    }

    ~contiguous_descriptor_arg() {
        if (packed_.base()) packed_.deallocate();
    }
    contiguous_descriptor_arg(const contiguous_descriptor_arg&) = delete;
    contiguous_descriptor_arg& operator=(const contiguous_descriptor_arg&) = delete;

    void* argument() {
        if (packed_.base()) return &packed_;
        return const_cast<Descriptor*>(source_);
    }

    void copy_back() {
        if (packed_.base()) copy_elements(*const_cast<Descriptor*>(source_), packed_);
    }
};

// ── A POINTER ARRAY associated with a DESCRIPTOR section ──
// ``p => a(lo:hi)`` where ``a`` is an assumed-shape / ALLOCATABLE dummy
// lowers its target to that array's own ``slice_view`` (the descriptor
// section), not to an ``f2c::arr`` section — so the container's
// ``arr``-overload of ``ptr_array_bind_section`` is not a candidate at all
// ("no matching function", measured: gap_dg_pointer_remapping_9).
//
// The association's own bounds are 1 in every dimension (F2018 9.7.1.1: a
// section's bounds are its own, not the parent's), and its storage is the
// parent array's — which is exactly what makes the association legal.
//
// A STEPPED section is a legal target too (F2018 9.7.1 R927: ``p => a(1:9:2)``
// is the standard's own example), so nothing is refused here.  The pointer
// records one ELEMENT STEP per dimension, which is the only spelling that can
// express ``c => b(::1,::2)`` (dimension 0 dense, dimension 1 two columns
// apart) — a single flat stride cannot.  ``ptr_array::elem_stride(d)`` and
// ``ptr_array::contiguous()`` read those recorded steps, so a later
// ``is_contiguous(c)`` and every element access answer for the SECTION.
// Measured before this: the section was materialized first, so the pointer
// designated a dense copy and ``fail_ar (c, .false.)`` saw .true.
// (gap_dg_is_contiguous_2, STOP 15.)
//
// The second parameter is spelled through the view's OWN ``value_type`` and
// ``_f2c_rank`` rather than a nested-name form: ``slice_view`` is a member
// template of ``fortran_array``, so a nested-name parameter is a NON-DEDUCED
// context and the call could not resolve at all.  Those two names alone are
// NOT enough to identify a descriptor section, though: ``arr<T,1>``'s
// ``slice_proxy`` states both as well, and with them this overload became an
// exact match beside array_v2.h's dedicated ``slice_proxy`` overload — an
// ambiguity for every ``p => a(lo:hi)`` (measured: gap_dg_is_contiguous_4).
// The constraint that actually distinguishes the two is the descriptor the
// view walks (``_arr``), which only a ``fortran_array`` section has.
// ── Lazy element-wise leaf for fortran_array<T, Rank> ─────────────────
// Self-contained value leaf (holds base pointer, dimensions, and byte strides
// by value — never a pointer to the descriptor object) so whole-array
// expressions like ``a = a + s * b`` or ``z = z - w * u`` over allocatable or
// assumed-shape descriptors evaluate in a single fused loop without
// allocating temporary arrays.
template <typename T, int R>
struct _ew_fa {
    using _f2c_ew_tag = void;
    using value_type = T;
    static constexpr int _f2c_rank = R;
    const T* _p0 = nullptr;
    std::ptrdiff_t _stride0 = 1;
    int _cnt = 0;
    bool _ln = true;
    std::array<int, R> _dims{};
    std::array<std::ptrdiff_t, R> _bstrides{};
    __attribute__((always_inline)) bool _lin() const { return _ln; }
    __attribute__((always_inline)) bool _unit() const {
        if constexpr (R >= 2) return _ln;
        else return _ln && _stride0 == 1;
    }
    __attribute__((always_inline)) int _n() const { return _cnt; }
    __attribute__((always_inline)) int size() const { return _cnt; }
    __attribute__((always_inline)) int _parent_extent(int d) const {
        return (d >= 0 && d < R) ? _dims[d] : 0;
    }
    __attribute__((always_inline)) bool _can_at2(int c0, int c1) const {
        if constexpr (R == 2) return _p0 != nullptr && _dims[0] == c0 && _dims[1] == c1;
        else { (void)c0; (void)c1; return false; }
    }
    __attribute__((always_inline)) T _at(int i) const {
        if constexpr (R >= 2) return _p0[i];
        else return _stride0 == 1 ? _p0[i] : _p0[static_cast<std::ptrdiff_t>(i) * _stride0];
    }
    __attribute__((always_inline)) T _at_u(int i) const { return _p0[i]; }
    __attribute__((always_inline)) T _at2(int i0, int i1) const {
        if (_ln) {
            return _p0[static_cast<std::ptrdiff_t>(i0)
                     + static_cast<std::ptrdiff_t>(i1) * static_cast<std::ptrdiff_t>(_dims[0])];
        }
        const std::ptrdiff_t boff =
            static_cast<std::ptrdiff_t>(i0) * _bstrides[0]
          + static_cast<std::ptrdiff_t>(i1) * _bstrides[1];
        return *reinterpret_cast<const T*>(
            reinterpret_cast<const char*>(_p0) + boff);
    }
    __attribute__((always_inline)) T _atg(int i) const {
        if (_ln) return _at(i);
        std::ptrdiff_t boff = 0;
        int rem = i;
        for (int k = 0; k < R; ++k) {
            const int d = _dims[k];
            const int coord = d > 0 ? (rem % d) : 0;
            if (d > 0) rem /= d;
            boff += static_cast<std::ptrdiff_t>(coord) * _bstrides[k];
        }
        return *reinterpret_cast<const T*>(
            reinterpret_cast<const char*>(_p0) + boff);
    }
    __attribute__((always_inline)) T flat_elem(int i) const {
        return _ln ? _at(i) : _atg(i);
    }
    __attribute__((always_inline)) T operator()(int i) const { return flat_elem(i - 1); }
    __attribute__((always_inline)) bool _clash(
        std::uintptr_t lo, std::uintptr_t hi,
        std::uintptr_t base, std::ptrdiff_t stride) const {
        if (_cnt <= 0 || !_p0) return false;
        if (_ln) {
            const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_p0);
            const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(
                _p0 + static_cast<std::ptrdiff_t>(_cnt - 1) * _stride0);
            const std::uintptr_t l = a < b ? a : b;
            const std::uintptr_t h = (a < b ? b : a)
                                   + static_cast<std::uintptr_t>(sizeof(T) - 1);
            if (h < lo || l > hi) return false;
            if (a == base && _stride0 == stride) return false;
            return true;
        }
        std::ptrdiff_t omin = 0, omax = 0;
        for (int k = 0; k < R; ++k) {
            if (_dims[k] > 1) {
                const std::ptrdiff_t span =
                    static_cast<std::ptrdiff_t>(_dims[k] - 1) * _bstrides[k];
                if (span < 0) omin += span;
                else omax += span;
            }
        }
        const std::uintptr_t l = reinterpret_cast<std::uintptr_t>(
            reinterpret_cast<const char*>(_p0) + omin);
        const std::uintptr_t h = reinterpret_cast<std::uintptr_t>(
            reinterpret_cast<const char*>(_p0) + omax)
            + static_cast<std::uintptr_t>(sizeof(T) - 1);
        return !(h < lo || l > hi);
    }
    __attribute__((always_inline)) bool _clash2d(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        int c0, int s0, int c1, int s1) const {
        if (_cnt <= 0 || !_p0) return false;
        if (_ln) {
            const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_p0);
            const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(
                _p0 + static_cast<std::ptrdiff_t>(_cnt - 1) * _stride0);
            const std::uintptr_t l = a < b ? a : b;
            const std::uintptr_t h = (a < b ? b : a)
                                   + static_cast<std::uintptr_t>(sizeof(T) - 1);
            if (h < lo || l > hi) return false;
            if constexpr (R == 2) {
                if (a == base && _dims[0] == c0 && _dims[1] == c1
                    && s0 == 1 && s1 == _dims[0])
                    return false;
            }
            return true;
        }
        std::ptrdiff_t omin = 0, omax = 0;
        for (int k = 0; k < R; ++k) {
            if (_dims[k] > 1) {
                const std::ptrdiff_t span =
                    static_cast<std::ptrdiff_t>(_dims[k] - 1) * _bstrides[k];
                if (span < 0) omin += span;
                else omax += span;
            }
        }
        const std::uintptr_t l = reinterpret_cast<std::uintptr_t>(
            reinterpret_cast<const char*>(_p0) + omin);
        const std::uintptr_t h = reinterpret_cast<std::uintptr_t>(
            reinterpret_cast<const char*>(_p0) + omax)
            + static_cast<std::uintptr_t>(sizeof(T) - 1);
        if (h < lo || l > hi) return false;
        if constexpr (R == 2) {
            if (reinterpret_cast<std::uintptr_t>(_p0) == base
                && _dims[0] == c0 && _dims[1] == c1
                && _bstrides[0] == static_cast<std::ptrdiff_t>(s0) * static_cast<std::ptrdiff_t>(sizeof(T))
                && _bstrides[1] == static_cast<std::ptrdiff_t>(s1) * static_cast<std::ptrdiff_t>(sizeof(T)))
                return false;
        } else {
            (void)base; (void)c0; (void)s0; (void)c1; (void)s1;
        }
        return true;
    }
    arr<T, R> to_arr() const {
        arr<T, R> r(typename arr<T, R>::_uninit_tag{}, _dims);
        T* o = r.data();
        if (_ln) {
            if (_stride0 == 1) { for (int i = 0; i < _cnt; ++i) o[i] = _p0[i]; }
            else               { for (int i = 0; i < _cnt; ++i) o[i] = _at(i); }
        } else {
            for (int i = 0; i < _cnt; ++i) o[i] = _atg(i);
        }
        return r;
    }
    template<int SR = R>
    arr<T, SR> to_arr_ranked() const {
        if constexpr (SR == R) {
            return to_arr();
        } else {
            std::array<int, SR> d{};
            for (int k = 0; k < SR; ++k) d[k] = k < R ? _dims[k] : 1;
            arr<T, SR> r(typename arr<T, SR>::_uninit_tag{}, d);
            T* o = r.data();
            const int m = _cnt < r.capacity() ? _cnt : r.capacity();
            if (_ln && _stride0 == 1) { for (int i = 0; i < m; ++i) o[i] = _p0[i]; }
            else if (_ln)             { for (int i = 0; i < m; ++i) o[i] = _at(i); }
            else                      { for (int i = 0; i < m; ++i) o[i] = _atg(i); }
            return r;
        }
    }
    operator arr<T, R>() const { return to_arr(); }
};

template <typename T, int R>
struct _ew_kind<_ew_fa<T, R>> { static constexpr int value = 1; };

template <typename T, int R>
struct array_traits<_ew_fa<T, R>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = R;
    static constexpr int static_result_rank = R;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = true;
    static int runtime_rank(const _ew_fa<T, R>&) { return R; }
    static std::size_t size(const _ew_fa<T, R>& a) {
        return a._cnt > 0 ? static_cast<std::size_t>(a._cnt) : 0;
    }
    static std::ptrdiff_t extent(const _ew_fa<T, R>& a, int d) {
        return (d >= 0 && d < R) ? static_cast<std::ptrdiff_t>(a._dims[d]) : 0;
    }
    static std::ptrdiff_t lbound(const _ew_fa<T, R>&, int) { return 1; }
    static bool runtime_contiguous(const _ew_fa<T, R>& a) { return a._ln && a._stride0 == 1; }
    static T flat_elem(const _ew_fa<T, R>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<T, 1> copy_owned_flat(const _ew_fa<T, R>& a) {
        arr<T, 1> r(typename arr<T, 1>::_uninit_tag{}, std::array<int, 1>{a._cnt});
        T* o = r.data();
        if (a._ln && a._stride0 == 1) { for (int i = 0; i < a._cnt; ++i) o[i] = a._p0[i]; }
        else if (a._ln)               { for (int i = 0; i < a._cnt; ++i) o[i] = a._at(i); }
        else                          { for (int i = 0; i < a._cnt; ++i) o[i] = a._atg(i); }
        return r;
    }
};

template <typename T, int Rank>
template <typename U, std::enable_if_t<(Rank > 0) && _is_ew_elem_v<U>, int>>
__attribute__((always_inline)) inline _ew_fa<T, Rank> fortran_array<T, Rank>::_ew_leaf() const {
    _ew_fa<T, Rank> leaf{};
    if (!is_allocated()) return leaf;
    ptrdiff_t tot = 1;
    for (int k = 0; k < Rank; ++k) {
        const ptrdiff_t e = _extent(k);
        leaf._dims[k] = static_cast<int>(e > 0 ? e : 0);
        leaf._bstrides[k] = _stride_bytes(k);
        tot *= leaf._dims[k];
    }
    leaf._cnt = static_cast<int>(tot);
    leaf._p0 = reinterpret_cast<const T*>(_data_ptr());
    const ptrdiff_t es = _elem_span();
    if (contiguous() && es == static_cast<ptrdiff_t>(sizeof(T))) {
        leaf._ln = true;
        leaf._stride0 = 1;
    } else if constexpr (Rank == 1) {
        if (es == static_cast<ptrdiff_t>(sizeof(T))
            && (leaf._bstrides[0] % static_cast<ptrdiff_t>(sizeof(T)) == 0)) {
            leaf._ln = true;
            leaf._stride0 = leaf._bstrides[0] / static_cast<ptrdiff_t>(sizeof(T));
        } else {
            leaf._ln = false;
            leaf._stride0 = 1;
        }
    } else {
        leaf._ln = false;
        leaf._stride0 = 1;
    }
    return leaf;
}

template <int PtrRank, typename SV, typename = decltype(std::declval<SV&>()._arr)>
__attribute__((always_inline))
inline void ptr_array_bind_section(ptr_array<typename SV::value_type, PtrRank>& p,
                                   const SV& s) {
    using T = typename SV::value_type;
    constexpr int R = SV::_f2c_rank;
    static_assert(R > 0, "a section view states its rank");
    (void)sizeof(T);
    std::size_t total = 1;
    ptrdiff_t steps[R];
    bool is_contig = true;
    ptrdiff_t run = 1;
    p.ndim_ = (R <= 7 ? R : 0);
    for (int k = 0; k < R && k < 7; ++k) {
        const ptrdiff_t e = s.assoc_extent(k);
        const ptrdiff_t st = s.assoc_step(k);
        p.ext_[k] = static_cast<int>(e);
        p.lbs_[k] = 1;
        steps[k] = st;
        if (e <= 0) {
            total = 0;
            is_contig = false;
        } else {
            total *= static_cast<std::size_t>(e);
            if (st != run) is_contig = false;
            run *= e;
        }
    }
    p.data_ = const_cast<T*>(total > 0 ? s.assoc_base_nonempty() : s.assoc_base());
    p.size_ = total;
    p.owns_ = false;
    // A SECTION is an ASSOCIATION — see the arr overload in array_v2.h.
    p.assoc_ = true;
    // The FLAT stride stays 1: a section's own elements are addressed through
    // the recorded per-dimension steps below, and ``stride_`` is the FLAT
    // scale only a dense or rank-1-stepped association uses.
    p.stride_ = 1;
    p.lb_ = 1;
    if (is_contig) {
        for (int k = 0; k < 7; ++k) p.steps_[k] = 0;
    } else {
        for (int k = 0; k < R && k < 7; ++k)
            p.steps_[k] = static_cast<int>(steps[k]);
        for (int k = R; k < 7; ++k) p.steps_[k] = 0;
    }
}

// Mirror of ptr_array_bind_section (array_v2.h) for a native-Fortran pointer
// array descriptor component (``p => a(lo:hi:st)`` or ``p => a(:, k)``).
template<typename T, int ParentRank, bool Contiguous>
inline fortran_array<T, 1> section_view_1d<T, ParentRank, Contiguous>::to_descriptor() const {
    ptrdiff_t extents[1] = {static_cast<ptrdiff_t>(this->_count)};
    ptrdiff_t lbs[1] = {1};
    ptrdiff_t steps[1] = {static_cast<ptrdiff_t>(this->_step())};
    return fortran_array<T, 1>::from_strides(this->_start, extents, lbs, steps);
}

template <typename T, int N, int PR, bool C>
inline void ptr_array_bind_section(
        fortran_array<T, N>& p, section_view_1d<T, PR, C> target) {
    ptrdiff_t extents[N];
    ptrdiff_t lbs[N];
    ptrdiff_t steps[N];
    const ptrdiff_t base_step = static_cast<ptrdiff_t>(target._step());
    ptrdiff_t run = base_step;
    for (int k = 0; k < N; ++k) {
        extents[k] = (k == 0) ? static_cast<ptrdiff_t>(target._count) : 1;
        lbs[k] = 1;
        steps[k] = run;
        run *= extents[k];
    }
    p.rebind_from(fortran_array<T, N>::from_strides(
        target._start, extents, lbs, steps));
}

template <typename T, int N>
inline void ptr_array_bind_section(
        fortran_array<T, N>& p, const arr<T, N>& target) {
    ptrdiff_t extents[N];
    ptrdiff_t lbs[N];
    for (int k = 0; k < N; ++k) {
        extents[k] = static_cast<ptrdiff_t>(target.extent(k));
        lbs[k] = 1;
    }
    p.rebind_from(fortran_array<T, N>::from_contiguous(
        const_cast<T*>(target.data()), extents, lbs));
}

// Mirror of ptr_array_bind_section for a native-Fortran pointer array
// descriptor bound to a descriptor slice_view (including rank remapping
// where N != SV::_f2c_rank, e.g. obj%view(0:m, 1:n) => obj%mem(1:len)).
// SFINAE matches the ptr_array overload above: only slice_view carries _arr.
template <int N, typename SV,
          typename = decltype(std::declval<SV&>()._arr)>
inline void ptr_array_bind_section(
        fortran_array<typename SV::value_type, N>& p, SV s) {
    using T = typename SV::value_type;
    constexpr int R = SV::_f2c_rank;
    static_assert(R > 0, "a section view states its rank");
    static_assert(N > 0, "a section target binds an array descriptor");
    if constexpr (N == R) {
        p.rebind_from(s.to_descriptor());
    } else {
        ptrdiff_t extents[N];
        ptrdiff_t lbs[N];
        ptrdiff_t steps[N];
        const ptrdiff_t base_step = (R == 1) ? s.assoc_step(0) : 1;
        ptrdiff_t run = base_step;
        for (int k = 0; k < N; ++k) {
            extents[k] = (k == 0) ? s.size() : 1;
            lbs[k] = 1;
            steps[k] = run;
            run *= extents[k];
        }
        const ptrdiff_t sp = s.assoc_elem_span();
        p.rebind_from(fortran_array<T, N>::from_strides(
            s.assoc_base(), extents, lbs, steps, static_cast<size_t>(sp)));
    }
}

// ── DOT_PRODUCT over a native-Fortran descriptor slice view ──
// A slice of a deferred-shape array (a(i,:) → slice_view) is a writeable
// view, not an f2c::arr, so the generic f2c::dot_product(const arr<T,N>&, ...)
// overload does not match.  Flatten each view through to_arr() (column-major
// element order — the same order the arr overload iterates) and accumulate
// the element-wise products: identical Fortran semantics.  SFINAE-bound to
// types exposing value_type + to_arr() (i.e. slice_view), so the arr overload
// stays unambiguous.
inline f2c_c8 _desc_dot_lhs(f2c_c8 v) { return {v.r, -v.i}; }
inline f2c_c16 _desc_dot_lhs(f2c_c16 v) { return {v.r, -v.i}; }
template <typename T> inline T _desc_dot_lhs(T v) { return v; }

template <typename SV, std::enable_if_t<!is_f2c_array_v<SV>, int> = 0>
inline typename SV::value_type dot_product(const SV& a, const SV& b) {
    using T = typename SV::value_type;
    auto av = a.to_arr();
    auto bv = b.to_arr();
    int n = av.capacity() < bv.capacity() ? av.capacity() : bv.capacity();
    if constexpr (is_logical_elem<T>::value) {
        // F2018 16.9.68: with LOGICAL operands the result is the OR of
        // ``a(i) .AND. b(i)`` over all i — a LOGICAL reduction, so the
        // arithmetic ``sum of products`` below does not apply (and does not
        // compile: LOGICAL has no multiply).
        for (int i = 0; i < n; ++i)
            if (static_cast<bool>(av.data()[i])
                    && static_cast<bool>(bv.data()[i]))
                return T(F2C_LOGICAL_TRUE_4);
        return T(0);
    } else {
        T s = 0;
        for (int i = 0; i < n; ++i) s += _desc_dot_lhs(av.data()[i]) * bv.data()[i];
        return s;
    }
}

// ── ALLOCATED intrinsic for a native-Fortran array descriptor ──
// A descriptor is allocated exactly when its data pointer is non-null — the
// state native ALLOCATE writes and DEALLOCATE resets (see deallocate()).
template<typename T, int Rank>
inline f2c_l4 allocated(const fortran_array<T, Rank>& a) {
    return f2c_l4(a.is_allocated() ? F2C_LOGICAL_TRUE_4 : 0);
}

// F2018 15.5.2.12: an optional dummy argument that is neither ALLOCATABLE
// nor POINTER is NOT present when associated with an unallocated allocatable
// or disassociated pointer actual argument.  In mixed builds gfortran passes
// a non-null descriptor with a null data pointer; ifort passes nullptr.
template<typename Desc>
inline bool desc_present(const void* p) {
    return p != nullptr && static_cast<const Desc*>(p)->is_allocated();
}

// ── ASSOCIATED intrinsic for a native-Fortran pointer array descriptor ──
// Shares the unified target-probe protocol in intrinsics.h (included before
// this header by common.h) with ptr_array<T, Rank>.
template<typename T, int Rank>
inline f2c_l4 associated(const fortran_array<T, Rank>& p) {
    return f2c_l4(p.is_associated() ? F2C_LOGICAL_TRUE_4 : 0);
}

template<typename T, int Rank, typename A,
         typename = decltype(_array_elems<A>::get(std::declval<const A&>()))>
inline f2c_l4 associated(const fortran_array<T, Rank>& p, const A& target) {
    // F2018 16.9.160 case (ii): with TARGET present, a zero-sized or
    // disassociated pointer (or disassociated pointer target) answers FALSE.
    if (!p.is_associated() || p.is_empty()) return f2c_l4(0);
    if (!_assoc_target_associated(target)) return f2c_l4(0);
    const void* pt = p._data_ptr();
    if constexpr (fortran_array<T, Rank>::_is_char_marker) {
        if (p.elem_len_bytes() == 0) return f2c_l4(0);
    }
    const void* tt = _array_elems<A>::get(target);
    if (pt != tt) return f2c_l4(0);
    return f2c_l4(_ptr_assoc_matches_shape_and_stride(p, target)
                      ? F2C_LOGICAL_TRUE_4 : 0);
}

// ── SIZE intrinsic for a native-Fortran array descriptor ──
// Mirror of f2c::size(const arr<T, N>&, int) in array_intrinsics_v2.h (audit
// 3.14/3.14a: mirror every operation on BOTH array types).  A deferred-shape
// array's extents exist only at runtime, in the descriptor's own dimension
// entries — SIZE(ARR) is the total element count, SIZE(ARR, DIM=k) the extent
// of the k-th dimension (DIM is 1-based in Fortran, the extent lookup is
// 0-based, matching the arr overload's dim-1 indexing).
template<typename R = f2c_i4, typename T, int Rank>
inline R size(const fortran_array<T, Rank>& a, int dim = 0) {
    return dim > 0 ? static_cast<R>(a._extent(dim - 1))
                   : static_cast<R>(a.size());
}
template<typename R = f2c_i4, typename T, int Rank>
inline R size(const fortran_array_alloc<T, Rank>& a, int dim = 0) {
    return size<R>(static_cast<const fortran_array<T, Rank>&>(a), dim);
}

// ── The rank-1 array-KIND intrinsics over a native array descriptor ──
// Mirrors of the ``array_like_rank1`` family in array_intrinsics_v2.h — SUM /
// PRODUCT / MAXVAL / MINVAL / MAXLOC / MINLOC / DOT_PRODUCT (audit 3.14/3.14a:
// mirror every operation on BOTH array types).
//
// These are what make such an intrinsic work on an ASSUMED-SHAPE dummy at
// all.  A ``v(:)`` dummy binds as this descriptor, so
//
//     INTEGER, INTENT(IN) :: v(:)
//     s = SUM(v)
//
// emits ``f2c::sum(v)`` — and no overload accepted ``fortran_array``, whose
// element pointer is ``base()`` (``data()`` cannot be mirrored: the gfortran
// layout already has a ``data`` FIELD) and whose element count is ``size()``
// rather than the ``capacity()`` the v2 accept asks for.  The omission was
// invisible only because every such intrinsic was reached through a NAME the
// caller declared itself, which is always an ``f2c::arr``; an array-VALUED
// actual, which Fortran associates with an assumed-shape dummy through a
// temporary (F2018 15.5.5.2), is the first shape to reach the DESCRIPTOR side.
//
// Each body mirrors its v2 counterpart element for element, in the same
// column-major linear order (so the two cannot disagree on the semantics they
// share), and reads the element count from ``size()`` exactly as the v2
// counterparts read ``capacity()``.
// HUGE over a descriptor operand: the ELEMENT TYPE's largest value, which is
// what the inquiry asks (F2018 16.9.97 — the argument's value is not used,
// only its type).  Without this overload ``huge(a)`` bound the SCALAR form
// with ``T`` deduced as the descriptor itself and returned a copy of the
// array, so ``-huge(a) - 1`` became a whole-array expression (measured:
// gap_dg_maxlocval_1's ``maxval(a,dim=1) /= -huge(a)-1``).
template <typename T, int Rank>
inline T huge(const fortran_array<T, Rank>&) {
    return std::numeric_limits<T>::max();
}

template <typename T, int Rank>
inline bool _is_dense_unit_span(const fortran_array<T, Rank>& a) {
    return a.contiguous() && a.elem_len_bytes() == static_cast<ptrdiff_t>(sizeof(T));
}

template <typename T, int Rank,
          typename = std::enable_if_t<(std::is_arithmetic_v<T> && !std::is_same_v<T, bool>)
                                      || std::is_same_v<T, f2c_c8>
                                      || std::is_same_v<T, f2c_c16>>>
inline T sum(const fortran_array<T, Rank>& a) {
    T s = T(0);
    const ptrdiff_t n = a.size();
    if (_is_dense_unit_span(a)) {
        const T* d = a.base();
        for (ptrdiff_t i = 0; i < n; ++i) s += d[i];
    } else {
        for (ptrdiff_t i = 0; i < n; ++i) s += a.flat_elem(i);
    }
    return s;
}

template <typename T, int Rank,
          typename = std::enable_if_t<(std::is_arithmetic_v<T> && !std::is_same_v<T, bool>)
                                      || std::is_same_v<T, f2c_c8>
                                      || std::is_same_v<T, f2c_c16>>>
inline T product(const fortran_array<T, Rank>& a) {
    T p = T(1);
    const ptrdiff_t n = a.size();
    if (_is_dense_unit_span(a)) {
        const T* d = a.base();
        for (ptrdiff_t i = 0; i < n; ++i) p *= d[i];
    } else {
        for (ptrdiff_t i = 0; i < n; ++i) p *= a.flat_elem(i);
    }
    return p;
}

template <typename T, int Rank,
          typename = std::enable_if_t<!std::is_same_v<T, f2c_c8>
                                      && !std::is_same_v<T, f2c_c16>>>
inline T maxval(const fortran_array<T, Rank>& a) {
    // Empty array: the reduction's IDENTITY, read from the one authority the
    // v2 counterparts read (``reduce_ident_maxval``).  Spelling it here as
    // ``-numeric_limits<T>::max()`` made the mirror differ from the v2 form
    // by exactly one for the signed integers — ``-HUGE`` where two's
    // complement's lowest value is ``-HUGE-1``, which the standard states
    // and gfortran answers (measured: gap_dg_maxlocval_1's ``maxval`` over a
    // zero-extent array).
    const ptrdiff_t n = a.size();
    if (n <= 0) return reduce_ident_maxval<T>();
    if (_is_dense_unit_span(a)) {
        const T* d = a.base();
        T m = d[0];
        for (ptrdiff_t i = 1; i < n; ++i) if (reduce_gt(d[i], m)) m = d[i];
        return m;
    }
    T m = a.flat_elem(0);
    for (ptrdiff_t i = 1; i < n; ++i) {
        const T v = a.flat_elem(i);
        if (reduce_gt(v, m)) m = v;
    }
    return m;
}

template <typename T, int Rank,
          typename = std::enable_if_t<!std::is_same_v<T, f2c_c8>
                                      && !std::is_same_v<T, f2c_c16>>>
inline T minval(const fortran_array<T, Rank>& a) {
    const ptrdiff_t n = a.size();
    if (n <= 0) return reduce_ident_minval<T>();
    if (_is_dense_unit_span(a)) {
        const T* d = a.base();
        T m = d[0];
        for (ptrdiff_t i = 1; i < n; ++i) if (reduce_lt(d[i], m)) m = d[i];
        return m;
    }
    T m = a.flat_elem(0);
    for (ptrdiff_t i = 1; i < n; ++i) {
        const T v = a.flat_elem(i);
        if (reduce_lt(v, m)) m = v;
    }
    return m;
}

// MAXLOC / MINLOC carry ``dim`` for the same reason their v2 counterparts do:
// the lowering emits ``MAXLOC(WORK(l:u), 1)`` positionally, so without the
// parameter the call does not compile.  The DIM forms themselves are declared
// in array_intrinsics_v2.h beside the rest of the standard's argument list
// (ARRAY[, DIM][, MASK]); what stays here is the whole-array form, which has
// no DIM to name.  Keeping a defaulted ``dim`` here as well would give
// ``MAXLOC(A, 1)`` two equally good candidates with identical parameter lists
// — an ambiguity rather than a preference — so the parameter is gone, and the
// DIM form now returns ARRAY's shape with that dimension removed instead of
// silently ignoring DIM the way a rank-1-only body must.
//
// The whole-array form's result is the flat POSITION only for a rank-one
// ARRAY: 16.9.123 makes it a rank-one integer array of size RANK(ARRAY) holding
// the SUBSCRIPTS, which is why the result type — and the body — turn on the
// rank.  Measured on gfortran 15.2 (and ifort 2021.4): the maximum of a 3x3
// sitting at (1,3) is (/1, 3/), where the flat position is 7.
template <typename R = f2c_i4, typename T, int Rank,
          typename = std::enable_if_t<!std::is_same_v<T, f2c_c8>
                                      && !std::is_same_v<T, f2c_c16>
                                      && !is_f2c_logical<T>::value>>
inline arr<R, 1>
maxloc(const fortran_array<T, Rank>& a) {
    // DIM absent: the result is ALWAYS the rank-one subscript vector
    // (16.9.123), size RANK(ARRAY) — one element for a rank-one operand.
    // Answering a bare R there made `ALLOCATABLE :: r(:) ; r = MAXLOC(a)`
    // assign a scalar to an unallocated descriptor (a null-base write).
    if constexpr (Rank == 1) {
        const ptrdiff_t n = a.size();
        if (n <= 0) return _index_vector<R>(R(0));  // nothing maximal
        int idx = 0;
        if (_is_dense_unit_span(a)) {
            const T* d = a.base();
            for (ptrdiff_t i = 1; i < n; ++i) if (reduce_gt(d[i], d[idx])) idx = (int)i;
        } else {
            T best = a.flat_elem(0);
            for (ptrdiff_t i = 1; i < n; ++i) {
                const T v = a.flat_elem(i);
                if (reduce_gt(v, best)) {
                    best = v;
                    idx = (int)i;
                }
            }
        }
        return _index_vector<R>(static_cast<R>(idx + 1));
    } else {
        return reduce_extreme_subscripts<R>(
            a, [](T x, T y) { return reduce_gt(x, y); },
            [](int) { return true; });
    }
}

template <typename R = f2c_i4, typename T, int Rank,
          typename = std::enable_if_t<!std::is_same_v<T, f2c_c8>
                                      && !std::is_same_v<T, f2c_c16>
                                      && !is_f2c_logical<T>::value>>
inline arr<R, 1>
minloc(const fortran_array<T, Rank>& a) {
    if constexpr (Rank == 1) {
        const ptrdiff_t n = a.size();
        if (n <= 0) return _index_vector<R>(R(0));
        int idx = 0;
        if (_is_dense_unit_span(a)) {
            const T* d = a.base();
            for (ptrdiff_t i = 1; i < n; ++i) if (reduce_lt(d[i], d[idx])) idx = (int)i;
        } else {
            T best = a.flat_elem(0);
            for (ptrdiff_t i = 1; i < n; ++i) {
                const T v = a.flat_elem(i);
                if (reduce_lt(v, best)) {
                    best = v;
                    idx = (int)i;
                }
            }
        }
        return _index_vector<R>(static_cast<R>(idx + 1));
    } else {
        return reduce_extreme_subscripts<R>(
            a, [](T x, T y) { return reduce_lt(x, y); },
            [](int) { return true; });
    }
}

template <typename T, int Rank>
inline T dot_product(const fortran_array<T, Rank>& a,
                     const fortran_array<T, Rank>& b) {
    const ptrdiff_t n = a.size() < b.size() ? a.size() : b.size();
    const bool dense = _is_dense_unit_span(a) && _is_dense_unit_span(b);
    if constexpr (is_logical_elem<T>::value) {
        if (dense) {
            const T* x = a.base();
            const T* y = b.base();
            for (ptrdiff_t i = 0; i < n; ++i)
                if (static_cast<bool>(x[i]) && static_cast<bool>(y[i]))
                    return T(F2C_LOGICAL_TRUE_4);
        } else {
            for (ptrdiff_t i = 0; i < n; ++i)
                if (static_cast<bool>(a.flat_elem(i)) && static_cast<bool>(b.flat_elem(i)))
                    return T(F2C_LOGICAL_TRUE_4);
        }
        return T(0);
    } else {
        T s = T(0);
        if (dense) {
            const T* x = a.base();
            const T* y = b.base();
            for (ptrdiff_t i = 0; i < n; ++i) s += _desc_dot_lhs(x[i]) * y[i];
        } else {
            for (ptrdiff_t i = 0; i < n; ++i)
                s += _desc_dot_lhs(a.flat_elem(i)) * b.flat_elem(i);
        }
        return s;
    }
}

// ── An implied-DO as an ARRAY VALUE ─────────────────────────────
// The counterpart, for the ASSUMED-SHAPE ABI, of ``arr::operator=(implied_do)``
// in array_v2.h.  ``operator=`` needs a destination whose shape is already
// known; a call argument has none, and the flattened length of a generator
// (nested implied-DOs and tuple bodies included) is not known before walking
// it.  So the walk happens ONCE — through the same ``for_each`` every other
// consumer uses, so a descending ``I=5,1,-1`` fills in the same order — and
// the result is handed to ``arr``, the container the constructor spelling of
// an array value is also materialized into.
//
// Walking once is not an optimization: an ac-value may call a function, and a
// second pass to count would invoke it twice where Fortran invokes it once.
template <typename Func, typename R>
inline arr<implied_leaf_t<typename implied_do<Func, R>::value_type>, 1>
to_array(const implied_do<Func, R>& ido) {
    using T = implied_leaf_t<typename implied_do<Func, R>::value_type>;
    std::vector<T> buf;
    ido.for_each([&](auto&& v) { buf.push_back(static_cast<T>(v)); });
    arr<T, 1> r(static_cast<int>(buf.size()));
    std::copy(buf.begin(), buf.end(), r.data());
    return r;
}

// ── The same walk, shaped like an OPERAND of higher rank ────────
// A generator yields one value per ELEMENT, in the order the expression
// would visit them — column-major, the order ``arr`` stores.  At rank one
// that order IS the container's shape, which is why ``to_array`` above is
// enough.  At rank two and above the values are still right but their SHAPE
// is not, and a container of the wrong rank matches no whole-array operator.
//
// The shape therefore comes from the OPERAND the expansion was written over
// (its extents exist only at run time, so it cannot come from the source's
// declaration), and the fill is by assignment into the flat storage — the
// same store ``arr::operator=(implied_do)`` uses, on the same order.
template <typename Func, typename R, typename A>
inline auto to_array_like(const implied_do<Func, R>& ido, const A& like) {
    // The operand states its rank when it is an array representation
    // (``_f2c_rank``); a generator operand without it is the rank-1 shape
    // this expansion has by construction (``_arr_rank_of``, the same
    // default the element-wise operators read).
    constexpr int Rank = _arr_rank_of<std::decay_t<A>>::value;
    using T = typename implied_do<Func, R>::leaf_type;
    std::array<int, Rank> dims;
    for (int k = 0; k < Rank; ++k) dims[k] = static_cast<int>(like.extent(k));
    arr<T, Rank> r(dims);
    int idx = 0;
    const int cap = r.capacity();
    T* dest = r.data();
    ido.for_each([&](auto&& v) {
        if (idx < cap) dest[idx++] = static_cast<T>(v);
    });
    return r;
}

// ── An ac-value-LIST as an ARRAY VALUE ──────────────────────────
// The list form of the same materialization (see the declaration in
// f2c_implied_do.h): every piece is a scalar value or an implied-DO, and the
// container holds them concatenated in the order written.  The pieces are
// visited through ``visit_implied_value``, so a generator contributes the
// values its body produces — nested implied-DOs included — and the walk is
// the same one an I/O list makes.
//
// The element is filled by ASSIGNMENT rather than construction: Fortran
// converts each ac-value to the constructor's element type, and for a
// CHARACTER element type that conversion exists only as assignment
// (``fstring_dyn`` has ``operator=(const char*)`` and no converting
// constructor), so constructing from the piece would refuse a list the
// standard allows.
//
// A piece may itself be an ARRAY (``(/ real :: a /)``, ``[a, b]``), and then
// it contributes ALL its elements, in array element order (F2018 R769; the
// values of an array ac-value are those of the array) — not one value.  That
// is what ``is_ac_array_value_v`` separates from the CHARACTER scalars, which
// share the container shape for an unrelated reason.
// ── The LENGTH of one ac-value, for a CHARACTER constructor ─────────
// F2018 7.8: a CHARACTER array constructor's LEN type parameter is that of
// its FIRST ac-value — the constructor's type and type parameters are those
// of the first element, and every other value is converted to it (padded or
// truncated, as CHARACTER assignment does).  Measured against gfortran:
// ``(/ ('abc'(j:j), j=1,3) /)`` is three length-1 values, while
// ``(/ ('abc'(j:1), j=3,1,-1) /)`` states length 0 from its first element
// and every value — including the last, which is 'a' on its own — converts
// to zero characters.  Each shape answers with what carries the fact — a
// fixed ``fstring<N>`` states N in its type, a view/dynamic string reports
// its own length, and a literal/``std::string`` is measured.
template <size_t N>
inline size_t ac_char_len(const fstring<N>&) { return N; }
// The view/dynamic shapes are only FORWARD-declared in this header, so these
// are templates on the argument: a template body is instantiated at the call
// site, where the type is complete.
template <typename S, std::enable_if_t<std::is_same_v<S, fstring_view>, int> = 0>
inline size_t ac_char_len(const S& s) { return s.len(); }
template <typename S, std::enable_if_t<std::is_same_v<S, fstring_dyn>, int> = 0>
inline size_t ac_char_len(const S& s) { return s.len(); }
inline size_t ac_char_len(const std::string& s) { return s.size(); }
inline size_t ac_char_len(const char* s) { return s ? std::strlen(s) : 0; }
inline size_t ac_char_len(char) { return 1; }

template <typename T, int N>
struct is_array_descriptor<fortran_array<T, N>> : std::true_type {};
template <typename T, int N>
struct is_array_descriptor<fortran_array_alloc<T, N>> : std::true_type {};

template <typename T, int Rank>
struct array_traits<fortran_array<T, Rank>> {
    static constexpr bool is_array = true;
    using _desc = fortran_array<T, Rank>;
    using value_type = typename _desc::_value_elem_t;
    static constexpr int static_parent_rank = (Rank > 0 ? Rank : dynamic_rank);
    static constexpr int static_result_rank = (Rank > 0 ? Rank : dynamic_rank);
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = !_desc::_is_char_marker;
    static constexpr bool is_writable = !_desc::_is_char_marker;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const _desc& a) { return a.rank(); }
    static std::size_t size(const _desc& a) {
        if (!a.is_allocated()) return 0;
        const ptrdiff_t n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const _desc& a, int d) { return a.extent(d); }
    static std::ptrdiff_t lbound(const _desc& a, int d) { return a.lbound(d); }
    static bool runtime_contiguous(const _desc& a) {
        if constexpr (_desc::_is_char_marker) return false;
        else return a.is_allocated() && a.contiguous() && a.elem_len_bytes() == static_cast<ptrdiff_t>(sizeof(T));
    }
    template<typename U = T, std::enable_if_t<!fortran_array<U, Rank>::_is_char_marker, int> = 0>
    static const U* data(const _desc& a) { return a.base(); }
    template<typename U = T, std::enable_if_t<!fortran_array<U, Rank>::_is_char_marker, int> = 0>
    static U* data(_desc& a) { return a.base(); }
    static decltype(auto) flat_elem(const _desc& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    template<typename U = T, std::enable_if_t<!fortran_array<U, Rank>::_is_char_marker, int> = 0>
    static decltype(auto) flat_elem_mut(_desc& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<value_type, 1> copy_owned_flat(const _desc& a) {
        const auto n = size(a);
        arr<value_type, 1> r(std::array<int, 1>{static_cast<int>(n)});
        for (std::size_t i = 0; i < n; ++i) r.data()[i] = a.flat_elem(static_cast<int>(i));
        return r;
    }
};

// A PACKED deferred-length CHARACTER array contributes its elements through
// ``to_arr()``, not through ``base()``: its element type is the zero-width
// MARKER (a descriptor fact, not a value), while ``to_arr()`` yields the
// owning dynamic strings an array constructor's ac-values convert from.
template <int N>
struct ac_materializes_first<fortran_array<fstring<0>, N>> : std::true_type {};
template <int N>
struct ac_materializes_first<fortran_array_alloc<fstring<0>, N>> : std::true_type {};

template <typename T, int Rank>
struct array_traits<fortran_array_alloc<T, Rank>> : array_traits<fortran_array<T, Rank>> {
    static constexpr bool is_contiguous_static = !fortran_array<T, Rank>::_is_char_marker;
    static bool runtime_contiguous(const fortran_array_alloc<T, Rank>& a) {
        if constexpr (fortran_array<T, Rank>::_is_char_marker) return false;
        else return a.is_allocated();
    }
};

template <typename T, int N>
inline const T* ac_value_data(const fortran_array<T, N>& v) { return v.base(); }
template <typename T, int N>
inline const T* ac_value_data(const fortran_array_alloc<T, N>& v) { return v.base(); }
template <typename T, int N>
inline ptrdiff_t ac_value_count(const fortran_array<T, N>& v) { return v.size(); }
template <typename T, int N>
inline ptrdiff_t ac_value_count(const fortran_array_alloc<T, N>& v) { return v.size(); }

template <typename T, typename... Pieces>
inline arr<T, 1> ac_values(const std::tuple<Pieces...>& pieces) {
    if constexpr (_is_array_elem_v<T> && !std::is_same_v<T, bool>
                  && std::is_trivially_copyable_v<T>) {
        // Direct-into-arr small-buffer path: writes elements straight into
        // arr's inline _small_buffer (zero std::vector, zero heap allocs for
        // <= K elements, zero redundant memcpy).
        arr<T, 1> r;
        r._data.reserve_uninit(1);
        auto push_elems_fast = [&](const auto* d, std::ptrdiff_t n) {
            if (n <= 0) return;
            r._data.reserve_uninit(r._data.size() + static_cast<std::size_t>(n));
            for (std::ptrdiff_t i = 0; i < n; ++i)
                r._data.push_back_fast(static_cast<T>(d[i]));
        };
        std::apply([&](const Pieces&... p) {
            (visit_implied_value(p, [&](auto&& v) {
                if constexpr (is_ac_array_value_v<decltype(v)>) {
                    push_elems_fast(ac_value_data(v),
                                    static_cast<std::ptrdiff_t>(ac_value_count(v)));
                } else if constexpr (_has_to_arr<std::decay_t<decltype(v)>>::value) {
                    auto av = v.to_arr();
                    push_elems_fast(av.data(), static_cast<std::ptrdiff_t>(av.capacity()));
                } else {
                    r._data.push_back_fast(static_cast<T>(v));
                }
            }), ...);
        }, pieces);
        r._dims[0] = static_cast<int>(r._data.size());
        r._p = r._data.data();
        return r;
    }
    std::vector<T> buf;
    // A CHARACTER element whose LENGTH is a run-time value (``fstring_dyn``)
    // starts out ZERO wide, and its assignment copies while PADDING/TRUNCATING
    // to the length it already has — so assigning into a fresh element stored
    // nothing at all.  Each value is therefore first given its own width.
    // F2018 7.8 then fixes the constructor's length parameter as that of the
    // FIRST ac-value, so the whole list is converted to that width afterwards
    // (padding or truncating — see ``char_width``).  A numeric (or
    // fixed-length) element is unaffected: its width is its type.
    constexpr bool kDynamicChar = std::is_same_v<T, fstring_dyn>;
    size_t first_len = 0;
    bool have_first = false;
    auto note_first = [&](size_t n) {
        if constexpr (kDynamicChar) {
            if (!have_first) { first_len = n; have_first = true; }
        }
    };
    // ONE element walk for every array-shaped ac-value: a container reports
    // its own ``data()``/``capacity()``, and anything else that is an array
    // OPERAND — a part reference (``x%z``, ``x%z%re``), a section proxy —
    // materializes through the runtime's ``to_arr()`` hook first.  Without
    // the second family such an operand fell to the SCALAR path and the
    // whole array was assigned to one element (measured:
    // gap_dg_actual_array_subref's ``[(x%z%re)]``).
    auto push_elems = [&](const auto* d, std::ptrdiff_t n) {
        for (std::ptrdiff_t i = 0; i < n; ++i) {
            T elem{};
            if constexpr (kDynamicChar) {
                elem.resize(ac_char_len(d[i]));
                note_first(ac_char_len(d[i]));
            }
            elem = static_cast<T>(d[i]);
            buf.push_back(elem);
        }
    };
    std::apply([&](const Pieces&... p) {
        (visit_implied_value(p, [&](auto&& v) {
            if constexpr (is_ac_array_value_v<decltype(v)>) {
                push_elems(ac_value_data(v),
                           static_cast<std::ptrdiff_t>(ac_value_count(v)));
            } else if constexpr (_has_to_arr<std::decay_t<decltype(v)>>::value) {
                auto av = v.to_arr();
                push_elems(av.data(), static_cast<std::ptrdiff_t>(av.capacity()));
            } else {
                T elem{};
                if constexpr (kDynamicChar) {
                    elem.resize(ac_char_len(v));
                    note_first(ac_char_len(v));
                }
                elem = v;
                buf.push_back(elem);
            }
        }), ...);
    }, pieces);
    if constexpr (kDynamicChar) {
        // Convert every value to the constructor's own length (F2018 7.8):
        // ``resize`` alone would BLANK the element, so the content is
        // re-assigned into a correctly sized element (``assign`` is the
        // conforming copy — pad or truncate).
        for (auto& e : buf) {
            if (have_first && e.len() != first_len) {
                T t{};
                t.resize(first_len);
                t.assign(e.data(), e.len());
                e = std::move(t);
            }
        }
    }
    arr<T, 1> r(static_cast<int>(buf.size()));
    std::copy(buf.begin(), buf.end(), r.data());
    return r;
}

// The CHARACTER width an ac-value ELEMENT states, for the stated-type-parameter
// walk below.  Every owning CHARACTER form reports ``len()``; the zero-width
// ``fstring<0>`` marker reports 0 because it carries no width of its own (its
// operand materializes through ``to_arr()`` first, so it does not reach here).
template <typename S, typename = void>
struct _ac_has_len : std::false_type {};
template <typename S>
struct _ac_has_len<S, std::void_t<decltype(
    std::declval<const S&>().len())>> : std::true_type {};

template <typename S>
inline std::size_t _ac_elem_width(const S& s) {
    if constexpr (_ac_has_len<S>::value) {
        return static_cast<std::size_t>(s.len());
    } else {
        return 0;
    }
}

// The same walk with the constructor's STATED width (F2018 R770 type-spec).
// A stated type-spec's parameters govern every ac-value — the values are
// converted to the declared type and length, padding/truncating exactly as a
// CHARACTER assignment does (7.4.4.2) — so the width is not the maximum of
// the pieces; it is what the constructor asked for, evaluated once.
template <typename T, typename... Pieces>
inline arr<T, 1> ac_values_len(std::ptrdiff_t len,
                               const std::tuple<Pieces...>& pieces) {
    std::vector<T> buf;
    constexpr bool kDynamicChar = std::is_same_v<T, fstring_dyn>;
    const std::ptrdiff_t w = len > 0 ? len : 0;
    auto push_elems = [&](const auto* d, std::ptrdiff_t n) {
        for (std::ptrdiff_t i = 0; i < n; ++i) {
            T elem{};
            if constexpr (kDynamicChar) {
                // The STATED width governs every ac-value (F2018 R770): the
                // element is resized to it BEFORE the characters are copied,
                // so the copy pads or truncates exactly as a CHARACTER
                // assignment to a declared-length target does (7.4.4.2).
                //
                // The SOURCE element states its own width only when it is not
                // the zero-width marker — an array whose LEN is a runtime
                // value spells its elements ``fstring<0>``, and assigning one
                // of those copies nothing (measured: gap_dg_dependency_51's
                // ``[character(len=n) :: words, 'three']``, whose copied
                // ``words`` elements kept width 3 instead of taking n=5).
                elem.resize(static_cast<size_t>(w));
                // The source element states its own width unless it is the
                // zero-width marker, which says only "CHARACTER" (an array
                // whose LEN is a runtime value spells its elements that way;
                // such an operand materializes through ``to_arr()`` first —
                // ``ac_materializes_first`` — so a marker cannot reach here).
                const std::size_t srclen = _ac_elem_width(d[i]);
                const std::size_t len = srclen < static_cast<std::size_t>(w)
                    ? srclen : static_cast<std::size_t>(w);
                if (len) std::memcpy(elem.data(), d[i].data(), len);
            } else {
                elem = static_cast<T>(d[i]);
            }
            buf.push_back(elem);
        }
    };
    std::apply([&](const Pieces&... p) {
        (visit_implied_value(p, [&](auto&& v) {
            if constexpr (is_ac_array_value_v<decltype(v)>) {
                push_elems(ac_value_data(v),
                           static_cast<std::ptrdiff_t>(ac_value_count(v)));
            } else if constexpr (_has_to_arr<std::decay_t<decltype(v)>>::value) {
                auto av = v.to_arr();
                push_elems(av.data(), static_cast<std::ptrdiff_t>(av.capacity()));
            } else {
                T elem{};
                if constexpr (kDynamicChar) elem.resize(static_cast<size_t>(w));
                elem = v;
                buf.push_back(elem);
            }
        }), ...);
    }, pieces);
    arr<T, 1> r(static_cast<int>(buf.size()));
    std::copy(buf.begin(), buf.end(), r.data());
    return r;
}

// ── LEN intrinsic for a native-Fortran CHARACTER array descriptor ──
// LEN(CHAR_ARRAY) is the DECLARED element length — a compile-time type
// parameter of the fstring<N> element, valid even before ALLOCATE (LEN
// queries the type parameter, not storage).  Mirror of
// f2c::len(const arr<fstring<N>, ND>&) in fortran_string.h (audit
// 3.14/3.14a: mirror every operation on BOTH array types;
// gap_module_alloc_char_array_len).
template <typename R = f2c_i4, size_t N, int Rank>
inline R len(const fortran_array<fstring<N>, Rank>&) {
    return static_cast<R>(N);
}

// LEN of a PACKED deferred-length CHARACTER array (``character(len=:),
// allocatable :: c(:)``).  The element type carries no width — the marker
// says only "CHARACTER" — and the LENGTH is the descriptor's own recorded
// element size (F2018 9.7.1.2: a property of the ALLOCATABLE object,
// established by ALLOCATE's type-spec), which is the field a native callee
// reads as the element stride.  Answered like this for a ZERO-SIZE array
// too: the object has a length whether or not it has elements.
template <typename R = f2c_i4, int Rank>
inline R len(const fortran_array<fstring<0>, Rank>& d) {
    return static_cast<R>(d.elem_len_bytes());
}

// LEN of a DEFERRED-length CHARACTER array (``character(len=:),
// allocatable :: m(:)``).  The element length is not a type parameter: each
// element is a runtime-length string, and the ALLOCATE recorded its width in
// that element.  So the answer is element 1's own LEN — the same fact the
// generic ``char_array_elem_len`` (fortran_string.h) reads off element 0 for
// every other CHARACTER array shape.  Every element of a Fortran CHARACTER
// array shares one length, so the first one answers for the type.  The
// descriptor's ``span`` is NOT that answer for this element type: it is
// ``sizeof(fstring_dyn)`` (32), the size of the C++ object, not the declared
// character count.  A zero-size array has no element to ask, so its span (the
// only width the descriptor records) is the remaining answer.
template <typename R = f2c_i4, int Rank>
inline R len(const fortran_array<fstring_dyn, Rank>& d) {
    if (d.size() <= 0) return static_cast<R>(d.elem_len_bytes());
    return static_cast<R>(d.base()[0].len());
}

template <typename R = f2c_i4, typename SV,
          std::enable_if_t<std::decay_t<SV>::_f2c_is_descriptor_slice, int> = 0>
inline R len(const SV& s) {
    return static_cast<R>(s.char_elem_len());
}

// ── Unary minus over a native-Fortran array descriptor ──
// ``-a`` (whole-array elementwise negation) materializes a contiguous 1-based
// f2c::arr — the mirror of f2c::arr's unary operator- (audit 3.14/3.14a:
// mirror every operation on BOTH array types).  Passed as an actual argument
// (Fortran ``CALL S(-A)``), f2c_arg's array overload then forwards the
// temporary's data buffer — matching Fortran's actual-argument-temporary
// semantics for an array expression (flang: expression bufferized into a
// temporary before the call).
// Unary -, !, and logical && / || on fortran_array<T, Rank> route through
// the unified array_traits + lazy _ew_* operator layer in array_v2.h.

// ── MASKL / MASKR over a native-Fortran array descriptor ──
// The mirror of the arr overloads above (audit 3.14/3.14a: mirror every
// operation on BOTH array types), for the same reason as ABS: a module
// ALLOCATABLE/POINTER array is a descriptor, not an f2c::arr, so the arr
// overload does not match and the descriptors' own elements must be masked
// through ``to_arr()``.  A KIND selector is accepted and ignored, as in both
// other spellings.
template<typename T, int Rank>
inline arr<T, Rank> maskl(const fortran_array<T, Rank>& a) {
    return f2c::maskl(a.to_arr());
}
template<typename T, int Rank>
inline arr<T, Rank> maskr(const fortran_array<T, Rank>& a) {
    return f2c::maskr(a.to_arr());
}
template<typename T, int Rank, typename S>
inline arr<T, Rank> maskl(const fortran_array<T, Rank>& a, S) {
    return f2c::maskl(a.to_arr());
}
template<typename T, int Rank, typename S>
inline arr<T, Rank> maskr(const fortran_array<T, Rank>& a, S) {
    return f2c::maskr(a.to_arr());
}

// gfortran BT_* (basic type) codes from libgfortran's gfortran.h:
// BT_UNKNOWN=0, BT_INTEGER=1, BT_LOGICAL=2, BT_REAL=3, BT_COMPLEX=4,
// BT_CHARACTER=6.  Default to BT_REAL: the aliased integer widths
// (f2c_i4/f2c_i4, f2c_logical_t, ...) share one underlying C++ type per
// configuration so they cannot all be specialized; a alforce-generated
// callee only addresses the result buffer through data + dim strides and
// never inspects dtype, and native gfortran callees of the SAME kind
// (REAL result) read the matching code.  complex structs are still
// specialized for correctness.
template <typename T> struct _gfc_bt_code { static const signed char value = 3; };
template <> struct _gfc_bt_code<f2c_c8> { static const signed char value = 4; };
template <> struct _gfc_bt_code<f2c_c16> { static const signed char value = 4; };

// ── Array-valued function result slot (compiler-specific ABI) ─────
// A Fortran array-valued function (explicit-shape RESULT, e.g.
// ``REAL(8) FUNCTION F(X)`` with ``REAL(8) :: F(3,3)``) returns its result
// through a hidden FIRST argument — NOT a scalar return register.  The two
// compilers differ in that argument's shape:
//   gfortran : void f_(gfc_descriptor* result, ...)  — a dope vector
//   ifort    : void f_(T** result, ...)              — address of the data ptr
// ``array_result`` builds the compiler's slot over a caller-owned buffer and
// exposes it as the opaque ABI argument; ``result_data`` recovers the buffer
// on the callee side.  This keeps the generated call site a single expression
// (``f_(f2c::array_result<T,R>(buf, dims, lbounds).abi_arg(), ...)``) while
// the compiler-specific layout lives here in the runtime — mirror of the
// descriptor layouts verified against gfortran 13 / ifx 2021 objects above.
template <typename T, int Rank>
struct array_result {
    array_result(T* data, const std::array<int, Rank>& extents,
                 const std::array<int, Rank>& lower_bounds) {
#ifdef F2C_ABI_IFORT
        _data = data;
        (void)extents;
        (void)lower_bounds;
#else
        _desc.data = data;
        _desc.offset = 0;
        _desc.dtype.elem_len = sizeof(T);
        _desc.dtype.version = 0;             // GFC_DESCRIPTOR_VERSION
        _desc.dtype.rank = static_cast<signed char>(Rank);
        _desc.dtype.type = _gfc_bt_code<T>::value;  // BT_* code
        _desc.dtype.attribute = 0;
        _desc.span = static_cast<ptrdiff_t>(sizeof(T));
        ptrdiff_t stride = 1;                // column-major
        for (int k = 0; k < Rank; ++k) {
            _desc.dim[k].stride = stride;
            _desc.dim[k].lbound = static_cast<ptrdiff_t>(lower_bounds[k]);
            _desc.dim[k].ubound = static_cast<ptrdiff_t>(
                lower_bounds[k] + extents[k] - 1);
            stride *= static_cast<ptrdiff_t>(extents[k]);
        }
#endif
    }
    void* abi_arg() {
#ifdef F2C_ABI_IFORT
        return static_cast<void*>(&_data);
#else
        return static_cast<void*>(&_desc);
#endif
    }
#ifdef F2C_ABI_IFORT
    T* _data;
#else
    fortran_array<T, Rank> _desc;
#endif
};

// Callee side of an array-valued function: recover the result buffer from the
// hidden FIRST argument (descriptor / data-ptr slot above).
// ── The hidden result slot of an array-valued function call ──────────
// A Fortran function returning an array is called with the result buffer as
// a hidden FIRST argument (gfortran: a descriptor; ifort: the address of the
// data pointer).  ``array_result`` builds that slot and ``abi_arg()`` exposes
// it, so every call site reads
//
//     f_(f2c::array_result<f2c_r8, 2>(t.data(), std::array<int, 2>{3, 3},
//                                     std::array<int, 2>{1, 1}).abi_arg(), ...)
//
// ``result_slot`` is that same object behind a name that says what it is.
// The extents come from the caller's BUFFER — the shape the caller is
// handing over — so only the lower bounds are spelled.  They stay an
// argument because the native callee addresses its result as
// ``(i - desc.lbound) * stride`` per ITS OWN declaration, so they come from
// the defining side and may differ from the buffer's own bounds.
//
// The element type and rank stay explicit template arguments on purpose.
// Inferring them would need a trait keyed on the array type, i.e. a THIRD
// place that recognizes array types by name — and every such mechanism
// missed so far has failed silently rather than at compile time.
//
// ABI: unchanged.  The slot is still an opaque ``void*`` argument and its
// layout still comes from array_result; this only renames the construction.
// Returns the SLOT BY VALUE, deliberately: ``abi_arg()`` points into the
// object, so a helper that returned ``abi_arg()`` would hand back a pointer
// to its own dead local — a dangling pointer that is invisible at -O0 and a
// SIGSEGV inside the callee at -O2 (the callee writes through it).  Letting
// the caller call ``abi_arg()`` on the returned temporary reproduces the
// original expression's lifetime exactly: the temporary lives until the end
// of the full expression, i.e. past the call.
template<typename T, int Rank>
inline array_result<T, Rank> result_slot(T* buf,
                                         std::initializer_list<int> dims,
                                         std::initializer_list<int> lbs) {
    std::array<int, Rank> dim_arr{}, lb_arr{};
    auto di = dims.begin();
    auto li = lbs.begin();
    for (int k = 0; k < Rank; ++k) {
        dim_arr[k] = (di != dims.end()) ? *di++ : 1;
        lb_arr[k]  = (li != lbs.end())  ? *li++ : 1;
    }
    return array_result<T, Rank>(buf, dim_arr, lb_arr);
}

// ── The IMPLICIT form: the slot is built from the array itself ────────
// The call site's result buffer is an ordinary array object that already
// carries its shape, so the descriptor's extents do not have to be spelled
// out again at every call.  This overload is what lets a call read
//
//     basis(result_slot<f2c_r8, 2>(t), r, s, t)
//
// instead of repeating ``t.data(), {3, 3}, {1, 1}`` — the same shape, said
// twice, and a second place that must stay in step with the first.
//
// The ELEMENT TYPE and RANK stay explicit template arguments, on the same
// ground the three-argument form states: inferring them needs a trait keyed
// on the array type, i.e. a third place that recognizes array types by
// name, and every such mechanism in this runtime that missed has failed
// silently rather than at compile time.  What is inferred here is only what
// the object itself knows for certain — its own extents.
//
// Lower bounds stay an explicit argument because they do NOT always belong
// to this array: a native callee addresses its result as
// ``(i - desc.lbound) * stride`` per its OWN declaration, so a result whose
// defining side declares ``X(0:2)`` while the caller's buffer is ``X(3)``
// must carry the DEFINING side's bound.  Omitting the argument means "the
// array's own bounds"; the lowering passes the defining side's bounds when
// the two differ.
// The ELEMENT storage of an array that carries its own shape, whichever hook
// its representation spells it with: ``data()`` for the containers and views,
// ``base()`` for a native-Fortran descriptor mirror (whose ``data`` member is
// a descriptor FIELD, not an accessor).  One reader, so the result-slot
// overload below can be written once for both families.
template<typename Arr, typename = void>
struct _slot_has_base : std::false_type {};
template<typename Arr>
struct _slot_has_base<Arr, std::void_t<decltype(std::declval<Arr&>().base())>>
    : std::true_type {};

// ``data`` as an ACCESSOR — the field on the descriptor mirror is not one, so
// asking for the result of calling it is what tells the two spellings apart.
template<typename Arr, typename = void>
struct _slot_has_data_fn : std::false_type {};
template<typename Arr>
struct _slot_has_data_fn<
    Arr, std::void_t<decltype((std::declval<Arr&>().data)())>>
    : std::true_type {};

template<typename Arr>
inline auto _slot_elements(Arr& a) {
    if constexpr (_slot_has_base<Arr>::value) return a.base();
    else return a.data();
}

// The array-shaped accept: an element-storage hook (either spelling) plus a
// shape.  A scalar has neither, so it cannot bind — the hidden result slot is
// only ever built from an array object.
template<typename T, int Rank, typename Arr,
         typename = std::enable_if_t<_slot_has_base<Arr>::value
                                     || _slot_has_data_fn<Arr>::value>,
         typename = decltype(std::declval<Arr&>().extent(0))>
inline array_result<T, Rank> result_slot(Arr& a,
                                         std::initializer_list<int> lbs = {}) {
    // The SHAPE is read through ``extent(d)`` — the accessor EVERY array
    // representation in this runtime carries (``arr``, ``farrs`` and
    // ``farrs_view``'s compile-time extents, a section, a native
    // descriptor).  ``shape()`` is ``arr``'s own spelling only, so keying
    // the overload on it left a static-extent module array with no
    // candidate at all (measured: gap_dg_aliasing_array_result_1's
    // ``foo_a = foo_f()`` over a module ``integer :: foo_a(1)``).
    std::array<int, Rank> dim_arr{};
    for (int k = 0; k < Rank; ++k) dim_arr[k] = a.extent(k);
    std::array<int, Rank> lb_arr{};
    auto li = lbs.begin();
    for (int k = 0; k < Rank; ++k) lb_arr[k] = (li != lbs.end()) ? *li++ : 1;
    return array_result<T, Rank>(_slot_elements(a), dim_arr, lb_arr);
}

template <typename T, int Rank>
inline T* result_data(void* p) {
#ifdef F2C_ABI_IFORT
    return *static_cast<T**>(p);
#else
    return static_cast<fortran_array<T, Rank>*>(p)->base();
#endif
}

// ``fortran_array`` IS an ABI descriptor: its whole value is the object the
// native Fortran side defines (common.h's ``is_abi_descriptor`` explains why
// that must cross the ABI by address rather than by its data field).
// Specialized here, where the type is complete — common.h declares the
// primary template before including this header.
template <typename T, int Rank>
struct is_abi_descriptor<fortran_array<T, Rank>> : std::true_type {};
template <typename T, int Rank>
struct is_abi_descriptor<fortran_array_alloc<T, Rank>> : std::true_type {};

// ── MOVE_ALLOC(FROM, TO) — F2018 16.9.137 ─────────────────────────
// An intrinsic SUBROUTINE that transfers FROM's allocation to TO.  The
// standard's three observable effects are exactly the three statements
// below:
//
//   1. TO is deallocated first if it is allocated, then takes FROM's value
//      and its allocation (bounds and type parameters preserved) — which is
//      what intrinsic assignment to an ALLOCATABLE does (F2018 10.2.1.3:
//      an allocated target's storage is replaced, an unallocated one's is
//      created).  Delegating to ``operator=`` rather than re-implementing
//      the transfer keeps the one authority for allocatable assignment,
//      and it is what lets a single helper serve every allocatable this
//      runtime models — an ABI ``fortran_array``, a ``fortran_char``, a
//      ``f2c_ptr_array``, a ``scalar_ptr``.
//   2. FROM becomes unallocated (``deallocate`` on each of those types).
//   3. MOVE_ALLOC(FROM, TO) with FROM unallocated leaves FROM unallocated
//      and deallocates TO.  That case needs the explicit branch: the
//      assignment would not distinguish "empty" from "zero-length", and a
//      zero-length CHARACTER descriptor reports ALLOCATED() true.
//
// The arguments are the objects themselves (by reference), not their
// storage: the two templates are deduced against different types on
// purpose — a LOCAL allocatable of a derived-type element is an owning
// ``arr`` while an ALLOCATABLE dummy is an ABI ``fortran_array``, and
// MOVE_ALLOC transfers between them.
//
// Both ``allocated`` and the assignment operators are dependent, so this
// definition needs neither type complete: they are resolved by ADL at the
// point of instantiation, in the generated translation unit, where
// fortran_string.h (``fortran_char``) has already been included.
template<typename F, typename T>
inline void move_alloc(F& from, T& to) {
    if (!allocated(from)) {
        to.deallocate();
        return;
    }
    to = from;
    from.deallocate();
}

// MOVE_ALLOC between two SCALAR descriptors — the transfer the generic form
// above can only approximate.
//
// Its ``to = from`` is an intrinsic ASSIGNMENT: it copies the pointee and
// leaves FROM allocated until the ``deallocate`` that follows.  For two
// descriptors of the SAME element type that is merely a wasted copy, which
// is why the generic form is written that way.  For DIFFERENT ones it is
// not merely wasteful but impossible: ``class(bar), allocatable :: to``
// taking ``type(bar2), allocatable :: from`` has no assignment at all (a
// copy would also slice the extension), while MOVE_ALLOC's whole meaning is
// that the SAME allocation now belongs to TO (F2018 16.9.137, and the
// target's dynamic type becomes the source's).  The storage therefore
// changes hands — the container's own operation (gap_dg_move_alloc_5).
template<typename F, typename T>
inline void move_alloc(scalar_ptr<F>& from, scalar_ptr<T>& to) {
    to.take_alloc_from(from);
}

// MOVE_ALLOC into an owning ``f2c::arr`` — the ONE target whose assignment
// above does not transfer the bounds.
//
// ``arr``'s array-OPERAND assignment is deliberately IN-PLACE (min-capacity):
// it is also the fixed-shape whole-array assignment (``a(1:3) = b``), where
// keeping the target's own shape is the whole point.  MOVE_ALLOC is the
// opposite statement — TO must take FROM's allocation AND its bounds
// (F2018 16.9.137) — so delegating to that overload kept the target's old
// extent (measured: ``size(loc)`` printed 0 where gfortran prints 4, then a
// double free, for ``CALL MOVE_ALLOC(dummy_descriptor, local_owning_array)``).
//
// Assigning through the source's own array VIEW reaches ``arr``'s
// shape-taking assignment instead: ``arr::operator=(const arr&)`` copies the
// extents and lower bounds with the elements, and it is selected because
// ``to_arr()`` yields exactly the ``arr<T, N>`` type.  For a source that is
// itself an ``arr`` this is the identity (``arr::to_arr()`` returns itself),
// so no copy is added on that path; a descriptor source is materialized once,
// which is what the descriptor's own ``to_arr()`` is for.
//
// The overload is more specialized than the generic one above and is chosen
// for an ``arr`` target by partial ordering.  A ``fortran_array`` target is a
// different class template (array_dispatch maps the ``abi`` spec to it), so
// it keeps the generic transfer — which is correct there, since a descriptor
// reallocates to the source's shape in ``_realloc_like``.
template<typename F, typename T, int N>
inline void move_alloc(F& from, arr<T, N>& to) {
    if (!allocated(from)) {
        to.deallocate();
        return;
    }
    to = from.to_arr();
    from.deallocate();
}

// ── Lightweight 1-D strided slice span for scalarized array-section loops ──
// Extracts (base pointer, element stride, element count, ok) in one flat pass
// without constructing slice_view / arrs_section / _ew_* objects.  Returns
// ok == false when the descriptor is unallocated, has a mismatched element
// span, is not rank-1 (rcnt != 1), or (under ifort ABI) has a non-multiple
// byte stride so the caller can leave the assignment unscalarized.
template <typename T>
struct slice_span_1d_t {
    T* p = nullptr;
    std::ptrdiff_t step = 0;
    std::ptrdiff_t n = 0;
    bool ok = false;
};

__attribute__((always_inline)) inline std::ptrdiff_t _section_count_pd(
    std::ptrdiff_t lo, std::ptrdiff_t hi, std::ptrdiff_t st) noexcept {
    if (st == 0) return 0;
    if (st > 0) return lo > hi ? 0 : (hi - lo) / st + 1;
    return lo < hi ? 0 : (lo - hi) / (-st) + 1;
}

template <typename Arg>
inline constexpr bool _is_span_range_arg_v =
    std::is_same_v<std::decay_t<Arg>, all_bound>
    || std::is_same_v<std::decay_t<Arg>, upto_bound>
    || std::is_same_v<std::decay_t<Arg>, from_bound>
    || std::is_same_v<std::decay_t<Arg>, range>;

template <typename A>
__attribute__((always_inline)) inline void _span1d_scan_desc(
    const A&, int, std::ptrdiff_t&, std::ptrdiff_t&, std::ptrdiff_t&) noexcept {}

template <typename A, typename Arg0, typename... Rest>
__attribute__((always_inline)) inline void _span1d_scan_desc(
    const A& a, int d, std::ptrdiff_t& off, std::ptrdiff_t& step,
    std::ptrdiff_t& n, Arg0 a0, Rest... rest) noexcept {
    using D = std::decay_t<Arg0>;
#ifdef F2C_ABI_IFORT
    const std::ptrdiff_t sd = a._dims()[d].stride_bytes;
#else
    const std::ptrdiff_t sd = a._dims()[d].stride;
#endif
    if constexpr (std::is_same_v<D, all_bound>) {
        step = sd;
        n = a._extent(d);
    } else if constexpr (std::is_same_v<D, upto_bound>) {
        const std::ptrdiff_t lb = a._lbound(d);
        const std::ptrdiff_t hi = static_cast<std::ptrdiff_t>(a0.hi);
        step = sd;
        n = _section_count_pd(lb, hi, 1);
    } else if constexpr (std::is_same_v<D, from_bound>) {
        const std::ptrdiff_t lb = a._lbound(d);
        const std::ptrdiff_t ext = a._extent(d);
        const std::ptrdiff_t lo = static_cast<std::ptrdiff_t>(a0.lo);
        const std::ptrdiff_t ub = lb + ext - 1;
        off += (lo - lb) * sd;
        step = sd;
        n = _section_count_pd(lo, ub, 1);
    } else if constexpr (std::is_same_v<D, range>) {
        const std::ptrdiff_t lb = a._lbound(d);
        const std::ptrdiff_t ext = a._extent(d);
        const std::ptrdiff_t lo = (a0.start == sec_elided) ? lb : static_cast<std::ptrdiff_t>(a0.start);
        const std::ptrdiff_t hi = (a0.end == sec_elided) ? (lb + ext - 1) : static_cast<std::ptrdiff_t>(a0.end);
        const std::ptrdiff_t st = a0.step ? static_cast<std::ptrdiff_t>(a0.step) : 1;
        off += (lo - lb) * sd;
        step = st * sd;
        n = _section_count_pd(lo, hi, st);
    } else {
        const std::ptrdiff_t lb = a._lbound(d);
        off += (static_cast<std::ptrdiff_t>(a0) - lb) * sd;
    }
    _span1d_scan_desc(a, d + 1, off, step, n, rest...);
}

template <typename A>
__attribute__((always_inline)) inline void _span1d_scan_alloc(
    const A&, int, std::ptrdiff_t&, std::ptrdiff_t&, std::ptrdiff_t&) noexcept {}

template <typename A, typename Arg0, typename... Rest>
__attribute__((always_inline)) inline void _span1d_scan_alloc(
    const A& a, int d, std::ptrdiff_t& off, std::ptrdiff_t& step,
    std::ptrdiff_t& n, Arg0 a0, Rest... rest) noexcept {
    using D = std::decay_t<Arg0>;
    const std::ptrdiff_t sd = a._fast_elem_stride(d);
    if constexpr (std::is_same_v<D, all_bound>) {
        step = sd;
        n = a._extent(d);
    } else if constexpr (std::is_same_v<D, upto_bound>) {
        const std::ptrdiff_t lb = a._lbound(d);
        const std::ptrdiff_t hi = static_cast<std::ptrdiff_t>(a0.hi);
        step = sd;
        n = _section_count_pd(lb, hi, 1);
    } else if constexpr (std::is_same_v<D, from_bound>) {
        const std::ptrdiff_t lb = a._lbound(d);
        const std::ptrdiff_t ext = a._extent(d);
        const std::ptrdiff_t lo = static_cast<std::ptrdiff_t>(a0.lo);
        const std::ptrdiff_t ub = lb + ext - 1;
        off += (lo - lb) * sd;
        step = sd;
        n = _section_count_pd(lo, ub, 1);
    } else if constexpr (std::is_same_v<D, range>) {
        const std::ptrdiff_t lb = a._lbound(d);
        const std::ptrdiff_t ext = a._extent(d);
        const std::ptrdiff_t lo = (a0.start == sec_elided) ? lb : static_cast<std::ptrdiff_t>(a0.start);
        const std::ptrdiff_t hi = (a0.end == sec_elided) ? (lb + ext - 1) : static_cast<std::ptrdiff_t>(a0.end);
        const std::ptrdiff_t st = a0.step ? static_cast<std::ptrdiff_t>(a0.step) : 1;
        off += (lo - lb) * sd;
        step = st * sd;
        n = _section_count_pd(lo, hi, st);
    } else {
        const std::ptrdiff_t lb = a._lbound(d);
        off += (static_cast<std::ptrdiff_t>(a0) - lb) * sd;
    }
    _span1d_scan_alloc(a, d + 1, off, step, n, rest...);
}

template <typename T, int Rank, typename... Args,
          std::enable_if_t<!std::is_void_v<T>
                           && !fortran_array<T, Rank>::_is_char_marker
                           && std::is_arithmetic_v<T>
                           && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<T> slice_span_1d(
    fortran_array_alloc<T, Rank>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_alloc(a, 0, off, step, n, args...);
        const bool ok = a.is_allocated();
        return {ok ? (a.base() + off) : nullptr, step, n, ok};
    }
}

template <typename T, int Rank, typename... Args,
          std::enable_if_t<!std::is_void_v<T>
                           && !fortran_array<T, Rank>::_is_char_marker
                           && std::is_arithmetic_v<T>
                           && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<const T> slice_span_1d(
    const fortran_array_alloc<T, Rank>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_alloc(a, 0, off, step, n, args...);
        const bool ok = a.is_allocated();
        return {ok ? (a.base() + off) : nullptr, step, n, ok};
    }
}

template <typename T, int Rank, typename... Args,
          std::enable_if_t<!std::is_void_v<T>
                           && !fortran_array<T, Rank>::_is_char_marker
                           && std::is_arithmetic_v<T>
                           && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<T> slice_span_1d(
    fortran_array<T, Rank>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        constexpr std::ptrdiff_t es = static_cast<std::ptrdiff_t>(sizeof(T));
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_desc(a, 0, off, step, n, args...);
        const bool ok = a.is_allocated() && a._elem_span() == es;
#ifdef F2C_ABI_IFORT
        if (!ok || (n > 1 && step % es != 0)) return {};
        return {a._elem_ptr_bytes_unchecked(off), n > 1 ? step / es : 1, n, true};
#else
        return {ok ? (static_cast<T*>(a.data) + off) : nullptr, step, n, ok};
#endif
    }
}

template <typename T, int Rank, typename... Args,
          std::enable_if_t<!std::is_void_v<T>
                           && !fortran_array<T, Rank>::_is_char_marker
                           && std::is_arithmetic_v<T>
                           && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<const T> slice_span_1d(
    const fortran_array<T, Rank>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        constexpr std::ptrdiff_t es = static_cast<std::ptrdiff_t>(sizeof(T));
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_desc(a, 0, off, step, n, args...);
        const bool ok = a.is_allocated() && a._elem_span() == es;
#ifdef F2C_ABI_IFORT
        if (!ok || (n > 1 && step % es != 0)) return {};
        return {a._elem_ptr_bytes_unchecked(off), n > 1 ? step / es : 1, n, true};
#else
        return {ok ? (static_cast<const T*>(a.data) + off) : nullptr, step, n, ok};
#endif
    }
}

template <typename A>
__attribute__((always_inline)) inline void _span1d_scan_shaped(
    const A&, int, std::ptrdiff_t, std::ptrdiff_t&, std::ptrdiff_t&,
    std::ptrdiff_t&) noexcept {}

template <typename A, typename Arg0, typename... Rest>
__attribute__((always_inline)) inline void _span1d_scan_shaped(
    const A& a, int d, std::ptrdiff_t fs, std::ptrdiff_t& off,
    std::ptrdiff_t& step, std::ptrdiff_t& n, Arg0 a0, Rest... rest) noexcept {
    using D = std::decay_t<Arg0>;
    const std::ptrdiff_t lb = static_cast<std::ptrdiff_t>(a.lbound(d));
    const std::ptrdiff_t ext = static_cast<std::ptrdiff_t>(a.extent(d));
    if constexpr (std::is_same_v<D, all_bound>) {
        step = fs;
        n = ext;
    } else if constexpr (std::is_same_v<D, upto_bound>) {
        const std::ptrdiff_t hi = static_cast<std::ptrdiff_t>(a0.hi);
        step = fs;
        n = _section_count_pd(lb, hi, 1);
    } else if constexpr (std::is_same_v<D, from_bound>) {
        const std::ptrdiff_t lo = static_cast<std::ptrdiff_t>(a0.lo);
        const std::ptrdiff_t ub = lb + ext - 1;
        off += (lo - lb) * fs;
        step = fs;
        n = _section_count_pd(lo, ub, 1);
    } else if constexpr (std::is_same_v<D, range>) {
        const std::ptrdiff_t lo = (a0.start == sec_elided) ? lb : static_cast<std::ptrdiff_t>(a0.start);
        const std::ptrdiff_t hi = (a0.end == sec_elided) ? (lb + ext - 1) : static_cast<std::ptrdiff_t>(a0.end);
        const std::ptrdiff_t st = a0.step ? static_cast<std::ptrdiff_t>(a0.step) : 1;
        off += (lo - lb) * fs;
        step = st * fs;
        n = _section_count_pd(lo, hi, st);
    } else {
        off += (static_cast<std::ptrdiff_t>(a0) - lb) * fs;
    }
    _span1d_scan_shaped(a, d + 1, fs * ext, off, step, n, rest...);
}

template <typename T, int N, typename... Args,
          std::enable_if_t<std::is_arithmetic_v<T> && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<T> slice_span_1d(
    arr<T, N>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        T* base = a.data();
        std::ptrdiff_t off = 0, step = 0, n = 0;
        const std::ptrdiff_t fs0 = static_cast<std::ptrdiff_t>(a.elem_step());
        _span1d_scan_shaped(a, 0, fs0, off, step, n, args...);
        const bool ok = (base != nullptr);
        return {ok ? (base + off) : nullptr, step, n, ok};
    }
}

template <typename T, int N, typename... Args,
          std::enable_if_t<std::is_arithmetic_v<T> && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<const T> slice_span_1d(
    const arr<T, N>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        const T* base = a.data();
        std::ptrdiff_t off = 0, step = 0, n = 0;
        const std::ptrdiff_t fs0 = static_cast<std::ptrdiff_t>(a.elem_step());
        _span1d_scan_shaped(a, 0, fs0, off, step, n, args...);
        const bool ok = (base != nullptr);
        return {ok ? (base + off) : nullptr, step, n, ok};
    }
}

template <typename T, int... Spec, typename... Args,
          std::enable_if_t<std::is_arithmetic_v<T> && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<T> slice_span_1d(
    farrs<T, Spec...>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_shaped(a, 0, 1, off, step, n, args...);
        return {a.data() + off, step, n, true};
    }
}

template <typename T, int... Spec, typename... Args,
          std::enable_if_t<std::is_arithmetic_v<T> && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<const T> slice_span_1d(
    const farrs<T, Spec...>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_shaped(a, 0, 1, off, step, n, args...);
        return {a.data() + off, step, n, true};
    }
}

template <typename T, int... Spec, typename... Args,
          std::enable_if_t<std::is_arithmetic_v<T> && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<T> slice_span_1d(
    farrs_view<T, Spec...>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        T* base = a.data();
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_shaped(a, 0, 1, off, step, n, args...);
        const bool ok = (base != nullptr);
        return {ok ? (base + off) : nullptr, step, n, ok};
    }
}

template <typename T, int... Spec, typename... Args,
          std::enable_if_t<std::is_arithmetic_v<T> && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<const T> slice_span_1d(
    const farrs_view<T, Spec...>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        const T* base = a.data();
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_shaped(a, 0, 1, off, step, n, args...);
        const bool ok = (base != nullptr);
        return {ok ? (base + off) : nullptr, step, n, ok};
    }
}

template <typename T, int R, bool OneBased, typename... Args,
          std::enable_if_t<std::is_arithmetic_v<T> && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<T> slice_span_1d(
    dyn_view<T, R, OneBased>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        T* base = a.data();
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_shaped(a, 0, 1, off, step, n, args...);
        const bool ok = (base != nullptr);
        return {ok ? (base + off) : nullptr, step, n, ok};
    }
}

template <typename T, int R, bool OneBased, typename... Args,
          std::enable_if_t<std::is_arithmetic_v<T> && !std::is_same_v<T, bool>, int> = 0>
__attribute__((always_inline)) inline slice_span_1d_t<const T> slice_span_1d(
    const dyn_view<T, R, OneBased>& a, Args... args) noexcept {
    if constexpr (((_is_span_range_arg_v<Args> ? 1 : 0) + ...) != 1) {
        (void)a; (void)sizeof...(args);
        return {};
    } else {
        const T* base = a.data();
        std::ptrdiff_t off = 0, step = 0, n = 0;
        _span1d_scan_shaped(a, 0, 1, off, step, n, args...);
        const bool ok = (base != nullptr);
        return {ok ? (base + off) : nullptr, step, n, ok};
    }
}

// Dispatch a 1-D element-wise loop compactly so GCC/Clang inline the lambda
// body even when a single routine contains many short-vector slice updates
// (e.g. tblite get_amat_sdq_dir_3d) while still unrolling compile-time extents.
template <typename Fn>
__attribute__((always_inline)) inline void for_each_1d(
    std::ptrdiff_t n, Fn&& fn) {
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC unroll 4
#elif defined(__clang__)
#pragma unroll 4
#endif
    for (std::ptrdiff_t i = 0; i < n; ++i) fn(i);
}

} // namespace f2c
