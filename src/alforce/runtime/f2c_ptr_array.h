// ═══════════════════════════════════════════════════════════════
// alforce runtime — Fortran F90 POINTER array wrapper
//
// Supports two modes:
//   1. Owned (via ALLOCATE):  ptr_array owns heap memory
//   2. Aliased (via =>):      ptr_array points to existing target
//
//   Fortran:  real, pointer :: p(:)
//   allocate(p(5))    → p owns 5 elements
//   p => target       → p aliases target's data
//   p(i) = 1.0        → modifies whichever p points to
//   deallocate(p)     → frees owned memory, disassociates
// ═══════════════════════════════════════════════════════════════
#pragma once
#include "f2c_null.h"
#include <cstddef>
#include <cassert>
#include <algorithm>
#include <cstring>
#include <functional>
#include <new>        // for std::nothrow
#include <initializer_list>
#include <optional>
#include <stdexcept>
#include <vector>

namespace f2c {

template<typename T, int N> struct arr;
template<typename T, int N> class arrs_section;   // array_v2.h
struct all_bound;    // array_v2.h: the open-bound section tags
struct upto_bound;
struct from_bound;
// The whole-array PART REFERENCE (``x%c`` over an array of derived type),
// defined in part_ref.h.  Forward-declared here so the pointer-array binding
// below can name it; the definition is written in part_ref.h, where the view
// is complete (the same arrangement ``to_arr`` uses).
template<typename Base, typename Acc> struct part_ref_view;
// The substring DESIGNATOR over an array section (``a(:)(2:3)``), defined in
// fortran_string.h beside the value form.
template<typename Sec> struct elem_substr_view;

// The pointer-array SECTION (``p({lo, hi[, st]})``).  Declared here, beside
// the class that produces it, and DEFINED in array_v2.h where ``arr`` and the
// section-count rule are complete — the one rule for how many elements a
// section subscript denotes (``section_count``) lives there, and this header
// is included before it.
// ``lo``/``hi``/``st`` are expressed in the POINTER's own elements, and
// ``es`` is the number of raw storage elements one such step covers — the
// association's stride (1 for every contiguous pointer, so the parameter is
// inert there).  The bounds are resolved once, in pointer elements, and the
// storage walk multiplies by ``es``: ``p => a(1:9:2)`` makes ``p(2:)`` the
// pointer's elements 2..5, which are ``a``'s 3rd, 5th, 7th and 9th.
template<typename T>
f2c::arr<T, 1> ptr_array_section(T* base, std::size_t size,
                                 int lo, int hi, int st, int lb = 1,
                                 int es = 1);

// Rank a descriptor-shaped binding target states, or 0 when it states none.
// ``_f2c_rank`` is the constant every array representation carries; a type
// without it is treated as flat rather than assumed to have one.
template<typename A, typename = void>
struct _ptr_array_rank : std::integral_constant<int, 0> {};
template<typename A>
struct _ptr_array_rank<A, std::void_t<decltype(A::_f2c_rank)>>
    : std::integral_constant<int, A::_f2c_rank> {};
template<typename A>
inline constexpr int _rank_of() { return _ptr_array_rank<std::decay_t<A>>::value; }

template<typename A, typename = void>
struct _ptr_has_rank_fn : std::false_type {};
template<typename A>
struct _ptr_has_rank_fn<A, std::void_t<decltype(std::declval<const A&>().rank())>>
    : std::true_type {};
template<typename A, typename = void>
struct _ptr_has_extent_fn : std::false_type {};
template<typename A>
struct _ptr_has_extent_fn<A, std::void_t<decltype(std::declval<const A&>().extent(0))>>
    : std::true_type {};
template<typename A>
inline int _ptr_runtime_rank_of(const A& a) {
    if constexpr (_ptr_has_rank_fn<std::decay_t<A>>::value)
        return static_cast<int>(a.rank());
    return 0;
}

template<typename T, int Rank = 0> struct ptr_array;
template<typename X> struct _is_ptr_array : std::false_type {};
template<typename U, int R> struct _is_ptr_array<ptr_array<U, R>> : std::true_type {};
template<typename X> inline constexpr bool _is_ptr_array_v = _is_ptr_array<std::decay_t<X>>::value;

// The NULL() sentinel (defined in common.h, after this header); see the
// constructor below for why the descriptor names it directly.
struct null_ptr_t;

// The string family is defined by headers included AFTER this one (see
// common.h's include order), so the few members that must hand back or accept
// a CHARACTER name them by declaration here and define the body there — the
// same arrangement ``to_arr`` and the part-reference binding already use.
class fstring_view;
class fstrs_view;
class fstring_dyn;

// ── "a CHARACTER of RUNTIME length" as an ELEMENT type ──
//
// ``f2c::fstring<0>`` is the runtime's zero-width CHARACTER marker, and its
// meaning inside a container is the one the descriptor machinery already
// gives it: a CHARACTER whose length is a RUNTIME value rather than a
// compile-time one (see ``as_char_array`` over
// ``fortran_array<fstring<0>, Rank, abi>``).  A container of such elements
// therefore stores PACKED characters — element i begins at element i's byte
// offset and is ``elem_len()`` bytes wide — and ``sizeof(T)`` is NOT that
// width (it is 1).  The trait is specialised in fortran_string.h, where the
// string family is complete; the primary template says "not one of those".
template<typename T> struct _ptr_runtime_char : std::false_type {};
template<typename T>
inline constexpr bool _ptr_runtime_char_v = _ptr_runtime_char<T>::value;

// The COMPILE-TIME byte width of one element of ``T``, for the element types
// that state one in the type itself (a fixed-length ``fstring<N>`` states
// N — the same number ``sizeof`` gives, but as the CHARACTER length the type
// means).  0 means "no compile-time CHARACTER width": either an arithmetic
// element (whose width IS ``sizeof``) or the runtime-length marker above.
template<typename T> struct _ptr_elem_width {
    static constexpr std::size_t value = 0;
};

// The VALUE type an association materializes to.  For every compiled-width
// element it is ``arr<T, R>`` (rank 1 when Rank is erased/0); for the
// runtime-length CHARACTER marker it is an array of CHARACTER VALUES
// (``fstring_dyn``), because a zero-width CHARACTER is not the value of
// anything.  Specialised beside the string family, where that type is
// complete.
template<typename T, int Rank = 0>
struct _ptr_to_arr_type {
    using type = arr<T, (Rank > 0 ? Rank : 1)>;
};
template<typename T>
struct _ptr_flat_arr_type {
    using type = arr<T, 1>;
};

// A NON-DEDUCED spelling of a template parameter: it keeps the parameter's
// default (the element type) in force, so an operand still converts to it
// exactly as a plain ``const T&`` parameter allowed, while leaving the
// ``enable_if`` on that parameter available to switch the family off.
template<typename T> struct _ptr_nondeduced { using type = T; };
template<typename T> using _ptr_nondeduced_t = typename _ptr_nondeduced<T>::type;

// Whether an operand has the runtime's array-value materialization hook.
// Asked here so the two broadcast/assign families below can each state when
// they apply, instead of one silently capturing the other's operands.
template<typename V, typename = void>
struct _ptr_has_to_arr : std::false_type {};
template<typename V>
struct _ptr_has_to_arr<V, std::void_t<
    decltype(std::declval<const V&>().to_arr())>> : std::true_type {};
template<typename V>
inline constexpr bool _ptr_has_to_arr_v = _ptr_has_to_arr<V>::value;

// A PACKED CHARACTER element type: one that states its width in the type (a
// ``fstring<N>``) or is the runtime-length marker (``fstring<0>``), whose
// elements are packed characters whose width the container records.  An
// OWNING string type is neither — its characters live in that string's own
// storage, which no stride-based association can address.
template<typename E>
inline constexpr bool _ptr_is_packed_char_v =
    (_ptr_elem_width<E>::value > 0) || _ptr_runtime_char_v<E>;

// ── Is one element type CONVERTIBLE to another, element by element? ────
// Two CHARACTER arrays whose element widths differ are still the same
// Fortran object kind (F2018 7.4.4.2 makes each element its own value of its
// own declared length), so a pointer/array operation between them converts
// element by element — pad or truncate, the assignment rule (10.2.1.3) — as
// long as BOTH elements ARE their characters.  An OWNING string element is
// not, and neither is a non-CHARACTER one: those keep exact type identity.
template<typename A, typename B>
struct _ptr_elem_like
    : std::bool_constant<
          std::is_same_v<A, B>
          || (_ptr_is_packed_char_v<A> && _ptr_is_packed_char_v<B>)> {};
template<typename A, typename B>
inline constexpr bool _ptr_elem_like_v = _ptr_elem_like<A, B>::value;

// The BASE ADDRESS of an association, as THIS container's element pointer.
// Two element types that are both packed CHARACTERs describe the same bytes
// at possibly different widths (F2018 7.4.4.2 — a pointer's LEN is the
// association's, and a CHARACTER target's storage is characters either way),
// so that conversion is a reinterpretation and not an element conversion.
// Every other pair keeps the exact identity the old ``static_cast`` implied,
// which is what makes a storage-shape mismatch a loud build failure.
template<typename T, typename U>
inline T* _ptr_bind_base(U* p) {
    if constexpr (_ptr_is_packed_char_v<T> && _ptr_is_packed_char_v<U>)
        return reinterpret_cast<T*>(p);
    else
        return const_cast<T*>(p);
}

// The BYTE width of one element of a BINDING TARGET: the target's own
// descriptor is the authority where it states one (``elem_len_bytes`` — the
// native span, which a runtime-length CHARACTER array records its element
// length in), and the element type's stated width otherwise.
template<typename A, typename = void>
struct _ptr_src_elem_width {
    template<typename E>
    static std::size_t get(const A&, E*) {
        return static_cast<std::size_t>(_ptr_elem_width<std::decay_t<E>>::value);
    }
};
template<typename A>
struct _ptr_src_elem_width<A, std::void_t<
    decltype(std::declval<const A&>().elem_len_bytes())>> {
    template<typename E>
    static std::size_t get(const A& a, E*) {
        return static_cast<std::size_t>(a.elem_len_bytes());
    }
};

template<typename T, int Rank>
struct ptr_array {
    // The element type, stated as every array-shaped operand in the runtime
    // states it: a POINTER array IS an array to Fortran, so a consumer that
    // must name its element (the implied-DO's materialization takes the
    // generator's leaf type) reads the same member it reads on ``arr``
    // (measured: gap_dg_array_constructor_9's ``(/(gen(i), i=1,order)/)``).
    using value_type = T;
    T* data_ = nullptr;
    std::size_t size_ = 0;
    // Lower bound of dimension 1.  ALLOCATE(p(lo:hi)) keeps ``lo`` as the
    // pointer's own bound (F2018 9.7.1.2), and every access below is
    // ``data_[(i - lb_) * stride_]``; a fresh association resets it to 1.
    int lb_ = 1;
    // FLAT element stride of the association — the distance between
    // consecutive elements of the object the pointer designates.
    //
    // A POINTER may be associated with an array SECTION whose elements are
    // not adjacent (F2018 9.7.1 R927: ``p => a(1:9:2)``), and the
    // association then denotes every second element of ``a`` — exactly what
    // the reference compiler keeps (``-fdump-tree-original`` records the
    // section's stride in the descriptor; ``size(p)`` is 5 and
    // ``is_contiguous(p)`` is false for that association).  This container
    // stored only a base pointer and a length, so every strided association
    // was REFUSED at the call site (the loud guard this field replaces) —
    // the representation, not the program, was the limit.
    //
    // 1 for every contiguous association (a whole array, an allocation, a
    // contiguous section), which is what makes the field inert everywhere
    // else.  It applies to the FLAT (column-major) walk: a rank-N
    // association is materialized before it is bound, so only a rank-1
    // association ever sets it.
    int stride_ = 1;
    // Per-dimension lower bounds, for a rank-N association.  A pointer's
    // bounds ARE its target's (F2018 9.7.1.2), and a target declared
    // ``b(-5:5, 10:20, 0:3)`` states one per dimension — recording only
    // dimension 1 answered LBOUND(p, 2) with dimension 1's bound
    // (measured: gap_dg_pointer_assign_4's ``multdim``, which checks all
    // three).  ``lbs_`` is read through ``lbound(d)`` and the indexing
    // below; ``lb_`` remains the dimension-1 answer every flat site reads.
    int lbs_[7] = {1, 1, 1, 1, 1, 1, 1};
    // ASSOCIATION STATUS — a fact of its own, not ``data_ != nullptr``.
    //
    // F2018 16.9.160 p1: a pointer is associated when its target is a
    // zero-SIZED object too, and such an object has no element address.  A
    // pointer bound to ``integer, target :: a(2,0)`` therefore has a null
    // ``data_`` while being associated, and reading the pointer's value to
    // answer the inquiry reported it disassociated (measured:
    // gap_dg_associated_5's ``ptr => ILA1`` with ILA1(2, 4:3), and
    // gap_dg_associated_2's ``a(2,0,2)``).
    bool assoc_ = false;
    bool owns_ = false;   // true only when ``resize`` allocated the storage.
                          // ``data_`` may point at someone else's storage
                          // (``p => t`` / ``p => arr``), and freeing that is
                          // the very bug the explicit-DEALLOCATE rule
                          // exists to prevent.
    // ── Multi-dimensional SHAPE of the current association ────────
    // A POINTER dummy declared ``integer, dimension(:,:), pointer`` denotes a
    // RANK-2 object, and a descriptor built from it must carry both extents:
    // Flat ``size_`` alone makes every descriptor site answer
    // ``extent(1) == 0``, and the callee then indexes shift(j,k) off the end
    // (measured: gap_dg_eoshift_5's ``shift(s2,s3)`` segfaulted on a
    // descriptor of {1200, 0}).  ``ndim_ == 0`` means "shape not recorded" and
    // falls back to the flat rank-1 answer, so nothing else changes.
    int ndim_ = 0;
    int decl_rank_ = (Rank > 0 ? Rank : 1);
    int ext_[7] = {0, 0, 0, 0, 0, 0, 0};
    // ── Per-dimension ELEMENT STEPS of a strided association ──────
    // A pointer may designate a section whose elements are not adjacent in
    // ANY of its dimensions (F2018 9.7.1 R927: ``c => b(::2,:)`` selects
    // every second element of dimension 1, ``b(::1,::2)`` every second COLUMN),
    // and the association then denotes exactly those elements.  ``stride_``
    // above states the FLAT step, which is only expressible when the elements
    // ARE one arithmetic run (a rank-1 stepped section, ``p => a(1:9:2)``);
    // a rank-N association needs one step per dimension, which is what the
    // reference compiler records in the descriptor it builds
    // (``-fdump-tree-original``: one ``stride`` per dimension, and its
    // ``is_contiguous`` walks them against the running product).
    //
    // ``steps_[k] == 0`` means "not recorded": the association is dense in
    // that dimension and every reader falls back to the flat ``stride_``, so
    // every existing path (allocation, whole-array bind, contiguous section)
    // is byte-identical.  Only a strided rank-N section bind records them.
    int steps_[7] = {0, 0, 0, 0, 0, 0, 0};

    // ── The ELEMENT WIDTH of the association, when it is a runtime value ──
    // A CHARACTER pointer's LEN is a property of the ASSOCIATION, not of any
    // C++ element: ``character(:), pointer :: p(:)`` takes its length from
    // the target on each association (F2018 7.4.4.2), while
    // ``character(len=l), pointer :: q(:)`` fixes it once at procedure entry
    // from ``l``.  Neither is a compile-time fact, so neither can be the
    // element type's ``sizeof``.  ``elem_`` is the byte width for the
    // runtime-length element marker (``fstring<0>``); it stays 0 for every
    // other element type, whose width IS ``sizeof(T)``/``_ptr_elem_width``.
    //
    // Both fields are stated UNCONDITIONALLY, for every element type: a
    // CHARACTER pointer crosses the ABI as ``void*`` to this very object, and
    // the callee may name a different element type for the same bytes (a
    // ``character(len=*), pointer`` dummy over a ``character(len=5)``
    // pointer actual reads it through the runtime-length marker).  The
    // object must therefore describe itself identically under either
    // spelling, which a per-instantiation field could not.
    std::size_t elem_ = _ptr_elem_width<T>::value;
    // Whether ``elem_`` was FIXED by the pointer's own declaration (a LEN
    // expression — ``character(len=l), pointer``), as opposed to being
    // established by an association or an ALLOCATE type-spec (the deferred
    // case).  Only a DEFERRED length type parameter takes the target's length
    // (F2018 7.4.4.2); a declared one keeps its own across every
    // association, so the binding must not overwrite it.
    bool len_bound_ = false;

    ptr_array() = default;
    ptr_array(T* data, std::size_t sz) : data_(data), size_(sz) {}
    // ``p => NULL()`` — the declaration's initializer, and a pointer
    // assignment's disassociating right-hand side.  ``scalar_ptr`` states the
    // same pair; a pointer ARRAY needs it too, or the declaration that
    // initializes it (``integer, pointer :: pa(:) => NULL()``) has no
    // constructor and no libstdc++ conversion covers a braced null sentinel
    // (measured: gap_dg_optional_absent_1 and three siblings).
    ptr_array(null_ptr_t) {}
    ptr_array& operator=(null_ptr_t) { this->nullify(); return *this; }

    // Destructor does NOT auto-free — Fortran POINTER semantics require
    // explicit DEALLOCATE. Owned memory is managed via resize()/deallocate().

    T* data() { return data_; }
    const T* data() const { return data_; }
    std::size_t size() const { return size_; }
    // The association's flat element stride (1 unless the pointer designates
    // a stepped SECTION).  Exposed because ``data()`` names the FIRST
    // element's address, not a contiguous run: a consumer that copies
    // ``size()`` elements from ``data()`` — unformatted I/O — would take the
    // elements between them instead.  Asked here, every such consumer makes
    // the same decision ``flat_elem`` does.
    int elem_stride() const { return stride_; }
    // The element step of DIMENSION *d* of this association, in elements.
    // ``steps_`` is the recorded per-dimension association (a strided rank-N
    // section bind); zeros mean "dense in that dimension", whose step is the
    // running product of the extents before it — the same formula every
    // descriptor factory states, so a recorded and a derived answer cannot
    // disagree about a dense dimension.
    ptrdiff_t elem_stride(int d) const {
        if (d < 0 || d >= 7) return 1;
        if (steps_[d] != 0) return static_cast<ptrdiff_t>(steps_[d]);
        ptrdiff_t run = 1;
        for (int k = 0; k < d; ++k) {
            const int e = extent(k);
            if (e <= 0) return 0;
            run *= e;
        }
        return run * static_cast<ptrdiff_t>(stride_);
    }
    // IS_CONTIGUOUS's answer for the object this pointer designates
    // (F2018 16.9.96).  Walking the association in array element order, each
    // dimension's step must be the running product of the extents before it
    // — the same rule ``fortran_array::contiguous`` states for a descriptor,
    // because this object IS that descriptor's other spelling.
    //
    // A rank-1 association reduces to ``stride_ == 1``, which is what this
    // used to answer for every case: a rank-N bind recorded only the flat
    // stride 1, so ``c => b(::2,:)`` was reported contiguous although its
    // dimension-0 elements are two apart (measured: gap_dg_is_contiguous_2's
    // ``c => b(::2,:)`` then ``fail_ar (c, .false.)``, STOP 15).
    bool contiguous() const {
        long long run = 1;
        const int _r = ndim_ > 0 ? ndim_ : 1;
        for (int k = 0; k < _r; ++k) {
            const long long st =
                static_cast<long long>(elem_stride(k));
            if (st != run) return false;
            const long long e = static_cast<long long>(extent(k));
            if (e <= 0) return true;   // a zero extent: no elements to split
            run *= e;
        }
        return true;
    }
    // ── Bounds, for the LBOUND/UBOUND inquiries ───────────────────────
    // A pointer array's own bounds are the ones its allocation/target gave
    // it.  This representation records only the element COUNT, so the
    // bound it can state is the 1-based span it addresses (``p(i)`` is
    // ``data_[i - 1]``).  ``f2c::lbound`` / ``f2c::ubound`` are written
    // against exactly this pair (extent + lbound, the latter beside
    // ``extent`` below), so a deferred-shape base answers a section bound
    // at RUN time instead of refusing it at lowering time.
    int lbound(int d = 0) const {
        if (d > 0 && ndim_ > 0 && d < ndim_) return lbs_[d];
        return lb_;
    }

    // ── The association's ELEMENT WIDTH ───────────────────────────────
    // ``elem_len()`` is the byte width of ONE element of the object this
    // pointer designates — the number a CHARACTER association carries as its
    // LEN type parameter.  For an arithmetic element or a fixed-length
    // CHARACTER it is the type's own width; for the runtime-length marker it
    // is the value the association recorded.
    std::size_t elem_len() const { return _elem_span(); }
    // The pointer's OWN LEN, fixed once at procedure entry from the
    // declaration's length expression (``character(len=l), pointer``).  A
    // declared length parameter never changes across associations
    // (F2018 7.4.4.2), which is what ``len_bound_`` then states to the
    // binding below.
    void set_elem_len(std::size_t n) {
        if constexpr (_ptr_runtime_char_v<T>) { elem_ = n; len_bound_ = true; }
    }

    // The CHARACTER view of one element (the runtime-length arm of
    // ``_elem_at``).  Declared here and defined in fortran_string.h, where
    // ``fstring_view`` is complete.
    template<typename U = T, std::enable_if_t<_ptr_runtime_char_v<U>, int> = 0>
    fstring_view elem_view(const T* at) const;

    // ALLOCATE(p(lo:hi)) / a declared bound: ``set_lbound(dim, lo)``.
    // ``dim`` is ZERO-BASED, the convention every other container here uses
    // (``arr::_lb[dim]``, ``fortran_array::set_lbound(dim, ...)``) and the
    // one the emitter's declaration path (``emitter._emit_var_decl``) and the
    // ALLOCATE lowering pass — ``enumerate(lbs)`` and a 0-based ``dim``.
    // Reading it as 1-based silently DROPPED dimension 1's bound (the call
    // ``set_lbound(0, -1)`` matched neither arm), so an ALLOCATE with a
    // non-unity lower bound left ``lb_`` at 1: ``allocate(t(-1:5))`` then
    // answered ``lbound(t) == 1`` and indexed one element off (measured:
    // gap_dg_PR85868A's ``call p(t, e(1))`` — ``a(1)`` read ``t(0)``).
    void set_lbound(int d, int v) {
        if (d >= 0 && d < 7) {
            lbs_[d] = v;
            if (d == 0) lb_ = v;
        }
    }

    // ── Element access: one rule, two shapes ─────────────���────────────
    // Every accessor below names a FLAT element index and hands back "the
    // element".  What that object IS depends on the element type:
    //
    //   arithmetic / fixed-length CHARACTER   ``T&`` — a reference to storage
    //                                         whose width is the type's
    //   runtime-length CHARACTER (``fstring<0>``)
    //                                         a CHARACTER VIEW over
    //                                         ``elem_len()`` bytes.  There is
    //                                         no ``T`` object to refer to: the
    //                                         elements are packed characters
    //                                         and the width belongs to the
    //                                         ASSOCIATION (F2018 7.4.4.2).
    //
    // Returning `decltype(auto)` keeps the reference arm byte-for-byte what
    // it was (every ``p(i) = x`` site still writes the pointee) and gives the
    // packed arm the value it denotes.  Both arms are asserted against the
    // same null rule the old accessors stated.
    decltype(auto) flat_elem(std::size_t i) {
        assert(data_ != nullptr || size_ == 0);
        return _elem_at(i);
    }
    decltype(auto) flat_elem(std::size_t i) const {
        assert(data_ != nullptr || size_ == 0);
        return _elem_at(i);
    }

    // Fortran 1-based () indexing
    // Collapse a Fortran subscript list to a flat element index.  The
    // extents come from the recorded shape, so a rank-N pointer indexes
    // column-major exactly as ``operator()(i, j)`` does: ``i1`` advances one
    // element, ``i2`` one extent(0), and so on.
    template<typename... Rest>
    std::size_t _flat_index(int i, int j, int k, Rest... rest) const {
        const int subs[sizeof...(Rest) + 3] = {i, j, k, static_cast<int>(rest)...};
        constexpr int n = static_cast<int>(sizeof...(Rest)) + 3;
        std::size_t idx = static_cast<std::size_t>(subs[0] - lb_);
        int stride = extent(0);
        for (int d = 1; d < n; ++d) {
            idx += static_cast<std::size_t>(subs[d] - lbound(d)) *
                   static_cast<std::size_t>(stride);
            stride *= extent(d);
        }
        return idx;
    }

    decltype(auto) operator()(int i) {
        assert(data_ != nullptr || size_ == 0);
        return _elem_at(static_cast<std::size_t>(i - lb_));
    }
    decltype(auto) operator()(int i) const {
        assert(data_ != nullptr || size_ == 0);
        return _elem_at(static_cast<std::size_t>(i - lb_));
    }

    // Rank-2 indexing ``p(i, j)`` — COLUMN-major, the Fortran order every
    // other array shape in this runtime stores (F2018 9.5.3.3): the first
    // subscript varies fastest.  The extents come from the recorded shape,
    // which the rank-2 ALLOCATE above sets; dimension 1 keeps ``lb_`` as its
    // lower bound and the higher dimensions are 1-based (this container
    // records one lower bound, exactly as its declaration does).
    decltype(auto) operator()(int i, int j) {
        assert(data_ != nullptr || size_ == 0);
        return _elem_at(static_cast<std::size_t>(
            (i - lb_) + (j - lbound(1)) * extent(0)));
    }
    decltype(auto) operator()(int i, int j) const {
        assert(data_ != nullptr || size_ == 0);
        return _elem_at(static_cast<std::size_t>(
            (i - lb_) + (j - lbound(1)) * extent(0)));
    }

    // Rank 3+ indexing — the same column-major rule (first subscript varies
    // fastest), folded over the recorded extents.  A POINTER dummy may be
    // declared at any rank (``complex, dimension(:,:,:), pointer :: work``),
    // and the two fixed overloads above stopped at rank 2, so a rank-3
    // reference emitted ``p(i, j, k)`` against a container with no such
    // operator (measured: gap_dg_pointer_intent_6).  The first dimension's
    // recorded lower bound is ``lb_``; the higher ones are 1-based, exactly
    // as the rank-2 overload states.
    template<typename... Rest>
    decltype(auto) operator()(int i, int j, int k, Rest... rest) {
        assert(data_ != nullptr || size_ == 0);
        return _elem_at(_flat_index(i, j, k, rest...));
    }
    template<typename... Rest>
    decltype(auto) operator()(int i, int j, int k, Rest... rest) const {
        assert(data_ != nullptr || size_ == 0);
        return _elem_at(_flat_index(i, j, k, rest...));
    }

    // The width of ONE element of the association, in bytes.  Asked once,
    // here, so every consumer (element addressing, I/O, LEN, ALLOCATE) reads
    // the same answer — the rule ``char_array_elem_len`` states for the
    // descriptor spelling of the same array.
    std::size_t _elem_span() const {
        if constexpr (_ptr_runtime_char_v<T>) return elem_;
        else return _ptr_elem_width<T>::value ? _ptr_elem_width<T>::value
                                              : sizeof(T);
    }
    // The ELEMENT OFFSET from ``data_`` for a FLAT (column-major) index.
    //
    // A DENSE association is one arithmetic run: element *i* sits ``stride_``
    // elements further on, which is what every association this container
    // made before strided rank-N binds needs.  An association with RECORDED
    // per-dimension steps (``steps_``) is not one run — ``c => b(::1,::2)``
    // visits every element of a column and then skips to the one two columns
    // on — so the flat index is decomposed over the recorded extents and
    // folded with those steps instead.  One implementation, so the element
    // accessors, ``flat_elem`` and the descriptor bridge cannot disagree
    // about which element an index names.
    ptrdiff_t _flat_off(std::size_t i) const {
        bool recorded = false;
        for (int k = 0; k < 7; ++k)
            if (steps_[k] != 0) { recorded = true; break; }
        if (!recorded)
            return static_cast<ptrdiff_t>(i) *
                   static_cast<ptrdiff_t>(stride_);
        ptrdiff_t off = 0;
        std::size_t rem = i;
        const int r = ndim_ > 0 ? ndim_ : 1;
        for (int k = 0; k < r; ++k) {
            const std::size_t e =
                static_cast<std::size_t>(extent(k) > 0 ? extent(k) : 1);
            off += static_cast<ptrdiff_t>(rem % e) * elem_stride(k);
            rem /= e;
        }
        return off;
    }
    // The BYTE distance from element 0 to element *i*: ``stride_`` element
    // steps, each ``_elem_span()`` bytes wide.  For a compiled-width element
    // this is exactly the old ``data_[i * stride_]``.
    std::size_t _flat_byte_off(std::size_t i) const {
        return static_cast<std::size_t>(_flat_off(i))
               * static_cast<std::size_t>(_elem_span());
    }
    // Flat element *i*, in the shape its element type states (see the
    // element-access comment above).
    decltype(auto) _elem_at(std::size_t i) {
        if constexpr (_ptr_runtime_char_v<T>)
            return elem_view(data_ + _flat_byte_off(i));
        else
            return (data_[_flat_off(i)]);
    }
    decltype(auto) _elem_at(std::size_t i) const {
        if constexpr (_ptr_runtime_char_v<T>)
            return elem_view(data_ + _flat_byte_off(i));
        else
            return static_cast<const T&>(data_[_flat_off(i)]);
    }

    // Section notation over the pointer-array view: ``p({2, 3})`` is the
    // Fortran ``p(2:3)``.  This type is what a POINTER/allocatable alias
    // binds to, so the same section a real array accepts has to work here —
    // the emitter writes braces for every array shape.  A section is a
    // non-owning f2c::arr over the same storage, so it reads and writes the
    // pointee exactly as ``p(i)`` does.
    //
    // A STEPPED section ``p({lo, hi, st})`` (the ``p(::st)`` spelling whose
    // bounds a deferred-shape base can only state at run time) is not a
    // contiguous run: the elements it denotes are ``section_count`` values
    // ``st`` apart.  One exception to the non-owning rule, stated by the
    // standard rather than chosen here: a non-contiguous section used as a
    // VALUE / passed as an actual is associated through a TEMPORARY
    // (F2018 15.5.5.2, the same copy-in a slice of any other array gets), so
    // the stepped form materializes it — ``arr::slice_stride``'s own walk,
    // which is the one implementation of "every step-th element".
    f2c::arr<T, 1> operator()(std::initializer_list<int> il) {
        return _section(il, false);
    }
    f2c::arr<T, 1> operator()(std::initializer_list<int> il) const {
        return _section(il, true);
    }

    f2c::arr<T, 1> _section(std::initializer_list<int> il, bool as_const) const {
        auto it = il.begin();
        int lo = il.size() >= 1 ? it[0] : 1;
        int hi = il.size() >= 2 ? it[1] : lo;
        int st = il.size() >= 3 && it[2] ? it[2] : 1;
        T* base = as_const ? const_cast<T*>(data_) : data_;
        // ``st`` stays in the pointer's own elements; the association's
        // stride is the raw-element scale the section walk applies, so
        // ``p => a(1:9:2)`` then ``p(2:4:2)`` composes without either one
        // having to know the other's units.
        return ptr_array_section<T>(base, size_, lo, hi, st, lb_, stride_);
    }

    // The OPEN-BOUND tags (``p(:)`` / ``p(:hi)`` / ``p(lo:)``): only the array
    // knows the elided bound, so it is resolved here against this object's own
    // span — the same contract the emitter's section notation has for every
    // array type (``f2c::sec::all`` / ``upto`` / ``from``).  Defined in
    // array_v2.h beside those tag types, which this header is included before.
    // The tag TYPES are named directly (not deduced): array_v2.h declares
    // them, and this header is included before it, so a deduced
    // ``_is_open_tag<Tag>`` trait is not usable here.  They are a closed,
    // documented family of three — the section machinery's own vocabulary —
    // and the runtime this mirrors resolves each against the array's bounds.
    f2c::arr<T, 1> operator()(all_bound) const;
    f2c::arr<T, 1> operator()(upto_bound t) const;
    f2c::arr<T, 1> operator()(from_bound t) const;

    // ── Rank-N section notation: p({lo,hi}, {lo,hi}...) ─────────────
    // A pointer array is a rank-N object when its allocation recorded a
    // shape, and the same brace subscript a plain array accepts has to work
    // on it — the emitter writes braces for EVERY array shape.  The arity is
    // the section's rank (F2018 9.5.3.2), and the result is the same lazy
    // section handle ``arr`` produces, over this pointer's storage.
    //
    // The slots are written exactly as ``arr``'s are: a braced bound pair is
    // ``std::initializer_list<int>`` (a braced-init-list does not take part
    // in template argument deduction, so that type is spelled out), and
    // every other slot is DEDUCED — a fixed subscript (int) or an open-bound
    // tag.  One overload per combination, as in ``arr``; the arities used by
    // the corpora are 1 (already above), 2 and 3.
    //
    // Defined in array_v2.h, where ``arrs_section`` and the section scan are
    // complete — the same arrangement the open-bound tags above use.
    f2c::arrs_section<T, 2> operator()(std::initializer_list<int> x1,
                                       std::initializer_list<int> x2) const;
    template<typename A2>
    f2c::arrs_section<T, 2> operator()(std::initializer_list<int> x1,
                                       A2 x2) const;
    template<typename A1>
    f2c::arrs_section<T, 2> operator()(A1 x1,
                                       std::initializer_list<int> x2) const;
    f2c::arrs_section<T, 3> operator()(std::initializer_list<int> x1,
                                       std::initializer_list<int> x2,
                                       std::initializer_list<int> x3) const;
    template<typename A3>
    f2c::arrs_section<T, 3> operator()(std::initializer_list<int> x1,
                                       std::initializer_list<int> x2,
                                       A3 x3) const;
    template<typename A2>
    f2c::arrs_section<T, 3> operator()(std::initializer_list<int> x1, A2 x2,
                                       std::initializer_list<int> x3) const;
    template<typename A1>
    f2c::arrs_section<T, 3> operator()(A1 x1,
                                       std::initializer_list<int> x2,
                                       std::initializer_list<int> x3) const;
    template<typename A2, typename A3>
    f2c::arrs_section<T, 3> operator()(std::initializer_list<int> x1, A2 x2,
                                       A3 x3) const;
    template<typename A1, typename A3>
    f2c::arrs_section<T, 3> operator()(A1 x1,
                                       std::initializer_list<int> x2,
                                       A3 x3) const;
    template<typename A1, typename A2>
    f2c::arrs_section<T, 3> operator()(A1 x1, A2 x2,
                                       std::initializer_list<int> x3) const;
    template<typename A1, typename A2,
             std::enable_if_t<
                 (std::is_integral_v<std::decay_t<A1>>
                  || std::is_same_v<std::decay_t<A1>, all_bound>
                  || std::is_same_v<std::decay_t<A1>, upto_bound>
                  || std::is_same_v<std::decay_t<A1>, from_bound>)
                 && (std::is_integral_v<std::decay_t<A2>>
                     || std::is_same_v<std::decay_t<A2>, all_bound>
                     || std::is_same_v<std::decay_t<A2>, upto_bound>
                     || std::is_same_v<std::decay_t<A2>, from_bound>)
                 && (std::is_same_v<std::decay_t<A1>, all_bound>
                     || std::is_same_v<std::decay_t<A1>, upto_bound>
                     || std::is_same_v<std::decay_t<A1>, from_bound>
                     || std::is_same_v<std::decay_t<A2>, all_bound>
                     || std::is_same_v<std::decay_t<A2>, upto_bound>
                     || std::is_same_v<std::decay_t<A2>, from_bound>), int> = 0>
    f2c::arrs_section<T, 2> operator()(A1 x1, A2 x2) const;
    template<typename A1, typename A2, typename A3,
             std::enable_if_t<
                 (std::is_integral_v<std::decay_t<A1>>
                  || std::is_same_v<std::decay_t<A1>, all_bound>
                  || std::is_same_v<std::decay_t<A1>, upto_bound>
                  || std::is_same_v<std::decay_t<A1>, from_bound>)
                 && (std::is_integral_v<std::decay_t<A2>>
                     || std::is_same_v<std::decay_t<A2>, all_bound>
                     || std::is_same_v<std::decay_t<A2>, upto_bound>
                     || std::is_same_v<std::decay_t<A2>, from_bound>)
                 && (std::is_integral_v<std::decay_t<A3>>
                     || std::is_same_v<std::decay_t<A3>, all_bound>
                     || std::is_same_v<std::decay_t<A3>, upto_bound>
                     || std::is_same_v<std::decay_t<A3>, from_bound>)
                 && (std::is_same_v<std::decay_t<A1>, all_bound>
                     || std::is_same_v<std::decay_t<A1>, upto_bound>
                     || std::is_same_v<std::decay_t<A1>, from_bound>
                     || std::is_same_v<std::decay_t<A2>, all_bound>
                     || std::is_same_v<std::decay_t<A2>, upto_bound>
                     || std::is_same_v<std::decay_t<A2>, from_bound>
                     || std::is_same_v<std::decay_t<A3>, all_bound>
                     || std::is_same_v<std::decay_t<A3>, upto_bound>
                     || std::is_same_v<std::decay_t<A3>, from_bound>), int> = 0>
    f2c::arrs_section<T, 3> operator()(A1 x1, A2 x2, A3 x3) const;
    f2c::arrs_section<T, 4> operator()(std::initializer_list<int> x1,
                                       std::initializer_list<int> x2,
                                       std::initializer_list<int> x3,
                                       std::initializer_list<int> x4) const;
    template<typename A3, typename A4>
    f2c::arrs_section<T, 4> operator()(std::initializer_list<int> x1,
                                       std::initializer_list<int> x2,
                                       A3 x3, A4 x4) const;
    template<typename A4>
    f2c::arrs_section<T, 4> operator()(std::initializer_list<int> x1,
                                       std::initializer_list<int> x2,
                                       std::initializer_list<int> x3,
                                       A4 x4) const;
    template<typename A1, typename A2, typename A3, typename A4,
             std::enable_if_t<
                 (std::is_integral_v<std::decay_t<A1>>
                  || std::is_same_v<std::decay_t<A1>, all_bound>
                  || std::is_same_v<std::decay_t<A1>, upto_bound>
                  || std::is_same_v<std::decay_t<A1>, from_bound>)
                 && (std::is_integral_v<std::decay_t<A2>>
                     || std::is_same_v<std::decay_t<A2>, all_bound>
                     || std::is_same_v<std::decay_t<A2>, upto_bound>
                     || std::is_same_v<std::decay_t<A2>, from_bound>)
                 && (std::is_integral_v<std::decay_t<A3>>
                     || std::is_same_v<std::decay_t<A3>, all_bound>
                     || std::is_same_v<std::decay_t<A3>, upto_bound>
                     || std::is_same_v<std::decay_t<A3>, from_bound>)
                 && (std::is_integral_v<std::decay_t<A4>>
                     || std::is_same_v<std::decay_t<A4>, all_bound>
                     || std::is_same_v<std::decay_t<A4>, upto_bound>
                     || std::is_same_v<std::decay_t<A4>, from_bound>)
                 && (std::is_same_v<std::decay_t<A1>, all_bound>
                     || std::is_same_v<std::decay_t<A1>, upto_bound>
                     || std::is_same_v<std::decay_t<A1>, from_bound>
                     || std::is_same_v<std::decay_t<A2>, all_bound>
                     || std::is_same_v<std::decay_t<A2>, upto_bound>
                     || std::is_same_v<std::decay_t<A2>, from_bound>
                     || std::is_same_v<std::decay_t<A3>, all_bound>
                     || std::is_same_v<std::decay_t<A3>, upto_bound>
                     || std::is_same_v<std::decay_t<A3>, from_bound>
                     || std::is_same_v<std::decay_t<A4>, all_bound>
                     || std::is_same_v<std::decay_t<A4>, upto_bound>
                     || std::is_same_v<std::decay_t<A4>, from_bound>), int> = 0>
    f2c::arrs_section<T, 4> operator()(A1 x1, A2 x2, A3 x3, A4 x4) const;

    // Iteration over ELEMENTS.  For a compiled-width element the pointer
    // arithmetic is the storage's own; a runtime-length association packs its
    // elements, so the range walk goes through the element accessor (the same
    // range-for spelling that already reached this container).
    T* begin() { return data_; }
    T* end() { return data_ + size_; }
    const T* begin() const { return data_; }
    const T* end() const { return data_ + size_; }

    // Fortran SCALAR assignment: p = 0.0  →  broadcast over the elements.
    //
    // Intrinsic assignment (F2018 10.2.1.3) writes the VALUE into the
    // existing object; for a POINTER it never re-associates the pointer, so
    // this fills the elements the pointer ALREADY HAS and allocates nothing.
    // A scalar is conformable with any shape, so it reaches every element —
    // the whole array, not just the first.
    //
    // The elements are the ones the pointer currently holds.  A
    // DISASSOCIATED (or zero-length) pointer has none to write, and
    // referencing one is not conforming Fortran — gfortran itself faults on
    // it.  Guarding on ``size_`` rather than dereferencing ``data_`` keeps
    // the write a no-op there, the same safe sink ``operator()`` and
    // ``flat_elem`` document for the accesses Fortran leaves undefined; it
    // is deliberately NOT asserted by a test, since the reference program
    // cannot state that case either.
    //
    // The constraint admits only the ELEMENT type (and what converts to it,
    // via the implicit conversion of ``v``): a scalar of an incompatible type
    // resolves elsewhere and is a loud build failure, not a silent
    // reinterpretation.
    //
    // The runtime-length element type has no such value: its ``T`` is the
    // zero-width marker, and what a whole-array CHARACTER assignment stores
    // is a CHARACTER, padded/truncated to the association's element length
    // (F2018 10.2.1.3).  That family is stated separately below; this one
    // stops applying when the element type is the marker, so neither spelling
    // silently answers for the other.
    template<typename U = T, std::enable_if_t<!_ptr_runtime_char_v<U>, int> = 0>
    ptr_array& operator=(const _ptr_nondeduced_t<U>& v) {
        for (std::size_t i = 0; i < size_; ++i) flat_elem(i) = v;
        return *this;
    }

    // Whole-array CHARACTER assignment to a runtime-length association:
    // ``p = 'xyz'`` writes every element the association holds, each one
    // padded/truncated to ``elem_len()``.  The element accessor hands back a
    // view over exactly those bytes, and the view's own assignment is the
    // CHARACTER assignment rule — one implementation, not a second copy of
    // it.  Operands that ARE array values (they materialize) belong to the
    // element-wise family below, hence the exclusion.
    template<typename V,
             std::enable_if_t<_ptr_runtime_char_v<T>
                              && !_ptr_has_to_arr_v<V>, int> = 0>
    ptr_array& operator=(const V& v) {
        for (std::size_t i = 0; i < size_; ++i) _elem_at(i) = v;
        return *this;
    }

    // The runtime's ONE array-value materialization hook (``to_arr()``),
    // mirroring every other array-shaped operand (``arr``, a section, a
    // native descriptor view).  A POINTER array IS an array, and a reader
    // that asks "is this operand an array value" — the whole-array
    // assignment's exclusion, the element-wise operators, the section
    // machinery — asks exactly this member.  Without it a pointer-valued
    // FUNCTION result (``character(len=len(self)), pointer :: res(:)``)
    // was classified as a SCALAR and the whole-array assignment tried to
    // broadcast it into one element (measured:
    // gap_dg_auto_pointer_array_result_1).  Defined in array_v2.h, where
    // ``arr`` is complete — the same arrangement the section accessor above
    // uses.
    //
    // TWO element types are possible, and the runtime-length one cannot
    // materialize as ``arr<fstring<0>>`` (a zero-width CHARACTER is not the
    // materialization of anything): the value of such an element is the
    // CHARACTER it designates, so the materialized rank-1 array holds
    // CHARACTER VALUES of their own lengths — ``fstring_dyn``, exactly as
    // ``fstrs_view::to_arr`` states for the same array.  That is also what
    // lets every shared array operator (``==``, ``SUM``, ``WRITE``) reach a
    // runtime-length pointer by the route it already uses for
    // ``character(len=*), dimension(:)``.  The choice is ``_ptr_to_arr_type``.
    typename _ptr_to_arr_type<T, Rank>::type to_arr() const;
    typename _ptr_flat_arr_type<T>::type to_arr_flat() const;
    template<int SR = (Rank > 0 ? Rank : 1)>
    typename _ptr_to_arr_type<T, SR>::type to_arr_ranked() const;

    // The container's own compile-time RANK (0 when rank-erased; >0 when
    // declared with an explicit Fortran rank).
    static constexpr int _f2c_rank = Rank;
    static constexpr int _f2c_static_rank = Rank;

    // Fortran array constructor assignment: p = {1.0, 2.0, 3.0}
    // Fortran array constructor assignment: p = {1.0, 2.0, 3.0}
    ptr_array& operator=(std::initializer_list<T> il) {
        if (owns_ && data_) { delete[] data_; data_ = nullptr; }
        size_ = il.size();
        data_ = new (std::nothrow) T[size_]();
        assoc_ = true;
        owns_ = data_ != nullptr;
        if (data_) {
            std::copy(il.begin(), il.end(), data_);
        }
        return *this;
    }

    // The same statement for a runtime-length association.  A constructor
    // states the elements themselves, so each value keeps its OWN length —
    // the width recorded is the widest, which is the only one the values
    // state among themselves — and the storage is packed at that width.
    template<typename U,
             std::enable_if_t<
                 _ptr_runtime_char_v<T> && _ptr_elem_like_v<T, U>, int> = 0>
    ptr_array& operator=(std::initializer_list<U> il) {
        if (owns_ && data_) { delete[] data_; data_ = nullptr; }
        size_ = il.size();
        if constexpr (_ptr_runtime_char_v<T>) {
            // The width is the WIDEST value (Fortran requires every value of a
            // CHARACTER array constructor to be conformable with the declared
            // type, which the constructor's own type-spec states; absent one,
            // this is the only width the values state among themselves).
            std::size_t w = 0;
            for (const auto& v : il) {
                const std::size_t vw = static_cast<std::size_t>(
                    _ptr_elem_width<std::decay_t<decltype(v)>>::value
                        ? _ptr_elem_width<std::decay_t<decltype(v)>>::value
                        : sizeof(std::decay_t<decltype(v)>));
                if (vw > w) w = vw;
            }
            if (!len_bound_) elem_ = w;
            const std::size_t bytes = size_ * (elem_ ? elem_ : 1);
            data_ = bytes ? new (std::nothrow) T[bytes]() : nullptr;
            owns_ = data_ != nullptr;
            assoc_ = true;
            if (data_) std::memset(static_cast<void*>(data_), ' ', bytes);
            std::size_t i = 0;
            for (const auto& v : il) _elem_at(i++) = v;
        } else {
            data_ = new (std::nothrow) T[size_]();
            assoc_ = true;
            owns_ = data_ != nullptr;
            if (data_) std::copy(il.begin(), il.end(), data_);
        }
        return *this;
    }

    // Intrinsic assignment from any array VALUE (F2018 10.2.1.3).  A
    // POINTER statement never re-associates here: the assignment writes the
    // pointer's ELEMENTS, which is the same rule ``operator=(const T&)``
    // above follows for a scalar.  The value's own materialization
    // (``to_arr()``) is the one hook every array-shaped operand provides,
    // so one overload serves a section, a descriptor view and the flat
    // CHARACTER view a deferred-length result is written through — the last
    // of which had no candidate at all (measured:
    // gap_dg_auto_pointer_array_result_1's ``res = self`` with a
    // ``character(len=len(self)), pointer :: res(:)`` result).
    //
    // The shape comes from the EXISTING association.  An ASSOCIATED pointer
    // (``data_ != nullptr``) already designates storage — its own allocation
    // or someone else's, ``owns_`` says which — and intrinsic assignment
    // writes THAT storage in place: re-associating it here would make the
    // write land in a fresh buffer and leave the target untouched (measured:
    // gap_dg_pointer_assign_15's ``array1d => solution%x`` followed by an
    // assignment read back the component's old values).  Only a
    // DISASSOCIATED pointer (or one whose extent the value exceeds) takes
    // new storage; Fortran requires conformability for the in-place case.
    template<typename V,
             std::enable_if_t<!_ptr_runtime_char_v<T>
                              && _ptr_has_to_arr_v<V>, int> = 0>
    ptr_array& operator=(const V& v) {
        assign_elements(v.to_arr());
        return *this;
    }

    // The same statement for a runtime-length association.  The destination
    // elements are CHARACTER VIEWS over packed bytes, not storage objects, so
    // the shared element-store rule cannot serve them: a view's own
    // ``operator=`` is what writes characters (binding the view instead would
    // rebind a temporary and write nothing — measured for
    // ``ptr_array<fstring_view>``, see ``_elem_is_view`` in array_v2.h).  The
    // write therefore goes through that assignment, element by element, and
    // the source is materialized first so an overlapping operand
    // (``p = p``) is evaluated in full before the destination is defined
    // (F2018 10.2.1.3 with 7.2.1.3).
    template<typename V,
             std::enable_if_t<_ptr_runtime_char_v<T>
                              && _ptr_has_to_arr_v<V>, int> = 0>
    ptr_array& operator=(const V& v) {
        const auto a = v.to_arr();
        const std::size_t n = static_cast<std::size_t>(a.capacity());
        const std::size_t m = n < size_ ? n : size_;
        for (std::size_t i = 0; i < m; ++i) _elem_at(i) = a.data()[i];
        return *this;
    }

    template<typename V,
             std::enable_if_t<_ptr_has_to_arr_v<V>, int> = 0>
    ptr_array& assign_conforming(const V& v) {
        return (*this = v);
    }

    // Fortran intrinsic assignment to a POINTER object whose value is
    // ITSELF a ``ptr_array`` (``a%vect = b%vect`` for two pointer
    // components).  It cannot ride ``operator=``: the implicitly-declared
    // copy assignment is an exact match and would copy the members verbatim
    // — ``data_``, ``size_``, ``owns_`` — ALIASING the source's buffer
    // instead of writing the target this pointer designates (F2018 10.2.1.3,
    // 7.4.1.3).  Nor may the copy assignment be replaced to mean this: a
    // DERIVED-TYPE intrinsic assignment pointer-associates each pointer
    // component (F2018 10.2.1.3), which IS memberwise copy, so the two
    // Fortran statements need two different C++ forms and lowering picks
    // this one where the statement is an assignment to a pointer object
    // (measured: gap_dg_where_operator_assign_1's ``a1%vect = a2%vect`` in
    // an ELEMENTAL subroutine bound over ``pv(i)%vect => ia(2i-1:2i)`` left
    // ``ia`` at zero).
    template<int R2>
    void assign_elements(const ptr_array<T, R2>& v);

    // Element write into the CURRENT association (the value form; defined in
    // array_v2.h, where ``arr`` is complete).
    //
    // The VALUE's element type is a template parameter, not ``T``: intrinsic
    // assignment CONVERTS element by element (F2018 10.2.1.3), so
    // ``real, pointer :: p(:); p = (/1,2,3,4,5/)`` — an INTEGER constructor —
    // is legal Fortran and must write ``f2c_r4`` elements.  Fixing the
    // parameter at ``T`` made every such assignment a build failure
    // (measured: f90_pointer_allocate's ``p = (/1,2,3,4,5/)``).
    // ANY rank: intrinsic assignment writes the elements the pointer holds,
    // in FLAT column-major order, and the shapes conform (Fortran rejects a
    // mismatched assignment), so the rank only enters the source's type.
    // Measured (gfortran.dg/reshape-alloc.f90: ``integer, pointer :: resh(:,:)``
    // assigned a rank-2 RESHAPE result had no candidate at all).
    template<typename U, int M>
    void assign_elements(const arr<U, M>& a);

    // Alias to [first, last) — non-owning view
    void assign(T* first, T* last) {
        data_ = first;
        size_ = (first && last) ? static_cast<std::size_t>(last - first) : 0;
        assoc_ = true;
        owns_ = false;
        stride_ = 1;
        lb_ = 1;
        for (int k = 0; k < 7; ++k) {
            lbs_[k] = 1;
            steps_[k] = 0;
        }
        ndim_ = 1;
        ext_[0] = static_cast<int>(size_);
    }

    // Alias count elements (compatibility with codegen fallback)
    void assign(std::size_t count, const T& /*val*/) {
        data_ = nullptr;
        size_ = count;
        assoc_ = false;
        owns_ = false;
        stride_ = 1;
    }

    // ALLOCATE: allocate heap memory (mimics Fortran ALLOCATE).  Returns the
    // Fortran allocation STATUS — the value the ALLOCATE statement's STAT
    // variable receives (see ``arr::resize``); a void entry point does not
    // compile once the statement assigns it.
    //
    // NO already-allocated error condition here, unlike ``arr::resize``: this
    // container IS the F90 POINTER form, and ALLOCATE of an object that is
    // already ASSOCIATED is not an error condition (F2018 7.5.6.3 — measured:
    // gfortran 13 and ifx 2021 both report STAT = 0 for the second ALLOCATE of
    // a pointer, where the same program's ALLOCATABLE reports a positive
    // value).  The old storage is released and replaced, as before.
    int resize(std::size_t n) {
        if (owns_ && data_) { delete[] data_; data_ = nullptr; }
        if constexpr (_ptr_runtime_char_v<T>) {
            // The elements are PACKED CHARACTERS, so the buffer is
            // ``n * width`` bytes.  ALLOCATE states the SHAPE first and the
            // type-spec's length afterwards (``resize`` then
            // ``resize_each``), so a first allocation has no width yet and
            // takes one byte per element — ``resize_each`` will re-shape it.
            // A pointer that already carries a width (a declared LEN, or a
            // re-ALLOCATE) allocates at that width here.
            const std::size_t w = elem_ ? elem_ : 1;
            data_ = n ? new (std::nothrow) T[n * w]() : new (std::nothrow) T[0]();
            size_ = n;
            assoc_ = true;
            owns_ = data_ != nullptr;
            if (data_ && elem_) std::memset(static_cast<void*>(data_), ' ', n * elem_);
        } else {
            data_ = new (std::nothrow) T[n]();
            size_ = data_ ? n : 0;
            assoc_ = true;
            owns_ = data_ != nullptr;
        }
        stride_ = 1;   // fresh storage is contiguous
        lb_ = 1;   // a fresh allocation has the default lower bound
        for (int k = 0; k < 7; ++k) lbs_[k] = 1;
        // The SHAPE is the new association's, not the previous one's.  A
        // rank-N association recorded extents; ALLOCATE(p(n)) replaces it
        // with a rank-1 object of extent n (F2018 9.7.1.2), so a stale
        // ``ndim_``/``ext_`` would answer SIZE from the array this pointer no
        // longer designates (measured: gap_dg_auto_char_dummy_array_1's
        // ``ptr => t`` followed by ``allocate(ptr(3))``, where SIZE still
        // answered the target's 2).
        ndim_ = 1;
        ext_[0] = static_cast<int>(size_);
        return owns_ ? 0 : 1;
    }

    // ALLOCATE(CHARACTER(LEN=<n>) :: p(m)) — the type-spec's ELEMENT length,
    // applied to the elements the association already holds.  The pointer-array
    // face of ``arr::resize_each`` / the descriptor mirror's: ``resize`` sizes
    // the association, this sets every element's declared length (the element
    // type provides ``resize(n)``, e.g. ``f2c::fstring_dyn``).  A pointer
    // association may be strided, so the walk goes through ``flat_elem`` — the
    // same element addressing every other operation here uses.
    void resize_each(std::size_t n) {
        if constexpr (_ptr_runtime_char_v<T>) {
            // ALLOCATE(CHARACTER(LEN=n) :: p(m)) — the type-spec's element
            // length, which for a runtime-length association IS the
            // association's own width (F2018 9.7.1.2: the length belongs to
            // the ALLOCATABLE object, not to any element).  The shape was
            // stated first, when the width was still unknown, so the storage
            // is re-shaped here to ``size_ * n`` bytes.
            if (elem_ != n) {
                const std::size_t keep = size_;
                if (owns_ && data_) { delete[] data_; data_ = nullptr; }
                const std::size_t bytes = keep * n;
                data_ = bytes ? new (std::nothrow) T[bytes]() : nullptr;
                owns_ = data_ != nullptr;
                elem_ = n;
            }
            if (data_) std::memset(static_cast<void*>(data_), ' ', size_ * n);
            return;
        }
        for (std::size_t i = 0; i < size_; ++i) flat_elem(i).resize(n);
    }

    // ALLOCATE(p, SOURCE=x / MOLD=x) — the pointer takes *a*'s shape
    // (F2018 9.7.1.2).  The member the free ``f2c::resize_like`` forwards to,
    // beside ``arr``'s and the descriptor mirror's own.  The extents come from
    // the operand's MATERIALIZATION — the one hook every array-shaped operand
    // provides (a section has no ``dims()`` of its own) — while the operand's
    // RANK is recorded with the shape when it states one (``_f2c_rank``): a
    // rank-N association sized only flat answers ``extent(k) == 0`` for k > 0,
    // and a later section or descriptor built from it addresses nothing.
    template<typename A,
             typename = decltype(std::declval<const A&>().to_arr())>
    int resize_like(const A& a) {
        const auto av = a.to_arr();
        constexpr int _sr = _rank_of<A>();
        int e[7] = {0, 0, 0, 0, 0, 0, 0};
        std::size_t n = 1;
        int _rr = _sr;
        if constexpr (_sr > 0) {
            for (int k = 0; k < _sr && k < 7; ++k) {
                e[k] = static_cast<int>(a.extent(k));
                n *= static_cast<std::size_t>(e[k] > 0 ? e[k] : 0);
            }
        } else if constexpr (_ptr_has_rank_fn<std::decay_t<A>>::value
                             && _ptr_has_extent_fn<std::decay_t<A>>::value) {
            _rr = _ptr_runtime_rank_of(a);
            if (_rr > 0) {
                for (int k = 0; k < _rr && k < 7; ++k) {
                    e[k] = static_cast<int>(a.extent(k));
                    n *= static_cast<std::size_t>(e[k] > 0 ? e[k] : 0);
                }
            } else {
                e[0] = av.capacity();
                n = static_cast<std::size_t>(e[0] > 0 ? e[0] : 0);
            }
        } else {
            e[0] = av.capacity();
            n = static_cast<std::size_t>(e[0] > 0 ? e[0] : 0);
        }
        const int st = resize(n);
        if constexpr (_ptr_runtime_char_v<T>) {
            if (elem_ == 0 && !len_bound_ && av.capacity() > 0) {
                const std::size_t w = av.data()[0].capacity();
                if (w > 0) resize_each(w);
            }
        }
        set_shape(_rr > 0 ? _rr : 1, e);
        return st;
    }

    // ALLOCATE(p(d0, d1, ...)) — the RANK-N form.  The statement states one
    // extent per dimension (``_shape_resize`` emits them positionally), and
    // the object is a rank-N pointer, so the storage is their product and the
    // SHAPE must be recorded: without it ``extent(k)`` answers 0 for every
    // k > 0, and a section or descriptor built over the pointer addresses
    // nothing (measured: gap_dg_is_contiguous_1's ``b(1:i*2,1:j)``).
    // ``resize(n)`` above stays the rank-1 entry point (it leaves ``ndim_``
    // flat, which ``extent`` already answers as the element count).
    template<typename... Dims>
    int resize(int d0, int d1, Dims... rest) {
        const int e[7] = {d0, d1, static_cast<int>(rest)...};
        const int r = 2 + static_cast<int>(sizeof...(rest));
        std::size_t n = 1;
        for (int k = 0; k < r; ++k)
            n *= static_cast<std::size_t>(e[k] > 0 ? e[k] : 0);
        const int st = resize(n);
        set_shape(r, e);
        return st;
    }

    // Reset to disassociated state (no ownership to release — see deallocate)
    void clear() {
        data_ = nullptr;
        size_ = 0;
        assoc_ = false;
        owns_ = false;
        stride_ = 1;
        // A disassociated pointer designates no object, so it has no shape
        // to report — the same reason ``size_`` goes to zero.
        ndim_ = 0;
        for (int k = 0; k < 7; ++k) steps_[k] = 0;
    }

    // Fortran DEALLOCATE — frees only what ``resize`` allocated.  A pointer
    // bound to someone else's storage (``p => t``) disassociates without
    // releasing it: freeing a target the program did not allocate is the
    // illegal program Fortran's own rule excludes, and doing it here would
    // corrupt the heap instead of failing visibly.
    // Returns the Fortran status (F2018 9.7.3.3): nonzero when the pointer
    // was not associated, which ``STAT=`` reports.
    int deallocate() {
        // F2018 9.7.3.3: DEALLOCATE disassociates the pointer, so the
        // reported status is the association's — never ``data_ != nullptr``
        // (a zero-sized association is associated with no address).
        const bool was = assoc_;
        if (owns_) delete[] data_;
        data_ = nullptr;
        size_ = 0;
        assoc_ = false;
        owns_ = false;
        stride_ = 1;
        ndim_ = 0;
        for (int k = 0; k < 7; ++k) steps_[k] = 0;
        return was ? 0 : 1;
    }

    // Fortran F90 pointer assignment: p => target  →  p.bind_to(target)
    void bind_to(T& target) {
        data_ = &target;
        size_ = 1;
        assoc_ = true;
        owns_ = false;
        stride_ = 1;
    }

    // Fortran array pointer to an ASSUMED-LENGTH CHARACTER array — the
    // (buffer, element length, shape) view an assumed-length / assumed-shape
    // CHARACTER dummy is bound as (``fstrs_view``).  The pointer's LEN is the
    // TARGET's (F2018 7.4.4.2), so the association takes the view's element
    // length and shape; the target's storage is packed characters of exactly
    // that width, which is what the runtime-length element arm addresses.
    // Declared here (where the binding lives) and DEFINED in fortran_string.h,
    // where the view is complete — the same arrangement ``to_arr`` uses.
    template<typename U = T, std::enable_if_t<_ptr_runtime_char_v<U>, int> = 0>
    void bind_to(const fstrs_view& target);

    // Fortran array pointer to array: p => arr  →  p.bind_to(arr)
    //
    // The target's element type need not be this container's: a CHARACTER
    // pointer's LEN is the ASSOCIATION's (F2018 7.4.4.2), so a
    // ``character(len=:), pointer :: p(:)`` binds a ``character(len=10)``
    // target.  What is required of it is that its elements ARE their
    // characters (``_ptr_elem_like``) — an array of OWNING strings keeps its
    // characters outside its element slots and cannot be addressed by a
    // stride at all, which stays a loud build failure.
    template<int N, typename U,
             std::enable_if_t<
                 _ptr_elem_like_v<T, U>, int> = 0>
    void bind_to(arr<U, N>& target) {
        size_ = static_cast<std::size_t>(target.capacity());
        assoc_ = true;
        owns_ = false;
        stride_ = 1;
        if constexpr (_ptr_runtime_char_v<T>) {
            // Packed characters at the TARGET's width, which its element type
            // states — unless this pointer's own declaration fixed the length
            // (only a DEFERRED type parameter takes the target's).
            if (!len_bound_)
                elem_ = static_cast<std::size_t>(_ptr_elem_width<U>::value);
            data_ = _ptr_bind_base<T>(const_cast<U*>(target.data()));
        } else {
            data_ = _ptr_bind_base<T>(target.data());
        }
        // F2018 9.7.1.2: a whole-array target gives the pointer the TARGET's
        // bounds, so ``ap => a`` on ``a(100:104)`` makes ap(100) the same
        // element a(100) is.  A SECTION target does not come through here —
        // the lowering emits ``ptr_array_bind_section`` for it (whose result
        // is 1-based, F2018 9.7.1.1) — so this overload sees only whole
        // arrays, and pinning 1 read the first element as a(1) of a
        // non-1-based array (measured: gap_dg_char_result_4).
        lb_ = target.lbound(0);
        for (int k = 0; k < N && k < 7; ++k) lbs_[k] = target.lbound(k);
        // The pointer's bounds are the TARGET's, rank included — a rank-2
        // target is a rank-2 pointer.
        int _e[7] = {0, 0, 0, 0, 0, 0, 0};
        for (int k = 0; k < N && k < 7; ++k) _e[k] = target.extent(k);
        set_shape(N, _e);
    }

    // Any other array-shaped target that carries its own extent — the
    // compiler-descriptor mirror an assumed-shape dummy restores
    // (``f2c::array<T, N, f2c::abi>`` = ``fortran_array``) is a class, so it
    // is neither a bare ``T`` nor an ``f2c::arr``.  It spells its element
    // pointer ``base()`` (its ``data`` member is the descriptor field) and
    // its extent ``extent(k)``; constrained on exactly those, so it cannot
    // capture a scalar.  Kept apart from the ``data()`` overload because
    // this header is included before the descriptor's.
    //
    // The target's ELEMENT type need not be this container's: a CHARACTER
    // pointer's LEN is the ASSOCIATION's (F2018 7.4.4.2), so
    // ``character(len=:), pointer :: p(:)`` binds a ``character(len=10)``
    // target — packed characters either way, at the TARGET's width.  What
    // cannot be bound is a target whose storage is not packed characters at
    // all (an array of OWNING strings, whose elements sit ``sizeof(string)``
    // apart with their characters somewhere else entirely): the constraint
    // below admits only packed CHARACTER element types, so that case stays a
    // loud build failure rather than a silently wrong stride.
    template <typename Arr,
              typename = decltype(std::declval<Arr&>().base()),
              typename = decltype(std::declval<const Arr&>().extent(0)),
              typename = std::enable_if_t<
                  !_ptr_runtime_char_v<T>
                  || _ptr_is_packed_char_v<std::decay_t<
                         decltype(std::declval<Arr&>().base()[0])>>>>
    void bind_to(Arr& target) {
        // A descriptor-shaped target states its own rank (``_f2c_rank``, the
        // constant every array representation carries); without it the
        // binding recorded only the flat element count.
        using _At = std::decay_t<Arr>;
        using _Ae = std::decay_t<decltype(std::declval<Arr&>().base()[0])>;
        int _e[7] = {0, 0, 0, 0, 0, 0, 0};
        const int _r = _rank_of<_At>();
        assoc_ = true;
        owns_ = false;
        stride_ = 1;
        if constexpr (_ptr_runtime_char_v<T>) {
            // The width is the TARGET's — unless this pointer's own
            // declaration FIXED it (``len_bound_``), because only a DEFERRED
            // length type parameter takes the target's (F2018 7.4.4.2).
            if (!len_bound_) elem_ = _ptr_src_elem_width<_At>::get(
                target, static_cast<_Ae*>(nullptr));
            data_ = _ptr_bind_base<T>(target.base());
        } else {
            data_ = _ptr_bind_base<T>(target.base());
        }
        std::size_t total = (_r > 0) ? 1 : 0;
        for (int k = 0; k < _r && k < 7; ++k) {
            _e[k] = target.extent(k);
            lbs_[k] = target.lbound(k);
            total *= static_cast<std::size_t>(_e[k] > 0 ? _e[k] : 0);
        }
        size_ = total;
        if (_r > 0) lb_ = lbs_[0];
        set_shape(_r, _e);
    }

    // Any STATIC-SHAPE container the runtime also spells ``f2c::array<T>``
    // (``farrs`` — the flat module-array form) exposes its storage through
    // ``data()``/``capacity()``/``extent(k)`` and its rank as ``_f2c_rank``,
    // like every other array representation.  Matched structurally, so no
    // layer has to name the type; ``arr`` and the descriptor mirror above
    // have their own overloads and are unchanged.
    template <typename Arr,
              typename = std::enable_if_t<
                  !_is_ptr_array_v<Arr> && !std::is_same_v<std::decay_t<Arr>, T>>,
              typename = decltype(std::declval<const Arr&>().data()),
              typename = decltype(std::declval<const Arr&>().capacity()),
              typename = decltype(std::declval<const Arr&>().extent(0)),
              typename = std::enable_if_t<(std::decay_t<Arr>::_f2c_rank > 0)>,
              typename = std::enable_if_t<
                  !_ptr_runtime_char_v<T>
                  || _ptr_is_packed_char_v<std::decay_t<
                         decltype(std::declval<const Arr&>().data()[0])>>>>
    void bind_to(Arr& target) {
        using _At = std::decay_t<Arr>;
        using _Ae = std::decay_t<decltype(std::declval<const Arr&>().data()[0])>;
        size_ = static_cast<std::size_t>(target.capacity());
        owns_ = false;
        stride_ = 1;
        lb_ = 1;
        if constexpr (_ptr_runtime_char_v<T>) {
            // Same rule as the descriptor overload above: the width belongs
            // to the association, and the TARGET states its own.
            if (!len_bound_) elem_ = _ptr_src_elem_width<_At>::get(
                target, static_cast<_Ae*>(nullptr));
            data_ = _ptr_bind_base<T>(const_cast<_Ae*>(target.data()));
            assoc_ = size_ > 0 || target.data() != nullptr;
        } else {
            data_ = _ptr_bind_base<T>(const_cast<_Ae*>(target.data()));
            assoc_ = size_ > 0 || target.data() != nullptr;
        }
        int _e[7] = {0, 0, 0, 0, 0, 0, 0};
        constexpr int _r = std::decay_t<Arr>::_f2c_rank;
        for (int k = 0; k < _r && k < 7; ++k) {
            _e[k] = target.extent(k);
            lbs_[k] = 1;
        }
        set_shape(_r, _e);
    }

    // A WHOLE-ARRAY PART REFERENCE (``vtab%rvar => x%r`` over an array of
    // derived type) designates an array of the component, so a pointer binds
    // to it exactly as to any other array value (F2018 9.7.2 makes the
    // reference an array).  Its elements sit at a CONSTANT offset inside the
    // base's elements, so the association is a strided view of the base's
    // storage: the first element's address plus the distance between two
    // consecutive ones.  Declared here (where the binding lives), DEFINED in
    // part_ref.h (where the view is complete) — the same arrangement
    // ``to_arr`` uses.  Enabled only for a component of this element type, so
    // it cannot capture a projection of some other type.
    template <typename Elem, typename = void>
    struct _part_elem_has_char_window : std::false_type {};
    template <typename Elem>
    struct _part_elem_has_char_window<Elem, std::void_t<
        decltype(std::declval<const Elem&>().data()),
        decltype(std::declval<const Elem&>().capacity())>> : std::true_type {};

    template <typename Base, typename Acc,
              typename Elem = std::decay_t<
                  decltype(std::declval<const part_ref_view<Base, Acc>&>()
                               .flat_elem(0))>,
              typename = std::enable_if_t<
                  std::is_same_v<Elem, T>
                  || (_ptr_is_packed_char_v<T> && _part_elem_has_char_window<Elem>::value)>>
    void bind_to(const part_ref_view<Base, Acc>& target);

    // Fortran array pointer to a SUBSTRING designator over an array section
    // (``p => a(:)(2:3)``).  The pointee is one CHARACTER WINDOW inside each
    // selected element (F2018 R918 with 9.7.1), so the association is a
    // STRIDED view of the base's storage: the first window's address, the
    // window's own width, and the distance between two consecutive windows
    // — which is the base element's width whenever the windows are narrower
    // than their elements (``a(:)(2:3)`` over ``character(4)`` is 2 bytes at
    // a 4-byte stride).  The window view states all three through the
    // interface it already offers the I/O runtime (``data()``/``capacity()``
    // per element), so no second model of a substring is introduced.
    // Declared here and DEFINED in fortran_string.h, where the view is
    // complete — the same arrangement ``to_arr`` uses.
    template <typename S>
    void bind_to(const elem_substr_view<S>& target);

    // Fortran array pointer to another POINTER ARRAY: ``q => p``.  A pointer
    // array denotes its TARGET, so the binding takes the target's buffer and
    // length — the same rule as the ``arr`` overload above, whose
    // ``data()``/``capacity()`` a ``ptr_array`` also has (it is the rank-1
    // array API every intrinsic in this runtime is written against).  Without
    // it ``q => p`` on two pointer arrays had no candidate at all (measured:
    // gap_dg_associated_target_2).
    template<int R2>
    void bind_to(const ptr_array<T, R2>& target) {
        // A pointer binding takes the TARGET, and ``target`` may be a
        // temporary (a section's materialization): its ``data()`` is the
        // const overload, while the binding designates the same mutable
        // storage the temporary aliases — the same const_cast the section
        // accessor above performs.
        data_ = const_cast<T*>(target.data());
        size_ = target.size();
        assoc_ = target.assoc_;
        owns_ = false;
        stride_ = target.stride_;
        // The ELEMENT WIDTH is part of the association for a runtime-length
        // CHARACTER array, exactly as the descriptor and container overloads
        // above state: a DEFERRED ``len`` takes the target's, while a
        // declared one keeps its own (F2018 7.4.4.2).  This overload used to
        // copy only the buffer and the shape, so ``b => a`` left ``b`` at
        // width 0 and ``ASSOCIATED(b, a)`` answered FALSE for a target that
        // was present — the zero-size test in ``intrinsics.h`` reads the
        // width (measured: gap_dg_associated_2's ``test3``, STOP 7 at n=1).
        if constexpr (_ptr_runtime_char_v<T>) {
            if (!len_bound_) elem_ = target.elem_len();
        }
        // F2018 9.7.1.2: the pointer's bounds ARE the target's — a target
        // allocated ``t(-1:5)`` gives ``p`` the lower bound -1, so ``p(1)``
        // designates the same element ``t(1)`` does.  Copying only the
        // buffer left ``lb_`` at its previous value and the association
        // read the WRONG element (gap_dg_PR85868A's ``u => t``).
        lb_ = target.lb_;
        for (int k = 0; k < 7; ++k) lbs_[k] = target.lbs_[k];
        set_shape(target.ndim_, target.ext_);
        for (int k = 0; k < 7; ++k) steps_[k] = target.steps_[k];
    }
    void bind_to(null_ptr_t) { nullify(); }

    // ── IS_CONTIGUOUS of a SECTION of this pointer ──
    //
    // F2018 16.9.96 asks whether the array's elements are contiguous, and for
    // a SECTION the answer is its STRIDE — nothing else.  The section
    // designator itself (``p(::s)``) has no C++ object here, because
    // ``operator()`` materializes a rank-1 section into an owning ``arr``
    // (F2018 15.5.5.2's copy-in), and a materialized copy is dense by
    // construction — so the fact being asked about is gone before the
    // inquiry could read it.  The rank-N form keeps a lazy handle
    // (``arrs_section``) that states it; this is the rank-1 answer, computed
    // from the two strides the inquiry is about:
    //
    //   * the SECTION's step ``st`` (``p(::2)`` → 2), and
    //   * the association's own element stride (``p => a(1:9:2)`` → 2).
    //
    // Both must be 1 for the elements to be adjacent.  The BOUNDS do not
    // enter: a zero-sized section answers by stride alone, which is what
    // every compiler here does (measured against gfortran in
    // tests/e2e_single/gap_dg_is_contiguous_1.f90 — ``a(2:1:s)`` is false
    // for s=4 and true for s=1).
    bool section_contiguous(int st) const { return st == 1 && contiguous(); }

    // Fortran array pointer to slice: p => arr(lo:hi)  →  p.bind_slice(arr, {lo, hi})
    // Accepts any type with .data() returning a pointer (f2c::arr<T>, std::vector, etc.)
    // Expects initializer_list with [lo, hi]
    template<typename U>
    void bind_slice(U& arr, std::initializer_list<int> range) {
        if (range.size() >= 2) {
            auto it = range.begin();
            int lo = *it++;
            int hi = *it;
            data_ = arr.data() + (lo - 1);  // Fortran is 1-based
            size_ = static_cast<std::size_t>(hi - lo + 1);
            assoc_ = true;
            owns_ = false;
            stride_ = 1;
        }
    }

    // Alternative: bind to raw [first, last) — non-owning view (already exists as assign)
    void bind_to(T* first, T* last) { assign(first, last); }

    // Fortran NULLIFY: p => NULL()  →  p.nullify()
    void nullify() {
        data_ = nullptr;
        size_ = 0;
        assoc_ = false;
        owns_ = false;
        stride_ = 1;
        ndim_ = 0;
        for (int k = 0; k < 7; ++k) steps_[k] = 0;
    }

    // Fortran array slice view: p(2:4) → p.slice({2, 4}) returns slice_view.
    // Compatible with write_builder generic template (has size() and flat_elem).
    struct slice_view {
        T* _start;
        int _count;
        int _stride;
        slice_view(T* start, int count, int stride = 1)
            : _start(start), _count(count), _stride(stride) {}
        int size() const { return _count; }
        T& flat_elem(int i) { return _start[i * _stride]; }
        const T& flat_elem(int i) const { return _start[i * _stride]; }
        T* data() { return _start; }
        const T* data() const { return _start; }
        slice_view& operator=(T val) {
            for (int i = 0; i < _count; i++) _start[i * _stride] = val;
            return *this;
        }
        slice_view& operator=(std::initializer_list<T> il) {
            int n = static_cast<int>(il.size()) < _count ? static_cast<int>(il.size()) : _count;
            for (int i = 0; i < n; i++) _start[i * _stride] = il.begin()[i];
            return *this;
        }
        slice_view& operator=(const slice_view& src) {
            return assign_elements(src.data(), src.size(), src._stride);
        }
        template<typename V, std::enable_if_t<_ptr_has_to_arr_v<V>, int> = 0>
        slice_view& operator=(const V& v) {
            const auto& src = v.to_arr();
            return assign_elements(src.data(), src.capacity(), src.elem_step());
        }

    private:
        template<typename U>
        slice_view& assign_elements(const U* src, int size, ptrdiff_t step) {
            const int n = std::min(size, _count);
            if (n <= 0) return *this;
            // Views into the same storage can have different start pointers.
            // Compare the byte spans of the elements actually read and written.
            const T* dst_last = _start + static_cast<ptrdiff_t>(n - 1) * _stride;
            const U* src_last = src + static_cast<ptrdiff_t>(n - 1) * step;
            const std::less<const void*> before;
            const bool overlaps = before(_stride < 0 ? dst_last : _start,
                                         (step < 0 ? src : src_last) + 1)
                               && before(step < 0 ? src_last : src,
                                         (_stride < 0 ? _start : dst_last) + 1);
            if (overlaps) {
                if constexpr (std::is_same_v<T, U> && std::is_trivially_copyable_v<T>) {
                    if (_stride == 1 && step == 1) {
                        std::memmove(_start, src, static_cast<size_t>(n) * sizeof(T));
                        return *this;
                    }
                }
                std::vector<T> values;
                values.reserve(n);
                for (int i = 0; i < n; ++i) values.emplace_back(src[i * step]);
                for (int i = 0; i < n; ++i) _start[i * _stride] = values[i];
            } else {
                for (int i = 0; i < n; ++i) _start[i * _stride] = static_cast<T>(src[i * step]);
            }
            return *this;
        }

        public:
        struct _f2c_nested_array_traits {
            static constexpr bool is_array = true;
            using value_type = T;
            static constexpr int static_parent_rank = 1;
            static constexpr int static_result_rank = 1;
            static constexpr bool is_contiguous_static = false;
            static constexpr bool has_data = false;
            static constexpr bool is_writable = true;
            static constexpr bool is_section = true;
            static constexpr bool is_lazy_expr = false;
            static int runtime_rank(const slice_view&) { return 1; }
            static std::size_t size(const slice_view& a) { return a._count > 0 ? static_cast<std::size_t>(a._count) : 0; }
            static std::ptrdiff_t extent(const slice_view& a, int d) { return d == 0 ? static_cast<std::ptrdiff_t>(a._count) : 0; }
            static std::ptrdiff_t lbound(const slice_view&, int) { return 1; }
            static bool runtime_contiguous(const slice_view& a) { return a._stride == 1; }
            static const T& flat_elem(const slice_view& a, std::size_t i) { return a.flat_elem(static_cast<int>(i)); }
            static T& flat_elem_mut(slice_view& a, std::size_t i) { return a.flat_elem(static_cast<int>(i)); }
            template<typename Dummy = void>
            static arr<T, 1> copy_owned_flat(const slice_view& a) {
                (void)sizeof(Dummy);
                const int n = a._count > 0 ? a._count : 0;
                arr<T, 1> r(std::array<int, 1>{n});
                for (int i = 0; i < n; ++i) r.data()[i] = a.flat_elem(i);
                return r;
            }
        };
    };

    // Omitted bounds are distinct from explicit subscripts, including zero.
    slice_view slice(std::optional<int> lower, std::optional<int> upper, int step = 1) {
        if (step == 0) throw std::invalid_argument("array section stride cannot be zero");
        const int ub = lb_ + static_cast<int>(size_) - 1;
        const int lo = lower.value_or(step > 0 ? lb_ : ub);
        const int hi = upper.value_or(step > 0 ? ub : lb_);
        const auto distance = static_cast<ptrdiff_t>(hi) - lo;
        const int count = (step > 0 ? distance >= 0 : distance <= 0)
            ? static_cast<int>(distance / step + 1) : 0;
        return {count > 0 ? data_ + (static_cast<ptrdiff_t>(lo) - lb_) * stride_ : nullptr,
                count, step * stride_};
    }

    slice_view slice(std::initializer_list<int> bounds) {
        if (bounds.size() < 2) return {nullptr, 0};
        const auto* b = bounds.begin();
        return slice(b[0], b[1], bounds.size() >= 3 ? b[2] : 1);
    }

    // Shrink-to-fit no-op (compatibility with codegen fallback)
    void shrink_to_fit() {}

    // ── array_intrinsics_v2.h compatibility ──────────────────────
    // A POINTER array is rank-1 in this runtime, so the dimensional
    // accessors the intrinsics share with f2c::arr report a single
    // dimension.  They exist so the array intrinsics (sum/maxval/size/…)
    // can be written once against the rank-1 API instead of needing a
    // near-duplicate overload per intrinsic (round-26 audit O2: SUM on a
    // pointer array had no matching overload at all).
    std::size_t capacity() const { return size_; }
    int extent(int d) const {
        if (ndim_ > 0) return (d >= 0 && d < ndim_) ? ext_[d] : 0;
        return d == 0 ? static_cast<int>(size_) : 0;
    }
    // The rank this association has, or the declared rank when disassociated.
    int rank() const { return ndim_ > 0 ? ndim_ : decl_rank_; }
    // Record the shape an association gives the pointer.  F2018 9.7.1.2: a
    // pointer's bounds ARE its target's bounds, so a rank-N target states N
    // extents and the container stops answering "rank 1".
    //
    // The per-dimension STEPS are cleared here: they belong to the association
    // being replaced.  A ``ptr_array`` is rebound many times in a program
    // (``c => b(::2,:)`` then ``c => d``), and a stale step would make the
    // second association address the wrong elements and report the wrong
    // contiguity.  Every binder states its shape through this one function
    // AFTER setting its steps, so declaration order is the rule and there is
    // no path that records a shape without also stating its steps.
    void set_shape(int ndim, const int* ext) {
        ndim_ = (ndim > 0 && ndim <= 7) ? ndim : 0;
        for (int k = 0; k < ndim_; ++k) ext_[k] = ext[k];
        for (int k = 0; k < 7; ++k) steps_[k] = 0;
    }
    // F2018 10.2.2.3 (bounds-remapping-list): ``p(lo1:hi1, ...) => target``.
    // The pointer object takes ITS OWN shape from the list — one lower:upper
    // pair per dimension of the POINTER — and its elements are associated
    // with the target's in array element order (9.5.3.3).  The binding has
    // already established the storage base and element stride, so this
    // replaces the shape, lower bounds and element COUNT the target gave;
    // target elements beyond the remapped size are not associated.  Without
    // it the pointer inherited the TARGET's rank and extents, so a rank-2
    // view of a rank-3 target indexed the wrong stride (measured:
    // gap_pointer_rank_remap_association's ``dr(1:ndim, 1:nat) => dcndr``).
    void remap_bounds(std::initializer_list<int> lbs,
                      std::initializer_list<int> ubs) {
        int _e[7] = {0, 0, 0, 0, 0, 0, 0};
        const int r = static_cast<int>(
            lbs.size() < 7 ? lbs.size() : static_cast<std::size_t>(7));
        auto li = lbs.begin();
        auto ui = ubs.begin();
        std::size_t total = r > 0 ? 1 : 0;
        for (int k = 0; k < r; ++k) {
            const int lo = *li++;
            const int hi = ui != ubs.end() ? static_cast<int>(*ui++) : lo;
            const int ext = hi >= lo ? (hi - lo + 1) : 0;
            _e[k] = ext;
            total *= static_cast<std::size_t>(ext);
            set_lbound(k, lo);
        }
        size_ = total;
        set_shape(r, _e);
    }
    int dims() const { return 1; }
    int shape_at(int i) const { return i == 0 ? static_cast<int>(size_) : 0; }

};

// ── A pointer array ASSOCIATED WITH A SECTION OF ANOTHER POINTER ─
// ``tp => tt(4:ubound(tt,1):3)`` — the target is a section whose own
// designator is a POINTER array.  Defined in array_v2.h, beside the section
// count rule and the sibling binders.
//
// Why this is NOT the section accessor: ``tt({lo, hi, st})`` is the section
// as a VALUE, which F2018 15.5.5.2 associates through a temporary — so it
// MATERIALIZES, and a materialized value is exactly what a pointer may not
// designate (the association would outlive it).  The statement being
// translated here is the pointer assignment (9.7.1 R927), whose object is
// the SECTION as a designator: the association starts at the section's first
// element and walks with the SECTION's step composed with the pointer's own,
// which is what the reference compiler records (``is_contiguous(tp)`` is
// FALSE for a step of 3).  Routing the designator through the value
// accessor therefore both gathered (a copy) and lost the step, and the
// gather is what the "materialized array value" guard refused.
template<typename T, int R1, int R2>
void ptr_array_bind_ptr_section(ptr_array<T, R1>& p, const ptr_array<T, R2>& t,
                                int lo, int hi, int st);

// ── A pointer array ASSOCIATED WITH an array value ──────────────
//
// A ``pointer`` dummy (``integer, pointer, intent(in) :: a(:)``) crosses the
// ABI as the ``ptr_array`` OBJECT, and its bounds are its target's
// (F2018 9.7.1.2).  A caller whose actual is not a pointer ARRAY — a whole
// array, or a section of one (``call p(t(:), e)``) — therefore has no object
// to pass: the section denotes elements, not a pointer.  Fortran associates
// the dummy with that array through a descriptor of its own, whose lower
// bound is the DUMMY's (1 for the ``(:)`` spelling), which is exactly the
// value this builds.
//
// The result is passed through ``f2c_arg``, whose address-of-a-temporary form
// keeps it alive for the full call expression — the same lifetime the
// runtime already relies on for a literal actual.
template<typename T, int Rank = 0, typename A>
inline ptr_array<T, Rank> ptr_array_view(const A& a) {
    ptr_array<T, Rank> r;
    r.data_ = const_cast<T*>(static_cast<const T*>(a.data()));
    r.size_ = static_cast<std::size_t>(a.size());
    r.assoc_ = true;
    r.owns_ = false;
    r.stride_ = 1;
    constexpr int _ar = _rank_of<A>();
    if constexpr (_ar > 1) {
        int _e[7] = {0, 0, 0, 0, 0, 0, 0};
        for (int k = 0; k < _ar && k < 7; ++k)
            _e[k] = static_cast<int>(a.extent(k));
        r.set_shape(_ar, _e);
    }
    return r;
}

} // namespace f2c
