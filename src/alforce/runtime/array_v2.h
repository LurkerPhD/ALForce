// ═══════════════════════════════════════════════════════════════
// alforce runtime — Unified Array Type (owning + view)
//
// Single type f2c::arr<T, N> with _is_view flag:
//   _view_ptr==nullptr  — owning (std::vector backend)
//   _view_ptr!=nullptr  — non-owning view (raw pointer, _lb support)
//
// 1-based Fortran-style () indexing everywhere.
// ═══════════════════════════════════════════════════════════════
#pragma once

#include <array>
#include <vector>
#include <memory>
#include <algorithm>
#include <cstring>
#include <cstdlib>
#include <new>
#include <cstdint>
#include <limits>
#include <type_traits>
#include <cassert>

namespace f2c {

// ── Range descriptor for array slicing ──
//   arr.slice({1, 5})       → 1D: elements 1..5
//   arr.slice({1, 3}, {2, 4}) → 2D: rows 1..3, cols 2..4
// The "this bound was ELIDED" marker a section's brace shorthand uses.
//
// It is NOT 0: 0 is an ordinary Fortran subscript (``i(0:)`` is a section
// whose first element is index 0), and using it as the marker made the two
// indistinguishable — ``i(0:,-1:)`` on an array with lower bound -1 selected
// from -1 instead of 0 (measured: gap_dg_bound_7, STOP 16).  A sentinel no
// valid element index can take keeps the two apart: an array whose index
// underflows INT_MIN has no addressable element in this runtime.
inline constexpr int sec_elided = (-2147483647 - 1);

struct range {
    int start;
    int end;
    int step;
    // A BARE subscript (``a(1, 1:4)``) — as opposed to a one-element RANGE
    // (``a(1:1, 1:4)``).  Both reach ``_sec_scan`` as the same (start, end,
    // step) triple, but they are different Fortran: a scalar subscript DROPS
    // its dimension (F2018 9.5.3.2), so the first is rank one and the second
    // rank two.  The flag is carried here because the subscript's spelling is
    // the only thing that knows which it is — ``a(1,1)`` and ``a(1:1,1:1)``
    // are otherwise indistinguishable.  Measured: gap_dg_ubound_1's
    // ``UBOUND(array(1, 1:4))`` answered two values instead of four.
    bool scalar;
    range(int s, int e) : start(s), end(e), step(1), scalar(false) {} // {s, e}
    range(int s, int e, int st) : start(s), end(e), step(st), scalar(false) {}
    range(int s, int e, int st, bool sc)
        : start(s), end(e), step(st), scalar(sc) {}
};

// The [lo, hi] byte span of a flat run of ``n`` elements at ``p`` with the
// given element stride.  ``uintptr_t`` rather than pointer ``<`` because two
// unrelated runs may not be compared relationally.
template<typename T>
inline void _run_span(const T* p, int n, int stride,
                      uintptr_t& lo, uintptr_t& hi) {
    uintptr_t p0 = reinterpret_cast<uintptr_t>(p);
    uintptr_t d = (uintptr_t)(stride < 0 ? -stride : stride)
                  * sizeof(T) * (uintptr_t)(n > 0 ? n - 1 : 0);
    lo = stride < 0 ? p0 - d : p0;
    hi = stride < 0 ? p0 : p0 + d;
}

// True when the flat run of ``n`` elements at ``p`` shares storage with the
// byte span [lo, hi].
template<typename T>
inline bool _run_hits(uintptr_t lo, uintptr_t hi, const T* p, int n) {
    if (n <= 0) return false;
    uintptr_t l, h;
    _run_span(p, n, 1, l, h);
    return !(hi < l || h < lo);
}

// Store ``n`` elements from a flat source run at ``src`` into the destination
// elements yielded by ``dst_at(i)``, given that every such destination element
// lies inside the byte span [lo, hi].
//
// Fortran intrinsic assignment evaluates the right-hand side in FULL before
// the left-hand side defines any element (F2018 10.2.1.3 with 7.2.1.3, which
// makes the statement equivalent to ``lhs = <value of rhs>``, not to a
// pairwise store).  Whether the two designators OVERLAP is a run-time fact —
// both subscripts are evaluated at run time and may denote the same storage
// (``d(1:5) = t%data(3:7)`` with ``d`` associated with ``t%data(5:9)``) — so
// the ordering rule belongs to the COPY, not to a caller's special case.  A
// forward store that reads storage it has already written collapses the
// destination onto its first element (measured: gap_dg_dependency_39, whose
// ``d`` read back ``3 4 3 4 3`` where the reference has ``3 4 5 6 7``).
//
// The span test is deliberately conservative: a false "overlaps" costs one
// temporary, a false "disjoint" is a wrong answer.  ``dst_at`` states the
// destination's addressing, so a STRIDED association (a pointer, whose
// elements are ``stride`` apart) uses this same rule.
template<typename Fn, typename TS>
inline void _assign_run_at(Fn&& dst_at, int n, const TS* src,
                           uintptr_t lo, uintptr_t hi) {
    if (n <= 0) return;
    if (!_run_hits(lo, hi, src, n)) {
        for (int i = 0; i < n; ++i) dst_at(i) = src[i];
        return;
    }
    std::vector<TS> tmp(src, src + n);
    for (int i = 0; i < n; ++i) dst_at(i) = tmp[(std::size_t)i];
}

// The contiguous-destination form.  Same element type and trivially
// copyable: one byte move, which IS the temporary semantics and costs what
// the forward loop did when the runs are disjoint (the same reasoning
// ``slice_proxy``'s section copy states).
template<typename TD, typename TS>
inline void _assign_run(TD* dst, const TS* src, int n) {
    if (n <= 0) return;
    if constexpr (std::is_same_v<TD, TS>
                  && std::is_trivially_copyable_v<TD>) {
        detail::raw_memmove(static_cast<void*>(dst), static_cast<const void*>(src),
                            static_cast<std::size_t>(n) * sizeof(TD));
    } else if constexpr (_is_alias_memcpy_v<TD> && _is_alias_memcpy_v<TS>) {
        uintptr_t lo, hi;
        _run_span(dst, n, 1, lo, hi);
        if (!_run_hits(lo, hi, src, n)) {
            for (int i = 0; i < n; ++i)
                alias_store(dst + i, static_cast<TD>(alias_load<TS>(src + i)));
        } else {
            std::vector<TS> tmp(static_cast<std::size_t>(n));
            for (int i = 0; i < n; ++i)
                tmp[static_cast<std::size_t>(i)] = alias_load<TS>(src + i);
            for (int i = 0; i < n; ++i)
                alias_store(dst + i, static_cast<TD>(tmp[static_cast<std::size_t>(i)]));
        }
    } else {
        uintptr_t lo, hi;
        _run_span(dst, n, 1, lo, hi);
        _assign_run_at([dst](int i) -> TD& { return dst[i]; }, n, src, lo, hi);
    }
}

// ── A section bound the source left OUT ──────────────────────────
// Fortran 2018 9.5.3.3 makes both bounds of a subscript-triplet optional:
//
//     B(:)    whole dimension      f2c::all
//     B(:3)   lower bound elided   f2c::upto(3)
//     B(3:)   upper bound elided   f2c::from(3)
//     B(1:3)  neither              {1, 3}   (plain range)
//
// and the elided bound is the ARRAY'S OWN lbound / ubound, not 1 — so the
// value can only be supplied by the array, at the point of the subscript.
//
// That is why "elided" is a TYPE here and not a value.  The convention this
// replaces spelled it as a 0, which collides with 0 being a legal subscript
// whenever lbound <= 0:
//
//     REAL*8 Z(-5:5)
//     Z(-5:0)   gfortran: 6 elements (95..100)
//               the 0 sentinel: 11 elements (95..105)   <- WRONG
//
// A tag cannot collide, because no subscript is a tag.  See _sec_scan for
// where each is resolved against the array's own bounds.
struct all_bound {};                              // B(:)
struct upto_bound { int hi; };                    // B(:3)
struct from_bound { int lo; };                    // B(3:)

// These live in their own namespace because the section-bound markers must
// not collide with the array intrinsics that share the f2c namespace: the
// obvious spelling ``f2c::all`` is taken by the ALL() reduction
// (``bool all(const arr<f2c_l4, N>&)``), so the markers are spelled
// ``f2c::sec::all`` / ``f2c::sec::upto`` / ``f2c::sec::from``.
namespace sec {
inline all_bound all{};                           // f2c::sec::all
inline upto_bound upto(int hi) { return {hi}; }   // f2c::sec::upto(hi)
inline from_bound from(int lo) { return {lo}; }   // f2c::sec::from(lo)
}  // namespace sec

// The three tags are the only "D" slots that carry no bound pair.  A section
// call must not be mistakable for element access, so a slot that is not a
// brace either is a fixed subscript (int) or one of those tags, and at least
// one slot in every section call is a brace (enforced by the operator family).
template<typename V> struct _is_open_tag : std::false_type {};
template<> struct _is_open_tag<all_bound>  : std::true_type {};
template<> struct _is_open_tag<upto_bound> : std::true_type {};
template<> struct _is_open_tag<from_bound> : std::true_type {};

template<typename V>
struct _is_sec_slot
    : std::integral_constant<bool, _is_open_tag<V>::value
                                   || std::is_convertible_v<V, int>> {};

// True iff a 2D bare section call is exactly (all_bound, integral) or
// (integral, all_bound) — routed to the lightweight 1D section_view_1d
// overloads instead of the generic arrs_section path.  Explicit
// <all_bound, all_bound> specialization disambiguates a(:,:).
template<typename... Ts> struct _is_fast_2d_slice : std::false_type {};
template<typename I> struct _is_fast_2d_slice<all_bound, I>
    : std::bool_constant<std::is_integral_v<I>> {};
template<typename I> struct _is_fast_2d_slice<I, all_bound>
    : std::bool_constant<std::is_integral_v<I>> {};
template<> struct _is_fast_2d_slice<all_bound, all_bound> : std::false_type {};

template<typename... Ts> struct _is_fast_1d_all : std::false_type {};
template<> struct _is_fast_1d_all<all_bound> : std::true_type {};

template<typename... Ts> struct _is_fast_nd_col_slice : std::false_type {};
template<typename... Rest>
struct _is_fast_nd_col_slice<all_bound, Rest...>
    : std::bool_constant<(sizeof...(Rest) >= 2) && (std::is_integral_v<Rest> && ...)> {};

template<typename... Ts> struct _is_fast_col_all : std::false_type {};
template<typename... Rest>
struct _is_fast_col_all<all_bound, Rest...>
    : std::bool_constant<(std::is_integral_v<Rest> && ...)> {};

// A writable SECTION of a column-major array (defined at the end of this
// header, where both array types are complete).  Forward-declared here
// because the brace-subscript overloads inside those classes return one.
template<typename T, int R> class arrs_section;
template<int R, typename Shape>
void _sec_scan(const Shape&, int*, int*, int*, int*);
template<int R, typename Shape, typename A0, typename... An>
void _sec_scan(const Shape&, int*, int*, int*, int*, A0, An...);

template<typename T, int N = 1> struct arr;
template<typename T, int N = 1> struct alias_view;
template<typename T, int R = 1, bool OneBased = true> class dyn_view;
// The column-major odometer the fused walks use (defined with the section
// machinery below; named here because arr's fused assignment needs it).
template<int R> struct _sec_odo;

// How many elements a section subscript denotes: the ONE rule for every
// section spelling in this header (`_sec_scan`, `_row_section`,
// `_col_section`, `raw_array_slice` all read it).  A subscript is EMPTY when
// the bounds run against the stride — `a(1:0)` (ascending, lo > hi) and
// `a(1:9:-2)` (descending, lo < hi) are both legal Fortran denoting ZERO
// elements — and the count is never negative: a negative extent reached
// `arr`'s constructor as `vector::resize((size_t)-8)` and aborted with
// `std::length_error` (gap_dg_shape_4, `SHAPE(a(1:1,10:1:1))` must be (1,0)).
// step == 0 is illegal Fortran but must not divide by zero.
inline int section_count(int lo, int hi, int st) {
    if (st == 1) return lo > hi ? 0 : (hi - lo) + 1;
    if (st == 0) return 0;
    if (st > 0) return lo > hi ? 0 : (hi - lo) / st + 1;
    return lo < hi ? 0 : (lo - hi) / (-st) + 1;
}

// ``arr OP <lazy _ew_* expression>`` — the whole array on the left, a lazy
// element-wise expression tree on the right.  Held so ONE assignment walks
// the destination once without allocating a temporary.
template<typename T, typename EV, int Op, typename Enable = void>
struct _arr_accum_elem {
    static constexpr bool ok = false;
};
template<typename T, typename EV>
struct _arr_accum_elem<T, EV, 0,
    std::void_t<decltype(std::declval<T>() + std::declval<EV>())>> {
    static constexpr bool ok = true;
    using type = std::decay_t<decltype(std::declval<T>() + std::declval<EV>())>;
};
template<typename T, typename EV>
struct _arr_accum_elem<T, EV, 1,
    std::void_t<decltype(std::declval<T>() - std::declval<EV>())>> {
    static constexpr bool ok = true;
    using type = std::decay_t<decltype(std::declval<T>() - std::declval<EV>())>;
};

template<typename T, int N, typename E, int Op>
struct arr_accum_section {
    static constexpr int _f2c_rank = N;
    using value_type = typename _arr_accum_elem<T, typename E::value_type, Op>::type;
    const T* _dst;           // left operand storage, already view-resolved
    const int* _dim;         // destination extents (N of them)
    int _cap;
    int _step;               // flat element step of left operand (1 when contiguous)
    E _rhs;
    int _count() const { return _rhs._n(); }
    // Materialize into an owning arr<value_type, N> when the expression is
    // consumed as a value (e.g. section assignment or chained arithmetic)
    // rather than assigned directly to an arr.
    arr<value_type, N> to_arr() const;
};

// ── Traits: unified array-operand detection for assignment ────
// Any type exposing to_arr() (f2c::arr itself, fortran_array's
// materialization, its slice_view — audit 3.14/3.14a's single
// materialization hook) is an array operand.  The f2c::arr identity
// check keeps the to_arr()-based operator= below from competing with
// the copy / cross-type assignment overloads.
template <typename V, typename = void>
struct _has_to_arr : std::false_type {};
template <typename V>
struct _has_to_arr<V, std::void_t<decltype(std::declval<const V&>().to_arr())>>
    : std::true_type {};

template <typename V> struct _is_arr_type : std::false_type {};
template <typename T, int N> struct _is_arr_type<arr<T, N>> : std::true_type {};
template <typename T, int N> struct _is_arr_type<alias_view<T, N>> : std::true_type {};

template <typename V> struct _is_ptr_array_type : std::false_type {};
template <typename T> struct _is_ptr_array_type<ptr_array<T>> : std::true_type {};

// A LAZY element-wise section expression (the ``_ew_*`` family defined at the
// end of this header): ``c1*sec1 + c2*sec2 + ...`` stays a small value tree
// that the destination walks ONCE, instead of allocating one temporary per
// operator.  Detected by a member tag so the assignment operators of ``arr``
// and ``arrs_section`` (defined long before the nodes) can ask the question.
template <typename V, typename = void> struct _is_ew_expr : std::false_type {};
template <typename V>
struct _is_ew_expr<V, std::void_t<typename V::_f2c_ew_tag>> : std::true_type {};
// Which operand pairs build such a tree (defined with the nodes).
// Which operand pairs build such a tree (defined with the nodes).
#ifndef F2C_IVDEP
#if defined(__clang__)
#define F2C_IVDEP _Pragma("clang loop vectorize(assume_safety)")
#elif defined(__GNUC__)
#define F2C_IVDEP _Pragma("GCC ivdep")
#else
#define F2C_IVDEP
#endif
#endif

template<typename A, typename B> struct _ew_pair_ok;
// How an operand takes part in such a tree:
//   1 = a tree node (_ew_*)
//   3 = a bare arithmetic (non-bool) arrs_section
//   4 = anything exposing ``_ew_leaf()`` (a descriptor section)   0 = not ours
// Forward-declare lazy leaf types for whole arrays and 1D SPREAD.
template<typename T, int R> struct _ew_flat;
template<typename T> struct _ew_spread_1d;

// ── Trait: element types the whole-array operators are defined for ──────
// These are the types `arr` may back with a numeric kernel: the intrinsic
// integer/real kinds, the two COMPLEX structs, and f2c_l4.  It is NOT a
// statement about storage — `arr` stores every element type in the same
// std::vector — but about which element types the array-wise arithmetic and
// comparison operators below can be instantiated for.
template<typename T>
constexpr bool _is_array_elem_v = std::is_arithmetic_v<T> ||
    std::is_same_v<T, f2c_c8> || std::is_same_v<T, f2c_c16> ||
    std::is_same_v<T, f2c_l4>;

// Element types eligible for lazy element-wise expression trees (`_ew_*`):
// every numeric intrinsic type (integer, real, complex), excluding `bool`.
template<typename T>
inline constexpr bool _is_ew_elem_v =
    _is_array_elem_v<T> && !std::is_same_v<T, bool>;

template<typename X, typename = void> struct _ew_kind { static constexpr int value = 0; };
template<typename T, int R>
struct _ew_kind<arrs_section<T, R>> {
    static constexpr int value = _is_ew_elem_v<T> ? 3 : 0;
};
template<typename X>
struct _ew_kind<X, std::void_t<decltype(std::declval<const X&>()._ew_leaf())>> {
    static constexpr int value = 4;
};
// An operand the scalar / unary operators below build a tree from.
template<typename X>
inline constexpr bool _ew_operand_v =
    _is_ew_expr<std::decay_t<X>>::value
    || _ew_kind<std::decay_t<X>>::value == 3
    || _ew_kind<std::decay_t<X>>::value == 4;

// ── Trait: element types that can be COMPARED for equality ──────────────
// Fortran defines array equality for any pair of arrays whose elements are
// comparable (F2018 10.1.5.2.2) — CHARACTER included, which is why
// ``character(5) :: a(3), b(3)`` may be compared with ``a == b``.  That is a
// wider set than the arithmetic one above, and keying the equality operators
// on ``_is_array_elem_v`` left CHARACTER arrays with no ``==`` at all
// (measured: an array-valued CHARACTER function compared against the
// assumed-shape dummy it was built from did not compile).  The trait asks
// the ELEMENT TYPE the question directly — has it an ``operator==`` — so
// every comparable element type is covered by one rule rather than by a list
// that has to be extended.
template<typename T, typename = void>
struct _is_comparable_elem : std::false_type {};
template<typename T>
struct _is_comparable_elem<
    T, std::void_t<decltype(std::declval<const T&>() == std::declval<const T&>())>>
    : std::true_type {};
template<typename T>
constexpr bool _is_comparable_elem_v = _is_comparable_elem<T>::value;

// ── Trait: a SCALAR an array of T may be compared against ───────────────
// The CHARACTER twin of the trait above, and the reason it has to exist: a
// Fortran comparison is between VALUES, and the two sides need not have the
// same C++ type — ``str(i:i) == valid_chars`` compares one CHARACTER (a
// substring) with an array of CHARACTER(1) elements.  The scalar side is not
// arithmetic and is not ``T`` itself, so every arithmetic-gated scalar
// overload refused it and the expression had no candidate at all.
//
// The question asked is the same one asked of two elements — is ``==``
// well-formed for this pair — so there is one rule for array-vs-array and
// array-vs-scalar rather than a list of scalar types to extend.
template<typename S, typename T, typename = void>
struct _is_comparable_scalar : std::false_type {};
template<typename S, typename T>
struct _is_comparable_scalar<S, T, std::void_t<decltype(
    std::declval<const T&>() == std::declval<const S&>())>>
    : std::true_type {};
template<typename S, typename T>
constexpr bool _is_comparable_scalar_v = _is_comparable_scalar<S, T>::value;

// The materialized element type of an array OPERAND — ``arr<T,N>``'s own
// ``T``, or the value_type of whatever ``to_arr()`` hands back for a view or
// a native descriptor.  Asking a scalar question about an array operand means
// asking it about this type, and going through ``to_arr()`` is the one
// materialization hook the comparison operators themselves use.
//
// The answer is ``void`` for an operand that has no ``to_arr()``.  That is
// not a value any comparison uses — it exists so the ALIAS itself is a valid
// substitution in an ``enable_if`` conjunction.  The conjunction's earlier
// terms (``_has_to_arr<A>``) are evaluated as expressions only after all of
// them have been SUBSTITUTED, so naming this alias unguarded was a hard error
// rather than a SFINAE failure whenever the operator was considered for a
// non-array operand — measured: ``p%a /= "c"`` on a CHARACTER scalar POINTER
// (``scalar_ptr``) and ``ptr /= [\'S\',...]`` on a CHARACTER pointer ARRAY
// (``ptr_array``) both failed with "no member named 'to_arr'" from this line
// instead of falling through to the operand's own comparison.
template<typename A, typename = void>
struct _to_arr_elem { using type = void; };
template<typename A>
struct _to_arr_elem<A, std::void_t<decltype(std::declval<A>().to_arr())>> {
    using type = typename std::decay_t<
        decltype(std::declval<A>().to_arr())>::value_type;
};
template<typename A>
using _to_arr_elem_t = typename _to_arr_elem<A>::type;

// ── The rule, in one place: may this SCALAR compare against that element ──
// Fortran compares VALUES, so an operand pair is legal whenever the relation
// is defined for it — arithmetic scalars by construction, and any other
// scalar for which ``==`` is well-formed against the element (CHARACTER:
// a substring, an ``fstring``, an element read out of another array).
// An ARRAY operand is excluded because it has its own overload family, so
// exactly one candidate remains per expression; that exclusion is
// load-bearing, not defensive — without it ``arr == fstrs_view`` is
// AMBIGUOUS between the two families (measured on
// gap_array_function_char_result_extent).
//
// Every scalar-comparison overload below reads this ONE predicate, so the
// element set compared cannot depend on which family's macro was expanded.
template<typename S, typename T>
constexpr bool _cmp_scalar_ok_v = std::is_arithmetic_v<S> ||
    (!_has_to_arr<std::decay_t<S>>::value && _is_comparable_scalar_v<S, T>);

// ── Multi-dim slice contiguity (column-major) ──
// A section is a contiguous run of the backing store iff its elements
// in Fortran (column-major) order occupy a consecutive block: the flat
// distance between first and last element equals the element count,
// with all ranges stride-1.  Contiguous sections are returned as a
// non-owning view — Fortran passes a contiguous array section to an
// explicit-shape dummy by reference (no copy), so a write through such
// an actual (e.g. an INTENT(OUT) column slice) must land in the
// caller's storage, never in a temporary that is discarded after the
// call.  Non-contiguous sections (multi-column + partial rows, strided)
// keep the copy — mirroring the compiler pack/unpack of discontiguous
// actuals (flang ArrayRepacking / gfortran -frepack-arrays).
//
// Single authority shared by f2c::arr::slice (its own storage) and
// raw_array_slice (bare C array storage) — the two slice entry points
// must never diverge on what "contiguous" means.  ``R`` is the number of
// sectioned dims (a runtime value for initializer-list based callers).
template<typename S, typename E, typename ST, typename D, typename L>
bool _slice_contiguous(int R, const S& start, const E& end, const ST& step,
                       const D& dims, const L& lb) {
    long long first = 0, last = 0, count = 1, stride = 1;
    for (int k = 0; k < R; ++k) {
        if (step[k] != 1) return false;
        first += (long long)(start[k] - lb[k]) * stride;
        last += (long long)(end[k] - lb[k]) * stride;
        count *= (long long)(end[k] - start[k] + 1);
        stride *= dims[k];
    }
    return count >= 1 && (last - first + 1 == count);
}

// ═══════════════════════════════════════════════════════════════
//  arr<T, N> — unified Fortran array (owning or non-owning view)
//
// Every element type stores in the same std::vector<T>; there is one
// storage kind, not two.  The array-wise operators below are constrained
// on _is_array_elem_v, so a type with no arithmetic meaning (e.g.
// f2c::fstring<N>) simply does not get them.
// ═══════════════════════════════════════════════════════════════

// ── Local-array initialization policy ──────────────────────────────
// gfortran does NOT zero local arrays: -finit-local-zero is an opt-in
// code-generation flag, and with it off a local array is plain
// uninitialized memory (reading before writing is UB in Fortran too).
// The owning constructors below therefore allocate WITHOUT initializing,
// matching the reference build; `--finit-local-zero` is handled on the
// conversion side, which emits the fill constructor (`declaration =
// assignment`), exactly as gfortran's flag changes its code generation.
// DATA-initializer semantics is defined Fortran behavior and keeps its
// own zero-fill (arr(dims, initializer_list)).
// Measured: the previous unconditional zero-fill (g++ lowered
// resize+setZero to calloc) cost 1.23B instructions/deck vs the Fortran
// reference's 0.18B at identical allocation counts.

// An allocator whose `construct` default-initializes instead of
// VALUE-initializing.  `std::vector<T>::resize` value-initializes, which for
// a scalar T is a memset; the Eigen storage this replaced did not, so every
// owning construction was paying for a memset Fortran never promised.  Only
// the fill path may rely on zeros, and it writes them explicitly.
//
// The raw-buffer alternative (`_buf`) was implemented and MEASURED, and is
// NOT used: it took MYSTRAN's instruction ratio from 1.0361 to 1.0166 but
// cost NASTRAN 3.09s -> 4.29s (1.39x, alternating A/B, same binary
// otherwise).  A 39% loss on one corpus is not worth 2 points on another.
template<typename T>
struct _no_init_allocator {
    using value_type = T;
    _no_init_allocator() = default;
    template<typename U>
    _no_init_allocator(const _no_init_allocator<U>&) noexcept {}
    // Needed explicitly: inheriting std::allocator's rebind would hand back
    // std::allocator<U>, and allocator_traits asserts
    // rebind_alloc<value_type> is the same type.
    template<typename U>
    struct rebind { using other = _no_init_allocator<U>; };

    T* allocate(std::size_t n) {
        return static_cast<T*>(::operator new(n * sizeof(T)));
    }
    void deallocate(T* p, std::size_t) noexcept { ::operator delete(p); }

    template<typename U, typename... Args>
    void construct(U* p, Args&&... args) {
        if constexpr (sizeof...(Args) == 0) ::new (static_cast<void*>(p)) U;
        else ::new (static_cast<void*>(p)) U(std::forward<Args>(args)...);
    }

    bool operator==(const _no_init_allocator&) const noexcept { return true; }
    bool operator!=(const _no_init_allocator&) const noexcept { return false; }
};

// ── arr's backing storage ──────────────────────────────────────────
// An arr's contract with every whole-array path is a CONTIGUOUS ``T[]``
// reached through ``data()``.  ``std::vector<bool>`` is the standard's one
// specialization: it packs bits and DELETES ``data()``, so every one of
// those paths fails to compile for ``T = bool`` ("use of deleted function
// std::vector<bool>::data()").  A Fortran LOGICAL wide enough to reach here
// is spelled ``f2c_l4``/``f2c_l8``, but the element type of a TRANSFER
// result comes from its MOLD's C++ type, and a bare logical literal is a
// C++ ``bool`` — so ``arr<bool, N>`` is instantiated by ordinary source
// (measured: gap_dg_transfer_simplify_4, whose ``transfer(x, .true., 4)``
// builds one).
//
// A bool buffer therefore takes the same contract through a minimal
// contiguous buffer instead of the bit-packed vector.  Every other element
// type keeps the vector, including the `_no_init_allocator` growth policy
// documented above.
class _bool_buffer {
public:
    using value_type = bool;
    _bool_buffer() = default;
    _bool_buffer(const _bool_buffer& o) : _n(o._n), _cap(o._n) {
        if (_n) { _p.reset(new bool[_n]); std::copy(o._p.get(), o._p.get() + _n, _p.get()); }
    }
    _bool_buffer(_bool_buffer&& o) noexcept : _p(std::move(o._p)), _n(o._n), _cap(o._cap) {
        o._n = 0;
        o._cap = 0;
    }
    _bool_buffer& operator=(const _bool_buffer& o) {
        if (this == &o) return *this;
        _bool_buffer tmp(o);
        *this = std::move(tmp);
        return *this;
    }
    _bool_buffer& operator=(_bool_buffer&& o) noexcept {
        _p = std::move(o._p);
        _n = o._n;
        _cap = o._cap;
        o._n = 0;
        o._cap = 0;
        return *this;
    }
    // Shrinking and same-size requests keep the address, exactly as
    // std::vector does: ``arr`` hands out views and ``_p`` into this buffer,
    // and moving the storage out from under a live pointer is heap
    // corruption, not a reallocation.
    void resize_uninit(std::size_t n) {
        if (n <= _cap) {
            _n = n;
            return;
        }
        std::unique_ptr<bool[]> q(new bool[n]);
        if (_n) std::copy(_p.get(), _p.get() + _n, q.get());
        _p = std::move(q);
        _n = n;
        _cap = n;
    }
    void resize(std::size_t n) {
        if (n <= _cap) {
            if (n > _n) std::fill(_p.get() + _n, _p.get() + n, false);
            _n = n;
            return;
        }
        std::unique_ptr<bool[]> q(new bool[n]());
        if (_n) std::copy(_p.get(), _p.get() + _n, q.get());
        _p = std::move(q);
        _n = n;
        _cap = n;
    }
    void release() noexcept {
        _p.reset();
        _n = 0;
        _cap = 0;
    }
    bool* data() noexcept { return _p.get(); }
    const bool* data() const noexcept { return _p.get(); }
    std::size_t size() const noexcept { return _n; }
    std::size_t capacity() const noexcept { return _cap; }
    bool* begin() noexcept { return _p.get(); }
    bool* end() noexcept { return _p ? _p.get() + _n : nullptr; }
    const bool* begin() const noexcept { return _p.get(); }
    const bool* end() const noexcept { return _p ? _p.get() + _n : nullptr; }

private:
    std::unique_ptr<bool[]> _p{};
    std::size_t _n = 0;
    std::size_t _cap = 0;
};

// Backing storage with an INLINE buffer for the small arrays that dominate
// element-level numerics (3-vectors, 3x3 / 6x6 blocks, short temporaries).
// A heap allocation per array temporary was the dominant cost of those
// expressions: ``x_r + s * x_d`` on 3-element arrays spent its time in
// malloc/free, not arithmetic.  Same contract as the vector it replaces
// (contiguous, uninitialized growth, ``capacity() == 0`` until first sized)
// and only for trivially copyable element types, so every copy is a memcpy.
//
// The inline buffer lives INSIDE the object, so moving an arr relocates a
// small array's storage (a big one keeps its heap block, as before).
template<typename T, std::size_t K>
class _small_buffer {
    static_assert(std::is_trivially_copyable_v<T>,
                  "_small_buffer requires trivially copyable T");
public:
    using value_type = T;
    _small_buffer() = default;
    _small_buffer(const _small_buffer& o) { _assign(o); }
    _small_buffer(_small_buffer&& o) noexcept { _steal(o); }
    _small_buffer& operator=(const _small_buffer& o) {
        if (this != &o) {
            _small_buffer tmp(o);
            *this = std::move(tmp);
        }
        return *this;
    }
    _small_buffer& operator=(_small_buffer&& o) noexcept {
        if (this != &o) { _release(); _steal(o); }
        return *this;
    }
    ~_small_buffer() { _release(); }

    __attribute__((always_inline)) void resize_uninit(std::size_t n) {
        if (n == 0) { _sz = 0; return; }
        if (_ptr == nullptr && n <= K) {
            _ptr = _inline_ptr();
            _sz = n;
            _cap = K;
            return;
        }
        if (n <= _cap) {
            _sz = n;
            return;
        }
        _resize_uninit_slow(n);
    }
    __attribute__((always_inline)) void resize(std::size_t n) {
        if (n == 0) { _sz = 0; return; }
        if (_ptr == nullptr && n <= K) {
            _ptr = _inline_ptr();
            std::memset(_inline_raw, 0, n * sizeof(T));
            _sz = n;
            _cap = K;
            return;
        }
        if (n <= _cap) {
            if (n > _sz) std::memset(static_cast<void*>(_ptr + _sz), 0, (n - _sz) * sizeof(T));
            _sz = n;
            return;
        }
        _resize_slow(n);
    }
    void resize(std::size_t n, const T& v) {
        const std::size_t old = _sz;
        resize(n);
        for (std::size_t i = old; i < n; ++i) _ptr[i] = v;
    }
    void clear() noexcept { _sz = 0; }
    void release() noexcept { _release(); }
    __attribute__((always_inline)) void push_back_fast(const T& v) {
        if (__builtin_expect(_sz < _cap, 1)) {
            _ptr[_sz++] = v;
            return;
        }
        _push_back_slow(v);
    }
    __attribute__((always_inline)) void reserve_uninit(std::size_t need) {
        if (__builtin_expect(need <= _cap, 1)) return;
        if (_ptr == nullptr && need <= K) {
            _ptr = _inline_ptr();
            _cap = K;
            return;
        }
        _reserve_slow(need);
    }
    T* data() noexcept { return _ptr; }
    const T* data() const noexcept { return _ptr; }
    std::size_t size() const noexcept { return _sz; }
    std::size_t capacity() const noexcept { return _cap; }
    bool empty() const noexcept { return _sz == 0; }
    T* begin() noexcept { return _ptr; }
    T* end() noexcept { return _ptr ? _ptr + _sz : nullptr; }
    const T* begin() const noexcept { return _ptr; }
    const T* end() const noexcept { return _ptr ? _ptr + _sz : nullptr; }

private:
    __attribute__((noinline)) void _push_back_slow(const T& v) {
        if (_ptr == nullptr) {
            _ptr = _inline_ptr();
            _cap = K;
            _ptr[_sz++] = v;
            return;
        }
        const std::size_t ncap = _cap < K ? K : (_cap * 2);
        _reserve_slow(ncap);
        _ptr[_sz++] = v;
    }
    __attribute__((noinline)) void _reserve_slow(std::size_t ncap) {
        if (ncap > (std::numeric_limits<std::size_t>::max)() / sizeof(T))
            throw std::bad_alloc();
        T* p = static_cast<T*>(std::malloc(ncap * sizeof(T)));
        if (!p) throw std::bad_alloc();
        if (_ptr != nullptr && _sz > 0)
            std::memcpy(static_cast<void*>(p), static_cast<const void*>(_ptr), _sz * sizeof(T));
        if (_ptr != nullptr && _ptr != _inline_ptr()) std::free(_ptr);
        _ptr = p; _cap = ncap;
    }
    __attribute__((noinline)) void _resize_slow(std::size_t n) {
        if (n > (std::numeric_limits<std::size_t>::max)() / sizeof(T))
            throw std::bad_alloc();
        if (_ptr == nullptr) {
            T* p = static_cast<T*>(std::calloc(n, sizeof(T)));
            if (!p) throw std::bad_alloc();
            _ptr = p; _sz = n; _cap = n;
            return;
        }
        T* p = static_cast<T*>(std::malloc(n * sizeof(T)));
        if (!p) throw std::bad_alloc();
        if (_sz > 0) std::memcpy(static_cast<void*>(p), static_cast<const void*>(_ptr), _sz * sizeof(T));
        std::memset(static_cast<void*>(p + _sz), 0, (n - _sz) * sizeof(T));
        if (_ptr != _inline_ptr()) std::free(_ptr);
        _ptr = p; _sz = n; _cap = n;
    }
    __attribute__((noinline)) void _resize_uninit_slow(std::size_t n) {
        if (n > (std::numeric_limits<std::size_t>::max)() / sizeof(T))
            throw std::bad_alloc();
        T* p = static_cast<T*>(std::malloc(n * sizeof(T)));
        if (!p) throw std::bad_alloc();
        if (_ptr != nullptr && _sz > 0)
            std::memcpy(static_cast<void*>(p), static_cast<const void*>(_ptr), _sz * sizeof(T));
        if (_ptr != nullptr && _ptr != _inline_ptr()) std::free(_ptr);
        _ptr = p; _sz = n; _cap = n;
    }
    T* _inline_ptr() noexcept { return reinterpret_cast<T*>(_inline_raw); }
    const T* _inline_ptr() const noexcept { return reinterpret_cast<const T*>(_inline_raw); }
    void _release() noexcept {
        if (_ptr && _ptr != _inline_ptr()) std::free(_ptr);
        _ptr = nullptr; _sz = 0; _cap = 0;
    }
    void _assign(const _small_buffer& o) {
        if (o._sz == 0) { _ptr = nullptr; _sz = 0; _cap = 0; return; }
        if (o._sz <= K) {
            _ptr = _inline_ptr();
            std::memcpy(_inline_raw, o._ptr, o._sz * sizeof(T));
            _sz = o._sz; _cap = K;
        } else {
            T* p = static_cast<T*>(std::malloc(o._sz * sizeof(T)));
            if (!p) throw std::bad_alloc();
            std::memcpy(p, o._ptr, o._sz * sizeof(T));
            _ptr = p; _sz = o._sz; _cap = o._sz;
        }
    }
    void _steal(_small_buffer& o) noexcept {
        if (o._ptr == nullptr) {
            _ptr = nullptr; _sz = 0; _cap = 0;
        } else if (o._ptr == o._inline_ptr()) {
            _ptr = _inline_ptr();
            if (o._sz) std::memcpy(_inline_raw, o._inline_raw, o._sz * sizeof(T));
            _sz = o._sz; _cap = K;
        } else {
            _ptr = o._ptr; _sz = o._sz; _cap = o._cap;
        }
        o._ptr = nullptr; o._sz = 0; o._cap = 0;
    }
    T* _ptr = nullptr;
    std::size_t _sz = 0;
    std::size_t _cap = 0;       // 0 = never sized; K or heap capacity otherwise
    alignas(T) unsigned char _inline_raw[K * sizeof(T)];
};

template<typename T>
struct _arr_storage_of {
    using type = std::conditional_t<
        _is_array_elem_v<T> && !std::is_same_v<T, bool>
            && std::is_trivially_copyable_v<T>,
        _small_buffer<T, (sizeof(T) <= 4 ? 16 : (sizeof(T) <= 8 ? 16 : 8))>,
        std::vector<T, _no_init_allocator<T>>>;
};

template<>
struct _arr_storage_of<bool> {
    using type = _bool_buffer;
};

template<typename T, int N>
struct arr {
    // The container's RANK, as a value a helper can name without deducing a
    // template argument back out of the type (``to_array_like`` below needs
    // it to build a container of the SAME rank as an operand).
    static constexpr int _f2c_rank = N;
    static constexpr bool _is_arithmetic_elem = _is_array_elem_v<T>;
    // The element type, as a standard container typedef.  The array-wise
    // scalar operators below are constrained on
    // ``decltype(<operand>.to_arr())::value_type`` to admit an element-typed
    // scalar (a COMPLEX or LOGICAL value, which ``is_arithmetic_v`` rejects);
    // without this typedef that clause is a hard SFINAE failure, so those
    // overloads were silently unusable and an operand that reaches them
    // (f2c::farrs_view, f2c::arrs_section) failed to compile with
    // ``no match for operator*``.
    using value_type = T;
    // One storage for every element type, with growth that does NOT zero —
    // see `_no_init_allocator` above.  ``bool`` takes the contiguous buffer
    // beside it: ``std::vector<bool>`` packs bits and has no ``data()``, and
    // an arr's storage contract is a contiguous ``T[]`` (`_bool_buffer`).
    using Storage = typename _arr_storage_of<T>::type;

    Storage _data;              // backing storage
    T* _view_ptr = nullptr;     // raw pointer (non-null = non-owning view)
    // FLAT element step of a non-owning VIEW.  1 for every view over a dense
    // run, and the association's stride for a view of a STEPPED section
    // (``p => a(1:10:3)``).
    //
    // A pointer may designate a stepped section (F2018 9.7.1 R927) and an
    // assumed-shape dummy denotes that actual's elements DIRECTLY
    // (15.5.2.4), so a SELECT TYPE branch's typed view has to walk the same
    // elements the association does.  Without a step the view indexed
    // adjacent elements and answered IS_CONTIGUOUS TRUE for a stride-3
    // association (measured: gap_dg_is_contiguous_4's ``sub_star(2)``).
    // The OWNING path never reads it — `_owns` is the same flag that already
    // selects the branch — so the container's hot loop is unchanged; only a
    // view pays the multiply, and a view of a dense run multiplies by 1.
    int _step = 1;
    bool _owns = true;          // true = _data owns storage (view rebind sets false)
    T* _p = nullptr;            // unified data pointer: owning->_data.data(),
                                // view->_view_ptr.  operator()/[]/data() use _p
                                // with a branch-free view path (perf: view
                                // loops 2x faster than branching per access).
    std::array<int, N> _dims = {};
    std::array<int, N> _lb = {};

    // ── Constructors ──
    // The ELEMENT COUNT of an extent list, by the standard's own rule:
    // an extent is ``MAX(upper - lower + 1, 0)`` (F2018 8.5.8.3), so a
    // dimension whose upper bound lies below its lower one contributes
    // NOTHING and the array has size zero — never a negative size.  A
    // run-time-bound declaration (``integer :: soda(b:c, 3:4)`` with
    // ``b > c``) reaches the constructor as that difference, and taking it
    // literally asked ``std::vector::resize`` for a huge size (measured:
    // gap_dg_bound_7, ``std::length_error``).  One helper, read by every
    // constructor, so no spelling of "the shape" can disagree.
    template<std::size_t... Is>
    __attribute__((always_inline)) static int _extent_count_unrolled(
        const std::array<int, N>& dims, std::index_sequence<Is...>) {
        int s = 1;
        ((s *= (dims[Is] > 0 ? dims[Is] : 0)), ...);
        return s;
    }
    __attribute__((always_inline)) static int _extent_count(const std::array<int, N>& dims) {
        return _extent_count_unrolled(dims, std::make_index_sequence<N>{});
    }
    // A dimension whose upper bound lies below its lower one has extent
    // ZERO (F2018 8.5.8.3's MAX), and its recorded extent must say so:
    // ``extent()`` feeds ``UBOUND`` (lbound + extent - 1, i.e. 1:0 for the
    // empty pair) and every runtime walk, so a negative count would report
    // a negative upper bound instead of the reference compiler's 0.
    template<std::size_t... Is>
    __attribute__((always_inline)) void _normalize_dims_unrolled(std::index_sequence<Is...>) {
        ((_dims[Is] = _dims[Is] < 0 ? 0 : _dims[Is]), ...);
    }
    __attribute__((always_inline)) void _normalize_dims() {
        _normalize_dims_unrolled(std::make_index_sequence<N>{});
    }
    template<std::size_t... Is>
    __attribute__((always_inline)) void _fill_lb_one_unrolled(std::index_sequence<Is...>) {
        ((_lb[Is] = 1), ...);
    }
    __attribute__((always_inline)) void _fill_lb_one() {
        _fill_lb_one_unrolled(std::make_index_sequence<N>{});
    }

    arr() { _lb.fill(1); _p = _data.data(); }
    // Custom copy: default member-wise copy would leave _p pointing at the
    // source's storage.  Rebuild _p from the copied _data / _view_ptr.
    // The copy is NOT `_data(o._data)`.  std::vector's copy for a custom
    // allocator runs `__uninitialized_copy_a`, i.e. a per-element call to
    // `construct` — through the allocator, so it cannot be vectorized or
    // turned into a memcpy, and `arr` is copied by value throughout the
    // generated code.  Measured on MYSTRAN: this path is the largest single
    // term in the remaining regression (`_M_default_append` +1.28e9
    // instructions, `operator new` +0.45e9, together ~55% of the delta).
    // A bulk copy for a trivially copyable T costs nothing to promise.
    arr(const arr& o) : _view_ptr(o._view_ptr), _step(o._step), _owns(o._owns),
                        _dims(o._dims), _lb(o._lb) {
        if (_is_view()) {
            _p = _view_ptr;
        } else {
            const int n = o.capacity();
            _resize_data_uninit(static_cast<std::size_t>(n));
            _bulk_copy(_data.data(), o.data(), n);
            _p = _data.data();
        }
    }
    arr(arr&& o) noexcept : _data(std::move(o._data)), _view_ptr(o._view_ptr),
                            _step(o._step), _owns(o._owns), _dims(o._dims), _lb(o._lb) {
        _p = _is_view() ? _view_ptr : _data.data();
        // o's storage moved away; make o a safe empty owning (no dangling _p).
        o._view_ptr = nullptr; o._p = o._data.data(); o._owns = true; o._step = 1;
    }

    // Initialize a container from an ARRAY VALUE of a DIFFERENT element type
    // (``f2c::array<f2c::fstring<3>, 3> e = <an arr<fstring_dyn, 3>>``).
    // Fortran's intrinsic assignment and array constructors CONVERT per
    // element (F2018 10.2.1.3), exactly as the cross-type ``operator=``
    // below already does; without the constructor spelling the declaration
    // had no candidate at all (measured: gap_dg_simplify_eoshift_1's
    // ``character(len=3), parameter :: e(...) = reshape([(repeat(...), i=...)], ...)``,
    // whose ac-values carry a run-time length).  It takes the SOURCE's shape
    // — the value being initialized decides it.
    //
    // The rank is the CLASS's (the parameter says ``arr<U, N>``), so there is
    // no second rank to state: a leading ``int M`` template parameter here
    // was never deducible from that parameter and made the whole constructor
    // unselectable, which is why the declaration above still had no
    // candidate (measured: gap_dg_simplify_eoshift_1).
    template<typename U,
             std::enable_if_t<!std::is_same<U, T>::value
                              && std::is_convertible_v<const U&, T>, int> = 0>
    arr(const arr<U, N>& o) : _view_ptr(nullptr), _owns(true),
                              _dims(o._dims), _lb(o._lb) {
        const int n = o.capacity();
        _dims = o._dims;
        _resize_data_uninit(static_cast<std::size_t>(n));
        const U* src = o.data();
        for (int i = 0; i < n; ++i) _data.data()[i] = static_cast<T>(src[i]);
        _p = _data.data();
    }

    // Initialize a container from ANY array-shaped VALUE exposing ``to_arr()``
    // — the native descriptor (``f2c::array<T,N,f2c::abi>``) a function
    // returning an allocatable array hands back, a native section's
    // ``slice_view``.  This is the CONSTRUCTION mirror of the ``to_arr()``
    // ``operator=`` below, and the two must accept the same operands: Fortran
    // initializes an array temporary from such a value by intrinsic
    // assignment (F2018 10.2.1.3), and a declaration that initializes it is
    // that same operation.  Without the mirror, a temporary materialized for
    // an array-valued actual had no candidate at all when the value was a
    // descriptor — measured: gap_dg_class_to_type_4's
    // ``subpr2_array (g ())``, whose ``g`` returns
    // ``f2c::array<t,1,f2c::abi>`` and whose temporary is an owning ``arr``
    // ("conversion from 'f2c::array<t, 1, f2c::abi>' to non-scalar type
    // 'f2c::array<t>' requested").
    // The source's SHAPE is adopted — the value being materialized decides it
    // — exactly as in the cross-element-type constructor above.
    template<typename V,
             typename AV = std::decay_t<
                 decltype(std::declval<const V&>().to_arr())>,
             std::enable_if_t<_has_to_arr<std::decay_t<V>>::value
                              && !_is_arr_type<std::decay_t<V>>::value
                              && _is_arr_type<AV>::value
                              && AV::_f2c_rank == N, int> = 0>
    arr(const V& other) : _view_ptr(nullptr), _owns(true) {
        AV av = other.to_arr();
        _dims = av._dims;
        _lb = av._lb;
        const int n = av.capacity();
        _resize_data_uninit(static_cast<std::size_t>(n));
        for (int i = 0; i < n; ++i) _data.data()[i] = static_cast<T>(av.data()[i]);
        _p = _data.data();
    }

    template<typename V,
             typename AV = std::decay_t<
                 decltype(std::declval<const V&>().template to_arr_ranked<N>())>,
             typename AV1 = std::decay_t<
                 decltype(std::declval<const V&>().to_arr())>,
             std::enable_if_t<(N > 1)
                              && !_is_arr_type<std::decay_t<V>>::value
                              && _is_arr_type<AV>::value
                              && AV::_f2c_rank == N
                              && AV1::_f2c_rank != N, int> = 0>
    arr(const V& other) : _view_ptr(nullptr), _owns(true) {
        AV av = other.template to_arr_ranked<N>();
        _dims = av._dims;
        _lb = av._lb;
        const int n = av.capacity();
        _resize_data_uninit(static_cast<std::size_t>(n));
        for (int i = 0; i < n; ++i) _data.data()[i] = static_cast<T>(av.data()[i]);
        _p = _data.data();
    }

    arr& operator=(const arr& other) {
        if ((const void*)this == (const void*)&other) return *this;
        // A NAME's bounds are part of its declaration: intrinsic assignment
        // copies VALUES into the target's own shape and leaves its bounds
        // exactly as declared (F2018 10.2.1.3).  Adopting the source's
        // ``_lb`` re-based a declared array on every assignment, so
        // ``integer :: a(100:104)`` followed by ``a = (/ ... /)`` became a
        // 1-based array and every later subscript was off by 99 (measured:
        // gap_dg_char_result_3's ``sum(a(101:103))`` answered 0).
        //
        // The source's shape is adopted only when this object has none yet —
        // a deferred-shape (ALLOCATABLE) target, whose allocation is defined
        // by the assignment (its resultant bounds are 1..N) — or when the
        // element count differs, so the storage is reallocated for it.
        // A VIEW is never reshaped: its shape is fixed by the designator it
        // came from.
        const int _self_n = _is_view() ? capacity()
                                       : static_cast<int>(_data.size());
        if (!_is_view()
                && (_dims == std::array<int, N>{}
                    || _self_n != other.capacity())) {
            _dims = other._dims;
            _lb = other._lb;
        }
        if (_is_view()) {
            // View: write other's elements INTO the view's memory.  The
            // source may be another window on this very storage
            // (``a(1:5) = b`` where ``b`` is a view of ``a``), so the store
            // follows Fortran's RHS-first rule — see ``_assign_run``.
            int total = capacity();
            const T* src = other._is_view() ? other._view_ptr : other._data.data();
            _assign_run(_view_ptr, src, total);
        } else {
            // Owning: deep-copy data.  A non-owning other keeps its elements
            // behind _view_ptr (its _data storage is empty), so copy the
            // pointed-to elements instead of the empty backing storage.
            if (other._is_view()) {
                int total = other.capacity();
                _resize_data_uninit(static_cast<std::size_t>(total));
                _bulk_copy(_data.data(), other._view_ptr, total);
            } else {
                // Bulk, not `_data = other._data`: see the copy constructor
                // for why the vector's own copy is the expensive path here.
                const int total = other.capacity();
                _resize_data_uninit(static_cast<std::size_t>(total));
                _bulk_copy(_data.data(), other._data.data(), total);
            }
            _view_ptr = nullptr;
        }
        _p = _is_view() ? _view_ptr : _data.data();
        return *this;
    }

    // Owning: construct with dimensions, UNINITIALIZED.  This is the
    // gfortran default (no -finit-local-zero): a local array is plain
    // uninitialized memory, and reading before writing is UB exactly as in
    // Fortran.  Zero-filling belongs to the --finit-local-zero conversion,
    // which emits the fill constructor below (declaration = assignment);
    // DATA-initializer semantics is defined Fortran behavior and keeps its
    // own zero-fill.  Measured: the unconditional zero-fill (g++ lowered
    // setZero to calloc) cost 1.23B instructions/deck vs the Fortran
    // reference's 0.18B at identical allocation counts.
    struct _uninit_tag {};
    void _resize_data_uninit(std::size_t n) {
        if constexpr (_is_array_elem_v<T> && !std::is_same_v<T, bool>
                      && std::is_trivially_copyable_v<T>) {
            _data.resize_uninit(n);
        } else {
            _data.resize(n);
        }
    }
    arr(_uninit_tag, std::array<int, N> dims) : _dims(dims) {
        _normalize_dims();
        _resize_data_uninit(static_cast<std::size_t>(_extent_count(_dims)));
        _p = _data.data();
        _lb.fill(1);
    }

    __attribute__((always_inline)) explicit arr(std::array<int, N> dims) : _dims(dims) {
        _normalize_dims();
        _data.resize(static_cast<std::size_t>(_extent_count(_dims)));
        _p = _data.data();
        _lb.fill(1);
    }

    // Owning: construct with dimensions + lower bounds (Fortran non-1
    // lower-bound array, e.g. a temporary materializing an array-valued
    // function result declared ``REAL :: F(-1:1)``).  Element addressing is
    // 1-based-with-_lb (operator() subtracts _lb), so the caller index maps
    // to the same storage slot the Fortran callee wrote via its descriptor.
    arr(std::array<int, N> dims, std::array<int, N> lb) : _dims(dims), _lb(lb) {
        _normalize_dims();
        _resize_data_uninit(static_cast<std::size_t>(_extent_count(_dims)));
        _p = _data.data();
    }

    // Owning: variadic dimension constructor, UNINITIALIZED — gfortran default
    // without -finit-local-zero (zero-init locals emit the explicit fill ctor
    // arr({dims...}, T{}) via CppArrayType.zero_init in _emit_stmts.py).
    template<typename... D, std::enable_if_t<(sizeof...(D) == N) && (std::is_convertible_v<D, int> && ...), int> = 0>
    explicit arr(D... dims) : _dims{static_cast<int>(dims)...} {
        _normalize_dims();
        _resize_data_uninit(static_cast<std::size_t>(_extent_count(_dims)));
        _p = _data.data();
        _lb.fill(1);
    }

    // Fill constructor: create 1D array of given size, fill all elements with val
    // Constrained to N==1 so multi-dim variadic constructor is not shadowed.
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U> && N == 1, int> = 0>
    arr(int d1, U fill_val) : _dims{d1 > 0 ? d1 : 0} {
        _resize_data_uninit(static_cast<std::size_t>(_extent_count(_dims)));
        _p = _data.data();
        _lb.fill(1);
        std::fill(_data.begin(), _data.end(), fill_val);
    }
    template<typename U = T, std::enable_if_t<!_is_array_elem_v<U> && N == 1, int> = 0>
    arr(int d1, const U& fill_val) : _dims{d1 > 0 ? d1 : 0} {
        // The SAME extent rule as every other dims constructor (see
        // ``_extent_count``): a negative extent is ZERO, never a huge
        // ``size_t``.  This overload resized the raw argument, so an empty
        // dimension reached ``std::vector::resize`` unnormalized and threw
        // ``length_error`` before the program could observe an empty array
        // (measured: gap_dg_array_constructor_22's ``sv2(2*lbound(sv1,1):
        // size(h4))``, whose upper bound is below its lower one because both
        // neighbours are empty; the sibling fill constructors already
        // normalize, this one did not).
        _resize_data_uninit(static_cast<std::size_t>(_extent_count(_dims)));
        _p = _data.data();
        _lb.fill(1);
        std::fill(_data.begin(), _data.end(), fill_val);
    }

    // Multi-dim fill constructor — the --finit-local-zero conversion emits
    // this (declaration = assignment), mirroring gfortran's opt-in flag:
    // locals of INTEGER/REAL/COMPLEX kind initialize to zero and CHARACTER
    // to null bytes, so the element type is deliberately unconstrained —
    // a rank>=2 CHARACTER local takes this same path, and the by-value
    // overload above is constrained to the array element types, so there is
    // no ambiguity.
    // The condition must mention U: a constraint reading only the CLASS
    // parameter N is evaluated when arr<T,N> is instantiated (a hard error
    // for N==1) instead of during overload resolution.
    // The fill value's type is T itself (not a deduced operand): a
    // CHARACTER scalar initializer arrives as a string LITERAL
    // (``const char[N]``), and a deduced ``U`` would fail the constraint and
    // leave the declaration with no constructor at all — measured on
    // ``character(12) :: r(2,3) = '0123456789AB'``
    // (gap_dg_arrayio_1/2/4/6).  The SFINAE test rides on a defaulted
    // non-type parameter so it is evaluated during overload resolution (a
    // constraint reading only the CLASS parameter N is evaluated at
    // instantiation, a hard error for N==1).
    template<int M = N, std::enable_if_t<(M >= 2), int> = 0>
    arr(std::array<int, N> dims, const T& fill_val) : _dims(dims) {
        // A zero-SIZE dimension — ``integer :: a(b:c)`` with ``b > c`` — is a
        // legal zero-extent array (F2018 7.4.4.2/9.5.3.2), not a negative
        // one.  The plain dims constructors normalize; this one computed the
        // product unnormalized, so the negative extent reached
        // ``std::vector::resize`` as a huge ``size_t`` and threw
        // ``length_error`` before the program could observe an empty array
        // (measured: gap_dg_negative_automatic_size's ``jello(b:c)`` with
        // ``b > c``).
        _normalize_dims();
        int s = 1; for (auto d : _dims) s *= d;
        _resize_data_uninit(static_cast<std::size_t>(s));
        _p = _data.data();
        _lb.fill(1);
        std::fill(_data.begin(), _data.end(), fill_val);
    }

    // The same, from an ARRAY OPERAND instead of a scalar fill: a declaration
    // whose shape is written as dims and whose value is an array expression
    // (``integer :: b(3,3) = a(1:3, 2, 2:4)``) is intrinsic assignment of the
    // value into the DECLARED shape (F2018 5.3.8.3 + 10.2.1.3), so the
    // declared dims are the authority here — never the value's own shape,
    // which for a section may be flat while the declaration is rank-N.
    //
    // Without it this shape had no candidate at all: the scalar fill takes
    // ``const T&`` and an array value is not one, so a section operand
    // reached the constructor untyped (measured: gap_dg_initialization_2's
    // ``b1``, "no matching function for call to
    // 'arr<int, 2>::arr(std::array<int, 2>, f2c::arrs_section<int, 3>)'").
    // The elements are copied in FLAT order, which is Fortran's array element
    // order, so a section's own shape plays no part in the copy.
    template<typename V,
             typename AV = std::decay_t<
                 decltype(std::declval<const V&>().to_arr())>,
             std::enable_if_t<_has_to_arr<std::decay_t<V>>::value
                              && !_is_arr_type<std::decay_t<V>>::value
                              && _is_arr_type<AV>::value, int> = 0>
    arr(std::array<int, N> dims, const V& value) : _dims(dims) {
        _lb.fill(1);
        _normalize_dims();
        const int s = _extent_count(_dims);
        _resize_data_uninit(static_cast<std::size_t>(s));
        _p = _data.data();
        if constexpr (is_implied_do<std::decay_t<V>>::value) {
            T* dst = _data.data();
            int i = 0;
            value.for_each([&](auto&& elem) {
                if (i < s) dst[i++] = static_cast<T>(elem);
            });
            for (; i < s; ++i) dst[i] = T{};
            return;
        }
        AV av = value.to_arr();
        const int n = static_cast<int>(av.capacity());
        const int k = n < s ? n : s;
        for (int i = 0; i < k; ++i) _data.data()[i] = static_cast<T>(av.data()[i]);
        for (int i = k; i < s; ++i) _data.data()[i] = T{};
    }

    // Initializer-list constructor (1D)
    arr(std::initializer_list<T> il) : _dims{static_cast<int>(il.size())} {
        _lb.fill(1);
        _resize_data_uninit(il.size());
        _p = _data.data();
        std::copy(il.begin(), il.end(), _data.data());
    }

    // Owning: dims + flat initializer list (column-major), zero-filling any
    // elements beyond the list — Fortran DATA compile-time static-init
    // semantics for multi-dim arrays (a DATA value list fills the array in
    // column-major storage order, and unmentioned elements stay zero).
    arr(std::array<int, N> dims, std::initializer_list<T> il) : _dims(dims) {
        _lb.fill(1);
        _normalize_dims();
        int s = _extent_count(_dims);
        _resize_data_uninit(static_cast<std::size_t>(s));
        _p = _data.data();
        if constexpr (_is_arithmetic_elem)
            std::fill(_data.begin(), _data.end(), T(0));
        else std::fill(_data.begin(), _data.end(), T{});
        std::copy(il.begin(), il.end(), _data.data());
    }

    // The same, carrying a NON-1 lower bound: a file-scope static has no
    // place to emit ``set_lbound()`` and no statements at all, so the shape
    // and the bound must arrive through the constructor — the alternative
    // (a brace initializer alone) leaves the object 1-based and every
    // subscript off by the declared lower bound (measured:
    // gap_dg_string_compare_2's ``character(*), dimension(100:154) :: exprs``
    // read as if it started at 1).
    arr(std::array<int, N> dims, std::array<int, N> lb,
        std::initializer_list<T> il) : _dims(dims), _lb(lb) {
        _normalize_dims();
        int s = _extent_count(_dims);
        _resize_data_uninit(static_cast<std::size_t>(s));
        _p = _data.data();
        if constexpr (_is_arithmetic_elem)
            std::fill(_data.begin(), _data.end(), T(0));
        else std::fill(_data.begin(), _data.end(), T{});
        std::copy(il.begin(), il.end(), _data.data());
    }

    // Owning: construct from const pointer + dims (copies data)
    arr(const T* src, std::array<int, N> dims) : _dims(dims) {
        _normalize_dims();
        int s = _extent_count(_dims);
        _resize_data_uninit(static_cast<std::size_t>(s));
        _p = _data.data();
        std::copy(src, src + s, _data.data());
        _lb.fill(1);
    }

    // Non-owning: construct from non-const pointer + dims (view, no copy)
    __attribute__((always_inline)) arr(T* src, std::array<int, N> dims)
        : _view_ptr(src), _owns(false), _p(src), _dims(dims) {
        _normalize_dims();
        _fill_lb_one();
    }

    // Non-owning 1D view over a raw C array section: arr(base + lo - 1, cnt)
    // — used for fixed-size derived-type member sections (Fortran
    // ``member(lo:hi)`` where the member is ``T member[N]``, which has no
    // .slice()).  Writes through the view land in the member's storage.
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    arr(T* src, int cnt) : _view_ptr(src), _dims{cnt} {
        _normalize_dims();
        _lb.fill(1); _p = _view_ptr; _owns = false;
    }

    // Non-owning: construct from pointer + dims + lower bounds (view, no copy)
    arr(T* src, std::array<int, N> dims, std::array<int, N> lb)
        : _view_ptr(src), _dims(dims), _lb(lb) {
        _normalize_dims();
        _p = _view_ptr; _owns = false;
    }
    // The same, for a view whose elements are NOT adjacent: *step* is the
    // flat distance between consecutive elements of dimension 0 (see
    // ``_step``).  Used by a polymorphic descriptor's typed view over a
    // stepped association.
    arr(T* src, std::array<int, N> dims, std::array<int, N> lb, int step)
        : _view_ptr(src), _step(step ? step : 1), _dims(dims), _lb(lb) {
        _normalize_dims();
        _p = _view_ptr; _owns = false;
    }

    // Move from storage (owning)
    arr(Storage&& data, std::array<int, N> dims)
        : _data(std::move(data)), _dims(dims) { _lb.fill(1); _p = _data.data(); }

    // ── Ownership query ──
    bool _is_view() const { return _view_ptr != nullptr; }

    // IS_CONTIGUOUS's answer for this object (F2018 16.9.96): its elements
    // are adjacent.  An OWNING array always is (it is one dense vector); a
    // VIEW is exactly when it walks with step 1.  Stated through the same
    // member name the section and ``ptr_array`` views use, so the shared
    // inquiry ``f2c::is_contiguous`` (array_intrinsics_v2.h) dispatches here
    // instead of answering its "states no contiguity" default of TRUE —
    // which was right for every arr until a view could carry a step
    // (measured: gap_dg_is_contiguous_4's ``sub_star(2)``).
    __attribute__((always_inline)) bool contiguous() const { return _step == 1; }

    // The distance between consecutive elements of dimension 0, in elements
    // — 1 for every owning array and every dense view, and the association's
    // step for a typed view over a strided one (``poly_array::view`` over
    // ``cptr(1:3) => tgt%der%r``).  Named apart from ``ptr_array``'s
    // ``elem_stride()`` on purpose: that spelling is the trait
    // ``poly_has_elem_stride`` keys "this object states its own association"
    // on, and an ``arr`` answers through ``to_arr()`` being a reference
    // instead — the two facts are read by different rules and must not
    // collapse into one.
    int elem_step() const { return _step; }
    ptrdiff_t elem_stride(int dim) const {
        ptrdiff_t step = _step;
        for (int d = 0; d < dim; ++d) step *= _dims[d];
        return step;
    }

    // Is this object ALLOCATED (the state ALLOCATE's already-allocated error
    // condition is about)?  An owning ``arr`` holds storage exactly when its
    // backing vector has CAPACITY — the same test ``allocated(arr)`` below
    // makes, and the one that keeps a zero-length ALLOCATE (legal Fortran,
    // and the case gap_allocate_zero_size_variant covers) succeed on a
    // freshly declared variable.  A view is allocated while it is associated.
    bool _is_allocated() const {
        return _is_view() ? _view_ptr != nullptr : _data.capacity() > 0;
    }

    // Bulk element copy.  For a trivially copyable T this is memcpy, which
    // is what the storage's own copy would NOT give us through a custom
    // allocator — see the copy constructor.
    static void _bulk_copy(T* dst, const T* src, int n) {
        if constexpr (std::is_trivially_copyable_v<T>) {
            if (n > 0) detail::raw_memcpy(static_cast<void*>(dst),
                                          static_cast<const void*>(src),
                                          static_cast<std::size_t>(n) * sizeof(T));
        } else {
            std::copy(src, src + n, dst);
        }
    }

    // ── Materialization hook ──
    // An f2c::arr is already the materialized form: return itself.  Generic
    // intrinsic overloads (e.g. matmul over native-Fortran descriptor slice
    // views) call to_arr() on every operand so arr and slice_view can be
    // treated uniformly — the shape-preserving mirror of
    // fortran_array::to_arr() / slice_view::to_arr() (audit 3.14/3.14a).
    const arr& to_arr() const { return *this; }

    // ── 1-based Fortran indexing (also provides flat access for any ND) ──
    // A view is a window over real memory (COMMON buffer, actual argument
    // storage): Fortran compilers without bounds checking treat an
    // out-of-range index as a plain memory access, so a negative index reads
    // the adjacent memory (e.g. the preceding COMMON variable) exactly like
    // the original program.  Only the owning storage keeps the negative-index
    // sink: reading before the storage is genuine UB that cannot be made
    // reproducible, so it stays a safe zero.
    // Single-index access on any rank: 1-based with the array's lower
    // bound (the historical dedicated 1-arg overload's semantics) — this
    // is the runtime-internal fill idiom ``result(++out)`` on any rank.
    // The negative-index sink is kept for the owning path, matching the
    // original 1-D behavior (reading before the storage is genuine UB).
    // A zero-extent owning array (``arr<T> a(0)`` — e.g. an automatic array
    // sized by a module variable that still holds 0 at procedure entry) has
    // no backing storage (``data() == nullptr``); an index write is a
    // guaranteed nullptr deref, whereas gfortran's alloca(0)-sized automatic
    // array hands back writable memory and the out-of-range store survives.
    // The null-store UB cannot be made reproducible either, so it shares the
    // same safe sink (gap_module_auto_array_modvar_dim).
    __attribute__((noinline, cold)) static T& _oob_sink() { static T _sink{}; return _sink; }
    __attribute__((always_inline)) T& operator()(int i) {
        int _idx = i - _lb[0];
        if (__builtin_expect(_owns, 1)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) return _oob_sink();
            return _p[_idx];
        }
        return _p[_idx * _step];
    }
    __attribute__((always_inline)) const T& operator()(int i) const {
        int _idx = i - _lb[0];
        if (__builtin_expect(_owns, 1)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) return _oob_sink();
            return _p[_idx];
        }
        return _p[_idx * _step];
    }
    template<typename I,
             std::enable_if_t<std::is_integral_v<I> && !std::is_same_v<I, bool>
                              && (sizeof(I) > sizeof(int)), int> = 0>
    __attribute__((always_inline)) T& operator()(I i) {
        std::ptrdiff_t _idx = static_cast<std::ptrdiff_t>(i) - _lb[0];
        if (__builtin_expect(_owns, 1)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) return _oob_sink();
            return _p[_idx];
        }
        return _p[_idx * static_cast<std::ptrdiff_t>(_step)];
    }
    template<typename I,
             std::enable_if_t<std::is_integral_v<I> && !std::is_same_v<I, bool>
                              && (sizeof(I) > sizeof(int)), int> = 0>
    __attribute__((always_inline)) const T& operator()(I i) const {
        std::ptrdiff_t _idx = static_cast<std::ptrdiff_t>(i) - _lb[0];
        if (__builtin_expect(_owns, 1)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) return _oob_sink();
            return _p[_idx];
        }
        return _p[_idx * static_cast<std::ptrdiff_t>(_step)];
    }

    template<int D, typename Idx, typename A0, typename... An>
    __attribute__((always_inline)) Idx _flat_off(A0 a0, An... an) const {
        if constexpr (sizeof...(An) == 0) {
            return static_cast<Idx>(a0) - static_cast<Idx>(_lb[D]);
        } else {
            return (static_cast<Idx>(a0) - static_cast<Idx>(_lb[D]))
                   + static_cast<Idx>(_dims[D]) * _flat_off<D + 1, Idx>(an...);
        }
    }

    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (sizeof...(I) == N)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) T& operator()(I... idx) {
        using Idx = std::conditional_t<((sizeof(std::decay_t<I>) > sizeof(int)) || ...), std::ptrdiff_t, int>;
        const Idx _idx = _flat_off<0, Idx>(idx...);
        if (__builtin_expect(_owns, 0)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) { static T _sink{}; return _sink; }
        }
        return _p[_idx];
    }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (sizeof...(I) == N)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) const T& operator()(I... idx) const {
        using Idx = std::conditional_t<((sizeof(std::decay_t<I>) > sizeof(int)) || ...), std::ptrdiff_t, int>;
        const Idx _idx = _flat_off<0, Idx>(idx...);
        if (__builtin_expect(_owns, 0)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) { static T _sink{}; return _sink; }
        }
        return _p[_idx];
    }

// ── Fortran section notation: A(2:3) → A({2,3}) ────────────────────
// A section is written the way Fortran writes it, not as a .slice() call,
// so the translated business code reads like its source.
//
// Two slot kinds, because a braced-init-list does NOT participate in
// template argument deduction:
//
//   B  a bound pair, spelled {lo, hi}       -> parameter TYPE must be
//                                             written std::initializer_list<int>
//   D  deduced: a fixed subscript (int) or one of the open-bound TAGS
//      (f2c::all / f2c::upto(h) / f2c::from(l)) -- real objects with real
//      types, so the ordinary deduction rules apply to them
//
// Every combination keeps at least one B, so a section call can never be
// confused with the element-access operator().  D used to be a bare ``int``;
// making it a deduced slot is what lets the open-bound tags travel through
// the same path.
//
// Each overload only converts and forwards to slice()/_sec_scan, which stay
// the ONE implementation.  Measured arity in the corpora: 1 argument 148
// sites, 2 args 247, 3 args 22, 4+ ZERO (NASTRAN/MYSTRAN/LAPACK).
#define F2C_SEC_B std::initializer_list<int>
#define F2C_SEC_R std::initializer_list<int>
#define F2C_SEC_I int

    // The brace → range conversion, plus one overload per arity in use.
    // `_as_range(int)` makes a FIXED subscript a one-element run, which
    // reads the same element the scalar operator() would; slice() folds it
    // into the flat offset exactly as it does a bare int.  It is marked
    // SCALAR so the section's own rank can tell it apart from a one-element
    // RANGE (see ``range::scalar``).
    static range _as_range(int v) { return range(v, v, 1, true); }
    // The open-bound tags pass through UNCHANGED: they carry no bounds, so
    // resolving them needs the array's own extent, which only _sec_scan has.
    static all_bound  _as_range(all_bound t)  { return t; }
    static upto_bound _as_range(upto_bound t) { return t; }
    static from_bound _as_range(from_bound t) { return t; }
    static range _as_range(F2C_SEC_B il) {
        auto it = il.begin();
        switch (il.size()) {
            case 0:  return range(1, 1 - 1);              // empty section
            case 1:  return range(*it, *it);
            case 2:  return range(it[0], it[1]);          // {lo, hi}
            default: return range(it[0], it[1], it[2]);   // {lo, hi, step}
        }
    }
    // A brace section's ELIDED bounds, resolved against THIS array (the
    // brace shorthand carries the marker, not the array's own bound).
    void _resolve_elided(range& r, int dim) const {
        if (r.start == sec_elided) r.start = _lb[dim];
        if (r.end == sec_elided) r.end = _lb[dim] + _dims[dim] - 1;
    }

    // Arity 1 with a TAG: B(:) on a rank-1 array.  Constrained to the tag
    // types so a bare int still means element access, not a one-element
    // section.  (An arity-1 brace list is the overload below.)
    template<typename A1,
             std::enable_if_t<_is_open_tag<std::decay_t<A1>>::value, int> = 0>
    __attribute__((always_inline)) auto operator()(A1 x1) {
        if constexpr (N == 1 && std::is_same_v<std::decay_t<A1>, all_bound>) {
            return slice_proxy(_p, _dims[0], _owns ? 1 : _step);
        } else {
            return this->slice(_as_range(x1));
        }
    }

    // A section whose dims are all BARE — no braced bound anywhere, at least
    // one open-bound tag (``B(2, :)`` → ``b(2, f2c::sec::all)``).
    //
    // The braced family below already mixes ints and tags, because its
    // non-brace slots are deduced and ``_is_sec_slot`` accepts either.  But
    // every one of its overloads takes at least one ``std::initializer_list``
    // parameter, and a call with no brace at all can never bind to one.  This
    // single variadic overload is that missing case: every slot is deduced
    // (ints and tags alike), constrained so that at least one tag is present
    // — which is also what keeps it clear of element access, whose slots must
    // all be convertible to int.
    template<typename A0, typename A1, int M = N,
             std::enable_if_t<M == 2 && _is_ew_elem_v<T>
                 && std::is_same_v<std::decay_t<A0>, all_bound>
                 && std::is_integral_v<std::decay_t<A1>>, int> = 0>
    __attribute__((always_inline)) auto operator()(A0, A1 x2) {
        return this->col(static_cast<int>(x2));
    }

    template<typename A0, typename A1, int M = N,
             std::enable_if_t<M == 2 && _is_ew_elem_v<T>
                 && std::is_integral_v<std::decay_t<A0>>
                 && std::is_same_v<std::decay_t<A1>, all_bound>, int> = 0>
    __attribute__((always_inline)) auto operator()(A0 x1, A1) {
        return this->row(static_cast<int>(x1));
    }

    template<typename A0, typename... Rest, int M = N,
             std::enable_if_t<(M >= 3) && (sizeof...(Rest) + 1 == M)
                 && _is_ew_elem_v<T>
                 && std::is_same_v<std::decay_t<A0>, all_bound>
                 && (std::is_integral_v<std::decay_t<Rest>> && ...), int> = 0>
    __attribute__((always_inline)) auto operator()(A0, Rest... rest) {
        return this->_col_nd(static_cast<int>(rest)...);
    }

    template<typename... A,
             std::enable_if_t<(sizeof...(A) == N)
                 && (_is_sec_slot<std::decay_t<A>>::value && ...)
                 && (_is_open_tag<std::decay_t<A>>::value || ...)
                 && !(N == 2 && _is_ew_elem_v<T> && _is_fast_2d_slice<std::decay_t<A>...>::value)
                 && !(N >= 3 && _is_ew_elem_v<T> && _is_fast_nd_col_slice<std::decay_t<A>...>::value), int> = 0>
    auto operator()(A... a) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(a)...);
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    auto operator()(F2C_SEC_B x1) {
        // A one-dimension section.  ``{lo, hi}`` forwards to slice(); a
        // stepped ``{lo, hi, step}`` MUST take slice_stride, because
        // ``slice`` treats its range as a contiguous run and would silently
        // select every element between the bounds instead of every step-th
        // one.  Both return slice_proxy, so the choice is a runtime one.
        range r = _as_range(x1);
        return r.step == 1 ? this->slice(r) : this->slice_stride(r);
    }

    __attribute__((always_inline)) auto operator()(F2C_SEC_B x1, F2C_SEC_B x2) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    __attribute__((always_inline)) auto operator()(F2C_SEC_B x1, A2 x2) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    __attribute__((always_inline)) auto operator()(A1 x1, F2C_SEC_B x2) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    __attribute__((always_inline)) auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    __attribute__((always_inline)) auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    __attribute__((always_inline)) auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    __attribute__((always_inline)) auto operator()(F2C_SEC_B x1, A2 x2, A3 x3) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3, F2C_SEC_B x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3, A4 x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3, F2C_SEC_B x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3, A4 x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3, F2C_SEC_B x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3, A4 x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, A3 x3, F2C_SEC_B x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, A3 x3, A4 x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3, F2C_SEC_B x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3, A4 x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3, F2C_SEC_B x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3, A4 x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3, F2C_SEC_B x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3, A4 x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, A3 x3, F2C_SEC_B x4) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3, F2C_SEC_B x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3, F2C_SEC_B x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3, A4 x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3, A4 x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3, F2C_SEC_B x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3, F2C_SEC_B x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3, A4 x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3, A4 x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3, F2C_SEC_B x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3, F2C_SEC_B x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3, A4 x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3, A4 x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, A3 x3, F2C_SEC_B x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, A3 x3, F2C_SEC_B x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, A3 x3, A4 x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, A3 x3, A4 x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3, F2C_SEC_B x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3, F2C_SEC_B x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3, A4 x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3, A4 x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3, F2C_SEC_B x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3, F2C_SEC_B x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3, A4 x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3, A4 x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3, F2C_SEC_B x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3, F2C_SEC_B x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3, A4 x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3, A4 x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, A3 x3, F2C_SEC_B x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A5, std::enable_if_t<_is_sec_slot<std::decay_t<A5>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, A3 x3, F2C_SEC_B x4, A5 x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, A3 x3, A4 x4, F2C_SEC_B x5) {
        int _o[N], _s[N], _c[N], _e[N];
        _sec_scan<N>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5));
        return arrs_section<T, N>(_p, _o, _s, _c, _e); }

    // ── const section overloads (PARAMETER / INTENT(IN) arrays) ──
    template<typename A1, std::enable_if_t<_is_open_tag<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1) const { return const_cast<arr*>(this)->operator()(x1); }
    template<typename... A,
             std::enable_if_t<(sizeof...(A) == N)
                 && (_is_sec_slot<std::decay_t<A>>::value && ...)
                 && (_is_open_tag<std::decay_t<A>>::value || ...), int> = 0>
    auto operator()(A... a) const { return const_cast<arr*>(this)->operator()(a...); }
    auto operator()(F2C_SEC_B x1) const { return const_cast<arr*>(this)->operator()(x1); }
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2) const { return const_cast<arr*>(this)->operator()(x1, x2); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2) const { return const_cast<arr*>(this)->operator()(x1, x2); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2) const { return const_cast<arr*>(this)->operator()(x1, x2); }
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3) const { return const_cast<arr*>(this)->operator()(x1, x2, x3); }
    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3) const { return const_cast<arr*>(this)->operator()(x1, x2, x3); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3) const { return const_cast<arr*>(this)->operator()(x1, x2, x3); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, A3 x3) const { return const_cast<arr*>(this)->operator()(x1, x2, x3); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3) const { return const_cast<arr*>(this)->operator()(x1, x2, x3); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3) const { return const_cast<arr*>(this)->operator()(x1, x2, x3); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3) const { return const_cast<arr*>(this)->operator()(x1, x2, x3); }
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3, F2C_SEC_B x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, F2C_SEC_B x3, A4 x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3, F2C_SEC_B x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, F2C_SEC_B x2, A3 x3, A4 x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3, F2C_SEC_B x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, F2C_SEC_B x3, A4 x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, A3 x3, F2C_SEC_B x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(F2C_SEC_B x1, A2 x2, A3 x3, A4 x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3, F2C_SEC_B x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, F2C_SEC_B x3, A4 x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3, F2C_SEC_B x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_B x2, A3 x3, A4 x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3, F2C_SEC_B x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A4, std::enable_if_t<_is_sec_slot<std::decay_t<A4>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_B x3, A4 x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0, typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0, typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, A3 x3, F2C_SEC_B x4) const { return const_cast<arr*>(this)->operator()(x1, x2, x3, x4); }
    template<typename... A,
             std::enable_if_t<(sizeof...(A) >= 4) && (sizeof...(A) <= N)
                 && ((std::is_same_v<std::decay_t<A>, F2C_SEC_R> ||
                      std::is_convertible_v<std::decay_t<A>, int>) && ...)
                 && (std::is_same_v<std::decay_t<A>, F2C_SEC_R> || ...),
                 int> = 0>
    auto operator()(A... a) { return this->slice(_as_range(a)...); }
    template<typename... A,
             std::enable_if_t<(sizeof...(A) >= 4) && (sizeof...(A) <= N)
                 && ((std::is_same_v<std::decay_t<A>, F2C_SEC_R> ||
                      std::is_convertible_v<std::decay_t<A>, int>) && ...)
                 && (std::is_same_v<std::decay_t<A>, F2C_SEC_R> || ...),
                 int> = 0>
    auto operator()(A... a) const { return this->slice(_as_range(a)...); }

    // 0-based flat access (DEPRECATED — use operator() instead)
    //
    // ``_step`` is the distance between consecutive elements of dimension 0
    // and is 1 for every owning array and every dense view.  It is NOT
    // decoration: a polymorphic descriptor's typed view over a strided
    // association (``cptr(1:3) => tgt%der%r``, whose elements sit one BASE
    // element apart) carries it so that a walk reads the ASSOCIATION's
    // elements rather than the ones between them (F2018 9.7.1 R927).  This
    // is the accessor every element-wise operator, comparison and
    // materialization walks, so it is the one that has to apply the step —
    // ``operator()`` above already did, and a reader that disagreed with it
    // read a different array than the subscripting did (measured:
    // gap_dg_pointer_array_8's ``any(cptr .ne. [2,4,6])``, STOP 5).
    //
    // Split the same way ``operator()`` splits, so the owning hot path stays
    // a bare index: an owning array is dense by construction, and this is the
    // accessor every corpus kernel walks its arrays through.
    T& flat_elem(int i) {
        if (__builtin_expect(_owns, 0)) return _p[i];
        return _p[i * _step];
    }
    const T& flat_elem(int i) const {
        if (__builtin_expect(_owns, 0)) return _p[i];
        return _p[i * _step];
    }

    // Cross-type array copy (e.g. arr<long>=arr<int> with element-wise conversion)
    template<typename U, std::enable_if_t<!std::is_same_v<U, T>, int> = 0>
    arr& operator=(const arr<U, N>& other) {
        int cap = capacity();
        int n = cap < other.capacity() ? cap : other.capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        const U* src = other._is_view() ? other._view_ptr : other._data.data();
        _assign_run(dest, src, n);
        return *this;
    }

    // Cross-RANK copy: ``arr<T,N> = arr<T,1>``, i.e. a whole array (or the
    // rank-1 view a section lowers to) assigned to a rank-N target.  The
    // elements copy linearly, which is exactly Fortran's rule for the
    // contiguous column-major storage both sides are views of.
    //
    // Needed because a rank-1 operand IS an arr, so the to_arr()-based
    // overload below — guarded by ``!_is_arr_type`` — does not accept it, and
    // the same-N overload above requires N to match.  Without this, a legal
    // section assignment had no candidate:
    //
    //   slaqz2.cpp:45: error: no match for 'operator=' (operand types are
    //     'f2c::arr<float, 2>' and 'f2c::arr<float, 1>')
    //     h = b.slice(f2c::range{ihi-1,ihi}, f2c::range{ihi-2,ihi});
    //   <- slaqz2.f:192  H = B( IHI-1:IHI, IHI-2:IHI )
    //
    // The operand is constrained to BE an arr with a DIFFERENT rank; a
    // scalar must not deduce this template (an early version defaulted the
    // parameter type and made every ``a = 0`` ambiguous), and same-rank
    // operands keep the dedicated overload above.
    template<int M, typename U,
             std::enable_if_t<(M != N) && _is_arr_type<arr<U, M>>::value, int> = 0>
    arr& operator=(const arr<U, M>& other) {
        int cap = capacity();
        int n = cap < other.capacity() ? cap : other.capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        const U* src = other.data();
        _assign_run(dest, src, n);
        return *this;
    }

    // Assign from any array-shaped operand exposing to_arr() (a
    // fortran_array section slice_view or materialized descriptor) — the
    // assignment-side mirror of the materialization hook (arr::to_arr /
    // fortran_array::to_arr / slice_view::to_arr, audit 3.14/3.14a).
    // Fortran ``a = section`` copies the section's elements shape-for-shape
    // in column-major order; the operand converts through to_arr() to a
    // 1-based arr and element-copies (min-capacity, like the cross-type
    // operator= above).
    // Fused store of a lazy element-wise expression (``_ew_*``): one pass over
    // the destination, no temporaries.  Declines (returns false) whenever the
    // plain materialize-then-copy path is the only safe one — an unallocated
    // target that must adopt the expression's shape, or any operand whose
    // storage overlaps the destination other than element-for-element.
    template<typename V>
    __attribute__((always_inline)) bool _assign_ew(const V& e0) {
        if (!contiguous()) return false;
        const int cap = capacity();
        if (cap <= 0) return false;
        // A LOCAL copy: its fields stay in registers across the stores below
        // (the destination pointer cannot alias a local whose address never
        // escapes), where reading them through ``e0`` would reload them every
        // iteration under -fno-strict-aliasing.
        const V e = e0;
        const int m = cap < e._n() ? cap : e._n();
        T* d = _is_view() ? _view_ptr : _data.data();
        if (e._clash(reinterpret_cast<std::uintptr_t>(d),
                     reinterpret_cast<std::uintptr_t>(d + (m > 0 ? m - 1 : 0)),
                     reinterpret_cast<std::uintptr_t>(d), 1))
            return false;
        if (e._unit()) {
            F2C_IVDEP
            for (int i = 0; i < m; ++i) alias_store(d + i, static_cast<T>(e._at_u(i)));
        } else if (e._lin()) {
            F2C_IVDEP
            for (int i = 0; i < m; ++i) alias_store(d + i, static_cast<T>(e._at(i)));
        } else {
            for (int i = 0; i < m; ++i) alias_store(d + i, static_cast<T>(e._atg(i)));
        }
        return true;
    }

    template<typename V>
    __attribute__((noinline)) arr& _assign_from_to_arr(const V& other) {
        using AV = decltype(std::declval<const V&>().to_arr());
        auto av = other.to_arr();
        if constexpr (AV::_f2c_rank == N) {
        if (!_is_view() && capacity() == 0 && av.capacity() > 0) {
            _dims = av._dims;
            _lb = av._lb;
            _resize_data_uninit(static_cast<std::size_t>(_extent_count(_dims)));
            _p = _data.data();
        }
        }
        int cap = capacity();
        int n = cap < av.capacity() ? cap : av.capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        const auto* src = av.data();
        if (contiguous()) {
            _assign_run(dest, src, n);
        } else {
            uintptr_t lo, hi;
            _run_span(dest, n, _step, lo, hi);
            _assign_run_at([this](int i) -> T& { return flat_elem(i); },
                           n, src, lo, hi);
        }
        return *this;
    }

    template <typename V, typename AV = decltype(std::declval<const V&>().to_arr()),
              std::enable_if_t<_has_to_arr<V>::value
                  && !_is_arr_type<std::decay_t<V>>::value
                  && _is_arr_type<std::decay_t<AV>>::value, int> = 0>
    __attribute__((always_inline)) arr& operator=(const V& other) {
        if constexpr (_is_ew_expr<V>::value) {
            if (_assign_ew(other)) return *this;
        }
        using DV = std::decay_t<V>;
        if constexpr (is_f2c_array_v<DV>) {
            if constexpr (array_traits<DV>::has_data) {
                const int cap = capacity();
                if (cap > 0 && contiguous() && array_traits<DV>::runtime_contiguous(other)) {
                    const int sz = static_cast<int>(array_traits<DV>::size(other));
                    const int n = cap < sz ? cap : sz;
                    if (n > 0) {
                        T* dest = _is_view() ? _view_ptr : _data.data();
                        _assign_run(dest, array_traits<DV>::data(other), n);
                    }
                    return *this;
                }
            }
        }
        return _assign_from_to_arr(other);
    }

    // Scalar assignment (copies value to all elements)
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U>, int> = 0>
    void operator=(U val) {
        const T v = static_cast<T>(val);
        if (_is_view()) { for (int i = 0; i < capacity(); i++) alias_store<T>(_view_ptr + i, v); }
        else { std::fill(_data.begin(), _data.end(), v); }
    }
    // Non-arithmetic scalar assignment (e.g. f2c::fstring<N>, common_ref<U>).
    // Array-shaped operands (any type exposing to_arr(), e.g. a
    // fortran_array slice_view) are excluded — they bind the
    // to_arr()-based array assignment instead of this scalar path.
    template<typename U = T, std::enable_if_t<!_is_array_elem_v<U>
        && !_has_to_arr<std::decay_t<U>>::value, int> = 0>
    void operator=(const U& val) {
        if constexpr (_is_alias_memcpy_v<T> && is_common_ref<std::decay_t<U>>::value) {
            using UV = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
            const T v = static_cast<T>(static_cast<UV>(val));
            if (_is_view()) { for (int i = 0; i < capacity(); i++) alias_store<T>(_view_ptr + i, v); }
            else { std::fill(_data.begin(), _data.end(), v); }
        } else {
            if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] = val; }
            else { for (int i = 0; i < static_cast<int>(_data.size()); i++) _data.data()[i] = val; }
        }
    }

    // Initializer list (resizes owning 1D arrays when sizes differ;
    //                   copies into multi-dim/view arrays without resize)
    void operator=(std::initializer_list<T> il) {
        int isz = static_cast<int>(il.size());
        if (!_is_view() && N == 1 && static_cast<int>(_data.size()) != isz) {
            resize(isz);
        }
        int cap = capacity();
        int n = isz < cap ? isz : cap;
        T* dest = _is_view() ? _view_ptr : _data.data();
        std::copy(il.begin(), il.begin() + n, dest);
    }

    // Implied-DO assignment: fill array from f2c::ido(...)
    template<typename Func, typename R>
    arr& operator=(const implied_do<Func, R>& ido) {
        int idx = 0;
        int cap = capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        ido.for_each([&](auto val) {
            if (idx < cap) {
                dest[idx++] = static_cast<T>(val);
            }
        });
        return *this;
    }

    template<typename ValT>
    arr& operator=(const implied_do_ref<ValT>& ido) {
        int idx = 0;
        int cap = capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        ido.for_each([&](auto val) {
            if (idx < cap) {
                dest[idx++] = static_cast<T>(val);
            }
        });
        return *this;
    }

    // Lazy element-wise leaf for arithmetic non-bool arr<T, N>.
    template<typename U = T,
             std::enable_if_t<_is_ew_elem_v<U>, int> = 0>
    __attribute__((always_inline)) inline _ew_flat<T, N> _ew_leaf() const;

    // ── Fused accumulator: ``arr +/- <lazy _ew_* expression>`` ─────────
    // Used for non-arithmetic array elements (e.g. COMPLEX) that do not
    // participate in lazy _ew_flat trees.
    template<typename E,
             std::enable_if_t<_is_ew_expr<std::decay_t<E>>::value
                              && _is_array_elem_v<T>
                              && !_is_ew_elem_v<T>
                              && _arr_accum_elem<T, typename std::decay_t<E>::value_type, 0>::ok,
                              int> = 0>
    arr_accum_section<T, N, std::decay_t<E>, 0>
    operator+(const E& b) & {
        return {_is_view() ? _view_ptr : _data.data(), _dims.data(),
                capacity(), _owns ? 1 : _step, b};
    }
    template<typename E,
             std::enable_if_t<_is_ew_expr<std::decay_t<E>>::value
                              && _is_array_elem_v<T>
                              && !_is_ew_elem_v<T>
                              && _arr_accum_elem<T, typename std::decay_t<E>::value_type, 1>::ok,
                              int> = 0>
    arr_accum_section<T, N, std::decay_t<E>, 1>
    operator-(const E& b) & {
        return {_is_view() ? _view_ptr : _data.data(), _dims.data(),
                capacity(), _owns ? 1 : _step, b};
    }
    template<typename U, typename E, int Op>
    __attribute__((always_inline))
    arr& operator=(const arr_accum_section<U, N, E, Op>& x) {
        // WRITE this, READ the accumulator's left operand.  Those are the
        // same array for the self-accumulating form (``b = b + sec*k``), and
        // DIFFERENT for ``c = a + sec*k``.
        if (capacity() == 0 && !_is_view()) {
            std::array<int, N> dims{};
            for (int d = 0; d < N; ++d) dims[d] = x._dim[d];
            _dims = dims;
            _lb.fill(1);
            _resize_data_uninit(static_cast<std::size_t>(_extent_count(_dims)));
            _p = _data.data();
        }
        T* dst = _is_view() ? _view_ptr : _data.data();
        const U* acc = x._dst;
        const int dstep = _owns ? 1 : _step;
        const int astep = x._step;
        int cap = capacity();
        if (x._cap < cap) cap = x._cap;
        const E e = x._rhs;
        const int m = cap < e._n() ? cap : e._n();
        if (m <= 0) return *this;

        uintptr_t dlo = 0, dhi = 0, alo = 0, ahi = 0;
        _run_span(dst, m, dstep, dlo, dhi);
        _run_span(acc, m, astep, alo, ahi);
        const bool acc_same = (static_cast<const void*>(dst) == static_cast<const void*>(acc))
                              && (dstep == astep) && (sizeof(T) == sizeof(U));
        const bool acc_disjoint = (ahi < dlo || dhi < alo);
        const bool rhs_ok = !e._clash(dlo, dhi, reinterpret_cast<std::uintptr_t>(dst), dstep);

        if ((acc_same || acc_disjoint) && rhs_ok) {
            if (dstep == 1 && astep == 1 && e._lin()) {
                // No __restrict on dst: dst may equal acc in the self-accumulating case.
                for (int i = 0; i < m; ++i) {
                    const auto v = e._at(i);
                    dst[i] = static_cast<T>(Op == 0 ? acc[i] + v : acc[i] - v);
                }
            } else if (e._lin()) {
                for (int i = 0; i < m; ++i) {
                    const auto v = e._at(i);
                    const auto av = acc[static_cast<std::ptrdiff_t>(i) * astep];
                    dst[static_cast<std::ptrdiff_t>(i) * dstep] =
                        static_cast<T>(Op == 0 ? av + v : av - v);
                }
            } else {
                for (int i = 0; i < m; ++i) {
                    const auto v = e._atg(i);
                    const auto av = acc[static_cast<std::ptrdiff_t>(i) * astep];
                    dst[static_cast<std::ptrdiff_t>(i) * dstep] =
                        static_cast<T>(Op == 0 ? av + v : av - v);
                }
            }
            return *this;
        }
        // Aliasing fallback: evaluate RHS (and acc if overlapping) before writing dst.
        auto rhs_tmp = e.to_arr();
        if (!acc_same && !acc_disjoint) {
            std::vector<U> acc_tmp(static_cast<std::size_t>(m));
            for (int i = 0; i < m; ++i)
                acc_tmp[static_cast<std::size_t>(i)] = acc[static_cast<std::ptrdiff_t>(i) * astep];
            for (int i = 0; i < m; ++i) {
                const auto v = rhs_tmp.data()[i];
                const auto av = acc_tmp[static_cast<std::size_t>(i)];
                dst[static_cast<std::ptrdiff_t>(i) * dstep] =
                    static_cast<T>(Op == 0 ? av + v : av - v);
            }
        } else {
            for (int i = 0; i < m; ++i) {
                const auto v = rhs_tmp.data()[i];
                const auto av = acc[static_cast<std::ptrdiff_t>(i) * astep];
                dst[static_cast<std::ptrdiff_t>(i) * dstep] =
                    static_cast<T>(Op == 0 ? av + v : av - v);
            }
        }
        return *this;
    }

    // The destination's own storage walk (its section is the whole array).
    _sec_odo<N> _storage_odo() const { return _storage_odo(_dims.data()); }
    _sec_odo<N> _storage_odo(const int* dim) const {
        int off[N], step[N], cnt[N];
        int stride = 1;
        for (int d = 0; d < N; ++d) {
            off[d] = 0; step[d] = stride; cnt[d] = dim[d];
            stride *= dim[d];
        }
        return _sec_odo<N>(off, step, cnt);
    }

    // ELEMENT access under the name the UNLIMITED POLYMORPHIC descriptor uses
    // (``poly_array::element``).  A SELECT TYPE branch binds its associate
    // name to a typed view of that descriptor, and the body's ``a(i)`` was
    // lowered against the DECLARED polymorphic type — so the view must answer
    // the same spelling.  Same indexing as ``operator()`` (1-based, per-dim
    // lower bound): it IS the element accessor, under the descriptor's name.
    template<typename... I>
    T& element(I... idx) { return (*this)(idx...); }
    template<typename... I>
    const T& element(I... idx) const { return (*this)(idx...); }

    // write.h compatibility
    __attribute__((always_inline)) int capacity() const {
        return _extent_count(_dims);
    }
    __attribute__((always_inline)) int size() const { return capacity(); }
    __attribute__((always_inline)) const T* data() const { return _p; }
    __attribute__((always_inline)) T* data() { return _p; }

    // ── View pointer rebind (Cray pointer support) ──
    // Update view pointer + dimensions to point to new memory.
    // The array remains a non-owning view after this call.
    void set_ptr(T* src, std::array<int, N> dims) {
        _view_ptr = src;
        _p = src;
        _owns = false;
        _dims = dims;
        _lb.fill(1);
    }

    // Overload: update view pointer only, keep existing dimensions.
    void set_ptr(T* src) {
        _view_ptr = src;
        _p = src;
        _owns = false;
    }

    // ── Resize (owning only) ──
    // The ONE allocation entry point for this container, so the ALLOCATE
    // already-allocated error condition is decided here and nowhere else (see
    // ``alloc_stat_scope`` above): under a STAT= statement an already-
    // allocated object is left EXACTLY as it was — no release, no re-shape —
    // and the stat variable takes the positive status the reference compiler
    // reports.
    int resize(int n) {
        if (_is_view()) return 1;
        if (alloc_stat_has_stat && _is_allocated())
            return alloc_stat_already_allocated;
        try { _data.resize(n); _dims[0] = n; _p = _data.data(); return 0; }
        catch (...) { return 1; }
    }
    int resize_zero(int n) {
        if (_is_view()) return 1;
        if (alloc_stat_has_stat && _is_allocated())
            return alloc_stat_already_allocated;
        _release_storage();
        return resize(n);
    }
    template<typename... Dims>
    int resize_zero(int first, Dims... rest) {
        if (_is_view()) return 1;
        if (alloc_stat_has_stat && _is_allocated())
            return alloc_stat_already_allocated;
        _release_storage();
        return resize(first, rest...);
    }
    // Fortran automatic-length CHARACTER array
    // (``CHARACTER(LEN=<run-time expr>) :: A(n)``): every element's declared
    // length is the same run-time value fixed at procedure entry.  Applies
    // that length to each element (the element type must provide
    // ``resize(n)``, e.g. f2c::fstring_dyn); the template body is
    // instantiated only where called, so arithmetic element types are
    // unaffected.
    void resize_each(size_t n) {
        T* p = data();
        for (int i = 0, c = capacity(); i < c; ++i) p[i].resize(n);
    }
    void clear() { if (!_is_view()) { _data.resize(0); _dims.fill(0); _p = _data.data(); } }
    void _release_storage() {
        if constexpr (std::is_same_v<Storage, _bool_buffer>
                      || (_is_array_elem_v<T> && !std::is_same_v<T, bool>
                          && std::is_trivially_copyable_v<T>)) {
            _data.release();
        } else {
            Storage().swap(_data);
        }
    }

    // Fortran DEALLOCATE — release the storage and answer the status the
    // statement reports through ``STAT=`` (F2018 9.7.3.3): nonzero when the
    // object held nothing to release.  The pointer containers already answer
    // this way (``ptr_array`` / ``scalar_ptr``); without it the statement
    // assigned the result of a void call and did not compile.
    int deallocate() {
        const bool was = _is_allocated();
        if (!_is_view()) {
            _release_storage();
            _dims.fill(0);
            _p = _data.data();
        }
        return was ? 0 : 1;
    }
    void nullify() {
        _view_ptr = nullptr;
        _p = _data.data();   // owning storage is untouched; point at it
        _dims.fill(0);
        _lb.fill(1);
    }

    // Fortran p => target: bind as non-owning view of another arr's data
    void bind_to(const arr<T, N>& src) {
        _view_ptr = const_cast<T*>(src.data());
        _p = _view_ptr;
        _owns = false;
        _dims = src._dims;
        _lb.fill(1);
    }
    // Fortran p => a(lo:hi): bind as non-owning view of array slice (1D only)
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    void bind_slice(arr<T, 1>& src, range r) {
        int idx = r.start - src._lb[0];
        int cnt = r.end - r.start + 1;
        _view_ptr = src.data() + idx;
        _p = _view_ptr;
        _owns = false;
        _dims = {cnt};
        _lb.fill(1);
    }
    void shrink_to_fit() {}
    void resize_if_needed(int n) {
        if (!_is_view() && static_cast<int>(_data.size()) != n) {
            _data.resize(n);
            if constexpr (N == 1) _dims[0] = n;
            _p = _data.data();
        }
    }

    // ── Multi-dim resize for ALLOCATE(a(5,3,4))
    template<typename... Dims>
    int resize(int first, Dims... rest) {
        static_assert(sizeof...(Dims) + 1 == N,
                      "resize arg count must equal array rank");
        if (_is_view()) return 1;
        if (alloc_stat_has_stat && _is_allocated())
            return alloc_stat_already_allocated;
        try {
            int dims[] = {first, static_cast<int>(rest)...};
            int s = 1;
            for (size_t i = 0; i < sizeof...(rest) + 1; ++i) s *= dims[i];
            _data.resize(s);
            _p = _data.data();
            for (size_t i = 0; i < sizeof...(rest) + 1; ++i) _dims[i] = dims[i];
            return 0;
        } catch (...) { return 1; }
    }

    // ALLOCATE(..., SOURCE=x / MOLD=x) on an operand: size this array to *a*'s
    // extents.  The member the free ``f2c::resize_like`` forwards to; see there
    // for why the operand's extents, and not an expression, are the argument.
    //
    // The extents are read from the operand's MATERIALIZATION, which is the one
    // hook every array-shaped operand already provides — asking each type for
    // its own ``dims()`` would instead leave every section (``arr::slice_proxy``,
    // ``fortran_array::slice_view``) without one, and a section IS a legal
    // SOURCE= operand (``allocate(h%data, source=b(2:n))``).
    //
    // The list is unpacked into the ONE ``resize`` above: that one is variadic
    // (``resize(d0, ..., dn-1)``) and its rank check is a ``static_assert``, so
    // an ``std::array`` argument would not deduce — the dimensions have to be
    // spelled out one by one.
    template<typename A,
             typename std::enable_if_t<_has_to_arr<std::decay_t<A>>::value, int> = 0>
    int resize_like(const A& a) {
        const std::array<int, N> d = a.to_arr().dims();
        return _resize_dims(d, std::make_index_sequence<N>{});
    }

    // Dimension queries
    // Shape adapter for the shared section scan (see arrs_section).
    struct _shape_a {
        const int* d; const int* l;
        int ext(int k) const { return d[k]; }
        int lb(int k) const { return l[k]; }
    };
    _shape_a _shape_of() const { return _shape_a{_dims.data(), _lb.data()}; }

    int extent(int dim) const { return _dims[dim]; }
    const std::array<int, N>& shape() const { return _dims; }
    // The bound pair of an EMPTY dimension is 1:0 whatever construction path
    // recorded it (see ``set_lbound`` below and ``_normalize_dims``), so the
    // accessor states that rule once instead of each caller remembering it.
    int lbound(int dim) const { return _dims[dim] > 0 ? _lb[dim] : 1; }
    // A dimension of ZERO extent reports the reference compiler's bounds:
    // ``LBOUND`` is 1 and ``UBOUND`` is 0 (measured on gfortran 15 for
    // ``integer :: soda(b:c)`` with ``b > c``), so a declared lower bound
    // that lies above the (empty) upper one is not stored — the shape has
    // no elements for it to describe (F2018 8.5.8.3's MAX rule gives the
    // extent, and the bound pair of an empty dimension is 1:0).
    void set_lbound(int dim, int val) {
        if (_dims[dim] > 0) _lb[dim] = val;
    }
    const std::array<int, N>& dims() const { return _dims; }

    // Address-of: returns pointer to data (ABI compat for &arr)
    T* operator&() { return data(); }
    const T* operator&() const { return data(); }

    // ── _bind: bind to COMMON block memory (for F2C_COMMON macro) ──
    // The member starts on its ELEMENT type's natural alignment boundary,
    // the rule a Fortran compiler applies inside a COMMON block (see
    // ``common_ref::_bind``, the scalar half of the same rule).  The
    // container's own ``alignof`` must NOT be used: it reflects the
    // internal representation (a pointer member), not the Fortran element
    // type, and would over-align an INTEGER(4) array to 8.
    void _bind(char* base, int& offset) {
        constexpr int _align = (int)alignof(T) > 0 ? (int)alignof(T) : 1;
        offset = (offset + _align - 1) / _align * _align;
        T* common_ptr = reinterpret_cast<T*>(base + offset);
        if (_is_view()) {
            _view_ptr = common_ptr;
        } else {
            // Convert to view: point to COMMON memory so writes go to shared storage
            _view_ptr = common_ptr;
        }
        _p = common_ptr;
        _owns = false;
        offset += static_cast<int>(sizeof(T)) * size();
    }

    // ── Unified 1-D section view aliases (Phase 3) ──
    using row_proxy   = section_view_1d<T, N, false>;
    using col_proxy   = section_view_1d<T, N, true>;
    using range_proxy = section_view_1d<T, N, false>;
    using slice_proxy = section_view_1d<T, N, false>;

    // ── slice range resolution ──
    // A 0 bound is the full-range marker (start==0 → lbound, end==0 →
    // ubound): deferred-shape (allocatable/pointer/assumed-shape) arrays
    // have runtime-only extents, so lowering cannot expand ':' to a
    // compile-time literal — the same contract fortran_descriptor.h's
    // slice_view implements.  0 is never a legal Fortran index (lbound ≥ 1).
    // Resolve one dimension's bounds.  An ELIDED bound is a tag (see
    // f2c::sec), never a value: the old spelling used 0, and its comment
    // claimed "0 is never a legal Fortran index (lbound >= 1)".  That claim
    // is false -- REAL*8 Z(-5:5) has lbound -5, and then Z(-5:0) is a legal
    // 6-element section whose upper bound the sentinel swallowed (it read
    // 11 elements).  A tag cannot collide with any subscript.
    void _bound_of(const range& r, int /*dim*/, int& lo, int& hi) const {
        lo = r.start; hi = r.end;
    }
    void _bound_of(all_bound, int dim, int& lo, int& hi) const {
        lo = _lb[dim]; hi = _lb[dim] + _dims[dim] - 1;
    }
    void _bound_of(upto_bound t, int dim, int& lo, int& hi) const {
        lo = _lb[dim]; hi = t.hi;
    }
    void _bound_of(from_bound t, int dim, int& lo, int& hi) const {
        lo = t.lo; hi = _lb[dim] + _dims[dim] - 1;
    }

    // ── Multi-dim slice contiguity (column-major) ──
    // The shared _slice_contiguous free function is defined above the
    // struct; these slice entry points pass their per-dimension
    // start/end/step/dims/lb lists to it.
    // Non-owning 1D view of a contiguous section (column-major run of the
    // backing store starting at flat offset ``start_flat``).
    arr<T, 1> _contiguous_slice_view(int start_flat, long long count) {
        T* base = _is_view() ? _view_ptr : _data.data();
        return arr<T, 1>(base + start_flat, (int)count);
    }

    // 1-D section factory declarations (defined out-of-line after section_view_1d).
    slice_proxy _slice_proxy_of(int s, int e, int st = 1);
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    slice_proxy slice(range r);
    template<int M = N, typename Tag,
             std::enable_if_t<M == 1
                              && _is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    slice_proxy slice(Tag t);
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    slice_proxy slice(std::initializer_list<int> il);
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    slice_proxy slice_stride(range r);

    // ── All-range slice: one variadic template (any rank >= 2) ──
    // arr.slice({1,3}, {2,4}) / ({1,3},{2,4},{5,6}) / ... — every
    // subscript is a range, so the section is the whole selected region
    // flattened into arr<T,1> in column-major order (the historical flat
    // semantics of the per-rank 2-D/3-D/4-D overloads).  A contiguous run
    // returns a non-owning view so writes (INTENT(OUT)/call actuals) reach
    // the caller's storage; a strided or partial section copies.
    template<typename... R,
             std::enable_if_t<(sizeof...(R) >= 2) && (sizeof...(R) <= N)
                 && (std::is_same_v<std::decay_t<R>, range> && ...), int> = 0>
    arr<T, 1> slice(R... rs) {
        constexpr int D = sizeof...(R);
        range rarr[D] = {rs...};
        int starts[D], ends[D], steps[D], cnts[D];
        long long total = 1;
        for (int d = 0; d < D; ++d) {
            _bound_of(rarr[d], d, starts[d], ends[d]);
            steps[d] = rarr[d].step;
            cnts[d] = section_count(starts[d], ends[d], steps[d]);
            total *= cnts[d];
        }
        if (_slice_contiguous(D, starts, ends, steps, _dims, _lb)) {
            int start_flat = 0, stride = 1;
            for (int d = 0; d < D; ++d) {
                start_flat += (starts[d] - _lb[d]) * stride;
                stride *= _dims[d];
            }
            return _contiguous_slice_view(start_flat, total);
        }
        arr<T, 1> result((int)total);
        T* base = _is_view() ? _view_ptr : _data.data();
        int out = 0;
        // Column-major linear walk (dim 0 innermost), mirroring the
        // compiler's pack of a discontiguous section.
        for (long long lin = 0; lin < total; ++lin) {
            long long rem = lin;
            int src = 0, stride = 1;
            for (int d = 0; d < D; ++d) {
                int c = rem % cnts[d];
                rem /= cnts[d];
                src += (starts[d] + c * steps[d] - _lb[d]) * stride;
                stride *= _dims[d];
            }
            result(++out) = base[src];
        }
        return result;
    }

    // ── Variadic slice: the ONE implementation for every fixed-index ──
    // Each argument is a `range` (lowered as ``range{lo, hi[, step]}``) or
    // a scalar ``int`` (fixed subscript, folded into the flat offset).
    // Output rank = number of range arguments.  This single template
    // serves every combination with at least one fixed int (2-D/3-D/4-D/
    // 5-D/...), e.g. A(:,K,L,M) → slice(range{1,3}, K, L, M) and
    // A(K,L,M,:) → slice(K, L, M, range{1,7}), replacing what used to be
    // a 2^N-member overload family.  The all-range forms (every argument a
    // range) live in the variadic all-range template above (flat arr<T,1>
    // semantics) and the 1-D slice(range) keeps its slice_proxy write
    // path — the enable_if below requires at least one fixed int, so the
    // two variadic templates never compete for the same call.
    template<typename... Args>
    static constexpr int _slice_range_count =
        (0 + ... + (std::is_same_v<std::decay_t<Args>, range> ? 1 : 0));

    template<typename... Args,
             std::enable_if_t<(sizeof...(Args) >= 1) && (sizeof...(Args) <= N)
                 && ((std::is_same_v<std::decay_t<Args>, range>
                      || std::is_convertible_v<std::decay_t<Args>, int>) && ...)
                 && (std::is_convertible_v<std::decay_t<Args>, int> || ...), int> = 0>
    auto slice(Args... args) -> arr<T, _slice_range_count<Args...>> {
        return _slice_variadic_impl(std::index_sequence_for<Args...>{}, args...);
    }

    template<typename... Args, size_t... Is>
    arr<T, _slice_range_count<Args...>> _slice_variadic_impl(
        std::index_sequence<Is...>, Args... args) {
        constexpr int R = _slice_range_count<Args...>;
        // Column-major flat stride of each argument's dimension.
        int stride_src[sizeof...(Args)] = {};
        {
            int acc = 1;
            for (int d = 0; d < (int)sizeof...(Args); ++d) {
                stride_src[d] = acc;
                acc *= _dims[d];
            }
        }
        // Normalize each argument: a range (0-bound markers resolved via
        // _bound_of) → one output dim (start/end/step, count,
        // source stride); an int → fixed offset only.
        int starts[R] = {}, ends[R] = {}, steps[R] = {};
        int cnts[R] = {}, range_stride[R] = {};
        int start_flat = 0;
        int r_idx = 0;
        // A section is a single contiguous run only when the range dims are
        // the INNERMOST ones (dim 0..R-1); a fixed dim below a range dim
        // breaks the run (e.g. A(2,:,L): flat stride-d0 steps) even though
        // _slice_contiguous over the range dims alone says "contiguous".
        bool prefix_ranges = true;
        auto norm = [&](auto arg, int dim, int stride) {
            if constexpr (std::is_same_v<std::decay_t<decltype(arg)>, range>) {
                if (dim != r_idx) prefix_ranges = false;
                int s, e;
                range rr = arg;
                _resolve_elided(rr, dim);
                _bound_of(rr, dim, s, e);
                starts[r_idx] = s; ends[r_idx] = e; steps[r_idx] = rr.step;
                cnts[r_idx] = (e - s) / rr.step + 1;
                range_stride[r_idx] = stride;
                start_flat += (s - _lb[dim]) * stride;
                ++r_idx;
            } else {
                start_flat += (arg - _lb[dim]) * stride;
            }
        };
        int _unused[] = {0, (norm(args, Is, stride_src[Is]), 0)...};
        (void)_unused;
        // Contiguity over the RANGE dims only — fixed dims contribute a
        // constant offset and never break contiguity.
        bool contig = prefix_ranges
                      && _slice_contiguous(R, starts, ends, steps, _dims, _lb);
        return _slice_finish<R>(start_flat, cnts, steps, range_stride, contig,
                                std::make_index_sequence<R>{});
    }

    template<int R, size_t... Rs>
    arr<T, R> _slice_finish(int start_flat, const int* cnts, const int* steps,
                            const int* range_stride, bool contig,
                            std::index_sequence<Rs...>) {
        T* base = _is_view() ? _view_ptr : _data.data();
        if (contig) {
            // Contiguous section → non-owning view (write-through actuals).
            if constexpr (R == 1) {
                return _contiguous_slice_view(start_flat, (long long)cnts[0]);
            } else {
                return arr<T, R>(base + start_flat,
                                 std::array<int, R>{cnts[Rs]...});
            }
        }
        // Non-contiguous (strided / discontiguous section) → copy, mirroring
        // the compiler pack/unpack of discontiguous actuals.  Output order
        // is column-major (innermost = first range dim), matching Fortran
        // section order; mixed-base decoding walks the output ranks.
        arr<T, R> result(std::array<int, R>{cnts[Rs]...});
        long long total = 1;
        for (int r = 0; r < R; ++r) total *= cnts[r];
        int out = 0;
        for (long long lin = 0; lin < total; ++lin) {
            long long rem = lin;
            int src = start_flat;
            for (int r = 0; r < R; ++r) {
                int c = rem % cnts[r];
                rem /= cnts[r];
                // Each output index c maps to source index
                // start_of_dim + c * step (the range's own step, e.g.
                // A(1, 2:8:2) → c-th element at j = 2 + c*2), times the
                // dimension's column-major stride.
                src += c * steps[r] * range_stride[r];
            }
            result(++out) = base[src];
        }
        return result;
    }

    // Fortran 1-based row/column access declarations (2D only; defined after section_view_1d).
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    row_proxy row(int i);
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    col_proxy col(int j);
    template<typename... Rest, int M = N,
             std::enable_if_t<(M >= 3) && (sizeof...(Rest) + 1 == M)
                 && (std::is_integral_v<std::decay_t<Rest>> && ...), int> = 0>
    __attribute__((always_inline)) col_proxy _col_nd(Rest... rest);
    range_proxy _row_section(int i, int lo, int hi, int st);
    range_proxy _col_section(int j, int lo, int hi, int st);
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    range_proxy row(int i, range r);
    template<int M = N, typename Tag,
             std::enable_if_t<M == 2
                              && _is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    range_proxy row(int i, Tag t);
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    range_proxy col(int j, range r);
    template<int M = N, typename Tag,
             std::enable_if_t<M == 2
                              && _is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    range_proxy col(int j, Tag t);

    // Compound assignment (arithmetic types only).
    //
    // These write THROUGH data() rather than through _data: `_data` is the
    // owning std::vector and is empty for a non-owning view (where _view_ptr
    // / _p points into the caller's storage).  Going through _p with
    // capacity() covers both cases with one loop, and it is the form that
    // keeps this a zero-temporary in-place walk -- the whole point of the
    // operator (``A = A + B`` materialises B's result into a fresh arr
    // before assigning it back; ``A += B`` does not).
    //
    // (Before: these called _data += o._data, which does not compile --
    // std::vector has no operator+= -- so all four were dead code that no
    // generated TU reached.  Lowering now emits them, which is what makes
    // them live: see whole_array_self_accumulate_allocates.f.)
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U>, int> = 0>
    arr& operator+=(const arr& o) {
        T* d = _p; const T* s = o.data(); const int n = capacity();
        for (int i = 0; i < n; ++i) d[i] += s[i];
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U>, int> = 0>
    arr& operator-=(const arr& o) {
        T* d = _p; const T* s = o.data(); const int n = capacity();
        for (int i = 0; i < n; ++i) d[i] -= s[i];
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U>, int> = 0>
    arr& operator*=(const arr& o) {
        T* d = _p; const T* s = o.data(); const int n = capacity();
        for (int i = 0; i < n; ++i) d[i] *= s[i];
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U>, int> = 0>
    arr& operator/=(const arr& o) {
        T* d = _p; const T* s = o.data(); const int n = capacity();
        for (int i = 0; i < n; ++i) d[i] /= s[i];
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U>, int> = 0>
    arr& operator+=(U s) {
        T* d = _p; const int n = capacity();
        for (int i = 0; i < n; ++i) d[i] += s;
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U>, int> = 0>
    arr& operator-=(U s) {
        T* d = _p; const int n = capacity();
        for (int i = 0; i < n; ++i) d[i] -= s;
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U>, int> = 0>
    arr& operator*=(U s) {
        T* d = _p; const int n = capacity();
        for (int i = 0; i < n; ++i) d[i] *= s;
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_array_elem_v<U>, int> = 0>
    arr& operator/=(U s) {
        T* d = _p; const int n = capacity();
        for (int i = 0; i < n; ++i) d[i] /= s;
        return *this;
    }

private:
    // Spread an extent list into the variadic ``resize`` above.  A private
    // detail of ``resize_like`` — the rank is a template parameter here, so
    // the argument count is always exactly N.
    template<size_t... Is>
    int _resize_dims(const std::array<int, N>& d, std::index_sequence<Is...>) {
        return resize(d[Is]...);
    }
};

// ═══════════════════════════════════════════════════════════════════
//  section_view_1d — unified 1-D section view (Phase 3)
//
//  Replaces arr::{row_proxy,col_proxy,range_proxy,slice_proxy} and
//  ptr_array::slice_view.  Contiguous=true stores only {_start, _count}
//  with constexpr stride 1 so column hot paths carry zero stride multiply.
// ═══════════════════════════════════════════════════════════════════
template<typename T, int Rank> struct fortran_array;

template<typename T, bool Contiguous>
struct _section_view_1d_storage;

template<typename T>
struct _section_view_1d_storage<T, true> {
    T* _start;
    int _count;
    _section_view_1d_storage(T* start, int count, int = 1)
        : _start(start), _count(count) {}
    static constexpr int _step() { return 1; }
};

template<typename T>
struct _section_view_1d_storage<T, false> {
    T* _start;
    int _count;
    int _stride;
    _section_view_1d_storage(T* start, int count, int stride = 1)
        : _start(start), _count(count), _stride(stride) {}
    constexpr int _step() const { return _stride; }
};

template<typename X> struct _is_section_view_1d : std::false_type {};
template<typename T, int PR, bool C>
struct _is_section_view_1d<section_view_1d<T, PR, C>> : std::true_type {};
template<typename X>
inline constexpr bool _is_section_view_1d_v =
    _is_section_view_1d<std::decay_t<X>>::value;

template<typename T, int ParentRank, bool Contiguous>
struct section_view_1d : _section_view_1d_storage<T, Contiguous> {
    using Base = _section_view_1d_storage<T, Contiguous>;
    static constexpr bool _f2c_is_array_section = true;
    static constexpr int _f2c_rank = 1;
    using value_type = T;

    section_view_1d(T* start, int count, int stride = 1)
        : Base(start, count, stride) {}
    section_view_1d(const section_view_1d&) = default;
    section_view_1d(section_view_1d&&) = default;

    T& _at(int i) const {
        if constexpr (Contiguous) return this->_start[i];
        else return this->_start[i * this->_stride];
    }

    __attribute__((always_inline)) int size() const { return this->_count; }
    __attribute__((always_inline)) int capacity() const { return this->_count; }
    __attribute__((always_inline)) bool contiguous() const { return this->_step() == 1; }
    __attribute__((always_inline)) int extent(int d) const { return d == 0 ? this->_count : 0; }
    __attribute__((always_inline)) int elem_stride(int d) const { return d == 0 ? this->_step() : 0; }
    __attribute__((always_inline)) T* first_elem() const { return this->_start; }
    int section_rank() const { return 1; }
    std::ptrdiff_t section_step(int d) const {
        return d == 1 ? static_cast<std::ptrdiff_t>(this->_step()) : 0;
    }
    int lbound(int) const { return 1; }
    __attribute__((always_inline)) T* data() { return this->_start; }
    __attribute__((always_inline)) const T* data() const { return this->_start; }
    __attribute__((always_inline)) bool _linear_span(const T*& p0, std::ptrdiff_t& stride, int& cnt) const {
        p0 = this->_start;
        stride = static_cast<std::ptrdiff_t>(this->_step());
        cnt = this->_count;
        return true;
    }
    T& flat_elem(int i) { return _at(i); }
    const T& flat_elem(int i) const { return _at(i); }

    template<typename I, std::enable_if_t<std::is_integral_v<std::decay_t<I>>, int> = 0>
    T& operator()(I i) const { return _at(static_cast<int>(i) - 1); }

    section_view_1d<T, ParentRank, false> operator()(all_bound) const {
        return section_view_1d<T, ParentRank, false>(
            this->_start, this->_count, this->_step());
    }
    section_view_1d<T, ParentRank, false> operator()(std::initializer_list<int> il) const {
        int lo = 1, hi = 0, step = 1;
        auto it = il.begin();
        if (it != il.end()) lo = *it++;
        if (it != il.end()) hi = *it++;
        else hi = lo;
        if (it != il.end()) step = *it;
        if (lo == sec_elided) lo = step < 0 ? this->_count : 1;
        if (hi == sec_elided) hi = step < 0 ? 1 : this->_count;
        int cnt = 0;
        if (step > 0 && hi >= lo) cnt = (hi - lo) / step + 1;
        else if (step < 0 && lo >= hi) cnt = (lo - hi) / (-step) + 1;
        if (cnt < 0) cnt = 0;
        if (lo < 1) lo = 1;
        const int st = this->_step();
        T* start = cnt > 0 ? (this->_start + (lo - 1) * st) : this->_start;
        return section_view_1d<T, ParentRank, false>(start, cnt, st * step);
    }

    arr<T, 1> to_arr() const {
        arr<T, 1> result(typename arr<T, 1>::_uninit_tag{},
                         std::array<int, 1>{this->_count});
        T* __restrict dst = result.data();
        if constexpr (Contiguous) {
            const T* src = this->_start;
            for (int i = 0; i < this->_count; ++i) dst[i] = src[i];
        } else {
            const int st = this->_step();
            const T* src = this->_start;
            for (int i = 0; i < this->_count; ++i)
                dst[i] = src[static_cast<std::ptrdiff_t>(i) * st];
        }
        return result;
    }

    fortran_array<T, 1> to_descriptor() const;

    section_view_1d& operator=(std::initializer_list<T> il) {
        const int n = static_cast<int>(il.size()) < this->_count
            ? static_cast<int>(il.size()) : this->_count;
        if constexpr (Contiguous) {
            std::copy(il.begin(), il.begin() + n, this->_start);
        } else {
            auto it = il.begin();
            for (int i = 0; i < n; ++i) _at(i) = *it++;
        }
        return *this;
    }

    section_view_1d& operator=(T val) {
        if constexpr (Contiguous) {
            for (int i = 0; i < this->_count; ++i) this->_start[i] = val;
        } else {
            for (int i = 0; i < this->_count; ++i) _at(i) = val;
        }
        return *this;
    }

    section_view_1d& operator=(const arr<T, 1>& src) {
        return _assign_from_ptr(src.data(), src.size(), src.elem_step());
    }

    section_view_1d& operator=(const section_view_1d& src) {
        if (this == &src) return *this;
        return _assign_from_view(src);
    }

    template<int PR2, bool C2,
             std::enable_if_t<PR2 != ParentRank || C2 != Contiguous, int> = 0>
    section_view_1d& operator=(const section_view_1d<T, PR2, C2>& src) {
        return _assign_from_view(src);
    }

    template<typename V>
    __attribute__((always_inline)) bool _assign_ew(const V& e) {
        const int n = this->_count;
        if (n <= 0) return true;
        const int m = n < e._n() ? n : e._n();
        if (m <= 0) return true;
        T* d = this->_start;
        if constexpr (Contiguous) {
            const std::uintptr_t first = reinterpret_cast<std::uintptr_t>(d);
            const std::uintptr_t last = reinterpret_cast<std::uintptr_t>(d + (m - 1));
            if (e._clash(first, last, first, 1)) return false;
            if (e._unit()) {
                F2C_IVDEP
                for (int i = 0; i < m; ++i) d[i] = static_cast<T>(e._at_u(i));
            } else if (e._lin()) {
                F2C_IVDEP
                for (int i = 0; i < m; ++i) d[i] = static_cast<T>(e._at(i));
            } else {
                for (int i = 0; i < m; ++i) d[i] = static_cast<T>(e._atg(i));
            }
            return true;
        } else {
            const std::ptrdiff_t dstep = static_cast<std::ptrdiff_t>(this->_step());
            const std::uintptr_t first = reinterpret_cast<std::uintptr_t>(d);
            const std::uintptr_t last = reinterpret_cast<std::uintptr_t>(
                d + static_cast<std::ptrdiff_t>(m - 1) * dstep);
            if (e._clash(first < last ? first : last, first < last ? last : first, first, dstep))
                return false;
            if (e._lin()) {
                if (dstep == 1) {
                    if (e._unit()) {
                        F2C_IVDEP
                        for (int i = 0; i < m; ++i) d[i] = static_cast<T>(e._at_u(i));
                    } else {
                        F2C_IVDEP
                        for (int i = 0; i < m; ++i) d[i] = static_cast<T>(e._at(i));
                    }
                } else {
                    F2C_IVDEP
                    for (int i = 0; i < m; ++i) d[static_cast<std::ptrdiff_t>(i) * dstep] = static_cast<T>(e._at(i));
                }
            } else {
                for (int i = 0; i < m; ++i) d[static_cast<std::ptrdiff_t>(i) * dstep] = static_cast<T>(e._atg(i));
            }
            return true;
        }
    }

    template<typename SliceLike>
    __attribute__((noinline)) section_view_1d& _assign_from_to_arr(const SliceLike& src) {
        auto av = src.to_arr();
        return _assign_from_ptr(av.data(), static_cast<int>(av.size()), av.elem_step());
    }

    template<typename SliceLike,
             std::enable_if_t<
                 std::is_class_v<std::decay_t<SliceLike>>
                 && !std::is_same_v<std::decay_t<SliceLike>, std::initializer_list<T>>
                 && !std::is_same_v<std::decay_t<SliceLike>, arr<T, 1>>
                 && !_is_section_view_1d_v<SliceLike>, int> = 0>
    __attribute__((always_inline)) section_view_1d& operator=(const SliceLike& src) {
        using DS = std::decay_t<SliceLike>;
        if constexpr (_is_ew_expr<DS>::value) {
            if (_assign_ew(src)) return *this;
        }
        if constexpr (is_f2c_array_v<DS>) {
            if constexpr (array_traits<DS>::has_data) {
                if (array_traits<DS>::runtime_contiguous(src)) {
                    return _assign_from_ptr(array_traits<DS>::data(src),
                                            static_cast<int>(array_traits<DS>::size(src)), 1);
                }
            }
        }
        return _assign_from_to_arr(src);
    }

    template<typename U = T,
             std::enable_if_t<_is_ew_elem_v<U>, int> = 0>
    __attribute__((always_inline)) inline _ew_flat<T, 1> _ew_leaf() const;

    // Mirror of ``arrs_section::assign_elements`` for 1-D section views of
    // pointer arrays; ``operator=`` writes in place with overlap safety.
    template<typename Src>
    void assign_elements(const Src& src) { *this = src; }

    template<typename Src, std::enable_if_t<!std::is_arithmetic_v<std::decay_t<Src>>, int> = 0>
    section_view_1d& operator+=(const Src& src) {
        const int n = static_cast<int>(src.size()) < this->_count
            ? static_cast<int>(src.size()) : this->_count;
        if constexpr (Contiguous) {
            for (int i = 0; i < n; ++i) this->_start[i] += static_cast<T>(src(i + 1));
        } else {
            for (int i = 0; i < n; ++i) _at(i) += static_cast<T>(src(i + 1));
        }
        return *this;
    }

    template<typename Src, std::enable_if_t<!std::is_arithmetic_v<std::decay_t<Src>>, int> = 0>
    section_view_1d& operator-=(const Src& src) {
        const int n = static_cast<int>(src.size()) < this->_count
            ? static_cast<int>(src.size()) : this->_count;
        if constexpr (Contiguous) {
            for (int i = 0; i < n; ++i) this->_start[i] -= static_cast<T>(src(i + 1));
        } else {
            for (int i = 0; i < n; ++i) _at(i) -= static_cast<T>(src(i + 1));
        }
        return *this;
    }

    template<typename S, std::enable_if_t<std::is_arithmetic_v<std::decay_t<S>>, int> = 0>
    section_view_1d& operator+=(S val) {
        const T v = static_cast<T>(val);
        if constexpr (Contiguous) {
            for (int i = 0; i < this->_count; ++i) this->_start[i] += v;
        } else {
            for (int i = 0; i < this->_count; ++i) _at(i) += v;
        }
        return *this;
    }

    template<typename S, std::enable_if_t<std::is_arithmetic_v<std::decay_t<S>>, int> = 0>
    section_view_1d& operator-=(S val) {
        const T v = static_cast<T>(val);
        if constexpr (Contiguous) {
            for (int i = 0; i < this->_count; ++i) this->_start[i] -= v;
        } else {
            for (int i = 0; i < this->_count; ++i) _at(i) -= v;
        }
        return *this;
    }

private:
    template<typename U>
    section_view_1d& _assign_from_ptr(const U* src, int size, ptrdiff_t step) {
        const int n = size < this->_count ? size : this->_count;
        if (n <= 0) return *this;
        const int dst_step = this->_step();
        if constexpr (std::is_same_v<T, U>
                      && std::is_trivially_copyable_v<T>
                      && std::is_trivially_copy_assignable_v<T>) {
            if (dst_step == 1 && step == 1) {
                detail::raw_memmove(this->_start, src, static_cast<std::size_t>(n) * sizeof(T));
                return *this;
            }
        }
        uintptr_t a_lo, a_hi, b_lo, b_hi;
        _run_span<T>(this->_start, n, dst_step, a_lo, a_hi);
        _run_span<U>(src, n, static_cast<int>(step), b_lo, b_hi);
        const bool overlaps = (a_lo < b_hi + sizeof(U)) && (b_lo < a_hi + sizeof(T));
        if (overlaps) {
            // Default-construct and copy-ASSIGN (never copy-construct via push_back):
            // derived types with allocatable components keep a defaulted shallow copy
            // ctor and perform deep copy inside user-defined operator=.
            std::vector<T> tmp(static_cast<std::size_t>(n));
            for (int i = 0; i < n; ++i)
                tmp[static_cast<std::size_t>(i)] = src[i * step];
            for (int i = 0; i < n; ++i)
                _at(i) = tmp[static_cast<std::size_t>(i)];
        } else if constexpr (Contiguous) {
            if (step == 1) {
                for (int i = 0; i < n; ++i) this->_start[i] = src[i];
            } else {
                for (int i = 0; i < n; ++i) this->_start[i] = src[i * step];
            }
        } else {
            for (int i = 0; i < n; ++i) _at(i) = src[i * step];
        }
        return *this;
    }

    template<int PR2, bool C2>
    section_view_1d& _assign_from_view(const section_view_1d<T, PR2, C2>& src) {
        return _assign_from_ptr(src._start, src._count, src._step());
    }
};

// ── Single top-level array_traits specialization for section_view_1d ──
// Arithmetic, comparison, and logical operators for section_view_1d route
// through the lazy _ew_* and unified array_traits operator families below.
template<typename T, int ParentRank, bool Contiguous>
struct array_traits<section_view_1d<T, ParentRank, Contiguous>> {
    using View = section_view_1d<T, ParentRank, Contiguous>;
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = ParentRank;
    static constexpr int static_result_rank = 1;
    static constexpr bool is_contiguous_static = Contiguous;
    static constexpr bool has_data = Contiguous;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = true;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const View&) { return 1; }
    __attribute__((always_inline)) static std::size_t size(const View& a) {
        return a._count > 0 ? static_cast<std::size_t>(a._count) : 0;
    }
    static std::ptrdiff_t extent(const View& a, int d) {
        return d == 0 ? static_cast<std::ptrdiff_t>(a._count) : 0;
    }
    static std::ptrdiff_t lbound(const View&, int) { return 1; }
    __attribute__((always_inline)) static bool runtime_contiguous(const View& a) {
        return Contiguous ? true : a.contiguous();
    }
    template<bool C = Contiguous, std::enable_if_t<C, int> = 0>
    __attribute__((always_inline)) static const T* data(const View& a) { return a.data(); }
    template<bool C = Contiguous, std::enable_if_t<C, int> = 0>
    __attribute__((always_inline)) static T* data(View& a) { return a.data(); }
    template<bool C = Contiguous, std::enable_if_t<C, int> = 0>
    static arr<T, 1> borrow_view(const View& a) {
        return arr<T, 1>(const_cast<T*>(a._start), a._count > 0 ? a._count : 0);
    }
    static const T& flat_elem(const View& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static T& flat_elem_mut(View& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<T, 1> copy_owned_flat(const View& a) {
        const int n = a._count > 0 ? a._count : 0;
        arr<T, 1> r(std::array<int, 1>{n});
        for (int i = 0; i < n; ++i) r.data()[i] = a.flat_elem(i);
        return r;
    }
};

// ── Out-of-line arr<T, N> 1-D section factory definitions ──
template<typename T, int N>
inline typename arr<T, N>::slice_proxy arr<T, N>::_slice_proxy_of(int s, int e, int st) {
    int idx = s - _lb[0];
    int cnt = section_count(s, e, st);
    if (_is_view()) return {_view_ptr + idx, cnt, st};
    return {_data.data() + idx, cnt, st};
}
template<typename T, int N>
template<int M, std::enable_if_t<M == 1, int>>
inline typename arr<T, N>::slice_proxy arr<T, N>::slice(range r) {
    _resolve_elided(r, 0);
    int s, e;
    _bound_of(r, 0, s, e);
    return _slice_proxy_of(s, e);
}
template<typename T, int N>
template<int M, typename Tag,
         std::enable_if_t<M == 1 && _is_open_tag<std::decay_t<Tag>>::value, int>>
inline typename arr<T, N>::slice_proxy arr<T, N>::slice(Tag t) {
    int s, e;
    _bound_of(t, 0, s, e);
    return _slice_proxy_of(s, e);
}
template<typename T, int N>
template<int M, std::enable_if_t<M == 1, int>>
inline typename arr<T, N>::slice_proxy arr<T, N>::slice(std::initializer_list<int> il) {
    return this->slice(_as_range(il));
}
template<typename T, int N>
template<int M, std::enable_if_t<M == 1, int>>
inline typename arr<T, N>::slice_proxy arr<T, N>::slice_stride(range r) {
    _resolve_elided(r, 0);
    int s, e;
    _bound_of(r, 0, s, e);
    int st = r.step;
    if (st == 0) return _slice_proxy_of(s, s - 1);
    if (st > 0 && s > e) return _slice_proxy_of(s, s - 1);
    if (st < 0 && s < e) return _slice_proxy_of(s, s - 1);
    return _slice_proxy_of(s, e, st);
}

// CRITICAL: section_view_1d takes (start, count, stride) — NOT (start, stride, count)!
template<typename T, int N>
template<int M, std::enable_if_t<M == 2, int>>
inline typename arr<T, N>::row_proxy arr<T, N>::row(int i) {
    T* base = _is_view() ? _view_ptr : _data.data();
    return row_proxy(base + (i - _lb[0]), _dims[1], _dims[0]);
}
template<typename T, int N>
template<int M, std::enable_if_t<M == 2, int>>
inline typename arr<T, N>::col_proxy arr<T, N>::col(int j) {
    T* base = _is_view() ? _view_ptr : _data.data();
    return col_proxy(base + (j - _lb[1]) * _dims[0], _dims[0]);
}
template<typename T, int N>
template<typename... Rest, int M,
         std::enable_if_t<(M >= 3) && (sizeof...(Rest) + 1 == M)
             && (std::is_integral_v<std::decay_t<Rest>> && ...), int>>
__attribute__((always_inline)) inline typename arr<T, N>::col_proxy
arr<T, N>::_col_nd(Rest... rest) {
    return col_proxy(
        _p + _flat_off<0, std::ptrdiff_t>(_lb[0], static_cast<int>(rest)...),
        _dims[0]);
}
template<typename T, int N>
inline typename arr<T, N>::range_proxy arr<T, N>::_row_section(int i, int lo, int hi, int st) {
    T* base = _is_view() ? _view_ptr : _data.data();
    return range_proxy(
        base + (i - _lb[0]) + (lo - _lb[1]) * _dims[0],
        section_count(lo, hi, st), _dims[0] * st);
}
template<typename T, int N>
inline typename arr<T, N>::range_proxy arr<T, N>::_col_section(int j, int lo, int hi, int st) {
    T* base = _is_view() ? _view_ptr : _data.data();
    return range_proxy(
        base + (j - _lb[1]) * _dims[0] + (lo - _lb[0]),
        section_count(lo, hi, st), st);
}
template<typename T, int N>
template<int M, std::enable_if_t<M == 2, int>>
inline typename arr<T, N>::range_proxy arr<T, N>::row(int i, range r) {
    int lo, hi;
    _bound_of(r, 1, lo, hi);
    return _row_section(i, lo, hi, r.step);
}
template<typename T, int N>
template<int M, typename Tag,
         std::enable_if_t<M == 2 && _is_open_tag<std::decay_t<Tag>>::value, int>>
inline typename arr<T, N>::range_proxy arr<T, N>::row(int i, Tag t) {
    int lo, hi;
    _bound_of(t, 1, lo, hi);
    return _row_section(i, lo, hi, 1);
}
template<typename T, int N>
template<int M, std::enable_if_t<M == 2, int>>
inline typename arr<T, N>::range_proxy arr<T, N>::col(int j, range r) {
    int lo, hi;
    _bound_of(r, 0, lo, hi);
    return _col_section(j, lo, hi, r.step);
}
template<typename T, int N>
template<int M, typename Tag,
         std::enable_if_t<M == 2 && _is_open_tag<std::decay_t<Tag>>::value, int>>
inline typename arr<T, N>::range_proxy arr<T, N>::col(int j, Tag t) {
    int lo, hi;
    _bound_of(t, 0, lo, hi);
    return _col_section(j, lo, hi, 1);
}

// ── Out-of-line ptr_array<T, Rank>::slice definitions ──
template<typename T, int Rank>
inline typename ptr_array<T, Rank>::slice_view ptr_array<T, Rank>::slice(
        std::optional<int> lower, std::optional<int> upper, int step) {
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
template<typename T, int Rank>
inline typename ptr_array<T, Rank>::slice_view ptr_array<T, Rank>::slice(
        std::initializer_list<int> bounds) {
    if (bounds.size() < 2) return {nullptr, 0};
    const auto* b = bounds.begin();
    return slice(b[0], b[1], bounds.size() >= 3 ? b[2] : 1);
}

// ── array_traits specializations for arr and ptr_array (Phase 1a) ──
template<typename T, int N>
struct array_traits<arr<T, N>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = N;
    static constexpr int static_result_rank = N;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = true;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const arr<T, N>&) { return N; }
    __attribute__((always_inline)) static std::size_t size(const arr<T, N>& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const arr<T, N>& a, int d) { return static_cast<std::ptrdiff_t>(a.extent(d)); }
    static std::ptrdiff_t lbound(const arr<T, N>& a, int d) { return static_cast<std::ptrdiff_t>(a.lbound(d)); }
    __attribute__((always_inline)) static bool runtime_contiguous(const arr<T, N>& a) { return a.contiguous(); }
    __attribute__((always_inline)) static const T* data(const arr<T, N>& a) { return a.data(); }
    __attribute__((always_inline)) static T* data(arr<T, N>& a) { return a.data(); }
    static const T& flat_elem(const arr<T, N>& a, std::size_t i) { return a.flat_elem(static_cast<int>(i)); }
    static T& flat_elem_mut(arr<T, N>& a, std::size_t i) { return a.flat_elem(static_cast<int>(i)); }
    static arr<T, N> borrow_view(const arr<T, N>& a) {
        return arr<T, N>(const_cast<T*>(a.data()), a._dims, a._lb, a._step);
    }
    static arr<T, 1> copy_owned_flat(const arr<T, N>& a) {
        const int n = a.size() > 0 ? a.size() : 0;
        arr<T, 1> r(std::array<int, 1>{n});
        for (int i = 0; i < n; ++i) r.data()[i] = a.flat_elem(i);
        return r;
    }
};

// ── Strict-aliasing & unaligned-safe non-owning array view ──────
// Subclass of arr<T, N> used for C1 (EQUIVALENCE), C2 (COMMON), C3 (F77 void*
// dummies via f2c::view / f2c::view_lb), and C4 (Cray pointees).  Owning
// arr<T, N> keeps plain T& element access for H3 TBAA and runtime test
// compatibility, while alias_view routes element loads/stores through
// common_ref<T> / alias_load / alias_store (std::memcpy).
template<typename T, int N>
struct alias_view : arr<T, N> {
    using Base = arr<T, N>;
    using Base::Base;
    using _elem_ref  = std::conditional_t<_is_alias_memcpy_v<T>, common_ref<T>, T&>;
    using _elem_cref = std::conditional_t<_is_alias_memcpy_v<T>, T, const T&>;

    alias_view() = default;
    alias_view(const alias_view&) = default;
    alias_view(alias_view&&) = default;
    alias_view(const Base& b) : Base(b) {}
    alias_view(Base&& b) : Base(std::move(b)) {}

    __attribute__((always_inline)) static _elem_ref _mk_ref(T* p) noexcept {
        if constexpr (_is_alias_memcpy_v<T>) return common_ref<T>(p);
        else return *p;
    }
    __attribute__((always_inline)) static _elem_cref _mk_cref(const T* p) noexcept {
        if constexpr (_is_alias_memcpy_v<T>) return alias_load<T>(p);
        else return *p;
    }

    using Base::operator();
    __attribute__((always_inline)) _elem_ref operator()(int i) {
        std::ptrdiff_t _idx = static_cast<std::ptrdiff_t>(i) - this->_lb[0];
        return _mk_ref(this->_p + _idx * static_cast<std::ptrdiff_t>(this->_step));
    }
    __attribute__((always_inline)) _elem_cref operator()(int i) const {
        std::ptrdiff_t _idx = static_cast<std::ptrdiff_t>(i) - this->_lb[0];
        return _mk_cref(this->_p + _idx * static_cast<std::ptrdiff_t>(this->_step));
    }
    __attribute__((always_inline)) _elem_ref operator()(long i) {
        std::ptrdiff_t _idx = static_cast<std::ptrdiff_t>(i) - this->_lb[0];
        return _mk_ref(this->_p + _idx * static_cast<std::ptrdiff_t>(this->_step));
    }
    __attribute__((always_inline)) _elem_cref operator()(long i) const {
        std::ptrdiff_t _idx = static_cast<std::ptrdiff_t>(i) - this->_lb[0];
        return _mk_cref(this->_p + _idx * static_cast<std::ptrdiff_t>(this->_step));
    }
    __attribute__((always_inline)) _elem_ref operator()(long long i) {
        std::ptrdiff_t _idx = static_cast<std::ptrdiff_t>(i) - this->_lb[0];
        return _mk_ref(this->_p + _idx * static_cast<std::ptrdiff_t>(this->_step));
    }
    __attribute__((always_inline)) _elem_cref operator()(long long i) const {
        std::ptrdiff_t _idx = static_cast<std::ptrdiff_t>(i) - this->_lb[0];
        return _mk_cref(this->_p + _idx * static_cast<std::ptrdiff_t>(this->_step));
    }
    // Strictly more specialized than Base::operator()(I...) via leading (I0, I1, In...)
    // so multi-dim element subscripts unambiguously select alias_view while preserving
    // inherited section overloads from Base.
    template<typename I0, typename I1, typename... In,
             std::enable_if_t<(2 + sizeof...(In) == N)
                 && std::is_convertible_v<std::decay_t<I0>, int>
                 && std::is_convertible_v<std::decay_t<I1>, int>
                 && (std::is_convertible_v<std::decay_t<In>, int> && ...), int> = 0>
    __attribute__((always_inline)) _elem_ref operator()(I0 i0, I1 i1, In... rest) {
        const std::ptrdiff_t _idx = this->template _flat_off<0, std::ptrdiff_t>(i0, i1, rest...);
        return _mk_ref(this->_p + _idx);
    }
    template<typename I0, typename I1, typename... In,
             std::enable_if_t<(2 + sizeof...(In) == N)
                 && std::is_convertible_v<std::decay_t<I0>, int>
                 && std::is_convertible_v<std::decay_t<I1>, int>
                 && (std::is_convertible_v<std::decay_t<In>, int> && ...), int> = 0>
    __attribute__((always_inline)) _elem_cref operator()(I0 i0, I1 i1, In... rest) const {
        const std::ptrdiff_t _idx = this->template _flat_off<0, std::ptrdiff_t>(i0, i1, rest...);
        return _mk_cref(this->_p + _idx);
    }

    __attribute__((always_inline)) _elem_ref flat_elem(int i) {
        return _mk_ref(this->_p + i * this->_step);
    }
    __attribute__((always_inline)) _elem_cref flat_elem(int i) const {
        return _mk_cref(this->_p + i * this->_step);
    }

    using Base::operator=;
    alias_view& operator=(const alias_view& other) {
        Base::operator=(static_cast<const Base&>(other));
        return *this;
    }
};

template<typename T, int N>
struct array_traits<alias_view<T, N>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = N;
    static constexpr int static_result_rank = N;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = true;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const alias_view<T, N>&) { return N; }
    static std::size_t size(const alias_view<T, N>& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const alias_view<T, N>& a, int d) {
        return static_cast<std::ptrdiff_t>(a.extent(d));
    }
    static std::ptrdiff_t lbound(const alias_view<T, N>& a, int d) {
        return static_cast<std::ptrdiff_t>(a.lbound(d));
    }
    static bool runtime_contiguous(const alias_view<T, N>& a) { return a.contiguous(); }
    static const T* data(const alias_view<T, N>& a) { return a.data(); }
    static T* data(alias_view<T, N>& a) { return a.data(); }
    static decltype(auto) flat_elem(const alias_view<T, N>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static decltype(auto) flat_elem_mut(alias_view<T, N>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<T, N> borrow_view(const alias_view<T, N>& a) {
        return arr<T, N>(const_cast<T*>(a.data()), a._dims, a._lb, a._step);
    }
    static arr<T, 1> copy_owned_flat(const alias_view<T, N>& a) {
        const int n = a.size() > 0 ? a.size() : 0;
        arr<T, 1> r(std::array<int, 1>{n});
        for (int i = 0; i < n; ++i) r.data()[i] = a.flat_elem(i);
        return r;
    }
};

template<typename T, int Rank>
struct array_traits<ptr_array<T, Rank>> {
    static constexpr bool is_array = true;
    using value_type = typename _ptr_flat_arr_type<T>::type::value_type;
    static constexpr int static_parent_rank = (Rank > 0 ? Rank : dynamic_rank);
    static constexpr int static_result_rank = (Rank > 0 ? Rank : dynamic_rank);
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = !_ptr_runtime_char_v<T>;
    static constexpr bool is_writable = !_ptr_runtime_char_v<T>;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const ptr_array<T, Rank>& a) { return a.rank(); }
    static std::size_t size(const ptr_array<T, Rank>& a) { return a.size(); }
    static std::ptrdiff_t extent(const ptr_array<T, Rank>& a, int d) { return static_cast<std::ptrdiff_t>(a.extent(d)); }
    static std::ptrdiff_t lbound(const ptr_array<T, Rank>& a, int d) { return static_cast<std::ptrdiff_t>(a.lbound(d)); }
    static bool runtime_contiguous(const ptr_array<T, Rank>& a) { return a.contiguous(); }
    template<typename U = T, std::enable_if_t<!_ptr_runtime_char_v<U>, int> = 0>
    static const U* data(const ptr_array<T, Rank>& a) { return a.data(); }
    template<typename U = T, std::enable_if_t<!_ptr_runtime_char_v<U>, int> = 0>
    static U* data(ptr_array<T, Rank>& a) { return a.data(); }
    static decltype(auto) flat_elem(const ptr_array<T, Rank>& a, std::size_t i) { return a.flat_elem(i); }
    template<typename U = T, std::enable_if_t<!_ptr_runtime_char_v<U>, int> = 0>
    static decltype(auto) flat_elem_mut(ptr_array<T, Rank>& a, std::size_t i) { return a.flat_elem(i); }
    static auto copy_owned_flat(const ptr_array<T, Rank>& a) { return a.to_arr_flat(); }
    template<int R = Rank, std::enable_if_t<(R > 0), int> = 0>
    static auto copy_owned_ranked(const ptr_array<T, Rank>& a) { return a.to_arr(); }
};

// ═══════════════════════════════════════════════════════════════════
//  farrs — statically-shaped array: inline storage, template extents
// ═══════════════════════════════════════════════════════════════════
//
// The generated code writes `a(i,j,k)` for every array, as Fortran does.
// This type makes that notation cost nothing.  Measured (machine idle, 3
// rounds, rank-3 6x48x4 access loop):
//
//     hand-written flat  p[(k-1)+(c-1)*6+(pt-1)*288]  0.430 0.423 0.430 ms
//     farrs (inline storage, template extents)        0.423 0.431 0.430 ms
//     farrs with template LOWER bounds too            0.419 0.425 0.436 ms
//     --- for contrast ---
//     arr<T,N>::operator()  (member metadata)          4.8   ms
//     _p + std::vector member                          0.93  ms
//     ... + int _lb[] member                           2.69  ms
//     ... + __restrict                                 2.73  ms  (no help)
//
// WHY the contrast: the build carries -fno-strict-aliasing (the void* ABI
// type-puns by design), so when anything besides the pointer being written
// lives in the object, g++ cannot prove the stores do not alias it and
// recomputes the offset after every store — blocking induction-variable
// simplification and vectorization.  With the storage INLINE and every
// extent/lower bound a template parameter, there is no metadata to alias:
// inlining leaves `_buf[constant offset]`, which is the flat form.
//
// One design, four measured defects (see tests/perf/):
//   perf_gauss2_complex   2.8x, SOL9 in-deck 7%->16%  — offset folded
//   perf_small_local_arr  ~600K malloc/free, ~11% of deck — storage inline
//   perf_gmmats_smallmatmul  "arr view carries a heap member" — none now
//   readability           a(i,j) instead of a[flat index]
//
// NOT a general array.  A runtime-extent array (DIMENSION A(N)) has no
// compile-time extent to put in a template parameter and keeps `arr<T,N>`;
// so does a shape that participates in whole-array/implied-DO assignment
// (converting those wholesale was measured to regress 136 e2e tests).
template<typename T, int... Spec>
class farrs;

template<typename T, int... Spec>
class farrs {
    static_assert(sizeof...(Spec) >= 2 && sizeof...(Spec) % 2 == 0,
                  "farrs: extents and lower bounds must pair up");
    static constexpr int R = (int)sizeof...(Spec) / 2;
    // Extents first, then lower bounds — the same order farrs_view takes,
    // so one spec string spells both types.
    static constexpr int _spec[sizeof...(Spec)] = {Spec...};
    template<int D, typename Idx>
    static constexpr Idx _off(const Idx* is) {
        if constexpr (D == R - 1) return is[D] - _spec[R + D];
        else return (is[D] - _spec[R + D]) + _spec[D] * _off<D + 1>(is);
    }
    template<int D>
    static constexpr int _prod() {
        if constexpr (D == R) return 1;
        else return _spec[D] * _prod<D + 1>();
    }
    static constexpr int _total = _prod<0>();

public:
    // The container's RANK under the one name every array representation
    // states (``arr::_f2c_rank``, ``fortran_array::_f2c_rank``), so a helper
    // that walks any of them can size its per-dimension state from the type.
    // Same value the private ``R`` carries; this is the spelling the outside
    // reads.
    static constexpr int _f2c_rank = R;

    // The element type, under the typedef every array representation states
    // (``arr::value_type``, ``ptr_array::value_type``, ...): a consumer that
    // must name a container's element from its TYPE alone reads this one
    // name, so farrs has to answer it too (``f2c::transfer``'s array-MOLD
    // overload is such a consumer).
    using value_type = T;

    // The ONLY member, deliberately.  A module explicit-shape array's linker
    // symbol IS the flat column-major data (emitter.py: "the Fortran ABI for
    // an explicit-shape module variable"), so this type must be exactly that
    // storage — sizeof == _total*sizeof(T) with the data at offset 0.  Any
    // second member (a pointer, a vector, an `_lb[]`) would change the
    // symbol's content and break the byte-for-byte aliasing against a native
    // Fortran object; it is also what made `arr` 2.2-6.3x slower than the
    // flat form (see the measurements block above).
    T _buf[_total > 0 ? _total : 1]{};

    // The element accessor is this class's OWN: the compile-time offset fold
    // is the entire reason the type exists (measured 0.42 ms vs arr's 4.8).
    //
    // Constrained on every slot being convertible to ``int``, exactly as
    // ``arr``'s is: an OPEN-BOUND TAG is not a subscript, and a tag section
    // (``a(f2c::sec::all)``) must reach the section overload below instead.
    // Left unconstrained, the tag arm failed inside the body —
    // ``static_cast<int>(all_bound)`` — rather than yielding to the section
    // (measured: gap_dg_aliasing_dummy_4's ``s(l,m)%a(:,:)``).
    template<typename... I,
             std::enable_if_t<(std::is_convertible_v<std::decay_t<I>, int>
                               && ...), int> = 0>
    __attribute__((always_inline)) T& operator()(I... idx) {
        static_assert(sizeof...(I) == R, "farrs: one subscript per dimension");
        using Idx = std::conditional_t<((sizeof(std::decay_t<I>) > sizeof(int)) || ...), std::ptrdiff_t, int>;
        Idx is[R] = {static_cast<Idx>(idx)...};
        return _buf[_off<0>(is)];
    }
    template<typename... I,
             std::enable_if_t<(std::is_convertible_v<std::decay_t<I>, int>
                               && ...), int> = 0>
    __attribute__((always_inline)) const T& operator()(I... idx) const {
        static_assert(sizeof...(I) == R, "farrs: one subscript per dimension");
        using Idx = std::conditional_t<((sizeof(std::decay_t<I>) > sizeof(int)) || ...), std::ptrdiff_t, int>;
        Idx is[R] = {static_cast<Idx>(idx)...};
        return _buf[_off<0>(is)];
    }

    // Shape adapter for the shared section scan (see arrs_section).
    struct _shape_v {
        int ext(int d) const { return _spec[d]; }
        int lb(int d) const { return _spec[R + d]; }
    };
    _shape_v _shape_of() const { return _shape_v{}; }

    static constexpr int rank = R;
    static constexpr int extent(int d) { return _spec[d]; }
    static constexpr int lbound(int d) { return _spec[R + d]; }
    static constexpr int size() { return _total; }
    static constexpr int capacity() { return _total; }
    static constexpr bool _is_view() { return false; }
    T* data() { return _buf; }
    const T* data() const { return _buf; }

    // ``fill`` — the whole-array assignment the module-array path emits
    // (``X = 0`` on a module array lowers to ``x.fill(0)`` for a descriptor
    // and to this for a static-shape one).  Inline storage, so it is a plain
    // loop with no resize: the shape is a compile-time fact.
    void fill(const T& v) { for (int i = 0; i < _total; ++i) _buf[i] = v; }

    // Build an inline statically-shaped array with every element initialized
    // to ``v``.  ``farrs`` intentionally declares no constructor so it stays
    // an aggregate (preserving braced element-list initialization ``= {a, b}``
    // and exact inline ABI layout ``sizeof == _total * sizeof(T)``).  A static
    // factory preserves both invariants while letting scalar-broadcast default
    // initializers of arbitrary size avoid expanding into an O(N) braced list.
    //
    // Taking ``const U&`` (defaulted to ``T``) preserves exact string-literal
    // array-reference binding (``fstring<N>(const char(&)[M])`` with embedded
    // NULs), accepts braced-init-lists for ``T``, and converts once before
    // filling.
    template<typename U = T>
    static constexpr farrs filled(const U& v) {
        farrs r{};
        if constexpr (_total > 0) {
            const T val = static_cast<T>(v);
            for (int i = 0; i < _total; ++i) r._buf[i] = val;
        } else {
            (void)v;
        }
        return r;
    }

    // ``set_lbound`` — a module array may declare a non-1 lower bound
    // (``DIMENSION X(0:9)``); the bounds are template arguments here, so
    // there is nothing to set at runtime.  The member exists so a generated
    // call site that is written uniformly for every array type still
    // compiles; an out-of-range dim is a no-op rather than UB.
    void set_lbound(int, int) {}

    // ``set_ptr`` / a rebind have no meaning for inline storage (the array
    // IS its storage).  Present for the same uniformity reason.
    void set_ptr(T*) {}

    // ── The rest of the array surface, forwarded ──────────────────────
    // Every non-element operation delegates to a temporary NON-OWNING
    // ``f2c::arr`` over this same storage — the identical arrangement
    // farrs_view uses.  That is safe, not lucky: arr's section proxies hold
    // only a raw element pointer, a stride and a count, so they never
    // reference the arr they came from and outlive the temporary.  Keeping
    // ONE set of proxies is the point; a second copy is how the two drift.
    arr<T, R> to_arr() const & { return _as_arr(); }
    arr<T, R> to_arr() & { return _as_arr(); }
    arr<T, R> to_arr() && {
        std::array<int, R> d{}, l{};
        for (int k = 0; k < R; ++k) { d[k] = _spec[k]; l[k] = _spec[R + k]; }
        arr<T, R> res(d, l);
        if constexpr (_total > 0) {
            T* dst = res.data();
            for (int i = 0; i < _total; ++i) dst[i] = _buf[i];
        }
        return res;
    }
    template<typename U = T,
             std::enable_if_t<_is_ew_elem_v<U>, int> = 0>
    __attribute__((always_inline)) inline _ew_flat<T, R> _ew_leaf() const;
    template<typename... Rs>
    auto slice(Rs... rs) { return _as_arr().slice(rs...); }
    // Strided 1-D slice — part of the surface a module array must answer once
    // it is declared as this type rather than as a bare C array.  Forwarded,
    // like every other non-element operation: arr's own implementation is the
    // one authority for the strided walk (ascending, descending, and the
    // legal-empty cases).
    auto slice_stride(range r) { return _as_arr().slice_stride(r); }
    auto row(int i) { return _as_arr().row(i); }
    auto col(int j) { return _as_arr().col(j); }
    auto row(int i, range r) { return _as_arr().row(i, r); }
    auto col(int j, range r) { return _as_arr().col(j, r); }
    template<typename Tag,
             std::enable_if_t<_is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    auto row(int i, Tag t) { return _as_arr().row(i, t); }
    template<typename Tag,
             std::enable_if_t<_is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    auto col(int j, Tag t) { return _as_arr().col(j, t); }
    T& flat_elem(int i) { return _buf[i]; }
    const T& flat_elem(int i) const { return _buf[i]; }
    template<typename V,
             std::enable_if_t<!std::is_same_v<std::decay_t<V>, farrs>, int> = 0>
    __attribute__((always_inline)) farrs& operator=(const V& v) {
        using DV = std::decay_t<V>;
        if constexpr (_is_ew_expr<DV>::value && _is_ew_elem_v<T>) {
            if (v._lin() && v._n() == _total) {
                const std::uintptr_t base = reinterpret_cast<std::uintptr_t>(_buf);
                const std::uintptr_t lo = base;
                const std::uintptr_t hi = base + static_cast<std::uintptr_t>(_total) * sizeof(T) - 1;
                if (!v._clash(lo, hi, base, 1)) {
                    if (v._unit()) {
                        for (int i = 0; i < _total; ++i) _buf[i] = static_cast<T>(v._at_u(i));
                    } else {
                        for (int i = 0; i < _total; ++i) _buf[i] = static_cast<T>(v._at(i));
                    }
                    return *this;
                }
            }
        }
        if constexpr (is_f2c_array_v<DV> && !std::is_same_v<DV, farrs>) {
            if constexpr (array_traits<DV>::has_data) {
                if (array_traits<DV>::runtime_contiguous(v)) {
                    const int sz = static_cast<int>(array_traits<DV>::size(v));
                    const int n = _total < sz ? _total : sz;
                    if (n > 0) _assign_run(_buf, array_traits<DV>::data(v), n);
                    return *this;
                }
            }
        }
        _as_arr() = v;
        return *this;
    }
    // ``X = (/1, 2, 3/)`` — a constructor list assigned to the WHOLE array.
    // Non-template on purpose: a braced-init-list does not participate in
    // template deduction, so the ``const V&`` overload above can never
    // receive one, and without this the list would fall to the element loop
    // and be spelled as raw subscripts.
    farrs& operator=(std::initializer_list<T> il) {
        _as_arr() = il;
        return *this;
    }
    // Copy construction and copy assignment stay implicitly declared (Rule of
    // Zero): C++ copies the ``T _buf[_total]`` member element-by-element, keeps
    // ``farrs`` trivially copyable for trivially copyable ``T``, preserves
    // aggregate status, and avoids ``-Wdeprecated-copy`` when returning by
    // value from ``filled()``.
    template<typename V, typename = decltype(std::declval<V>().to_arr())>
    farrs& operator+=(const V& v) { _as_arr() += v; return *this; }
    template<typename V, typename = decltype(std::declval<V>().to_arr())>
    farrs& operator-=(const V& v) { _as_arr() -= v; return *this; }
    farrs& operator+=(const T& s) { _as_arr() += s; return *this; }
    farrs& operator-=(const T& s) { _as_arr() -= s; return *this; }

    // Fortran section notation A(2:3) → A({2,3}), exactly as arr/farrs_view.
    static range _as_range(int v) { return range(v, v, 1, true); }
    // The open-bound tags carry no bounds, so they pass through UNCHANGED for
    // ``_sec_scan`` to resolve against this array's own extent — the same
    // three overloads ``arr::_as_range`` states.
    static all_bound  _as_range(all_bound t)  { return t; }
    static upto_bound _as_range(upto_bound t) { return t; }
    static from_bound _as_range(from_bound t) { return t; }
    static range _as_range(F2C_SEC_R il) {
        auto it = il.begin();
        switch (il.size()) {
            case 0:  return range(1, 0);
            case 1:  return range(*it, *it);
            case 2:  return range(it[0], it[1]);
            default: return range(it[0], it[1], it[2]);
        }
    }
// One sectioned subscript: `arr::slice` treats its range as a CONTIGUOUS run,
// so a stepped triplet (`A(9:1:-1)`) has to take `slice_stride` — exactly the
// choice `arr::operator()(F2C_SEC_B)` makes for the same spelling.  Routing
// every section through `slice` silently selected the elements BETWEEN the
// bounds instead of every step-th one (measured: gap_dg_dependency_22's
// `uda(1)%ia(9:1:-1)`, which also made the assignment read the destination it
// was writing).
    auto operator()(F2C_SEC_R x1) {
        range _r = _as_range(x1);
        return _r.step == 1 ? _as_arr().slice(_r)
                            : _as_arr().slice_stride(_r); }
    auto operator()(F2C_SEC_R x1) const {
        range _r = _as_range(x1);
        return _r.step == 1 ? _as_arr().slice(_r)
                            : _as_arr().slice_stride(_r); }

    __attribute__((always_inline))
    auto operator()(F2C_SEC_R x1, F2C_SEC_R x2) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    __attribute__((always_inline))
    auto operator()(F2C_SEC_R x1, F2C_SEC_R x2) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_SEC_R x1, A2 x2) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_SEC_R x1, A2 x2) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_R x2) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_R x2) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

    auto operator()(F2C_SEC_R x1, F2C_SEC_R x2, F2C_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    auto operator()(F2C_SEC_R x1, F2C_SEC_R x2, F2C_SEC_R x3) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_R x1, F2C_SEC_R x2, A3 x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    template<typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_R x1, F2C_SEC_R x2, A3 x3) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_SEC_R x1, A2 x2, F2C_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_SEC_R x1, A2 x2, F2C_SEC_R x3) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_R x1, A2 x2, A3 x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    template<typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_SEC_R x1, A2 x2, A3 x3) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_R x2, F2C_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_R x2, F2C_SEC_R x3) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_R x2, A3 x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, F2C_SEC_R x2, A3 x3) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    template<typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_SEC_R x3) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3));
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

#define F2C_FARRS_SEC_I int
#define F2C_FARRS_SEC_OP4(T1, T2, T3, T4)                                \
    template<int _R = R, std::enable_if_t<_R == 4, int> = 0>            \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) {                       \
        int _o[R], _s[R], _c[R], _e[R];                                 \
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4)); \
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }              \
    template<int _R = R, std::enable_if_t<_R == 4, int> = 0>            \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) const {                 \
        int _o[R], _s[R], _c[R], _e[R];                                 \
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4)); \
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }
#define F2C_FARRS_SEC_OP5(T1, T2, T3, T4, T5)                            \
    template<int _R = R, std::enable_if_t<_R == 5, int> = 0>            \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) {                \
        int _o[R], _s[R], _c[R], _e[R];                                 \
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5)); \
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }              \
    template<int _R = R, std::enable_if_t<_R == 5, int> = 0>            \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) const {          \
        int _o[R], _s[R], _c[R], _e[R];                                 \
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(x1), _as_range(x2), _as_range(x3), _as_range(x4), _as_range(x5)); \
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }
    F2C_FARRS_SEC_OP4(F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP4(F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP4(F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP4(F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP4(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP4(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP4(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP4(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP4(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP4(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP4(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP4(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP4(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP4(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP4(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_SEC_R)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R, F2C_FARRS_SEC_I)
    F2C_FARRS_SEC_OP5(F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_FARRS_SEC_I, F2C_SEC_R)
#undef F2C_FARRS_SEC_I
#undef F2C_FARRS_SEC_OP4
#undef F2C_FARRS_SEC_OP5

    // A section whose dims are all BARE — no braced bound anywhere, at least
    // one open-bound tag (``a(:)`` → ``a(f2c::sec::all)``, ``a(:, 2)``).
    // Same rule as ``arr``'s identically-named overload, and the same
    // constraints: every slot is deduced and at least one is a tag, which is
    // what keeps this clear of the element accessor (whose slots all convert
    // to int).  The braced family above cannot serve a call with no brace at
    // all, so without this overload the call fell to the element accessor.
    template<typename A0, int M = R,
             std::enable_if_t<M == 1 && _is_ew_elem_v<T>
                 && std::is_same_v<std::decay_t<A0>, all_bound>, int> = 0>
    __attribute__((always_inline)) section_view_1d<T, 1, true> operator()(A0) {
        return section_view_1d<T, 1, true>(_buf, _spec[0]);
    }
    template<typename A0, int M = R,
             std::enable_if_t<M == 1 && _is_ew_elem_v<T>
                 && std::is_same_v<std::decay_t<A0>, all_bound>, int> = 0>
    __attribute__((always_inline)) section_view_1d<T, 1, true> operator()(A0) const {
        return section_view_1d<T, 1, true>(const_cast<T*>(_buf), _spec[0]);
    }

    template<typename A0, typename A1, int M = R,
             std::enable_if_t<M == 2 && _is_ew_elem_v<T>
                 && std::is_same_v<std::decay_t<A0>, all_bound>
                 && std::is_integral_v<std::decay_t<A1>>, int> = 0>
    __attribute__((always_inline)) section_view_1d<T, 2, true> operator()(A0, A1 x2) {
        return section_view_1d<T, 2, true>(_buf + (static_cast<int>(x2) - _spec[3]) * _spec[0], _spec[0]);
    }
    template<typename A0, typename A1, int M = R,
             std::enable_if_t<M == 2 && _is_ew_elem_v<T>
                 && std::is_same_v<std::decay_t<A0>, all_bound>
                 && std::is_integral_v<std::decay_t<A1>>, int> = 0>
    __attribute__((always_inline)) section_view_1d<T, 2, true> operator()(A0, A1 x2) const {
        return section_view_1d<T, 2, true>(const_cast<T*>(_buf) + (static_cast<int>(x2) - _spec[3]) * _spec[0], _spec[0]);
    }
    template<typename A0, typename A1, int M = R,
             std::enable_if_t<M == 2 && _is_ew_elem_v<T>
                 && std::is_integral_v<std::decay_t<A0>>
                 && std::is_same_v<std::decay_t<A1>, all_bound>, int> = 0>
    __attribute__((always_inline)) section_view_1d<T, 2, false> operator()(A0 x1, A1) {
        return section_view_1d<T, 2, false>(_buf + (static_cast<int>(x1) - _spec[2]), _spec[1], _spec[0]);
    }
    template<typename A0, typename A1, int M = R,
             std::enable_if_t<M == 2 && _is_ew_elem_v<T>
                 && std::is_integral_v<std::decay_t<A0>>
                 && std::is_same_v<std::decay_t<A1>, all_bound>, int> = 0>
    __attribute__((always_inline)) section_view_1d<T, 2, false> operator()(A0 x1, A1) const {
        return section_view_1d<T, 2, false>(const_cast<T*>(_buf) + (static_cast<int>(x1) - _spec[2]), _spec[1], _spec[0]);
    }

    template<typename... A,
             std::enable_if_t<(sizeof...(A) == R)
                 && (_is_sec_slot<std::decay_t<A>>::value && ...)
                 && (_is_open_tag<std::decay_t<A>>::value || ...)
                 && !(R == 1 && _is_ew_elem_v<T> && _is_fast_1d_all<std::decay_t<A>...>::value)
                 && !(R == 2 && _is_ew_elem_v<T> && _is_fast_2d_slice<std::decay_t<A>...>::value), int> = 0>
    auto operator()(A... a) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(a)...);
        return arrs_section<T, R>(_buf, _o, _s, _c, _e); }
    template<typename... A,
             std::enable_if_t<(sizeof...(A) == R)
                 && (_is_sec_slot<std::decay_t<A>>::value && ...)
                 && (_is_open_tag<std::decay_t<A>>::value || ...)
                 && !(R == 1 && _is_ew_elem_v<T> && _is_fast_1d_all<std::decay_t<A>...>::value)
                 && !(R == 2 && _is_ew_elem_v<T> && _is_fast_2d_slice<std::decay_t<A>...>::value), int> = 0>
    auto operator()(A... a) const {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _as_range(a)...);
        return arrs_section<T, R>(const_cast<T*>(_buf), _o, _s, _c, _e); }

private:
    arr<T, R> _as_arr() const {
        std::array<int, R> dims{}, lbs{};
        for (int d = 0; d < R; ++d) { dims[d] = _spec[d]; lbs[d] = _spec[R + d]; }
        return arr<T, R>(const_cast<T*>(_buf), dims, lbs);
    }
};

// ── Non-owning counterpart: a statically-shaped VIEW ──
// A dummy argument must point at the caller's storage, so it cannot carry
// the storage itself.  Same template extents/lower bounds as farrs, minus
// the buffer — measured equal to the flat form when passed by reference
// (0.92-0.93 ms vs flat 0.93-0.95 on the rank-3 loop above; the whole
// by-value/by-reference gap is the compiler's inability to prove a
// reference-bound pointer is loop-invariant, and it costs the flat form
// exactly the same).
//
// This is the "non-own" half of the split.  The two are separate types on
// purpose: a type that carries BOTH a written pointer and metadata is the
// shape measured at 2.69 ms.
template<typename T, int... Spec>
class farrs_view {
    static_assert(sizeof...(Spec) >= 2 && sizeof...(Spec) % 2 == 0,
                  "farrs_view: need E0..En-1, L0..Ln-1");
public:
    static constexpr int R = (int)sizeof...(Spec) / 2;
    // See ``farrs::_f2c_rank`` — the same fact under the name every array
    // representation shares.
    static constexpr int _f2c_rank = R;
    using value_type = T;
    static constexpr int _spec[sizeof...(Spec)] = {Spec...};
    template<int D, typename Idx>
    static constexpr Idx _off(const Idx* is) {
        if constexpr (D == R - 1) return is[D] - _spec[R + D];
        else return (is[D] - _spec[R + D]) + _spec[D] * _off<D + 1>(is);
    }
    template<int D>
    static constexpr int _prod() {
        if constexpr (D == R) return 1;
        else return _spec[D] * _prod<D + 1>();
    }
    static constexpr int _total = _prod<0>();

    using _elem_ref  = std::conditional_t<_is_alias_memcpy_v<T>, common_ref<T>, T&>;
    using _elem_cref = std::conditional_t<_is_alias_memcpy_v<T>, T, const T&>;

    __attribute__((always_inline)) static _elem_ref _mk_ref(T* p) noexcept {
        if constexpr (_is_alias_memcpy_v<T>) return common_ref<T>(p);
        else return *p;
    }
    __attribute__((always_inline)) static _elem_cref _mk_cref(const T* p) noexcept {
        if constexpr (_is_alias_memcpy_v<T>) return alias_load<T>(p);
        else return *p;
    }

    T* _p;
    farrs_view() : _p(nullptr) {}
    explicit farrs_view(T* src) : _p(src) {}

    // Bind to COMMON block memory at base+offset, updating offset.
    void _bind(char* base, int& offset) {
        constexpr int _align = (int)alignof(T) > 0 ? (int)alignof(T) : 1;
        offset = (offset + _align - 1) / _align * _align;
        _p = reinterpret_cast<T*>(base + offset);
        offset += static_cast<int>(sizeof(T)) * _total;
    }

    template<typename... I,
             std::enable_if_t<(std::is_convertible_v<std::decay_t<I>, int>
                               && ...), int> = 0>
    __attribute__((always_inline)) _elem_ref operator()(I... idx) {
        static_assert(sizeof...(I) == R, "farrs_view: one subscript per dimension");
        using Idx = std::conditional_t<((sizeof(std::decay_t<I>) > sizeof(int)) || ...), std::ptrdiff_t, int>;
        Idx is[R] = {static_cast<Idx>(idx)...};
        return _mk_ref(_p + _off<0>(is));
    }
    template<typename... I,
             std::enable_if_t<(std::is_convertible_v<std::decay_t<I>, int>
                               && ...), int> = 0>
    __attribute__((always_inline)) _elem_cref operator()(I... idx) const {
        static_assert(sizeof...(I) == R, "farrs_view: one subscript per dimension");
        using Idx = std::conditional_t<((sizeof(std::decay_t<I>) > sizeof(int)) || ...), std::ptrdiff_t, int>;
        Idx is[R] = {static_cast<Idx>(idx)...};
        return _mk_cref(_p + _off<0>(is));
    }

    // Shape adapter for the shared section scan (see arrs_section).
    struct _shape_v {
        int ext(int d) const { return _spec[d]; }
        int lb(int d) const { return _spec[R + d]; }
    };
    _shape_v _shape_of() const { return _shape_v{}; }

    static constexpr int extent(int d) { return _spec[d]; }
    static constexpr int lbound(int d) { return _spec[R + d]; }
    static constexpr int size() { return _total; }
    static constexpr int capacity() { return _total; }
    static constexpr bool _is_view() { return true; }
    T* data() { return _p; }
    const T* data() const { return _p; }
    void set_ptr(T* src) { _p = src; }
    // ``&view`` is the ARRAY, not the view object.
    //
    // Generated code passes a dummy to a callee as ``&x`` (the Fortran
    // "pass by reference" spelling), and while a dummy was bound as
    // ``f2c::arr`` that spelled the data pointer, because arr declares
    // this operator (see its own definition) — as does common_ref.  Bound
    // as a view instead, ``&x`` fell back to the built-in address-of and
    // handed the callee the address of the VIEW OBJECT, whose first member
    // is the very pointer being handed over.  The callee then wrote
    // elements straight through it: measured on BANDIT's GIBSTK, where
    // renumbering wrote into ``_p`` and the next dereference faulted
    // (SIGSEGV, 5 of 132 NASTRAN cases).
    //
    // Same contract as the other two: for a Fortran array object, ``&`` is
    // its first element's address.
    T* operator&() { return data(); }
    const T* operator&() const { return data(); }
    // ── The rest of the f2c::arr surface, non-owning ─────────────────
    // A dummy is bound as this view rather than an ``f2c::arr&``, so it
    // must answer everything generated code does to an array dummy: a
    // section, a row/column, whole-array assignment, an element-wise
    // expression, and an actual argument to an array-valued intrinsic.
    // Each forwards to a TEMPORARY non-owning ``f2c::arr`` over the same
    // storage.  That is safe, not lucky: arr's section proxies hold only a
    // raw element pointer, a stride and a count — they never reference the
    // arr they came from.  Keeping ONE set of proxies is the point; a
    // second copy is how the two drift apart.
    //
    // The element accessor above stays this class's OWN: it is the one
    // operation the compile-time offset fold exists for.
    arr<T, R> to_arr() const { return _as_arr(); }
    arr<T, R> to_arr() { return _as_arr(); }
    template<typename U = T,
             std::enable_if_t<_is_ew_elem_v<U>, int> = 0>
    __attribute__((always_inline)) inline _ew_flat<T, R> _ew_leaf() const;
    template<typename... Rs>
    auto slice(Rs... rs) { return _as_arr().slice(rs...); }
    // Strided 1-D slice — part of the surface a module array must answer once
    // it is declared as this type rather than as a bare C array.  Forwarded,
    // like every other non-element operation: arr's own implementation is the
    // one authority for the strided walk (ascending, descending, and the
    // legal-empty cases).
    auto slice_stride(range r) { return _as_arr().slice_stride(r); }
    auto row(int i) { return _as_arr().row(i); }
    auto col(int j) { return _as_arr().col(j); }
    auto row(int i, range r) { return _as_arr().row(i, r); }
    auto col(int j, range r) { return _as_arr().col(j, r); }
    template<typename Tag,
             std::enable_if_t<_is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    auto row(int i, Tag t) { return _as_arr().row(i, t); }
    template<typename Tag,
             std::enable_if_t<_is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    auto col(int j, Tag t) { return _as_arr().col(j, t); }
    _elem_ref flat_elem(int i) { return _mk_ref(_p + i); }
    _elem_cref flat_elem(int i) const { return _mk_cref(_p + i); }
    template<typename V,
             std::enable_if_t<!std::is_same_v<std::decay_t<V>, farrs_view>, int> = 0>
    farrs_view& operator=(const V& v) { _as_arr() = v; return *this; }
    // ``dst = src`` between two VIEWS writes the ELEMENTS, never the pointer:
    // Fortran's intrinsic assignment stores values (F2018 10.2.1.3), and the
    // implicitly-declared copy assignment — which an exact match beats the
    // templated ``to_arr()`` overload above — would only rebind ``_p`` and
    // leave the target untouched.  Measured: gap_dg_internal_pack_10's
    // ``dst = src`` between two assumed-size dummies copied nothing, so the
    // caller's array kept its old values (STOP 2).  The element loop is
    // ``arr``'s own (``to_arr()`` on each side), so no second walk exists.
    farrs_view(const farrs_view&) = default;
    farrs_view& operator=(const farrs_view& v) {
        // ``&`` is overloaded to yield the DATA pointer (see above), so the
        // self test compares the raw view addresses.
        if (static_cast<const void*>(this)
                == static_cast<const void*>(std::addressof(v))) return *this;
        _as_arr() = v.to_arr();
        return *this;
    }

    // Compound assignment forwards to arr, like every other non-element
    // operation here: arr's loop is the one authority for the walk, so this
    // type does not carry a second copy of it.  Without these, lowering a
    // self-accumulate on a static-extent dummy (``A = A + B`` → ``A += B``)
    // would not compile.
    template<typename V>
    farrs_view& operator+=(const V& v) { _as_arr() += v; return *this; }
    template<typename V>
    farrs_view& operator-=(const V& v) { _as_arr() -= v; return *this; }
    template<typename V>
    farrs_view& operator*=(const V& v) { _as_arr() *= v; return *this; }
    template<typename V>
    farrs_view& operator/=(const V& v) { _as_arr() /= v; return *this; }

    // ── Section notation, the same spelling as f2c::arr's family ───────
    // The arity must be spelled out because a braced-init-list is not
    // deduced; only brace-CONTAINING combinations are declared, so ``a(i,j)``
    // keeps selecting the variadic element accessor (the fast path).
#define F2C_VIEW_SEC_R std::initializer_list<int>
#define F2C_VIEW_SEC_I int
    static range _sec_arg(int v) { return range(v, v, 1, true); }
    static all_bound  _sec_arg(all_bound t)  { return t; }
    static upto_bound _sec_arg(upto_bound t) { return t; }
    static from_bound _sec_arg(from_bound t) { return t; }
    static range _sec_arg(F2C_VIEW_SEC_R il) {
        auto it = il.begin();
        switch (il.size()) {
            case 0:  return range(1, 0);
            case 1:  return range(*it, *it);
            case 2:  return range(it[0], it[1]);
            default: return range(it[0], it[1], it[2]);
        }
    }
#define F2C_VIEW_SEC_OP1(T1)                                                    \
    template<int _R = R, std::enable_if_t<_R == 1, int> = 0>                    \
    auto operator()(T1 x1) {                                                    \
        range _r = _sec_arg(x1);                                                \
        return _r.step == 1 ? _as_arr().slice(_r) : _as_arr().slice_stride(_r); }
#define F2C_VIEW_SEC_OP4(T1, T2, T3, T4)                                \
    template<int _R = R, std::enable_if_t<_R == 4, int> = 0>          \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) {                     \
        int _o[R], _s[R], _c[R], _e[R];                                      \
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3), _sec_arg(x4));\
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
#define F2C_VIEW_SEC_OP5(T1, T2, T3, T4, T5)                            \
    template<int _R = R, std::enable_if_t<_R == 5, int> = 0>          \
    auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) {              \
        int _o[R], _s[R], _c[R], _e[R];                                      \
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3), _sec_arg(x4), _sec_arg(x5));\
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    F2C_VIEW_SEC_OP1(F2C_VIEW_SEC_R)

    template<int _R = R, std::enable_if_t<_R == 2, int> = 0>
    auto operator()(F2C_VIEW_SEC_R x1, F2C_VIEW_SEC_R x2) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<int _R = R, std::enable_if_t<_R == 2, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_VIEW_SEC_R x1, A2 x2) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<int _R = R, std::enable_if_t<_R == 2, int> = 0,
             typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_VIEW_SEC_R x2) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<int _R = R, std::enable_if_t<_R == 3, int> = 0>
    auto operator()(F2C_VIEW_SEC_R x1, F2C_VIEW_SEC_R x2, F2C_VIEW_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_VIEW_SEC_R x1, F2C_VIEW_SEC_R x2, A3 x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_VIEW_SEC_R x1, A2 x2, F2C_VIEW_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_VIEW_SEC_R x1, A2 x2, A3 x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_VIEW_SEC_R x2, F2C_VIEW_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, F2C_VIEW_SEC_R x2, A3 x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_VIEW_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP4(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_R)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R, F2C_VIEW_SEC_I)
    F2C_VIEW_SEC_OP5(F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_I, F2C_VIEW_SEC_R)
#undef F2C_VIEW_SEC_R
#undef F2C_VIEW_SEC_I
#undef F2C_VIEW_SEC_OP1
#undef F2C_VIEW_SEC_OP4
#undef F2C_VIEW_SEC_OP5

    template<typename... A,
             std::enable_if_t<(sizeof...(A) == R)
                 && (_is_sec_slot<std::decay_t<A>>::value && ...)
                 && (_is_open_tag<std::decay_t<A>>::value || ...), int> = 0>
    auto operator()(A... a) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(a)...);
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }

    template<typename... A,
             std::enable_if_t<(sizeof...(A) >= 2) && (sizeof...(A) < R)
                 && (std::is_convertible_v<std::decay_t<A>, int> && ...), int> = 0>
    auto operator()(A... a) { return _as_arr().slice(a...); }
private:
    arr<T, R> _as_arr() const {
        std::array<int, R> dims{}, lbs{};
        for (int d = 0; d < R; ++d) { dims[d] = _spec[d]; lbs[d] = _spec[R + d]; }
        return arr<T, R>(const_cast<T*>(_p), dims, lbs);
    }


};

template<typename T, int... Spec>
struct array_traits<farrs<T, Spec...>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = farrs<T, Spec...>::_f2c_rank;
    static constexpr int static_result_rank = farrs<T, Spec...>::_f2c_rank;
    static constexpr bool is_contiguous_static = true;
    static constexpr bool has_data = true;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const farrs<T, Spec...>&) { return static_result_rank; }
    static std::size_t size(const farrs<T, Spec...>&) {
        constexpr int n = farrs<T, Spec...>::size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const farrs<T, Spec...>&, int d) {
        return static_cast<std::ptrdiff_t>(farrs<T, Spec...>::extent(d));
    }
    static std::ptrdiff_t lbound(const farrs<T, Spec...>&, int d) {
        return static_cast<std::ptrdiff_t>(farrs<T, Spec...>::lbound(d));
    }
    static bool runtime_contiguous(const farrs<T, Spec...>&) { return true; }
    static const T* data(const farrs<T, Spec...>& a) { return a.data(); }
    static T* data(farrs<T, Spec...>& a) { return a.data(); }
    static const T& flat_elem(const farrs<T, Spec...>& a, std::size_t i) { return a.flat_elem(static_cast<int>(i)); }
    static T& flat_elem_mut(farrs<T, Spec...>& a, std::size_t i) { return a.flat_elem(static_cast<int>(i)); }
    static arr<T, static_result_rank> borrow_view(const farrs<T, Spec...>& a) { return a.to_arr(); }
    static arr<T, 1> copy_owned_flat(const farrs<T, Spec...>& a) {
        constexpr int n = farrs<T, Spec...>::size() > 0 ? farrs<T, Spec...>::size() : 0;
        arr<T, 1> r(std::array<int, 1>{n});
        for (int i = 0; i < n; ++i) r.data()[i] = a.flat_elem(i);
        return r;
    }
};

template<typename T, int... Spec>
struct array_traits<farrs_view<T, Spec...>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = farrs_view<T, Spec...>::_f2c_rank;
    static constexpr int static_result_rank = farrs_view<T, Spec...>::_f2c_rank;
    static constexpr bool is_contiguous_static = true;
    static constexpr bool has_data = true;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const farrs_view<T, Spec...>&) { return static_result_rank; }
    static std::size_t size(const farrs_view<T, Spec...>&) {
        constexpr int n = farrs_view<T, Spec...>::size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const farrs_view<T, Spec...>&, int d) {
        return static_cast<std::ptrdiff_t>(farrs_view<T, Spec...>::extent(d));
    }
    static std::ptrdiff_t lbound(const farrs_view<T, Spec...>&, int d) {
        return static_cast<std::ptrdiff_t>(farrs_view<T, Spec...>::lbound(d));
    }
    static bool runtime_contiguous(const farrs_view<T, Spec...>&) { return true; }
    static const T* data(const farrs_view<T, Spec...>& a) { return a.data(); }
    static T* data(farrs_view<T, Spec...>& a) { return a.data(); }
    static decltype(auto) flat_elem(const farrs_view<T, Spec...>& a, std::size_t i) { return a.flat_elem(static_cast<int>(i)); }
    static decltype(auto) flat_elem_mut(farrs_view<T, Spec...>& a, std::size_t i) { return a.flat_elem(static_cast<int>(i)); }
    static arr<T, static_result_rank> borrow_view(const farrs_view<T, Spec...>& a) { return a.to_arr(); }
    static arr<T, 1> copy_owned_flat(const farrs_view<T, Spec...>& a) {
        constexpr int n = farrs_view<T, Spec...>::size() > 0 ? farrs_view<T, Spec...>::size() : 0;
        arr<T, 1> r(std::array<int, 1>{n});
        for (int i = 0; i < n; ++i) r.data()[i] = a.flat_elem(i);
        return r;
    }
};

// ── dyn_view<T, R, OneBased>: lightweight POD non-owning view for f2c::view / view_lb ──
// Replaces heavy arr<T, R> (std::vector + _owns + _step + destructor) for
// runtime-extent F77/explicit-shape dummy bindings while preserving 100% C3
// strict-aliasing & unaligned safety (common_ref / alias_load) and 64-bit
// ptrdiff_t stride arithmetic matching gfortran.
template<int R, bool OneBased>
struct _dyn_view_lb {};

template<int R>
struct _dyn_view_lb<R, false> {
    int _lb[R];
};

template<typename T, int R, bool OneBased>
class dyn_view : private _dyn_view_lb<R, OneBased> {
    static_assert(R >= 1, "dyn_view: rank must be >= 1");
public:
    static constexpr int _f2c_rank = R;
    static constexpr bool _is_arithmetic_elem = _is_array_elem_v<T>;
    using value_type = T;
    using _elem_ref  = std::conditional_t<_is_alias_memcpy_v<T>, common_ref<T>, T&>;
    using _elem_cref = std::conditional_t<_is_alias_memcpy_v<T>, T, const T&>;

    __attribute__((always_inline)) static _elem_ref _mk_ref(T* p) noexcept {
        if constexpr (_is_alias_memcpy_v<T>) return common_ref<T>(p);
        else return *p;
    }
    __attribute__((always_inline)) static _elem_cref _mk_cref(const T* p) noexcept {
        if constexpr (_is_alias_memcpy_v<T>) return alias_load<T>(p);
        else return *p;
    }
    __attribute__((always_inline)) static int _norm_dim(int d) noexcept {
        return d < 0 ? 0 : d;
    }

    T* _p;
    int _dims[R];

    __attribute__((always_inline)) dyn_view() noexcept : _p(nullptr), _dims{} {
        if constexpr (!OneBased) {
            for (int d = 0; d < R; ++d) this->_lb[d] = 1;
        }
    }

    template<bool OB = OneBased, std::enable_if_t<OB, int> = 0>
    __attribute__((always_inline)) dyn_view(T* src, const std::array<int, R>& dims) noexcept
        : _p(src), _dims{} {
        for (int d = 0; d < R; ++d) _dims[d] = _norm_dim(dims[d]);
    }

    template<bool OB = OneBased, std::enable_if_t<!OB, int> = 0>
    __attribute__((always_inline)) dyn_view(T* src, const std::array<int, R>& dims,
                                            const std::array<int, R>& lbs) noexcept
        : _p(src), _dims{} {
        for (int d = 0; d < R; ++d) {
            _dims[d] = _norm_dim(dims[d]);
            this->_lb[d] = lbs[d];
        }
    }

    __attribute__((always_inline)) int lbound(int d) const noexcept {
        if constexpr (OneBased) return 1;
        else return this->_lb[d];
    }
    __attribute__((always_inline)) int extent(int d) const noexcept { return _dims[d]; }
    __attribute__((always_inline)) int ubound(int d) const noexcept { return lbound(d) + _dims[d] - 1; }
    __attribute__((always_inline)) int size() const noexcept {
        int s = 1;
        for (int d = 0; d < R; ++d) s *= _dims[d];
        return s;
    }
    __attribute__((always_inline)) int capacity() const noexcept { return size(); }
    static constexpr int rank() noexcept { return R; }
    static constexpr bool _is_view() noexcept { return true; }
    static constexpr bool contiguous() noexcept { return true; }
    static constexpr int elem_step() noexcept { return 1; }
    bool _is_allocated() const noexcept { return _p != nullptr; }

    __attribute__((always_inline)) T* data() noexcept { return _p; }
    __attribute__((always_inline)) const T* data() const noexcept { return _p; }
    void set_ptr(T* src) noexcept { _p = src; }
    __attribute__((always_inline)) T* operator&() noexcept { return _p; }
    __attribute__((always_inline)) const T* operator&() const noexcept { return _p; }

    __attribute__((always_inline)) _elem_ref flat_elem(int i) noexcept {
        return _mk_ref(_p + static_cast<std::ptrdiff_t>(i));
    }
    __attribute__((always_inline)) _elem_cref flat_elem(int i) const noexcept {
        return _mk_cref(_p + static_cast<std::ptrdiff_t>(i));
    }

    // 1-D fast subscript (64-bit ptrdiff_t offset matching gfortran)
    template<typename I,
             std::enable_if_t<std::is_convertible_v<std::decay_t<I>, int>
                              && !std::is_same_v<std::decay_t<I>, bool>, int> = 0>
    __attribute__((always_inline)) _elem_ref operator()(I i) noexcept {
        std::ptrdiff_t off;
        if constexpr (OneBased) off = static_cast<std::ptrdiff_t>(i) - std::ptrdiff_t(1);
        else off = static_cast<std::ptrdiff_t>(i) - static_cast<std::ptrdiff_t>(this->_lb[0]);
        return _mk_ref(_p + off);
    }
    template<typename I,
             std::enable_if_t<std::is_convertible_v<std::decay_t<I>, int>
                              && !std::is_same_v<std::decay_t<I>, bool>, int> = 0>
    __attribute__((always_inline)) _elem_cref operator()(I i) const noexcept {
        std::ptrdiff_t off;
        if constexpr (OneBased) off = static_cast<std::ptrdiff_t>(i) - std::ptrdiff_t(1);
        else off = static_cast<std::ptrdiff_t>(i) - static_cast<std::ptrdiff_t>(this->_lb[0]);
        return _mk_cref(_p + off);
    }

    // Multi-dimensional fast subscript (compile-time unrolled 64-bit ptrdiff_t Horner)
    template<int D, typename A0, typename... An>
    __attribute__((always_inline)) std::ptrdiff_t _flat_off(A0 a0, An... an) const noexcept {
        std::ptrdiff_t idx_d;
        if constexpr (OneBased) idx_d = static_cast<std::ptrdiff_t>(a0) - std::ptrdiff_t(1);
        else idx_d = static_cast<std::ptrdiff_t>(a0) - static_cast<std::ptrdiff_t>(this->_lb[D]);
        if constexpr (sizeof...(An) == 0) {
            return idx_d;
        } else {
            return idx_d + static_cast<std::ptrdiff_t>(_dims[D]) * _flat_off<D + 1>(an...);
        }
    }

    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (sizeof...(I) == R)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) _elem_ref operator()(I... idx) noexcept {
        return _mk_ref(_p + _flat_off<0>(idx...));
    }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (sizeof...(I) == R)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) _elem_cref operator()(I... idx) const noexcept {
        return _mk_cref(_p + _flat_off<0>(idx...));
    }

    // Shape adapter for shared section scan
    struct _shape_v {
        const dyn_view* v;
        int ext(int d) const noexcept { return v->extent(d); }
        int lb(int d) const noexcept { return v->lbound(d); }
    };
    _shape_v _shape_of() const noexcept { return _shape_v{this}; }

    std::array<int, R> _dims_array() const noexcept {
        std::array<int, R> d{};
        for (int k = 0; k < R; ++k) d[k] = _dims[k];
        return d;
    }
    std::array<int, R> _lbs_array() const noexcept {
        std::array<int, R> l{};
        for (int k = 0; k < R; ++k) l[k] = lbound(k);
        return l;
    }

    arr<T, R> to_arr() const { return _as_arr(); }
    arr<T, R> to_arr() { return _as_arr(); }
    operator arr<T, R>() const { return _as_arr(); }

    template<typename U = T, std::enable_if_t<_is_ew_elem_v<U>, int> = 0>
    __attribute__((always_inline)) inline _ew_flat<T, R> _ew_leaf() const;

    // Direct 1-D column slice on dim 0 with fixed scalar subscripts on dims 1..R-1:
    // returns lightweight section_view_1d without materializing arr<T, R> / arr<T, 1>.
    template<typename... I,
             std::enable_if_t<(sizeof...(I) + 1 == R)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline))
    section_view_1d<T, R, false> slice(range r0, I... rest) const noexcept {
        int lo = r0.start, hi = r0.end;
        const int st = r0.step ? r0.step : 1;
        const int lb0 = lbound(0), ub0 = lb0 + _dims[0] - 1;
        if (lo == sec_elided) lo = st < 0 ? ub0 : lb0;
        if (hi == sec_elided) hi = st < 0 ? lb0 : ub0;
        const int cnt = section_count(lo, hi, st);
        T* start = cnt > 0 ? (const_cast<T*>(_p) + _flat_off<0>(lo, rest...))
                           : const_cast<T*>(_p);
        return section_view_1d<T, R, false>(start, cnt, st);
    }

    template<typename... I,
             std::enable_if_t<(sizeof...(I) + 1 == R)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline))
    section_view_1d<T, R, true> slice(all_bound, I... rest) const noexcept {
        const int cnt = _dims[0];
        T* start = cnt > 0 ? (const_cast<T*>(_p) + _flat_off<0>(lbound(0), rest...))
                           : const_cast<T*>(_p);
        return section_view_1d<T, R, true>(start, cnt);
    }

    template<typename... Rs>
    auto slice(Rs... rs) const { return _as_arr().slice(rs...); }
    auto slice_stride(range r) { return _as_arr().slice_stride(r); }
    auto row(int i) { return _as_arr().row(i); }
    auto col(int j) { return _as_arr().col(j); }
    auto row(int i, range r) { return _as_arr().row(i, r); }
    auto col(int j, range r) { return _as_arr().col(j, r); }
    template<typename Tag, std::enable_if_t<_is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    auto row(int i, Tag t) { return _as_arr().row(i, t); }
    template<typename Tag, std::enable_if_t<_is_open_tag<std::decay_t<Tag>>::value, int> = 0>
    auto col(int j, Tag t) { return _as_arr().col(j, t); }

    // Whole-array assignment copies elements (never rebinds _p), matching Fortran
    // semantics and farrs_view; arr's view-path uses alias_load/alias_store.
    dyn_view(const dyn_view&) = default;
    dyn_view& operator=(const dyn_view& v) {
        if (static_cast<const void*>(this) == static_cast<const void*>(std::addressof(v))) return *this;
        _as_arr() = v.to_arr();
        return *this;
    }
    template<typename V, std::enable_if_t<!std::is_same_v<std::decay_t<V>, dyn_view>, int> = 0>
    dyn_view& operator=(const V& v) { _as_arr() = v; return *this; }
    template<typename V> dyn_view& operator+=(const V& v) { _as_arr() += v; return *this; }
    template<typename V> dyn_view& operator-=(const V& v) { _as_arr() -= v; return *this; }
    template<typename V> dyn_view& operator*=(const V& v) { _as_arr() *= v; return *this; }
    template<typename V> dyn_view& operator/=(const V& v) { _as_arr() /= v; return *this; }

    // Section notation (matching farrs_view / arr for 1D-5D + open tags)
#define F2C_DYN_SEC_R std::initializer_list<int>
#define F2C_DYN_SEC_I int
    static range _sec_arg(int v) { return range(v, v, 1, true); }
    static all_bound  _sec_arg(all_bound t)  { return t; }
    static upto_bound _sec_arg(upto_bound t) { return t; }
    static from_bound _sec_arg(from_bound t) { return t; }
    static range _sec_arg(F2C_DYN_SEC_R il) {
        auto it = il.begin();
        switch (il.size()) {
            case 0:  return range(1, 0);
            case 1:  return range(*it, *it);
            case 2:  return range(it[0], it[1]);
            default: return range(it[0], it[1], it[2]);
        }
    }
#define F2C_DYN_SEC_OP1(T1)                                                     \
    template<int _R = R, std::enable_if_t<_R == 1, int> = 0>                    \
    __attribute__((always_inline)) auto operator()(T1 x1) {                     \
        return this->slice(_sec_arg(x1)); }
#define F2C_DYN_SEC_OP4(T1, T2, T3, T4)                                         \
    template<int _R = R, std::enable_if_t<_R == 4, int> = 0>                    \
    __attribute__((always_inline)) auto operator()(T1 x1, T2 x2, T3 x3, T4 x4) { \
        if constexpr (std::is_same_v<T1, F2C_DYN_SEC_R>                         \
                      && std::is_same_v<T2, int> && std::is_same_v<T3, int>     \
                      && std::is_same_v<T4, int>) {                             \
            return this->slice(_sec_arg(x1), x2, x3, x4);                       \
        } else {                                                                \
            int _o[R], _s[R], _c[R], _e[R];                                     \
            _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3), _sec_arg(x4)); \
            return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e);      \
        } }
#define F2C_DYN_SEC_OP5(T1, T2, T3, T4, T5)                                     \
    template<int _R = R, std::enable_if_t<_R == 5, int> = 0>                    \
    __attribute__((always_inline)) auto operator()(T1 x1, T2 x2, T3 x3, T4 x4, T5 x5) { \
        if constexpr (std::is_same_v<T1, F2C_DYN_SEC_R>                         \
                      && std::is_same_v<T2, int> && std::is_same_v<T3, int>     \
                      && std::is_same_v<T4, int> && std::is_same_v<T5, int>) {  \
            return this->slice(_sec_arg(x1), x2, x3, x4, x5);                   \
        } else {                                                                \
            int _o[R], _s[R], _c[R], _e[R];                                     \
            _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3), _sec_arg(x4), _sec_arg(x5)); \
            return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e);      \
        } }
    F2C_DYN_SEC_OP1(F2C_DYN_SEC_R)
    template<int _R = R, std::enable_if_t<_R == 2, int> = 0>
    auto operator()(F2C_DYN_SEC_R x1, F2C_DYN_SEC_R x2) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    template<int _R = R, std::enable_if_t<_R == 2, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    __attribute__((always_inline)) auto operator()(F2C_DYN_SEC_R x1, A2 x2) {
        if constexpr (std::is_integral_v<std::decay_t<A2>>) {
            return this->slice(_sec_arg(x1), static_cast<int>(x2));
        } else {
            int _o[R], _s[R], _c[R], _e[R];
            _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2));
            return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e);
        } }
    template<int _R = R, std::enable_if_t<_R == 2, int> = 0,
             typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_DYN_SEC_R x2) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    template<int _R = R, std::enable_if_t<_R == 3, int> = 0>
    auto operator()(F2C_DYN_SEC_R x1, F2C_DYN_SEC_R x2, F2C_DYN_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(F2C_DYN_SEC_R x1, F2C_DYN_SEC_R x2, A3 x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(F2C_DYN_SEC_R x1, A2 x2, F2C_DYN_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    __attribute__((always_inline)) auto operator()(F2C_DYN_SEC_R x1, A2 x2, A3 x3) {
        if constexpr (std::is_integral_v<std::decay_t<A2>> && std::is_integral_v<std::decay_t<A3>>) {
            return this->slice(_sec_arg(x1), static_cast<int>(x2), static_cast<int>(x3));
        } else {
            int _o[R], _s[R], _c[R], _e[R];
            _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
            return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e);
        } }
    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0>
    auto operator()(A1 x1, F2C_DYN_SEC_R x2, F2C_DYN_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0,
             typename A3, std::enable_if_t<_is_sec_slot<std::decay_t<A3>>::value, int> = 0>
    auto operator()(A1 x1, F2C_DYN_SEC_R x2, A3 x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    template<int _R = R, std::enable_if_t<_R == 3, int> = 0,
             typename A1, std::enable_if_t<_is_sec_slot<std::decay_t<A1>>::value, int> = 0,
             typename A2, std::enable_if_t<_is_sec_slot<std::decay_t<A2>>::value, int> = 0>
    auto operator()(A1 x1, A2 x2, F2C_DYN_SEC_R x3) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(x1), _sec_arg(x2), _sec_arg(x3));
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e); }
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP4(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_R)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R, F2C_DYN_SEC_I)
    F2C_DYN_SEC_OP5(F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_I, F2C_DYN_SEC_R)
#undef F2C_DYN_SEC_R
#undef F2C_DYN_SEC_I
#undef F2C_DYN_SEC_OP1
#undef F2C_DYN_SEC_OP4
#undef F2C_DYN_SEC_OP5

    template<typename A0, typename... Rest,
             std::enable_if_t<(sizeof...(Rest) + 1 == R)
                 && std::is_same_v<std::decay_t<A0>, all_bound>
                 && (std::is_integral_v<std::decay_t<Rest>> && ...), int> = 0>
    __attribute__((always_inline)) section_view_1d<T, R, true> operator()(A0, Rest... rest) const noexcept {
        return this->slice(all_bound{}, static_cast<int>(rest)...);
    }

    template<typename... A,
             std::enable_if_t<(sizeof...(A) == R)
                 && (_is_sec_slot<std::decay_t<A>>::value && ...)
                 && (_is_open_tag<std::decay_t<A>>::value || ...)
                 && !_is_fast_col_all<std::decay_t<A>...>::value, int> = 0>
    auto operator()(A... a) {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_shape_of(), _o, _s, _c, _e, _sec_arg(a)...);
        return arrs_section<T, R>(const_cast<T*>(_p), _o, _s, _c, _e);
    }

    template<typename... A,
             std::enable_if_t<(sizeof...(A) >= 2) && (sizeof...(A) < R)
                 && (std::is_convertible_v<std::decay_t<A>, int> && ...), int> = 0>
    auto operator()(A... a) { return _as_arr().slice(a...); }

private:
    arr<T, R> _as_arr() const {
        if constexpr (OneBased) return arr<T, R>(const_cast<T*>(_p), _dims_array());
        else return arr<T, R>(const_cast<T*>(_p), _dims_array(), _lbs_array());
    }
};

template<typename T, int R, bool OneBased>
struct array_traits<dyn_view<T, R, OneBased>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = R;
    static constexpr int static_result_rank = R;
    static constexpr bool is_contiguous_static = true;
    static constexpr bool has_data = true;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const dyn_view<T, R, OneBased>&) { return R; }
    __attribute__((always_inline)) static std::size_t size(const dyn_view<T, R, OneBased>& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const dyn_view<T, R, OneBased>& a, int d) {
        return static_cast<std::ptrdiff_t>(a.extent(d));
    }
    static std::ptrdiff_t lbound(const dyn_view<T, R, OneBased>& a, int d) {
        return static_cast<std::ptrdiff_t>(a.lbound(d));
    }
    __attribute__((always_inline)) static bool runtime_contiguous(const dyn_view<T, R, OneBased>&) { return true; }
    __attribute__((always_inline)) static const T* data(const dyn_view<T, R, OneBased>& a) { return a.data(); }
    __attribute__((always_inline)) static T* data(dyn_view<T, R, OneBased>& a) { return a.data(); }
    static decltype(auto) flat_elem(const dyn_view<T, R, OneBased>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static decltype(auto) flat_elem_mut(dyn_view<T, R, OneBased>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<T, R> borrow_view(const dyn_view<T, R, OneBased>& a) { return a.to_arr(); }
    static arr<T, 1> copy_owned_flat(const dyn_view<T, R, OneBased>& a) {
        const int n = a.size() > 0 ? a.size() : 0;
        arr<T, 1> r(std::array<int, 1>{n});
        for (int i = 0; i < n; ++i) r.data()[i] = a.flat_elem(i);
        return r;
    }
};

// ── Materializing a COMPARISON operand at the pair's rank ───────────────
// A section's ``to_arr()`` is deliberately FLAT (rank one), because that is
// the shape an assignment wants; but a Fortran comparison is between two
// arrays of the SAME shape, and when both operands are rank-N the section's
// flat temporary matched no operator at all (measured: gap_dg_eof_6's
// ``transpose(res) /= tdat(1:np,:)``).  A section of an all-triplet
// subscript list has the parent's rank and can hand back that shape
// (``to_arr_ranked``), so the comparison materializes each operand at the
// OTHER's rank when the operand can state it.
template <typename V, typename = void>
struct _arr_member_rank : std::integral_constant<int, 1> {};
template <typename V>
struct _arr_member_rank<V, std::void_t<decltype(V::_f2c_rank)>>
    : std::integral_constant<int, (V::_f2c_rank > 0 ? V::_f2c_rank : 1)> {};

template <typename V>
struct _arr_rank_of
    : std::integral_constant<int, (f2c_result_rank_v<V> > 0
                                   ? f2c_result_rank_v<V>
                                   : _arr_member_rank<std::decay_t<V>>::value)> {};

template <typename V, typename = void>
struct _has_to_arr_ranked : std::false_type {};
template <typename V>
struct _has_to_arr_ranked<
    V, std::void_t<decltype(std::declval<const V&>().to_arr_ranked())>>
    : std::true_type {};

template <int Rank, typename V>
inline auto _cmp_operand(const V& v) {
    if constexpr (_has_to_arr_ranked<std::decay_t<V>>::value
                  && _arr_rank_of<std::decay_t<V>>::value == Rank)
        return v.to_arr_ranked();
    else
        return v.to_arr();
}

// The rank a comparison materializes BOTH operands at.
//
// ``to_arr_ranked`` exists on the operands whose rank is meaningful to them
// (a section keeps the parent's rank), but not on every operand, and a
// RANK-REDUCING section (``tmp(:, i)`` — a column, declared with the
// parent's ``_f2c_rank``) states the parent's rank even though the section
// it denotes is rank one.  Mixing the two made the call unsatisfiable: one
// side materialized at rank 2 and the other at rank 1, and no comparison
// overload takes that pair (measured: gap_dg_string_compare_2's
// ``exprs(:)(1:1) == 'a' != tmp(:,i)``).  The FLAT order is the ONE order
// every operand here shares (column-major element order), so it is the
// answer whenever the two sides do not agree on a rank — and Fortran
// requires the shapes to conform anyway.
template <typename A, typename B>
constexpr int _cmp_common_rank() {
    constexpr int ra = _arr_rank_of<std::decay_t<A>>::value;
    constexpr int rb = _arr_rank_of<std::decay_t<B>>::value;
    // A side WITHOUT ``to_arr_ranked`` is an owning/whole-array operand:
    // its ``to_arr()`` already returns an array of its own stated rank, so
    // it needs no ranked entry point.  Requiring BOTH sides to carry one
    // made a rank-3 section compared with a rank-3 array fall to the flat
    // order, where the two materializations disagree in rank and no
    // comparison overload exists (measured: gap_dg_eoshift_4's
    // ``c2(1:2*n1:2,:,:) /= c``).
    return (ra == rb) ? ra : 1;
}

// ── Element-wise operators over ANY array_traits operand ────────────
// Keyed on the closed array_traits<A> registry + to_arr() materialization,
// covering arr, farrs, farrs_view, section_view_1d, fortran_array,
// fortran_array::slice_view, part_ref_view, ptr_array, and fstrs_view
// through one dispatch layer (with lazy _ew_* trees claiming eligible pairs).
template<typename A>
inline constexpr bool _is_materializable_array_v =
    is_f2c_array_v<A> && _has_to_arr<std::decay_t<A>>::value;

template<typename A, typename B,
         std::enable_if_t<_is_materializable_array_v<A>
                          && _is_materializable_array_v<B>
                          && !_ew_pair_ok<A, B>::value, int> = 0>
inline auto operator+(const A& a, const B& b)
    -> decltype(_arr_ew_add(_cmp_operand<_cmp_common_rank<A, B>()>(a),
                            _cmp_operand<_cmp_common_rank<A, B>()>(b))) {
    constexpr int R = _cmp_common_rank<A, B>();
    return _arr_ew_add(_cmp_operand<R>(a), _cmp_operand<R>(b));
}
template<typename A, typename B,
         std::enable_if_t<_is_materializable_array_v<A>
                          && _is_materializable_array_v<B>
                          && !_ew_pair_ok<A, B>::value, int> = 0>
inline auto operator-(const A& a, const B& b)
    -> decltype(_arr_ew_sub(_cmp_operand<_cmp_common_rank<A, B>()>(a),
                            _cmp_operand<_cmp_common_rank<A, B>()>(b))) {
    constexpr int R = _cmp_common_rank<A, B>();
    return _arr_ew_sub(_cmp_operand<R>(a), _cmp_operand<R>(b));
}
template<typename T>
__attribute__((noinline))
inline arr<T, 2> _ptr2_sub_arr2_slow(const ptr_array<T, 2>& a, const arr<T, 2>& b) {
    return _arr_ew_sub(a.template to_arr_ranked<2>(), b);
}
template<typename T,
         std::enable_if_t<_is_array_elem_v<T> && !std::is_same_v<T, bool>
                          && !_ptr_runtime_char_v<T>, int> = 0>
inline arr<T, 2> operator-(const ptr_array<T, 2>& a, arr<T, 2>&& b) {
    const int n = b.capacity();
    if (!b._is_view() && b.elem_step() == 1 && a.data_ != nullptr
        && a.ndim_ == 2 && static_cast<std::size_t>(n) == a.size_) {
        const int e0 = a.ext_[0];
        const int e1 = a.ext_[1];
        const ptrdiff_t s0 = a.steps_[0] != 0
            ? static_cast<ptrdiff_t>(a.steps_[0])
            : static_cast<ptrdiff_t>(a.stride_);
        if (s0 == 1 && e0 == b.extent(0) && e1 == b.extent(1) && e0 > 0 && e1 > 0) {
            const ptrdiff_t s1 = a.steps_[1] != 0
                ? static_cast<ptrdiff_t>(a.steps_[1])
                : static_cast<ptrdiff_t>(e0) * static_cast<ptrdiff_t>(a.stride_);
            const ptrdiff_t span1 = static_cast<ptrdiff_t>(e1 - 1) * s1;
            const ptrdiff_t omin = span1 < 0 ? span1 : 0;
            const ptrdiff_t omax = (e0 - 1) + (span1 > 0 ? span1 : 0);
            T* bp = b.data();
            const std::uintptr_t alo = reinterpret_cast<std::uintptr_t>(a.data_ + omin);
            const std::uintptr_t ahi = reinterpret_cast<std::uintptr_t>(a.data_ + omax);
            const std::uintptr_t blo = reinterpret_cast<std::uintptr_t>(bp);
            const std::uintptr_t bhi = reinterpret_cast<std::uintptr_t>(bp + (n - 1));
            if (bhi < alo || ahi < blo) {
                T* __restrict rbp = bp;
                const T* __restrict abase = a.data_;
                for (int j = 0; j < e1; ++j) {
                    const T* __restrict ap = abase + static_cast<ptrdiff_t>(j) * s1;
                    for (int i = 0; i < e0; ++i) rbp[i] = ap[i] - rbp[i];
                    rbp += e0;
                }
                return std::move(b);
            }
        }
    }
    return _ptr2_sub_arr2_slow(a, b);
}
template<typename A, typename B,
         std::enable_if_t<_is_materializable_array_v<A>
                          && _is_materializable_array_v<B>
                          && !_ew_pair_ok<A, B>::value, int> = 0>
inline auto operator*(const A& a, const B& b)
    -> decltype(_arr_ew_mul(_cmp_operand<_cmp_common_rank<A, B>()>(a),
                            _cmp_operand<_cmp_common_rank<A, B>()>(b))) {
    constexpr int R = _cmp_common_rank<A, B>();
    return _arr_ew_mul(_cmp_operand<R>(a), _cmp_operand<R>(b));
}
template<typename A, typename B,
         std::enable_if_t<_is_materializable_array_v<A>
                          && _is_materializable_array_v<B>
                          && !_ew_pair_ok<A, B>::value, int> = 0>
inline auto operator/(const A& a, const B& b)
    -> decltype(_arr_ew_div(_cmp_operand<_cmp_common_rank<A, B>()>(a),
                            _cmp_operand<_cmp_common_rank<A, B>()>(b))) {
    constexpr int R = _cmp_common_rank<A, B>();
    return _arr_ew_div(_cmp_operand<R>(a), _cmp_operand<R>(b));
}

// Element-wise COMPARISON over any non-arr array_traits operand pair.
// Exact complement of F2C_EW_CMP_OP: excludes only pairs where at least one
// side is an _ew_* tree AND both sides are lazy _ew_operand_v (so non-_ew
// array_traits views like part_ref_view / ptr_array / slice_view<R>=2 paired
// with a lazy _ew_* expression like ``c * 2`` route cleanly here).
// Trailing decltype keeps invalid element orderings (e.g. COMPLEX <) cleanly
// SFINAE-rejected rather than hard-erroring in the body.
#define F2C_TRAITS_ARR_CMP_OP(OP)                                              \
    template<typename A, typename B,                                           \
             std::enable_if_t<_is_materializable_array_v<A>                    \
                              && _is_materializable_array_v<B>                 \
                              && !(_is_arr_type<std::decay_t<A>>::value        \
                                   && _is_arr_type<std::decay_t<B>>::value)    \
                              && !((_is_ew_expr<std::decay_t<A>>::value        \
                                    || _is_ew_expr<std::decay_t<B>>::value)    \
                                   && _ew_operand_v<A> && _ew_operand_v<B>),   \
                              int> = 0>                                        \
    inline auto operator OP(const A& a, const B& b)                            \
        -> decltype(_cmp_operand<_cmp_common_rank<A, B>()>(a)                  \
                    OP _cmp_operand<_cmp_common_rank<A, B>()>(b)) {            \
        constexpr int _R = _cmp_common_rank<A, B>();                           \
        return _cmp_operand<_R>(a) OP _cmp_operand<_R>(b);                     \
    }
F2C_TRAITS_ARR_CMP_OP(==)
F2C_TRAITS_ARR_CMP_OP(!=)
F2C_TRAITS_ARR_CMP_OP(<)
F2C_TRAITS_ARR_CMP_OP(<=)
F2C_TRAITS_ARR_CMP_OP(>)
F2C_TRAITS_ARR_CMP_OP(>=)
#undef F2C_TRAITS_ARR_CMP_OP

// Only operands participating in lazy ``_ew_*`` expressions are excluded from
// the eager ``array_traits`` scalar/unary operators below.
template<typename V>
inline constexpr bool _is_arrs_section_v = _ew_operand_v<V>;

template<typename A,
         std::enable_if_t<_is_materializable_array_v<A>
                          && !_is_arrs_section_v<std::decay_t<A>>
                          && !_is_arr_type<std::decay_t<A>>::value
                          && detail::_is_fortran_numeric_v<f2c_elem_t<A>>,
                          int> = 0>
inline auto operator-(const A& a) { return _arr_ew_neg(a.to_arr()); }

template<typename A, typename S, typename Enable = void>
struct _to_arr_scalar_ok : std::false_type {};
template<typename A, typename S>
struct _to_arr_scalar_ok<
    A, S,
    std::enable_if_t<_is_materializable_array_v<A>
                     && !_is_arrs_section_v<std::decay_t<A>>
                     && !_is_arr_type<std::decay_t<A>>::value>>
    : std::bool_constant<
          has_fortran_common_type_v<f2c_elem_t<A>, typename detail::unwrap_common_ref<std::decay_t<S>>::type>
          && (std::is_arithmetic_v<typename detail::unwrap_common_ref<std::decay_t<S>>::type>
              || detail::_is_fortran_complex_v<typename detail::unwrap_common_ref<std::decay_t<S>>::type>)> {};

template<typename A, typename S, std::enable_if_t<_to_arr_scalar_ok<A, S>::value, int> = 0>
inline auto operator*(const A& a, S s) {
    using U = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return a.to_arr() * static_cast<U>(s);
}
template<typename A, typename S, std::enable_if_t<_to_arr_scalar_ok<A, S>::value, int> = 0>
inline auto operator+(const A& a, S s) {
    using U = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return a.to_arr() + static_cast<U>(s);
}
template<typename A, typename S, std::enable_if_t<_to_arr_scalar_ok<A, S>::value, int> = 0>
inline auto operator-(const A& a, S s) {
    using U = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return a.to_arr() - static_cast<U>(s);
}
template<typename A, typename S, std::enable_if_t<_to_arr_scalar_ok<A, S>::value, int> = 0>
inline auto operator/(const A& a, S s) {
    using U = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return a.to_arr() / static_cast<U>(s);
}
template<typename A, typename S, std::enable_if_t<_to_arr_scalar_ok<A, S>::value, int> = 0>
inline auto operator*(S s, const A& a) {
    using U = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return static_cast<U>(s) * a.to_arr();
}
template<typename A, typename S, std::enable_if_t<_to_arr_scalar_ok<A, S>::value, int> = 0>
inline auto operator+(S s, const A& a) {
    using U = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return static_cast<U>(s) + a.to_arr();
}

#define F2C_ARR_EW_SCALAR_FIRST(NAME, OP)                                     \
    template<typename T, int N, typename S,                                   \
             std::enable_if_t<has_fortran_common_type_v<T, S>                 \
                              && (std::is_arithmetic_v<std::decay_t<S>>       \
                                  || detail::_is_fortran_complex_v<S>), int> = 0> \
    inline arr<fortran_common_type_t<T, S>, N> NAME(S s, const arr<T, N>& a) {\
        using R = fortran_common_type_t<T, S>;                                \
        arr<R, N> r(typename arr<R, N>::_uninit_tag{}, a.dims());             \
        const int n = a.capacity();                                           \
        const int as = a.elem_step();                                         \
        const R sv = static_cast<R>(s);                                       \
        const T* ap = a.data();                                               \
        R* __restrict rp = r.data();                                          \
        if (as == 1) {                                                        \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = static_cast<R>(sv OP static_cast<R>(ap[i]));          \
        } else {                                                              \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = static_cast<R>(sv OP static_cast<R>(ap[i * as]));     \
        }                                                                     \
        return r;                                                             \
    }
F2C_ARR_EW_SCALAR_FIRST(_arr_ew_rsub, -)
F2C_ARR_EW_SCALAR_FIRST(_arr_ew_rdiv, /)
#undef F2C_ARR_EW_SCALAR_FIRST

template<typename A, typename S, std::enable_if_t<_to_arr_scalar_ok<A, S>::value, int> = 0>
inline auto operator-(S s, const A& a) { return _arr_ew_rsub(s, a.to_arr()); }
template<typename A, typename S, std::enable_if_t<_to_arr_scalar_ok<A, S>::value, int> = 0>
inline auto operator/(S s, const A& a) { return _arr_ew_rdiv(s, a.to_arr()); }

template<typename T> struct common_ref;
template<typename T> struct _arr_is_common_ref : std::false_type {};
template<typename T> struct _arr_is_common_ref<common_ref<T>> : std::true_type {};

// Non-arr array_traits scalar concatenation (e.g. fstrs_view + "abc")
template<typename A, typename S,
         std::enable_if_t<_is_materializable_array_v<A>
                          && !_is_arr_type<std::decay_t<A>>::value
                          && !detail::_is_fortran_numeric_v<f2c_elem_t<A>>
                          && !is_f2c_array_v<S>
                          && !_has_to_arr<std::decay_t<S>>::value
                          && !_arr_is_common_ref<std::decay_t<S>>::value
                          && std::is_convertible_v<
                                 decltype(std::declval<const f2c_elem_t<A>&>()
                                          + std::declval<const S&>()),
                                 std::string>, int> = 0>
inline auto operator+(const A& a, const S& s) { return a.to_arr() + s; }
template<typename S, typename A,
         std::enable_if_t<_is_materializable_array_v<A>
                          && !_is_arr_type<std::decay_t<A>>::value
                          && !detail::_is_fortran_numeric_v<f2c_elem_t<A>>
                          && !is_f2c_array_v<S>
                          && !_has_to_arr<std::decay_t<S>>::value
                          && !_arr_is_common_ref<std::decay_t<S>>::value
                          && std::is_convertible_v<
                                 decltype(std::declval<const S&>()
                                          + std::declval<const f2c_elem_t<A>&>()),
                                 std::string>, int> = 0>
inline auto operator+(const S& s, const A& a) { return s + a.to_arr(); }

// ── Scalar COMPARISON over any non-arr array_traits operand ───────────
// Single unified family for ==, !=, <, <=, >, >= across section_view_1d,
// fortran_array, fortran_array::slice_view, part_ref_view, ptr_array, farrs,
// farrs_view, arrs_section, and fstrs_view.  Accepts S by const& so string
// literals keep their array bound.  Excludes common_ref/scalar_ptr on ==/!=
// (and char common_ref/scalar_ptr on ordering) so their unwrapping operators
// stay unambiguous, without eagerly instantiating char_scalar_traits on
// non-wrapped types before fortran_string.h is included.
template<typename S, bool IsEq>
struct _is_wrapped_cmp_scalar : std::false_type {};
template<typename T>
struct _is_wrapped_cmp_scalar<common_ref<T>, true> : std::true_type {};
template<typename T>
struct _is_wrapped_cmp_scalar<scalar_ptr<T>, true> : std::true_type {};
template<typename T>
struct _is_wrapped_cmp_scalar<common_ref<T>, false> : is_f2c_char_scalar<T> {};
template<typename T>
struct _is_wrapped_cmp_scalar<scalar_ptr<T>, false> : is_f2c_char_scalar<T> {};

template<typename S, bool IsEq>
inline constexpr bool _is_wrapped_cmp_scalar_v =
    _is_wrapped_cmp_scalar<std::decay_t<S>, IsEq>::value;

#define F2C_TRAITS_CMP_SCALAR(OP, IS_EQ)                                      \
    template<typename A, typename S,                                          \
             std::enable_if_t<_is_materializable_array_v<A>                   \
                              && !_is_arr_type<std::decay_t<A>>::value        \
                              && !(_is_ew_expr<std::decay_t<A>>::value        \
                                   && (std::is_arithmetic_v<std::decay_t<S>>  \
                                       || detail::_is_fortran_complex_v<S>))  \
                              && !is_f2c_array_v<S>                           \
                              && !_has_to_arr<std::decay_t<S>>::value         \
                              && !_is_wrapped_cmp_scalar_v<S, IS_EQ>,         \
                              int> = 0>                                       \
    inline auto operator OP(const A& a, const S& s)                           \
        -> decltype(a.to_arr() OP s) {                                        \
        return a.to_arr() OP s;                                               \
    }                                                                         \
    template<typename S, typename A,                                          \
             std::enable_if_t<_is_materializable_array_v<A>                   \
                              && !_is_arr_type<std::decay_t<A>>::value        \
                              && !(_is_ew_expr<std::decay_t<A>>::value        \
                                   && (std::is_arithmetic_v<std::decay_t<S>>  \
                                       || detail::_is_fortran_complex_v<S>))  \
                              && !is_f2c_array_v<S>                           \
                              && !_has_to_arr<std::decay_t<S>>::value         \
                              && !_is_wrapped_cmp_scalar_v<S, IS_EQ>,         \
                              int> = 0>                                       \
    inline auto operator OP(const S& s, const A& a)                           \
        -> decltype(s OP a.to_arr()) {                                        \
        return s OP a.to_arr();                                               \
    }
F2C_TRAITS_CMP_SCALAR(==, true)
F2C_TRAITS_CMP_SCALAR(!=, true)
F2C_TRAITS_CMP_SCALAR(<,  false)
F2C_TRAITS_CMP_SCALAR(<=, false)
F2C_TRAITS_CMP_SCALAR(>,  false)
F2C_TRAITS_CMP_SCALAR(>=, false)
#undef F2C_TRAITS_CMP_SCALAR

// ── Binary operators for arr<T,N> (return new owning arr) ────
// Plain element loops.  An operand may be an owning arr or a view; both expose
// the same data()/capacity(), so one loop serves both — which is what the
// former mapped-expression wrapper was for, minus the intermediate object.
// Only defined for element types the arithmetic means something for.
#define F2C_ARR_EW_BINOP(NAME, OP)                                            \
    template<typename T, int N, int M,                                       \
             std::enable_if_t<_is_array_elem_v<T>, int> = 0>                  \
    inline auto NAME(const arr<T,N>& a, const arr<T,M>& b) {                  \
        constexpr int OutR = (N == 1 && M > 1) ? M : N;                       \
        arr<T,OutR> r = [&]() {                                               \
            if constexpr (N == 1 && M > 1)                                    \
                return arr<T,OutR>(typename arr<T,OutR>::_uninit_tag{}, b.dims()); \
            else                                                              \
                return arr<T,OutR>(typename arr<T,OutR>::_uninit_tag{}, a.dims()); \
        }();                                                                  \
        const int n = a.capacity();                                           \
        const int as = a.elem_step();                                         \
        const int bs = b.elem_step();                                         \
        T* __restrict rp = r.data();                                          \
        if (as == 1 && bs == 1) {                                             \
            const T* __restrict ap = a.data();                                \
            const T* __restrict bp = b.data();                                \
            for (int i = 0; i < n; ++i) rp[i] = ap[i] OP bp[i];               \
        } else {                                                              \
            const T* ap = a.data();                                           \
            const T* bp = b.data();                                           \
            for (int i = 0; i < n; ++i) rp[i] = ap[i * as] OP bp[i * bs];     \
        }                                                                     \
        return r;                                                             \
    }
F2C_ARR_EW_BINOP(_arr_ew_add, +)
F2C_ARR_EW_BINOP(_arr_ew_sub, -)
F2C_ARR_EW_BINOP(_arr_ew_mul, *)
F2C_ARR_EW_BINOP(_arr_ew_div, /)
#undef F2C_ARR_EW_BINOP

// ── Binary operators between arrays of DIFFERENT element types ──
// Element type follows exact Fortran F2018 10.1.5.2.1 Table 10.2 promotion
// (f2c::fortran_common_type_t<T, U>, never std::common_type_t).
#define F2C_ARR_EW_MIXED_BINOP(NAME, OP)                                      \
    template<typename T, typename U, int N, int M,                            \
             std::enable_if_t<has_fortran_common_type_v<T, U>                 \
                              && !std::is_same_v<T, U>, int> = 0>             \
    inline auto NAME(const arr<T,N>& a,                                       \
                     const arr<U,M>& b) {                                     \
        using R = fortran_common_type_t<T, U>;                                \
        constexpr int OutR = (N == 1 && M > 1) ? M : N;                       \
        arr<R,OutR> r = [&]() {                                               \
            if constexpr (N == 1 && M > 1)                                    \
                return arr<R,OutR>(typename arr<R,OutR>::_uninit_tag{}, b.dims()); \
            else                                                              \
                return arr<R,OutR>(typename arr<R,OutR>::_uninit_tag{}, a.dims()); \
        }();                                                                  \
        const int n = a.capacity();                                           \
        const int as = a.elem_step();                                         \
        const int bs = b.elem_step();                                         \
        R* __restrict rp = r.data();                                          \
        if (as == 1 && bs == 1) {                                             \
            const T* __restrict ap = a.data();                                \
            const U* __restrict bp = b.data();                                \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = static_cast<R>(static_cast<R>(ap[i]) OP static_cast<R>(bp[i])); \
        } else {                                                              \
            const T* ap = a.data();                                           \
            const U* bp = b.data();                                           \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = static_cast<R>(static_cast<R>(ap[i * as]) OP static_cast<R>(bp[i * bs])); \
        }                                                                     \
        return r;                                                             \
    }
F2C_ARR_EW_MIXED_BINOP(_arr_ew_add, +)
F2C_ARR_EW_MIXED_BINOP(_arr_ew_sub, -)
F2C_ARR_EW_MIXED_BINOP(_arr_ew_mul, *)
F2C_ARR_EW_MIXED_BINOP(_arr_ew_div, /)
#undef F2C_ARR_EW_MIXED_BINOP

template<typename T, typename U, int N, int M,
         std::enable_if_t<(!_is_array_elem_v<T> || !_is_array_elem_v<U>)
                          && std::is_convertible_v<
                                 decltype(std::declval<const T&>() + std::declval<const U&>()),
                                 std::string>,
                          int> = 0>
inline arr<std::string, N> _arr_ew_add(const arr<T, N>& a, const arr<U, M>& b) {
    arr<std::string, N> r(a.dims());
    const int n = a.capacity();
    const T* __restrict ap = a.data();
    const U* __restrict bp = b.data();
    std::string* __restrict rp = r.data();
    for (int i = 0; i < n; ++i) rp[i] = std::string(ap[i] + bp[i]);
    return r;
}

template<typename T, int N, typename S,
         std::enable_if_t<!_is_array_elem_v<T>
                          && !_has_to_arr<std::decay_t<S>>::value
                          && std::is_convertible_v<
                                 decltype(std::declval<const T&>() + std::declval<const S&>()),
                                 std::string>,
                          int> = 0>
inline arr<std::string, N> operator+(const arr<T, N>& a, const S& s) {
    arr<std::string, N> r(a.dims());
    const int n = a.capacity();
    const T* __restrict ap = a.data();
    std::string* __restrict rp = r.data();
    for (int i = 0; i < n; ++i) rp[i] = std::string(ap[i] + s);
    return r;
}

template<typename S, typename T, int N,
         std::enable_if_t<!_is_array_elem_v<T>
                          && !_has_to_arr<std::decay_t<S>>::value
                          && std::is_convertible_v<
                                 decltype(std::declval<const S&>() + std::declval<const T&>()),
                                 std::string>,
                          int> = 0>
inline arr<std::string, N> operator+(const S& s, const arr<T, N>& a) {
    arr<std::string, N> r(a.dims());
    const int n = a.capacity();
    const T* __restrict ap = a.data();
    std::string* __restrict rp = r.data();
    for (int i = 0; i < n; ++i) rp[i] = std::string(s + ap[i]);
    return r;
}

template<typename T, int N, std::enable_if_t<_is_array_elem_v<T>, int> = 0>
inline arr<T,N> _arr_ew_neg(const arr<T,N>& a) {
    arr<T,N> r(typename arr<T,N>::_uninit_tag{}, a.dims());
    const int n = a.capacity();
    const T* __restrict ap = a.data();
    T* __restrict rp = r.data();
    for (int i = 0; i < n; ++i) rp[i] = -ap[i];
    return r;
}

// Non-lazy arr<T, N> scalar operators (e.g. arr<bool, N>), using
// f2c::fortran_common_type_t<T, S> (all numeric arr<T, N> route via _ew_*).
#define F2C_ARR_SCALAR_OP(OP)                                                 \
    template<typename T, int N, typename S,                                   \
             std::enable_if_t<_is_array_elem_v<T>                             \
                 && !_is_ew_elem_v<T>                                         \
                 && has_fortran_common_type_v<T, S>, int> = 0>                \
    inline arr<fortran_common_type_t<T, S>, N> operator OP(                   \
            const arr<T,N>& a, S s) {                                         \
        using R = fortran_common_type_t<T, S>;                                \
        arr<R,N> r(typename arr<R,N>::_uninit_tag{}, a.dims());               \
        const R sv = static_cast<R>(s);                                       \
        const int n = a.capacity();                                           \
        const int as = a.elem_step();                                         \
        const T* ap = a.data();                                               \
        R* __restrict rp = r.data();                                          \
        if (as == 1) {                                                        \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = static_cast<R>(static_cast<R>(ap[i]) OP sv);          \
        } else {                                                              \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = static_cast<R>(static_cast<R>(ap[i * as]) OP sv);     \
        }                                                                     \
        return r;                                                             \
    }                                                                         \
    template<typename T, int N, typename S,                                   \
             std::enable_if_t<_is_array_elem_v<T>                             \
                 && !_is_ew_elem_v<T>                                         \
                 && has_fortran_common_type_v<T, S>, int> = 0>                \
    inline arr<fortran_common_type_t<T, S>, N> operator OP(                   \
            S s, const arr<T,N>& a) {                                         \
        using R = fortran_common_type_t<T, S>;                                \
        arr<R,N> r(typename arr<R,N>::_uninit_tag{}, a.dims());               \
        const R sv = static_cast<R>(s);                                       \
        const int n = a.capacity();                                           \
        const int as = a.elem_step();                                         \
        const T* ap = a.data();                                               \
        R* __restrict rp = r.data();                                          \
        if (as == 1) {                                                        \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = static_cast<R>(sv OP static_cast<R>(ap[i]));          \
        } else {                                                              \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = static_cast<R>(sv OP static_cast<R>(ap[i * as]));     \
        }                                                                     \
        return r;                                                             \
    }
F2C_ARR_SCALAR_OP(+)
F2C_ARR_SCALAR_OP(-)
F2C_ARR_SCALAR_OP(*)
F2C_ARR_SCALAR_OP(/)
#undef F2C_ARR_SCALAR_OP

// ── Element-wise comparison operators on arr<T, N> ──────────────────
// Unified across same/mixed element types, same/different ranks, strided views,
// and exact Fortran numeric promotion (fortran_common_type_t<T, U>).
// COMPLEX ordering (<, <=, >, >=) is explicitly SFINAE-excluded per F2018.
template<typename T, typename U, typename = void>
struct _is_cross_comparable : std::false_type {};
template<typename T, typename U>
struct _is_cross_comparable<
    T, U, std::void_t<decltype(std::declval<const T&>()
                               == std::declval<const U&>())>>
    : std::true_type {};
template<typename T, typename U>
inline constexpr bool _is_cross_comparable_v = _is_cross_comparable<T, U>::value;

template<typename T, typename U, typename = void>
struct _is_cross_ordered : std::false_type {};
template<typename T, typename U>
struct _is_cross_ordered<
    T, U, std::void_t<decltype(std::declval<const T&>()
                               < std::declval<const U&>())>>
    : std::true_type {};
template<typename T, typename U>
inline constexpr bool _is_cross_ordered_v = _is_cross_ordered<T, U>::value;

template<typename T, typename U>
inline constexpr bool _is_ordered_pair_v =
    !detail::_is_fortran_complex_v<T>
    && !detail::_is_fortran_complex_v<U>
    && (has_fortran_common_type_v<T, U> || _is_cross_ordered_v<T, U>);

template<typename T, typename U>
inline constexpr bool _is_eq_pair_v =
    has_fortran_common_type_v<T, U> || _is_cross_comparable_v<T, U>;

#define F2C_ARR_REL_OP(OP)                                                    \
    template<typename T, typename U, int N, int M,                            \
             std::enable_if_t<_is_ordered_pair_v<T, U>, int> = 0>             \
    inline arr<f2c_l4, N> operator OP(const arr<T,N>& a, const arr<U,M>& b) { \
        arr<f2c_l4, N> r(a.dims());                                           \
        const int na = a.capacity();                                          \
        const int nb = b.capacity();                                          \
        const int n = na < nb ? na : nb;                                      \
        const int as = a.elem_step();                                         \
        const int bs = b.elem_step();                                         \
        const T* ap = a.data();                                               \
        const U* bp = b.data();                                               \
        f2c_l4* __restrict rp = r.data();                                     \
        if constexpr (has_fortran_common_type_v<T, U>) {                      \
            using R = fortran_common_type_t<T, U>;                            \
            if (as == 1 && bs == 1) {                                         \
                for (int i = 0; i < na; ++i)                                  \
                    rp[i] = f2c_l4((i < n                                     \
                        && static_cast<R>(ap[i]) OP static_cast<R>(bp[i]))    \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
            } else {                                                          \
                for (int i = 0; i < na; ++i)                                  \
                    rp[i] = f2c_l4((i < n                                     \
                        && static_cast<R>(ap[i * as]) OP static_cast<R>(bp[i * bs])) \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
            }                                                                 \
        } else {                                                              \
            if (as == 1 && bs == 1) {                                         \
                for (int i = 0; i < na; ++i)                                  \
                    rp[i] = f2c_l4((i < n && (ap[i] OP bp[i]))                \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
            } else {                                                          \
                for (int i = 0; i < na; ++i)                                  \
                    rp[i] = f2c_l4((i < n && (ap[i * as] OP bp[i * bs]))      \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
            }                                                                 \
        }                                                                     \
        return r;                                                             \
    }
F2C_ARR_REL_OP(>)
F2C_ARR_REL_OP(<)
F2C_ARR_REL_OP(>=)
F2C_ARR_REL_OP(<=)
#undef F2C_ARR_REL_OP

#define F2C_ARR_EQ_OP(OP)                                                     \
    template<typename T, typename U, int N, int M,                            \
             std::enable_if_t<_is_eq_pair_v<T, U>, int> = 0>                  \
    inline arr<f2c_l4, N> operator OP(const arr<T,N>& a, const arr<U,M>& b) { \
        arr<f2c_l4, N> r(a.dims());                                           \
        const int na = a.capacity();                                          \
        const int nb = b.capacity();                                          \
        const int n = na < nb ? na : nb;                                      \
        const int as = a.elem_step();                                         \
        const int bs = b.elem_step();                                         \
        const T* ap = a.data();                                               \
        const U* bp = b.data();                                               \
        f2c_l4* __restrict rp = r.data();                                     \
        if constexpr (has_fortran_common_type_v<T, U>) {                      \
            using R = fortran_common_type_t<T, U>;                            \
            if (as == 1 && bs == 1) {                                         \
                for (int i = 0; i < na; ++i)                                  \
                    rp[i] = f2c_l4((i < n                                     \
                        && static_cast<R>(ap[i]) OP static_cast<R>(bp[i]))    \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
            } else {                                                          \
                for (int i = 0; i < na; ++i)                                  \
                    rp[i] = f2c_l4((i < n                                     \
                        && static_cast<R>(ap[i * as]) OP static_cast<R>(bp[i * bs])) \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
            }                                                                 \
        } else {                                                              \
            if (as == 1 && bs == 1) {                                         \
                for (int i = 0; i < na; ++i)                                  \
                    rp[i] = f2c_l4((i < n && (ap[i] OP bp[i]))                \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
            } else {                                                          \
                for (int i = 0; i < na; ++i)                                  \
                    rp[i] = f2c_l4((i < n && (ap[i * as] OP bp[i * bs]))      \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
            }                                                                 \
        }                                                                     \
        return r;                                                             \
    }
F2C_ARR_EQ_OP(==)
F2C_ARR_EQ_OP(!=)
#undef F2C_ARR_EQ_OP

// ── LOGICAL .AND. / .OR. over arrays (F2018 10.1.5.2.2) ─────────────────
template <typename T>
inline constexpr bool _is_logical_array_elem_v =
    is_f2c_logical<std::remove_cv_t<T>>::value ||
    std::is_same_v<std::remove_cv_t<T>, f2c_l1> ||
    std::is_same_v<std::remove_cv_t<T>, f2c_l2>;

#define F2C_ARR_LOGICAL_OP(OP)                                                \
    template<typename T, typename U, int N, int M,                            \
             std::enable_if_t<_is_logical_array_elem_v<T>                     \
                              && _is_logical_array_elem_v<U>, int> = 0>       \
    inline arr<f2c_l4, N> operator OP(const arr<T,N>& a, const arr<U,M>& b) { \
        arr<f2c_l4, N> r(a.dims());                                           \
        const int na = a.capacity();                                          \
        const int nb = b.capacity();                                          \
        const int n = na < nb ? na : nb;                                      \
        const int as = a.elem_step();                                         \
        const int bs = b.elem_step();                                         \
        const T* ap = a.data();                                               \
        const U* bp = b.data();                                               \
        f2c_l4* __restrict rp = r.data();                                     \
        if (as == 1 && bs == 1) {                                             \
            for (int i = 0; i < na; ++i)                                      \
                rp[i] = f2c_l4(                                               \
                    (i < n && (static_cast<bool>(ap[i]) OP                    \
                        static_cast<bool>(bp[i])))                            \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
        } else {                                                              \
            for (int i = 0; i < na; ++i)                                      \
                rp[i] = f2c_l4(                                               \
                    (i < n && (static_cast<bool>(ap[i * as]) OP               \
                        static_cast<bool>(bp[i * bs])))                       \
                        ? F2C_LOGICAL_TRUE_4 : 0);                            \
        }                                                                     \
        return r;                                                             \
    }
F2C_ARR_LOGICAL_OP(&&)
F2C_ARR_LOGICAL_OP(||)
#undef F2C_ARR_LOGICAL_OP

// Unified elemental LOGICAL .AND. / .OR. over any non-arr array_traits pair
// (section_view_1d, fortran_array, fortran_array::slice_view, part_ref_view,
// ptr_array, farrs, farrs_view, arrs_section, _ew_map).
#define F2C_ARR_EW_LOGICAL_OP(OP)                                             \
    template<typename A, typename B,                                          \
             std::enable_if_t<_is_materializable_array_v<A>                   \
                              && _is_materializable_array_v<B>                \
                              && !(_is_arr_type<std::decay_t<A>>::value       \
                                   && _is_arr_type<std::decay_t<B>>::value)   \
                              && _is_logical_array_elem_v<f2c_elem_t<A>>      \
                              && _is_logical_array_elem_v<f2c_elem_t<B>>,     \
                              int> = 0>                                       \
    inline auto operator OP(const A& a, const B& b) {                         \
        constexpr int _R = _cmp_common_rank<A, B>();                          \
        return _cmp_operand<_R>(a) OP _cmp_operand<_R>(b);                    \
    }
F2C_ARR_EW_LOGICAL_OP(&&)
F2C_ARR_EW_LOGICAL_OP(||)
#undef F2C_ARR_EW_LOGICAL_OP

// ── LOGICAL .AND. / .OR. between an array and a scalar (F2018 10.1.5.1, 10.1.5.4) ──
template <typename S>
inline constexpr bool _is_logical_scalar_v =
    !is_f2c_array_v<S> && !_has_to_arr<std::decay_t<S>>::value &&
    std::is_constructible_v<bool, const std::decay_t<S>&>;

#define F2C_ARR_LOGICAL_SCALAR_OP(OP)                                         \
    template<typename T, int N, typename S,                                   \
             std::enable_if_t<_is_logical_array_elem_v<T>                     \
                              && _is_logical_scalar_v<S>, int> = 0>           \
    inline arr<f2c_l4, N> operator OP(const arr<T,N>& a, const S& s) {        \
        arr<f2c_l4, N> r(a.dims());                                           \
        const int n = a.capacity();                                           \
        const int as = a.elem_step();                                         \
        const bool sv = static_cast<bool>(s);                                 \
        const T* ap = a.data();                                               \
        f2c_l4* __restrict rp = r.data();                                     \
        if (as == 1) {                                                        \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = f2c_l4((static_cast<bool>(ap[i]) OP sv)               \
                                   ? F2C_LOGICAL_TRUE_4 : 0);                 \
        } else {                                                              \
            for (int i = 0; i < n; ++i)                                       \
                rp[i] = f2c_l4((static_cast<bool>(ap[i * as]) OP sv)          \
                                   ? F2C_LOGICAL_TRUE_4 : 0);                 \
        }                                                                     \
        return r;                                                             \
    }                                                                         \
    template<typename T, int N, typename S,                                   \
             std::enable_if_t<_is_logical_array_elem_v<T>                     \
                              && _is_logical_scalar_v<S>, int> = 0>           \
    inline arr<f2c_l4, N> operator OP(const S& s, const arr<T,N>& a) {        \
        return a OP s;                                                        \
    }
F2C_ARR_LOGICAL_SCALAR_OP(&&)
F2C_ARR_LOGICAL_SCALAR_OP(||)
#undef F2C_ARR_LOGICAL_SCALAR_OP

#define F2C_ARR_EW_LOGICAL_SCALAR_OP(OP)                                      \
    template<typename A, typename S,                                          \
             std::enable_if_t<_is_materializable_array_v<A>                   \
                              && !_is_arr_type<std::decay_t<A>>::value        \
                              && _is_logical_array_elem_v<f2c_elem_t<A>>      \
                              && _is_logical_scalar_v<S>,                     \
                              int> = 0>                                       \
    inline auto operator OP(const A& a, const S& s) {                         \
        return a.to_arr() OP s;                                               \
    }                                                                         \
    template<typename A, typename S,                                          \
             std::enable_if_t<_is_materializable_array_v<A>                   \
                              && !_is_arr_type<std::decay_t<A>>::value        \
                              && _is_logical_array_elem_v<f2c_elem_t<A>>      \
                              && _is_logical_scalar_v<S>,                     \
                              int> = 0>                                       \
    inline auto operator OP(const S& s, const A& a) {                         \
        return s OP a.to_arr();                                               \
    }
F2C_ARR_EW_LOGICAL_SCALAR_OP(&&)
F2C_ARR_EW_LOGICAL_SCALAR_OP(||)
#undef F2C_ARR_EW_LOGICAL_SCALAR_OP

// ── Scalar comparison on arr<T, N> (both directions, Fortran promotion) ──
// Numeric pairs promote BOTH operands to fortran_common_type_t<T, S> so e.g.
// ``arr<int> < 2.5`` compares in double instead of truncating 2.5 to int(2).
// COMPLEX ordering (<, <=, >, >=) is SFINAE-excluded; COMPLEX ==/!= promotes
// via fortran_common_type_t (e.g. c8 == r8 promotes to c16).  Non-numeric
// pairs (CHARACTER, LOGICAL, etc.) accept S by const& so string literals keep
// their compile-time array length N - 1.
#define F2C_ARR_SCALAR_EQ_OP(OP)                                              \
    template<typename T, int N, typename S,                                   \
             std::enable_if_t<!is_f2c_array_v<S>                              \
                              && !_has_to_arr<std::decay_t<S>>::value         \
                              && !_is_wrapped_cmp_scalar_v<S, true>           \
                              && _is_eq_pair_v<T, S>, int> = 0>               \
    inline arr<f2c_l4, N> operator OP(const arr<T,N>& a, const S& s) {        \
        arr<f2c_l4, N> r(a.dims());                                           \
        const int n = a.capacity();                                           \
        const int as = a.elem_step();                                         \
        const T* ap = a.data();                                               \
        f2c_l4* __restrict rp = r.data();                                     \
        if constexpr (has_fortran_common_type_v<T, S>) {                      \
            using R = fortran_common_type_t<T, S>;                            \
            const R sv = static_cast<R>(s);                                   \
            if (as == 1) {                                                    \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((static_cast<R>(ap[i]) OP sv)              \
                                       ? F2C_LOGICAL_TRUE_4 : 0);             \
            } else {                                                          \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((static_cast<R>(ap[i * as]) OP sv)         \
                                       ? F2C_LOGICAL_TRUE_4 : 0);             \
            }                                                                 \
        } else {                                                              \
            if (as == 1) {                                                    \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((ap[i] OP s) ? F2C_LOGICAL_TRUE_4 : 0);    \
            } else {                                                          \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((ap[i * as] OP s)                          \
                                       ? F2C_LOGICAL_TRUE_4 : 0);             \
            }                                                                 \
        }                                                                     \
        return r;                                                             \
    }                                                                         \
    template<typename S, typename T, int N,                                   \
             std::enable_if_t<!is_f2c_array_v<S>                              \
                              && !_has_to_arr<std::decay_t<S>>::value         \
                              && !_is_wrapped_cmp_scalar_v<S, true>           \
                              && _is_eq_pair_v<S, T>, int> = 0>               \
    inline arr<f2c_l4, N> operator OP(const S& s, const arr<T,N>& a) {        \
        return a OP s;                                                        \
    }
F2C_ARR_SCALAR_EQ_OP(==)
F2C_ARR_SCALAR_EQ_OP(!=)
#undef F2C_ARR_SCALAR_EQ_OP

#define F2C_ARR_SCALAR_REL_OP(OP)                                             \
    template<typename T, int N, typename S,                                   \
             std::enable_if_t<!is_f2c_array_v<S>                              \
                              && !_has_to_arr<std::decay_t<S>>::value         \
                              && !_is_wrapped_cmp_scalar_v<S, false>          \
                              && _is_ordered_pair_v<T, S>, int> = 0>          \
    inline arr<f2c_l4, N> operator OP(const arr<T,N>& a, const S& s) {        \
        arr<f2c_l4, N> r(a.dims());                                           \
        const int n = a.capacity();                                           \
        const int as = a.elem_step();                                         \
        const T* ap = a.data();                                               \
        f2c_l4* __restrict rp = r.data();                                     \
        if constexpr (has_fortran_common_type_v<T, S>) {                      \
            using R = fortran_common_type_t<T, S>;                            \
            const R sv = static_cast<R>(s);                                   \
            if (as == 1) {                                                    \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((static_cast<R>(ap[i]) OP sv)              \
                                       ? F2C_LOGICAL_TRUE_4 : 0);             \
            } else {                                                          \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((static_cast<R>(ap[i * as]) OP sv)         \
                                       ? F2C_LOGICAL_TRUE_4 : 0);             \
            }                                                                 \
        } else {                                                              \
            if (as == 1) {                                                    \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((ap[i] OP s) ? F2C_LOGICAL_TRUE_4 : 0);    \
            } else {                                                          \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((ap[i * as] OP s)                          \
                                       ? F2C_LOGICAL_TRUE_4 : 0);             \
            }                                                                 \
        }                                                                     \
        return r;                                                             \
    }                                                                         \
    template<typename S, typename T, int N,                                   \
             std::enable_if_t<!is_f2c_array_v<S>                              \
                              && !_has_to_arr<std::decay_t<S>>::value         \
                              && !_is_wrapped_cmp_scalar_v<S, false>          \
                              && _is_ordered_pair_v<S, T>, int> = 0>          \
    inline arr<f2c_l4, N> operator OP(const S& s, const arr<T,N>& a) {        \
        arr<f2c_l4, N> r(a.dims());                                           \
        const int n = a.capacity();                                           \
        const int as = a.elem_step();                                         \
        const T* ap = a.data();                                               \
        f2c_l4* __restrict rp = r.data();                                     \
        if constexpr (has_fortran_common_type_v<S, T>) {                      \
            using R = fortran_common_type_t<S, T>;                            \
            const R sv = static_cast<R>(s);                                   \
            if (as == 1) {                                                    \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((sv OP static_cast<R>(ap[i]))              \
                                       ? F2C_LOGICAL_TRUE_4 : 0);             \
            } else {                                                          \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((sv OP static_cast<R>(ap[i * as]))         \
                                       ? F2C_LOGICAL_TRUE_4 : 0);             \
            }                                                                 \
        } else {                                                              \
            if (as == 1) {                                                    \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((s OP ap[i]) ? F2C_LOGICAL_TRUE_4 : 0);    \
            } else {                                                          \
                for (int i = 0; i < n; ++i)                                   \
                    rp[i] = f2c_l4((s OP ap[i * as])                          \
                                       ? F2C_LOGICAL_TRUE_4 : 0);             \
            }                                                                 \
        }                                                                     \
        return r;                                                             \
    }
F2C_ARR_SCALAR_REL_OP(>)
F2C_ARR_SCALAR_REL_OP(<)
F2C_ARR_SCALAR_REL_OP(>=)
F2C_ARR_SCALAR_REL_OP(<=)
#undef F2C_ARR_SCALAR_REL_OP

// ── Unary minus, elementally (F2018 10.1.5: ``-`` on an array is the
// elementwise negation, and its result is an array EXPRESSION, so 1-based —
// 9.5.3.2).  Without it ``merge(array, -array, mask)`` had no candidate
// (measured: gap_dg_merge_init_expr).
template<typename T, int N,
         std::enable_if_t<!_is_ew_elem_v<T>, int> = 0>
inline arr<T, N> operator-(const arr<T,N>& a) {
    arr<T, N> r(a.dims());
    const int n = a.capacity();
    const int as = a.elem_step();
    const T* ap = a.data();
    T* __restrict rp = r.data();
    if (as == 1) {
        for (int i = 0; i < n; ++i) rp[i] = -ap[i];
    } else {
        for (int i = 0; i < n; ++i) rp[i] = -ap[i * as];
    }
    return r;
}

// ── Logical NOT, elementally (F2018 10.1.5: ``.NOT.`` is an array operator,
// so applying it to a LOGICAL array yields a LOGICAL array of the same shape
// and an array EXPRESSION's bounds are 1 (9.5.3.2)).  The scalar ``!`` has no
// container counterpart, so ``any(.not. called)`` over a LOGICAL array had no
// candidate (measured: gap_dg_merge_1, "no match for 'operator!'").  Gated on
// ``_is_logical_array_elem_v`` (the same trait ``operator&&``/``operator||``
// above use) rather than ``is_f2c_logical``, because ``f2c_l1``/``f2c_l2``
// alias ``int8_t``/``int16_t`` and are intentionally excluded from
// ``is_f2c_logical`` (changing that would misclassify ``INTEGER*1/2``).
// The result stays in the element's own LOGICAL representation — using each
// wrapper's ``operator!`` for ``f2c_l4``/``f2c_l8`` (preserving the width's
// canonical true pattern) and ``F2C_LOGICAL_TRUE_4`` for ``f2c_l1``/``f2c_l2``.
template<typename T, int N,
         std::enable_if_t<_is_logical_array_elem_v<T>, int> = 0>
inline arr<T, N> operator!(const arr<T,N>& a) {
    arr<T, N> r(a.dims());
    const int n = a.capacity();
    const int as = a.elem_step();
    const T* ap = a.data();
    T* __restrict rp = r.data();
    if (as == 1) {
        for (int i = 0; i < n; ++i) {
            if constexpr (is_f2c_logical<T>::value) {
                rp[i] = !ap[i];
            } else {
                rp[i] = static_cast<bool>(ap[i]) ? T(0) : T(F2C_LOGICAL_TRUE_4);
            }
        }
    } else {
        for (int i = 0; i < n; ++i) {
            if constexpr (is_f2c_logical<T>::value) {
                rp[i] = !ap[i * as];
            } else {
                rp[i] = static_cast<bool>(ap[i * as]) ? T(0) : T(F2C_LOGICAL_TRUE_4);
            }
        }
    }
    return r;
}

// Unified elemental ``.NOT.`` over any non-arr array_traits operand
// (fortran_array, fortran_array::slice_view, part_ref_view, ptr_array,
// section_view_1d, farrs, farrs_view, arrs_section, _ew_map).
template<typename A,
         std::enable_if_t<_is_materializable_array_v<A>
                          && !_is_arr_type<std::decay_t<A>>::value
                          && _is_logical_array_elem_v<f2c_elem_t<A>>,
                          int> = 0>
inline auto operator!(const A& a) {
    return !a.to_arr();
}

// ── Vector subscript: gather elements at positions from idx array ──
// Fortran: a(idx) where idx = [2, 5, 8] → returns elements at 2, 5, 8
//
// A SELECTOR of the mixed form below is a list of POSITIONS (F2018 9.5.3.3),
// and a subscript TRIPLET selects a run of positions just as surely as a
// constructor lists them.  ``a([2,3], :)`` therefore needs the range
// expressed as its position list — passing a section proxy instead would
// supply that section's VALUES, which is a different thing entirely.  The
// bound resolution is the CALLER's (it knows the base's declared lower bound
// and extent); this helper only builds the run.
inline arr<f2c_i4, 1> index_range(int lo, int hi, int step = 1) {
    const int n = (step > 0 ? (hi >= lo ? (hi - lo) / step + 1 : 0)
                            : (hi <= lo ? (lo - hi) / (-step) + 1 : 0));
    arr<f2c_i4, 1> r(n);
    for (int i = 0; i < n; ++i) r.flat_elem(i) = lo + i * step;
    return r;
}

template<typename A, typename = void>
struct _f2c_vs_has_flat_elem : std::false_type {};
template<typename A>
struct _f2c_vs_has_flat_elem<
    A, std::void_t<decltype(array_traits<std::decay_t<A>>::flat_elem(
           std::declval<const std::decay_t<A>&>(), std::size_t{0}))>>
    : std::true_type {};

template<typename I>
inline constexpr bool _f2c_vs_is_idx_array_v =
    is_f2c_array_v<I>
    && _f2c_vs_has_flat_elem<I>::value
    && (f2c_result_rank_v<I> == 1 || f2c_result_rank_v<I> == dynamic_rank)
    && std::is_integral_v<std::decay_t<f2c_elem_t<I>>>
    && !std::is_same_v<std::decay_t<f2c_elem_t<I>>, bool>;

// ── Vector subscript over ANY array operand (F2018 9.5.3.3) ──────────
// Unified gather through ``array_traits<A>`` and ``array_traits<I>``:
// covers ``arr``, ``farrs``, ``farrs_view``, ``fortran_array``,
// ``ptr_array``, ``slice_view``, ``part_ref_view``, ``arrs_section``,
// ``_ew_*``, and ``implied_do`` in one template, honouring strided views
// and non-1 lower bounds on both sides.  ``poly_array`` lacks
// ``flat_elem`` and is excluded by ``_f2c_vs_has_flat_elem<A>``.
template<typename A, typename I,
         std::enable_if_t<
             is_f2c_array_v<A>
             && _f2c_vs_has_flat_elem<A>::value
             && _f2c_vs_is_idx_array_v<I>,
             int> = 0>
inline auto vector_subscript(const A& a, const I& idx) {
    using TraitsA = array_traits<std::decay_t<A>>;
    using TraitsI = array_traits<std::decay_t<I>>;
    using T = std::decay_t<typename TraitsA::value_type>;
    const std::size_t n = TraitsI::size(idx);
    if constexpr (std::is_same_v<T, fstring_dyn> && _has_to_arr<A>::value) {
        auto av = a.to_arr();
        arr<T, 1> result(static_cast<int>(n));
        for (std::size_t i = 0; i < n; ++i) {
            const auto idx_i = static_cast<int>(TraitsI::flat_elem(idx, i));
            result.flat_elem(static_cast<int>(i)) = av(idx_i);
        }
        return result;
    } else {
        const std::ptrdiff_t lb = TraitsA::lbound(a, 0);
        arr<T, 1> result(static_cast<int>(n));
        for (std::size_t i = 0; i < n; ++i) {
            const auto idx_i =
                static_cast<std::ptrdiff_t>(TraitsI::flat_elem(idx, i));
            result.flat_elem(static_cast<int>(i)) =
                TraitsA::flat_elem(a, static_cast<std::size_t>(idx_i - lb));
        }
        return result;
    }
}

// ── Vector subscript WRITE ────────────────────────────────────────
// ``a(idx) = value`` (F2018 9.5.3.3) stores into the elements the index
// array selects, in the index's own order — it is a SCATTER, not a new
// value.  The gather above returns an owning ``arr``, so using it on the
// left of an assignment wrote into that temporary and left ``a`` untouched:
// a silently wrong answer rather than a compile error (measured:
// gap_dg_vector_subscript_1's ``a(idx) = b``).
//
// A proxy rather than a function taking the value, so the statement keeps
// its ordinary ``target = value`` shape and every source form (a whole
// array, a scalar broadcast, a section, a constructor — anything the
// runtime already knows how to read positionally) reaches the same store.
// GENERIC over the destination's array type, not over ``arr<T,N>``: the same
// scatter is written through every array representation the runtime has (a
// plain ``arr``, an owned ``farrs``, a non-owning ``farrs_view``), and each
// states the three facts this walk needs — element type, extent, lower bound
// — under the same member names (``data``/``extent``/``lbound``).  Constraining
// the parameter to ``arr<T,N>`` made a vector-subscript write on a
// static-extent module array match no candidate at all (measured:
// gap_dg_forall_17's ``aa(10*[0,1,2]+i) = 1d0``).
// ── The two facts the odometer reads from EVERY array representation ──
//
// An array operand states its elements and its element count, but the two
// ABIs-of-shape in this runtime spell them differently: ``arr`` / ``farrs`` /
// a section proxy say ``data()`` + ``capacity()``, while the native
// descriptor mirror (``fortran_array`` — every assumed-shape dummy and every
// ``f2c::array<T,N,f2c::abi>``) says ``base()`` + ``size()``, because its
// ``data`` member is the DESCRIPTOR FIELD and its ``capacity()`` would mean
// something else (the header documents exactly that trap).  Asking for
// ``data()``/``capacity()`` unconditionally made this proxy ill-formed for
// the descriptor — "expression cannot be used as a function" on the first
// line, then "no member named 'capacity'" in the walk (measured:
// gap_dg_elemental_subroutine_11's whole-array assignment after its defined
// operator had begun resolving).
//
// Asked of the OBJECT through ``if constexpr``, the pattern the rest of this
// runtime uses, so no caller has to know which representation it holds.
template<typename A, typename = void>
struct _vs_has_base : std::false_type {};
template<typename A>
struct _vs_has_base<A, std::void_t<decltype(
    std::declval<const A&>().base())>> : std::true_type {};

template<typename A, typename = void>
struct _vs_has_capacity : std::false_type {};
template<typename A>
struct _vs_has_capacity<A, std::void_t<decltype(
    std::declval<const A&>().capacity())>> : std::true_type {};

template<typename A>
inline auto _vs_elem_ptr(A& a) {
    if constexpr (_vs_has_base<A>::value) return a.base();
    else return a.data();
}

template<typename A>
inline long long _vs_elem_count(const A& a) {
    if constexpr (_vs_has_capacity<A>::value)
        return static_cast<long long>(a.capacity());
    else
        return static_cast<long long>(a.size());
}

// ``f2c::ptr_array<T>`` is rank-erased in C++ (its static ``_f2c_rank`` is
// always 1 while its runtime ``ndim_`` and variadic ``operator()`` accept
// any Fortran rank).  In a vector-subscript call, ``sizeof...(Sel)`` IS the
// Fortran rank of the reference, so ``ptr_array`` accepts any selector count
// at least ``PtrMinRank`` (1 for ``vector_subscript_ref``; 2 for gather
// candidate 5, leaving the 1-selector gather to candidate 3).  Every other
// array type still requires an exact match against ``_f2c_rank``.
template<typename A, int NSel, int PtrMinRank = 1, typename = void>
struct _vs_rank_ok : std::false_type {};
template<typename A, int NSel, int PtrMinRank>
struct _vs_rank_ok<A, NSel, PtrMinRank,
                   std::enable_if_t<_is_ptr_array_type<std::decay_t<A>>::value>>
    : std::bool_constant<(NSel >= PtrMinRank)> {};
template<typename A, int NSel, int PtrMinRank>
struct _vs_rank_ok<A, NSel, PtrMinRank,
                   std::enable_if_t<!_is_ptr_array_type<std::decay_t<A>>::value
                                    && (NSel == std::decay_t<A>::_f2c_rank)>>
    : std::true_type {};

template<typename A, int Rank = A::_f2c_rank>
struct vector_subscript_proxy {
    using T = std::decay_t<decltype(_vs_elem_ptr(std::declval<A&>())[0])>;
    static constexpr int N = Rank;
    A& a_;
    std::array<std::vector<int>, N> lists_;
    long long total_ = 0;

    template<size_t... Is>
    decltype(auto) _call(const std::array<int, N>& idx, std::index_sequence<Is...>) const {
        return a_(idx[Is]...);
    }

    // Element access goes through the target's own 1-based ``operator()``
    // (the same accessor ``vector_subscript`` reads through), so strided
    // descriptors, strided views, and non-unit lower bounds are all honoured
    // without assuming contiguous column-major layout.
    decltype(auto) _at(long long k, std::vector<int>& pick) const {
        std::array<int, N> idx{};
        for (int d = 0; d < N; ++d)
            idx[d] = lists_[d][static_cast<size_t>(pick[d])];
        (void)k;
        return _call(idx, std::make_index_sequence<N>{});
    }

    // The k-th SELECTED element (1-based), in the section's own order.  An
    // ELEMENTAL procedure applied to a vector-subscripted actual walks it
    // element by element (F2018 10.1.5), and this is that walk's element
    // access — the same odometer the scatter uses, so the two agree.
    decltype(auto) operator()(long long k) {
        long long rem = k - 1;
        std::vector<int> pick(N, 0);
        for (int d = 0; d < N; ++d) {
            const auto n = static_cast<long long>(lists_[d].size());
            pick[d] = n > 0 ? static_cast<int>(rem % n) : 0;
            rem = n > 0 ? rem / n : 0;
        }
        return _at(k, pick);
    }
    decltype(auto) operator()(long long k) const {
        return const_cast<vector_subscript_proxy*>(this)->operator()(k);
    }

    // The 0-based FLAT accessor — the interface every array value in this
    // runtime answers (``arr``, ``farrs``, ``arrs_section``, the descriptor
    // and its section, the whole-array part reference).  A vector-subscripted
    // section IS an array value of its own shape (F2018 9.5.3.3), and a
    // whole-array part reference over it reads its elements through
    // ``flat_elem``; without it the member walk could not bind this base at
    // all (measured: gap_dg_char_length_15's ``a(iv)%c``).
    decltype(auto) flat_elem(int i) const {
        return const_cast<vector_subscript_proxy*>(this)
            ->operator()(static_cast<long long>(i) + 1);
    }
    // The element count, spelled as the shape contract's other half.
    long long size() const { return total_; }

    // Fortran evaluates the right-hand side before storing any element, so a
    // scalar source needs no temporary; an array source is read through its
    // own storage while elements are being overwritten, which Fortran
    // forbids only when the two overlap — a case that would already be
    // illegal in the source (F2018 10.2.1.3 p3).
    template<typename V>
    vector_subscript_proxy& operator=(const V& v) {
        using S = std::decay_t<V>;
        std::vector<int> pick(N, 0);
        if constexpr (is_common_ref<S>::value) {
            using UV = typename detail::unwrap_common_ref<S>::type;
            const T val = static_cast<T>(static_cast<UV>(v));
            for (long long k = 0; k < total_; ++k) {
                _at(k, pick) = val;
                for (int d = 0; d < N; ++d) {
                    if (++pick[d] < static_cast<int>(lists_[d].size())) break;
                    pick[d] = 0;
                }
            }
        } else if constexpr (std::is_convertible_v<S, T>) {
            for (long long k = 0; k < total_; ++k) {
                _at(k, pick) = static_cast<T>(v);
                for (int d = 0; d < N; ++d) {
                    if (++pick[d] < static_cast<int>(lists_[d].size())) break;
                    pick[d] = 0;
                }
            }
        } else {
            // One element-reader for every array representation: a
            // container/view/section answers ``flat_elem``; a native
            // descriptor does too.  Element count goes through
            // ``_vs_elem_count`` so representations that expose ``size()``
            // instead of ``capacity()`` (e.g. ``fortran_array``) work too.
            const long long n = _vs_elem_count(v);
            long long k = 0;
            for (; k < total_ && k < n; ++k) {
                _at(k, pick) = static_cast<T>(v.flat_elem(static_cast<int>(k)));
                for (int d = 0; d < N; ++d) {
                    if (++pick[d] < static_cast<int>(lists_[d].size())) break;
                    pick[d] = 0;
                }
            }
        }
        return *this;
    }
};

// Build the proxy from the same selectors the gather takes: an ``int`` is a
// fixed position, anything else is an index LIST (a variable, a section, a
// constructor's value).  Read through ``flat_elem`` so a stepped section's
// stride is honoured.
template<typename A, typename... Sel,
         std::enable_if_t<
             _vs_rank_ok<A, static_cast<int>(sizeof...(Sel)), 1>::value,
             int> = 0>
inline vector_subscript_proxy<A, static_cast<int>(sizeof...(Sel))>
vector_subscript_ref(A& a, Sel... sel) {
    constexpr int N = static_cast<int>(sizeof...(Sel));
    vector_subscript_proxy<A, N> p{a, {}, 0};
    int k = 0;
    auto add = [&](auto s) {
        using S = std::decay_t<decltype(s)>;
        if constexpr (std::is_convertible_v<S, int>) {
            p.lists_[k].push_back(static_cast<int>(s));
        } else {
            for (int i = 0; i < static_cast<int>(_vs_elem_count(s)); ++i)
                p.lists_[k].push_back(static_cast<int>(s.flat_elem(i)));
        }
        ++k;
    };
    (add(sel), ...);
    long long total = 1;
    for (int d = 0; d < N; ++d)
        total *= static_cast<long long>(p.lists_[d].size());
    p.total_ = total;
    return p;
}

// One ELEMENT of a vector-subscripted section, as a reference: the k-th
// selected element in section order.  An ELEMENTAL procedure applied to
// ``a(idx)`` walks the section element by element (F2018 10.1.5), and this is
// that walk's element access — the same odometer the scatter uses, so the
// three views (gather, store, element) cannot disagree about which element an
// index list names.
template<typename A, typename K, typename... Sel>
inline auto vector_subscript_at(A& a, K k, Sel... sel) -> decltype(auto) {
    return vector_subscript_ref(a, sel...)(static_cast<long long>(k));
}

// ── Mixed scalar + vector subscript ───────────────────────────────
// A vector subscript may appear in ONE dimension of a rank-N reference
// (``b(1, [2,1,3])``, F2018 9.5.3.3): the scalar dimension selects a single
// position and the vector dimension selects a LIST, so the result is a rank-1
// array in the vector's order.  One selector per dimension — an ``int`` for a
// fixed position, an index array for a list — read through the same 1-based
// accessor every container here uses.
//
// Kept beside the rank-1 overloads above (and constrained to N selectors) so
// a single vector subscript still binds the simpler overload.
template<typename T, int N, typename Idx, size_t... Is>
inline T _vs_gather(const arr<T, N>& a, const Idx& idx,
                    std::index_sequence<Is...>) {
    return a(idx[Is]...);
}

// The RESULT RANK is the number of array-valued selectors — one per
// dimension whose subscript denotes a LIST (a vector) or a RUN (a triplet),
// with a scalar subscript selecting a single position and contributing no
// dimension (F2018 9.5.3.3; measured against gfortran 15:
//   ``a(:,v)``   rank 2, shape 4 4
//   ``a([2,3],:)`` rank 2, shape 2 4
//   ``a(1,v)``   rank 1, shape 4
//   ``a(:,:)``   rank 2, shape 4 4).
// This gather used to answer rank ONE for every mixed spelling — the comment
// beside it claimed "rank one regardless of the base's rank", which the
// reference compiler contradicts and which broke ``c = matmul(a(:,v),
// b(v,:))`` at the C++ level: the rank-1 result matched no MATMUL overload
// (measured: gap_dg_inline_matmul_10).
//
// The flat walk below is unchanged and still column-major over EVERY
// selector (a scalar's list has one element), so dropping the scalar
// dimensions from the SHAPE leaves the element ORDER exactly as Fortran
// defines it.
template<typename T, int N, typename... Sel>
struct _vs_rank {
    static constexpr int value =
        (0 + ... + (std::is_convertible_v<std::decay_t<Sel>, int> ? 0 : 1));
};

// The ALL-SCALAR spelling (``a(1,2)``) is an ELEMENT, not a section, and it
// has its own accessor — so this gather requires at least one array-valued
// selector.  That keeps the result rank in 1..N and leaves no rank-0 array
// to represent.
template<typename T, int N, typename... Sel,
         std::enable_if_t<sizeof...(Sel) == N
                          && (_vs_rank<T, N, Sel...>::value > 0)
                          && !(sizeof...(Sel) == 1
                               && (is_f2c_array_v<Sel> && ...)),
                          int> = 0>
inline arr<T, _vs_rank<T, N, Sel...>::value>
vector_subscript(const arr<T, N>& a, Sel... sel) {
    std::vector<int> lists[N];
    bool scalar_dim[N] = {};
    int k = 0;
    auto add = [&](auto s) {
        using S = std::decay_t<decltype(s)>;
        if constexpr (std::is_convertible_v<S, int>) {
            scalar_dim[k] = true;
            lists[k].push_back(static_cast<int>(s));
        } else {
            // The index sequence is read through ``data()``/``capacity()`` —
            // the ONE shape every array representation here states — rather
            // than through a 1-based ``s(i)``.  A SECTION selector
            // (``a(idx(1:7:3))``) is a ``slice_proxy``, whose only call
            // operator takes a brace list: it has the buffer and the count
            // and nothing else, so ``s(i)`` matched no overload while the
            // elements were right there (measured: gap_dg_vector_subscript_8).
            // ``flat_elem`` is the one 0-based accessor every array
            // representation states (a container, a section proxy, a native
            // descriptor), and it is the one that honours a STEPPED section's
            // stride — ``data()[i]`` would read the gaps between the
            // selected elements.
            for (int i = 0; i < static_cast<int>(_vs_elem_count(s)); ++i)
                lists[k].push_back(static_cast<int>(s.flat_elem(i)));
        }
        ++k;
    };
    (add(sel), ...);
    long long total = 1;
    for (int d = 0; d < N; ++d) total *= (long long)lists[d].size();
    constexpr int R = _vs_rank<T, N, Sel...>::value;
    arr<T, R> result;
    {
        // Extents in SUBSCRIPT order, scalars dropped: a scalar selector
        // selects one position and contributes no dimension, so the SHAPE
        // has one extent per array-valued selector.  ``scalar_dim`` is
        // recorded by the same ``add`` lambda that built the lists, so the
        // shape and the walk cannot disagree about which dimension is which.
        std::array<int, R> _ext{};
        int _k = 0;
        for (int d = 0; d < N; ++d)
            if (!scalar_dim[d])
                _ext[_k++] = static_cast<int>(lists[d].size());
        result._dims = _ext;
        result._lb.fill(1);
        result._data.resize(static_cast<int>(total));
        result._p = result._data.data();
    }
    std::vector<int> pick(N, 0);
    long long n = 0;
    while (n < total) {
        int idx[N];
        for (int d = 0; d < N; ++d) idx[d] = lists[d][(size_t)pick[d]];
        // ``flat_elem`` is 0-BASED where the container's ``operator()`` is
        // 1-based, so the odometer's own count is the index and is advanced
        // AFTER the store.
        result.flat_elem(static_cast<long long>(n++)) =
            _vs_gather<T, N>(a, idx, std::make_index_sequence<N>{});
        // Column-major odometer: dimension 0 varies fastest.
        for (int d = 0; d < N; ++d) {
            if (++pick[d] < static_cast<int>(lists[d].size())) break;
            pick[d] = 0;
        }
    }
    return result;
}

// ── The SAME gather for every OTHER array representation ──────────────
// The overload above names ``arr<T,N>`` as its base because that is where
// the shape-taken result is built — but the FORTRAN construct it implements
// is stated over the ARRAY, not over one C++ container.  A component
// declared with the native-descriptor form (``real, allocatable :: d(:,:)``
// is ``f2c::array<T,N,f2c::abi>`` = ``fortran_array``), an assumed-shape
// dummy and every other representation here are arrays to Fortran too, and
// the lowering sends all of them through this same entry point
// (``expr_hir._mixed_vector_selectors``).  Naming only ``arr`` left every
// such actual with NO overload — measured: gap_dg_dependency_25's
// ``Table%RealData(:,[1,2,3,5])``,
// "no match for call to '(f2c::fortran_array<float, 2>) (f2c::all_bound&,
// f2c::arr<int, 1>&)'".
//
// The element is read through the base's own 1-based ``operator()`` with the
// selectors resolved to ints, which is the accessor every representation
// states; and it is read through THAT rather than through ``flat_elem``
// because the offsets here are per-dimension indices, not a flat position.
// ``arr`` itself is excluded so the dedicated overload above stays the one
// candidate for it (that one also assigns through the result's internal
// storage, which this generic form deliberately does not touch).
template<typename... Sel>
struct _vs_rank_n {
    static constexpr int value =
        (0 + ... + (std::is_convertible_v<std::decay_t<Sel>, int> ? 0 : 1));
};

// ``result.flat_elem(n) = a(idx...)`` with the index pack expanded.  Declared
// before its user so the call inside the gather below is an ordinary lookup,
// not an ADL accident.  The subscripts arrive as an ``std::array`` so the
// dimension count is deducible from the argument itself.
template<typename R, typename A, size_t N, size_t... Is>
inline void _vs_store_n(R& result, long long n, const A& a,
                        const std::array<int, N>& idx,
                        std::index_sequence<Is...>) {
    result.flat_elem(n) = a(idx[Is]...);
}

template<typename A, typename... Sel,
         std::enable_if_t<
             !_is_arr_type<std::decay_t<A>>::value
             && (_vs_rank_n<Sel...>::value > 0)
             && _vs_rank_ok<A, static_cast<int>(sizeof...(Sel)), 2>::value
             && !(sizeof...(Sel) == 1
                  && _f2c_vs_has_flat_elem<A>::value
                  && (is_f2c_array_v<Sel> && ...)),
             int> = 0>
inline auto vector_subscript(const A& a, Sel... sel) {
    using T = typename detail::unwrap_common_ref<std::decay_t<decltype(a.flat_elem(0))>>::type;
    constexpr int N = static_cast<int>(sizeof...(Sel));
    constexpr int R = _vs_rank_n<Sel...>::value;
    std::vector<int> lists[N];
    bool scalar_dim[N] = {};
    int k = 0;
    auto add = [&](auto s) {
        using S = std::decay_t<decltype(s)>;
        if constexpr (std::is_convertible_v<S, int>) {
            scalar_dim[k] = true;
            lists[k].push_back(static_cast<int>(s));
        } else {
            // The index list is read through ``flat_elem`` — the one 0-based
            // accessor every representation states, and the one that honours
            // a STEPPED section's stride.
            for (int i = 0; i < static_cast<int>(_vs_elem_count(s)); ++i)
                lists[k].push_back(static_cast<int>(s.flat_elem(i)));
        }
        ++k;
    };
    (add(sel), ...);
    long long total = 1;
    for (int d = 0; d < N; ++d) total *= (long long)lists[d].size();
    std::array<int, R> ext{};
    {
        int j = 0;
        for (int d = 0; d < N; ++d)
            if (!scalar_dim[d]) ext[j++] = static_cast<int>(lists[d].size());
    }
    arr<T, R> result(ext);
    std::vector<int> pick(N, 0);
    long long n = 0;
    while (n < total) {
        std::array<int, N> idx{};
        for (int d = 0; d < N; ++d)
            idx[d] = lists[d][static_cast<size_t>(pick[d])];
        _vs_store_n(result, n, a, idx, std::make_index_sequence<N>{});
        ++n;
        for (int d = 0; d < N; ++d) {
            if (++pick[d] < static_cast<int>(lists[d].size())) break;
            pick[d] = 0;
        }
    }
    return result;
}

// ── Convenience aliases ──
template<typename T> using arr1d_v2 = arr<T, 1>;
template<typename T> using arr2d_v2 = arr<T, 2>;
template<typename T> using arr3d_v2 = arr<T, 3>;

// ── ASSOCIATED intrinsic for f2c::arr ──
// Returns true if arr has allocated storage (capacity > 0)
//
// The .TRUE. is the TARGET COMPILER's canonical value, not a literal -1: a
// non-canonical true escapes across the ABI when the result is passed to a
// native Fortran unit (gfortran's .TRUE. is 1), and `.EQV.`/`.NEQV.` on the
// far side may compare representations.  Same class as the f2c_l4/f2c_l8
// constructors — every producer of a logical value must take the value from
// F2C_LOGICAL_TRUE_*, never spell it (`-1` here was the last such literal).
template<typename T, int N>
inline f2c_l4 associated(const arr<T, N>& a) {
    return f2c_l4(a.capacity() > 0 ? F2C_LOGICAL_TRUE_4 : 0);
}

// ── ALLOCATED intrinsic for f2c::arr ──
// Same storage test as ASSOCIATED: an owning arr is allocated exactly when it
// holds elements (capacity > 0).  Mirrors Fortran ALLOCATED on an ALLOCATABLE
// array: false right after declaration, true after ALLOCATE (.resize).
template<typename T, int N>
inline f2c_l4 allocated(const arr<T, N>& a) {
    return f2c_l4(a.capacity() > 0 ? F2C_LOGICAL_TRUE_4 : 0);
}

// ── EQUIVALENCE: wire a non-owning view into an owning array ──
template<typename T>
inline void equivalence(arr<T, 1>& view, arr<T, 1>& source, int start_elem, int count) {
    view.set_ptr(source.data() + (start_elem - 1), std::array<int, 1>{count});
}
template<typename T>
inline void equivalence(arr<T, 1>& view, arr<T, 1>& source, int start_elem) {
    view.set_ptr(source.data() + (start_elem - 1));
}

// ── Slice of a raw C array (fixed-size derived-type member) ──
// The fixed-size member ``T member[N]`` has no .slice(); a Fortran section
// ``member(lo:hi)`` becomes a slice over the raw storage.  step == 1 wraps
// a non-owning view (writes through it land in the member's memory);
// strided sections copy into an owning 1D array (Fortran section value
// semantics; a strided write target has no writable view).  ``lb`` is the
// Fortran lower bound (``dimension(0:9)`` → 0), matching the multi-dim
// helper and the scalar-subscript path.
template<typename T>
inline arr<T, 1> raw_array_slice(T* base, int lo, int hi, int step = 1,
                                 int lb = 1) {
    // Direction-aware 1-D section (audit round 14 F1): a negative step is a
    // legal Fortran DESCENDING read (a(9:1:-2) → 9 7 5 3 1) and walks from
    // lo DOWN to hi.  Only a wrong-direction section is EMPTY — lo > hi under
    // a positive step (a(1:0), legal) or lo < hi under a negative step
    // (a(1:9:-2), legal empty) — mirroring arr::slice_stride.  step == 0 is
    // illegal Fortran but must not divide by zero.  step == 1 keeps the
    // contiguous non-owning view fast path (writes through it reach the
    // caller's storage).  ``step`` is a runtime int, so the walk bound is a
    // per-iteration ternary — the compiler hoists the loop-invariant sign.
    if (step == 0) return arr<T, 1>(0);    // degenerate stride — no elements
    const int cnt = section_count(lo, hi, step);
    if (cnt == 0) return arr<T, 1>(0);     // wrong-direction section — empty
    if (step == 1) {
        return arr<T, 1>(base + (lo - lb), std::array<int, 1>{cnt});
    }
    arr<T, 1> result(cnt);
    int out = 0;
    for (int i = lo; step > 0 ? i <= hi : i >= hi; i += step) {
        result(++out) = base[i - lb];
    }
    return result;
}

// ── Multi-dim slice of a raw C array (flat column-major storage) ──
// A USE-imported external-module explicit-shape array is a bare C array
// ``extern T F2C_ABI_MODULE(mod, name)[N]`` — it has no ``.slice()``/``.row()``
// (those are ``f2c::arr`` members).  A Fortran section ``a(i, :)`` /
// ``a(1:2, 3:4)`` over such storage becomes a flattened 1D value over the
// raw storage, mirroring ``f2c::arr<T, N>::slice`` (column-major traversal).
// ``extents``/``lo``/``hi`` are per-dimension 1-based lists; ``lb`` are the
// per-dimension Fortran lower bounds (``dimension(0:9)`` → lb=0), used to
// compute the flat offset exactly like the scalar-subscript path.
//
// All three entry points share one column-major traversal core
// (``_raw_section_walk``): reading materializes an ``arr<T, 1>`` value,
// writing either copies a 1D value in or broadcasts a scalar (Fortran
// section-assignment semantics).  An empty section visits nothing: legal
// Fortran ``a(1:0)`` under an ascending stride and ``a(9:1)`` under a
// descending stride both yield zero elements.  ``step`` (per-dimension,
// default 1) selects strided sections ``a(1:5:2)`` (ascending) or
// ``a(5:1:-2)`` (descending, negative step); the odometer rolls in the
// stride's own direction.  Strided sections written through
// ``raw_array_slice_write`` distribute one source element per visited
// position, in walk order.  A contiguous section (all stride-1, one flat run —
// e.g. a column slice ``a(:, k)``) returns a NON-OWNING view over the raw
// storage so writes through it (INTENT(OUT) call actuals) land in the
// caller's array; a non-contiguous section copies — the compiler
// pack/unpack of a discontiguous actual.  Both rules match arr::slice.
template<typename T, typename Fn>
inline void _raw_section_walk(T* base, std::initializer_list<int> extents,
                              std::initializer_list<int> lb,
                              std::initializer_list<int> lo,
                              std::initializer_list<int> hi,
                              std::initializer_list<int> step, Fn&& fn) {
    int n = static_cast<int>(extents.size());
    // Per-dimension state on fixed arrays (cap 8, above Fortran's max rank
    // of 7): rank is a runtime property of the section, but the arrays are
    // small and stack-resident — avoiding per-call std::vector heap
    // allocation in element hot loops.
    int e[8], b[8], l[8], h[8], s[8], idx[8];
    for (int i = 0; i < 8; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = idx[i] = 0; }
    for (int i = 0; i < 8 && i < n; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = 1; idx[i] = 0; }
    int k = 0; for (int v : extents) { if (k < n && k < 8) e[k] = v; ++k; }
    k = 0; for (int v : lb) { if (k < n && k < 8) b[k] = v; ++k; }
    k = 0; for (int v : lo) { if (k < n && k < 8) l[k] = v; ++k; }
    k = 0; for (int v : hi) { if (k < n && k < 8) h[k] = v; ++k; }
    k = 0; for (int v : step) { if (k < n && k < 8) s[k] = v; ++k; }
    // Reverted to the round-10 ASCENDING-ONLY core (audit round 11 C-2's
    // negative-step support was moved OUT of this shared hot walker — see the
    // step-taking raw_array_slice_write overloads, which handle a descending
    // stride with a dedicated local walker).  This function runs inside
    // element loops across MYSTRAN's MITC kernels; any added sign-dispatch or
    // second-loop structure measurably regressed the corpus (48.5s → 54.4s,
    // CPU-time A/B) even when the ascending code path was textually identical
    // — a codegen/inlining interaction at scale.  Keep this the exact
    // original single-tight-loop shape.
    for (int d = 0; d < n; ++d) {
        if (l[d] > h[d]) return;   // empty section a(1:0) — legal Fortran
        idx[d] = l[d];
    }
    while (true) {
        int flat = 0, mult = 1;
        for (int d = 0; d < n; ++d) { flat += (idx[d] - b[d]) * mult; mult *= e[d]; }
        fn(base[flat]);
        int d = 0;
        while (d < n && (idx[d] += s[d]) > h[d]) { idx[d] = l[d]; ++d; }
        if (d >= n) break;
    }
}

// Descending-capable section walk (audit round 11 C-2).  Kept SEPARATE from
// the hot ascending-only ``_raw_section_walk`` above: this one is only
// reached by the step-taking ``raw_array_slice_write`` overloads when a
// negative stride is actually present (a Fortran descending section write
// like ``c(1, 9:1:-2, 2) = (/1,2,3,4,5/)``) — rare, never the MYSTRAN MITC
// element-loop path.  Odometers roll in the stride's own direction: ascending
// dims overflow past hi, descending dims underflow past hi.
template<typename T, typename Fn>
inline void _raw_section_walk_desc(T* base, std::initializer_list<int> extents,
                                   std::initializer_list<int> lb,
                                   std::initializer_list<int> lo,
                                   std::initializer_list<int> hi,
                                   std::initializer_list<int> step, Fn&& fn) {
    int n = static_cast<int>(extents.size());
    int e[8], b[8], l[8], h[8], s[8], idx[8];
    for (int i = 0; i < 8; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = idx[i] = 0; }
    for (int i = 0; i < 8 && i < n; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = 1; idx[i] = 0; }
    int k = 0; for (int v : extents) { if (k < n && k < 8) e[k] = v; ++k; }
    k = 0; for (int v : lb) { if (k < n && k < 8) b[k] = v; ++k; }
    k = 0; for (int v : lo) { if (k < n && k < 8) l[k] = v; ++k; }
    k = 0; for (int v : hi) { if (k < n && k < 8) h[k] = v; ++k; }
    k = 0; for (int v : step) { if (k < n && k < 8) s[k] = v; ++k; }
    for (int d = 0; d < n; ++d) {
        if (s[d] == 0) return;                 // degenerate stride — no elements
        if (s[d] > 0 && l[d] > h[d]) return;   // ascending, empty
        if (s[d] < 0 && l[d] < h[d]) return;   // descending, empty
        idx[d] = l[d];
    }
    while (true) {
        int flat = 0, mult = 1;
        for (int d = 0; d < n; ++d) { flat += (idx[d] - b[d]) * mult; mult *= e[d]; }
        fn(base[flat]);
        int d = 0;
        while (d < n) {
            idx[d] += s[d];
            bool over = (s[d] > 0) ? (idx[d] > h[d]) : (idx[d] < h[d]);
            if (!over) break;
            idx[d] = l[d];
            ++d;
        }
        if (d >= n) break;
    }
}

// True if any per-dimension stride is negative — the step-taking write
// overloads dispatch to ``_raw_section_walk_desc`` when so (descending write),
// else to the fast ascending ``_raw_section_walk``.
inline bool _section_has_descending(std::initializer_list<int> step) {
    for (int v : step) if (v < 0) return true;
    return false;
}

template<typename T>
inline arr<T, 1> raw_array_slice(T* base, std::initializer_list<int> extents,
                                 std::initializer_list<int> lb,
                                 std::initializer_list<int> lo,
                                 std::initializer_list<int> hi,
                                 std::initializer_list<int> step = {1}) {
    int n = static_cast<int>(extents.size());
    // Normalize per-dimension lists (missing step → 1), mirroring
    // _raw_section_walk's defaulting.  Fixed-size arrays instead of
    // std::vector: this runs inside element loops (a MYSTRAN deck invokes
    // raw_array_slice ~6×/element), and per-call vector heap allocations
    // dominated perf as ~13% malloc/free.
    int e[8], b[8], l[8], h[8], s[8];
    for (int i = 0; i < 8; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = 1; }
    int k = 0; for (int v : extents) { if (k < n && k < 8) e[k] = v; ++k; }
    k = 0; for (int v : lb) { if (k < n && k < 8) b[k] = v; ++k; }
    k = 0; for (int v : lo) { if (k < n && k < 8) l[k] = v; ++k; }
    k = 0; for (int v : hi) { if (k < n && k < 8) h[k] = v; ++k; }
    k = 0; for (int v : step) { if (k < n && k < 8) s[k] = v; ++k; }
    // Contiguous section (all stride-1, one flat run of the storage — e.g.
    // a column slice ``a(:, k)`` of an explicit-shape array): return a
    // non-owning view so a write-through actual (an INTENT(OUT) argument,
    // a slice-assignment LHS) lands in the caller's storage — the same
    // rule as f2c::arr::slice.  Non-contiguous sections (multi-column +
    // partial rows, strided) keep the owning copy — the compiler pack of
    // a discontiguous actual.
    if (_slice_contiguous(n, l, h, s, e, b)) {
        long long start_flat = 0, stride = 1, cnt = 1;
        for (int d = 0; d < n; ++d) {
            start_flat += (long long)(l[d] - b[d]) * stride;
            cnt *= (long long)(h[d] - l[d] + 1);
            stride *= e[d];
        }
        return arr<T, 1>(base + start_flat, (int)cnt);
    }
    // Descending read (audit round 14 F1): a negative stride in any dim
    // dispatches to the descending-capable _raw_section_walk_desc with a
    // direction-aware element count — the read-side sibling of the write
    // overloads' dispatch below.  The pure-ascending path keeps the exact
    // original count + fast _raw_section_walk core (this wrapper runs inside
    // element loops; only the shared walker's untouched shape matters).
    if (_section_has_descending(step)) {
        int cnt = 1;
        for (int d = 0; d < n; ++d) {
            int c;
            if (s[d] == 0) c = 0;                       // degenerate stride
            else if (s[d] > 0)
                c = (l[d] <= h[d]) ? (h[d] - l[d]) / s[d] + 1 : 0;  // ascending
            else
                c = (l[d] >= h[d]) ? (l[d] - h[d]) / (-s[d]) + 1 : 0;  // descending
            cnt *= c;
        }
        if (cnt == 0) return arr<T, 1>(0);   // empty section — legal Fortran
        arr<T, 1> result(cnt);
        int out = 0;
        _raw_section_walk_desc(base, extents, lb, lo, hi, step,
                               [&](T& v) { result(++out) = v; });
        return result;
    }
    int cnt = 1;
    for (int d = 0; d < n; ++d) {
        int c = (h[d] - l[d]) / (s[d] > 0 ? s[d] : 1) + 1;
        if (c < 0) c = 0;   // empty section a(1:0) — legal Fortran
        cnt *= c;
    }
    arr<T, 1> result(cnt);
    int out = 0;
    _raw_section_walk(base, extents, lb, lo, hi, step,
                      [&](T& v) { result(++out) = v; });
    return result;
}

template<typename T>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  const arr<T, 1>& src) {
    int out = 0;
    std::initializer_list<int> ones{1};
    _raw_section_walk(base, extents, lb, lo, hi, ones,
                      [&](T& v) { v = src(++out); });
}
// Strided section source (a stepped single-range write like
// ``c(1, 1:9:2, 2) = (/1,2,3,4,5/)``): threads the per-dim step list so the
// column-major walk visits every `step`th element of the ranged dim.  A
// NEGATIVE step (descending write, ``c(1, 9:1:-2, 2) = ...``) dispatches to
// the separate ``_raw_section_walk_desc`` so the shared ascending-only walker
// stays the untouched fast core (audit round 11 C-2 / round-11 perf revert).
template<typename T>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  std::initializer_list<int> step,
                                  const arr<T, 1>& src) {
    int out = 0;
    if (_section_has_descending(step)) {
        _raw_section_walk_desc(base, extents, lb, lo, hi, step,
                               [&](T& v) { v = src(++out); });
    } else {
        _raw_section_walk(base, extents, lb, lo, hi, step,
                          [&](T& v) { v = src(++out); });
    }
}
// Strided section + initializer-list source.
template<typename T>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  std::initializer_list<int> step,
                                  std::initializer_list<T> il) {
    arr<T, 1> src(il);
    int out = 0;
    if (_section_has_descending(step)) {
        _raw_section_walk_desc(base, extents, lb, lo, hi, step,
                               [&](T& v) { v = src(++out); });
    } else {
        _raw_section_walk(base, extents, lb, lo, hi, step,
                          [&](T& v) { v = src(++out); });
    }
}
// An ARRAY-VALUED RHS (``tbl(1:2, j) = f(...)`` where f returns a section or
// a view): distribute one SOURCE ELEMENT per visited position, in the same
// order the initializer-list overload above does.  Without this the call
// fails to bind at all (the scalar overload is constrained away, and the
// list overload takes initializer_list<T>).
template<typename T, typename A,
         std::enable_if_t<_has_to_arr<std::decay_t<A>>::value, int> = 0>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  std::initializer_list<int> step,
                                  const A& src_arr) {
    arr<T, 1> src = src_arr.to_arr();
    int out = 0;
    if (_section_has_descending(step)) {
        _raw_section_walk_desc(base, extents, lb, lo, hi, step,
                               [&](T& v) { v = src(++out); });
    } else {
        _raw_section_walk(base, extents, lb, lo, hi, step,
                          [&](T& v) { v = src(++out); });
    }
}

// ``S`` must be a SCALAR: an array operand (f2c::arr, a view, a section —
// all convertible to arr through to_arr()) would bind here and then fail on
// ``static_cast<T>(val)``.  The array-RHS overload below takes those.
template<typename T, typename S,
         std::enable_if_t<!_has_to_arr<std::decay_t<S>>::value, int> = 0>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  S val) {
    std::initializer_list<int> ones{1};
    _raw_section_walk(base, extents, lb, lo, hi, ones,
                      [&](T& v) { v = static_cast<T>(val); });
}
// Scalar RHS with an EXPLICIT stride (``tbl(9:1:-2) = 0.0d0`` on a bare
// external-module array).  The 5-argument overload above hard-codes a stride
// of 1, which walks the whole span; a stepped section must visit only the
// stepped positions.  Same shape as the step-taking arr / initializer-list
// overloads, so all three section sources agree on what a stride means.
//
// Routes to ``_raw_section_walk_desc``, NOT ``_raw_section_walk``: the plain
// walker is deliberately ascending-only (see its own comment — the hot MITC
// path must stay a single tight loop), so a descending stride there yields
// ``l[0] > h[0]`` and writes NOTHING.  The _desc walker rolls each dimension's
// odometer in that dimension's own stride direction, which is what the two
// sibling step-taking overloads already use for this exact case.
template<typename T, typename S>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  std::initializer_list<int> step,
                                  S val) {
    _raw_section_walk_desc(base, extents, lb, lo, hi, step,
                           [&](T& v) { v = static_cast<T>(val); });
}
// Initializer-list source: an array-constructor RHS distributed over the
// section positionally (Fortran ``c(1, 1:5, 2) = (/1,2,3,4,5/)`` — a strided
// line on a rank>=3 target).  Builds a temporary 1-D arr so the same
// _raw_section_walk distributes one element per section position.
template<typename T>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  std::initializer_list<T> il) {
    arr<T, 1> src(il);
    int out = 0;
    std::initializer_list<int> ones{1};
    _raw_section_walk(base, extents, lb, lo, hi, ones,
                      [&](T& v) { v = src(++out); });
}
// Array-operand RHS for the no-step form: same walk, one SOURCE ELEMENT per
// visited position (mirror of the stepped twin above).
template<typename T, typename A,
         std::enable_if_t<_has_to_arr<std::decay_t<A>>::value, int> = 0>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  const A& src_arr) {
    arr<T, 1> src = src_arr.to_arr();
    int out = 0;
    std::initializer_list<int> ones{1};
    _raw_section_walk(base, extents, lb, lo, hi, ones,
                      [&](T& v) { v = src(++out); });
}

// ── A writable SECTION of a column-major array ─────────────────────────
// ``A(2:4, 3:5) = X`` must reach the caller's storage, so a brace subscript
// has to yield something writable rather than a copy (``slice()`` returns
// ``arr<T,1>`` — a copy — which is why multi-range section assignment used
// to be lowered as an element-by-element loop).
//
// A section is an affine map: element (k0..kr) sits at
// ``_p[_off[0] + k0*_step[0] + ...]``, with offsets/steps in FLAT elements.
// They are runtime values because a section copy is not the hot path this
// runtime's compile-time offset folding exists for (that is single-element
// access), and a runtime section needs no arity-by-arity family.
//
// ONE class serves BOTH array types — that is the point.  ``f2c::arr`` and
// ``f2c::farrs_view`` describe their shape differently (runtime ``_dims``/
// ``_lb`` vs template ``Spec``), but a section is the same object either
// way, and a per-class copy is exactly how the two drift apart: changing
// only one of them made ``a({2,3},{2,3}) = 7.0`` a silent no-op on the other.
// Fortran-element-order walk over a section's flat offsets: one addition per
// element, no per-element index arithmetic.
//
// The obvious way to reach element i is _flat(i), but that costs an R-deep
// %// per call, and the fused section assignment needs an offset for BOTH
// sides on every element.  The odometer advances the fastest dimension by its
// own step and carries into the next when that dimension runs out, so the
// cost is one add per element for EVERY section shape — a contiguous section
// simply happens to advance by 1 each step.
//
// This deliberately replaces an "is the section contiguous?" predicate.  Such
// a predicate needs the product of the section's COUNTS (a row of a 2-D array
// has step != extent yet is not contiguous), and getting it wrong does not
// fail to compile — it silently walks the wrong elements.
// Lockstep column-major walk of two sections, one running flat offset each.
//
// Same element order a per-element carry produces, but expressed as a nested
// loop: the innermost dimension advances by a constant, so the compiler
// unrolls and vectorizes it, while an ``if (++idx < cnt) ... else unwind``
// carry branch does not.  That difference is not academic — on
// perf_section_lo_offset's shape (a 3-of-6 by 6 section of a runtime-extent
// array, 2M iterations) the carry form measured 164ms against 29ms here, and
// the fused write exists precisely to make this shape fast.
//
// The offsets are taken BY VALUE for exactly one reason: the recursive call
// advances its OWN copy, so when it returns the caller's offset is still at
// the start of the row it just walked and ``+= step[D]`` moves it to the next
// row.  By reference, the inner walk's final increment would land on top of
// the outer one and the walk would run past the end — 0..5, 12..17, 24..29,
// 36..41 for a full 6x6, which is a heap overflow, not a short walk.
//
// PRECONDITION: both sections have the SAME COUNT in every dimension, so that
// element i of one is element i of the other.  _sec_walk2_ok is the test;
// _sec_odo below is the general fallback for sections whose shapes differ.
template<int D, typename F>
inline void _sec_walk2(const int* ls, const int* lc, int lo,
                       const int* rs, const int* rc, int ro, F&& f) {
    for (int i = 0; i < lc[D]; ++i) {
        if constexpr (D == 0) f(lo, ro);
        else _sec_walk2<D - 1>(ls, lc, lo, rs, rc, ro, f);
        lo += ls[D];
        ro += rs[D];
    }
}

// True when both sections have the same count in every dimension — the
// precondition of the nested walk above.
template<int R>
inline bool _sec_walk2_ok(const int* lc, const int* rc) {
    for (int d = 0; d < R; ++d) if (lc[d] != rc[d]) return false;
    return true;
}

// Three-way form, for a section expression with TWO section leaves.  Same
// by-value rule and same precondition, all three agreeing: _sec_walk3_ok.
template<int D, typename F>
inline void _sec_walk3(const int* as, const int* ac, int ao,
                       const int* bs, const int* bc, int bo,
                       const int* cs, const int* cc, int co, F&& f) {
    for (int i = 0; i < ac[D]; ++i) {
        if constexpr (D == 0) f(ao, bo, co);
        else _sec_walk3<D - 1>(as, ac, ao, bs, bc, bo, cs, cc, co, f);
        ao += as[D];
        bo += bs[D];
        co += cs[D];
    }
}

template<int R>
inline bool _sec_walk3_ok(const int* ac, const int* bc, const int* cc) {
    for (int d = 0; d < R; ++d) if (ac[d] != bc[d] || ac[d] != cc[d]) return false;
    return true;
}

// The general walk: each side advances through its OWN element order and the
// pair stops after the smallest TOTAL.  Correct for any two sections, which
// is why it is the fallback, but its per-element carry branch costs ~6x.
template<int R>
struct _sec_odo {
    const int* _step;
    const int* _cnt;
    int _idx[R];
    int _o;
    _sec_odo(const int* off, const int* step, const int* cnt)
        : _step(step), _cnt(cnt), _o(0) {
        for (int d = 0; d < R; ++d) { _idx[d] = 0; _o += off[d]; }
    }
    int first() const { return _o; }
    int next() {
        for (int d = 0; d < R; ++d) {
            if (++_idx[d] < _cnt[d]) { _o += _step[d]; return _o; }
            _o -= _step[d] * (_cnt[d] - 1);
            _idx[d] = 0;
        }
        return _o;
    }
};

// True when two sections of the SAME array may share storage.  Fortran
// intrinsic assignment behaves as though the right-hand side were fully
// evaluated before any element of the left-hand side is stored, so an
// in-place element walk is only legal when the two do NOT overlap:
// ``A(2:6) = A(1:5)`` (A = 10 20 30 40 50 60 70 80) stored A[1]=A[0], then
// A[2]=A[1] — the value it had just written — and collapsed the whole
// destination onto 10.
//
// A different base pointer means a different array, so the offsets below —
// all relative to their own base — would not be comparable and the sections
// cannot overlap.  Within one array the bases are equal (the section scan
// leaves the base at the array start and puts the difference in the
// offsets), so the per-dimension spans are directly comparable.  The span
// is conservative (a strided section's span includes its gaps): a false
// "overlaps" costs one temporary, a false "disjoint" is a wrong answer.
template<typename T, int R>
inline bool _sec_overlaps(T* ap, const int* aoff, const int* astep,
                          const int* acnt, const int* aext,
                          T* bp, const int* boff, const int* bstep,
                          const int* bcnt, const int* bext) {
    if (ap != bp) return false;
    ptrdiff_t a_lo = 0, a_hi = 0, b_lo = 0, b_hi = 0;
    for (int d = 0; d < R; ++d) {
        ptrdiff_t as = astep[d] * (ptrdiff_t)aext[d];   // this dim's flat stride
        ptrdiff_t ae = (acnt[d] > 0) ? as * (acnt[d] - 1) : 0;
        a_lo += aoff[d] + (ae < 0 ? ae : 0);
        a_hi += aoff[d] + (ae > 0 ? ae : 0);
        ptrdiff_t bs = bstep[d] * (ptrdiff_t)bext[d];
        ptrdiff_t be = (bcnt[d] > 0) ? bs * (bcnt[d] - 1) : 0;
        b_lo += boff[d] + (be < 0 ? be : 0);
        b_hi += boff[d] + (be > 0 ? be : 0);
    }
    return !(a_hi < b_lo || b_hi < a_lo);
}

template<typename T, int R>
class arrs_section {
public:
    //: This operand IS a section (F2018 9.5.3.2: a section is an array of its
    //: own rank), which the runtime's one section predicate reads.  It matters
    //: to ``ac_values``: an array-constructor ac-value that is a section must
    //: go through ``to_arr()`` rather than ``data()``, because ``data()`` is
    //: only the flat buffer for a UNIT-STRIDE section — a reversed one
    //: (``c(3:2:-1,:)``) has no contiguous run and ``data()`` asserts exactly
    //: that (measured: gap_dg_array_initializer_2 aborted there).
    static constexpr bool _f2c_is_array_section = true;
    template<std::size_t... Is>
    __attribute__((always_inline)) void _init_from(
        const int* off, const int* step, const int* cnt, const int* ext,
        std::index_sequence<Is...>) {
        ((_off[Is] = off[Is], _step[Is] = step[Is],
          _cnt[Is] = cnt[Is], _ext[Is] = ext[Is]), ...);
    }
    __attribute__((always_inline))
    arrs_section(T* base, const int* off, const int* step, const int* cnt,
                 const int* ext)
        : _p(base) {
        _init_from(off, step, cnt, ext, std::make_index_sequence<R>{});
    }
    static constexpr int rank() { return R; }
    // The section's own RANK, mirroring ``f2c::arr``'s constant: every
    // subscript was a triplet, so this IS the section's rank (F2018
    // 9.5.3.2).  The flat ``to_arr()`` below drops it on purpose (that is
    // what an assignment wants), and a reader that needs the shape —
    // comparison against a rank-N array — reads this and ``to_arr_ranked``.
    static constexpr int _f2c_rank = R;
    int extent(int d) const { return _cnt[d]; }
    int lbound(int) const { return 1; }
    __attribute__((always_inline)) int size() const { return _count(); }
    __attribute__((always_inline)) int capacity() const { return _count(); }
    template<typename Src>
    void assign_elements(const Src& src) { *this = src; }
    // IS_CONTIGUOUS's answer for THIS section (F2018 16.9.96): walking the
    // section in array element order, each dimension's step must be the
    // running count of the ones before it.  A dim with step 0 was a SCALAR
    // subscript — dropped from the section's rank (F2018 9.5.3.2), so it
    // contributes neither a step nor an extent.  The answer is stated here
    // because it is the only place it survives: the materialized form
    // (``to_arr``) is a dense temporary by construction.
    bool contiguous() const {
        long long run = 1;
        for (int d = 0; d < R; ++d) {
            if (_step[d] == 0) continue;
            if (_step[d] != run) return false;
            run *= _cnt[d];
        }
        return true;
    }
    // A CONTIGUOUS section (every step == the dimension's flat stride) is
    // already linear in storage, so its first element is a valid buffer and
    // the rank-1 intrinsics (sum/product/maxval — they read data()+capacity)
    // see the right elements.  A strided section is NOT contiguous, and
    // handing out a pointer would make those intrinsics read the gaps; the
    // lowering's fast path is guarded to unit-stride sections, and this
    // asserts the invariant rather than silently mis-summing.
    T* data() const {
        // Handing out a buffer is only meaningful for a CONTIGUOUS section
        // (every step equal to that dimension's flat stride): then the
        // elements lie in storage order and the rank-1 intrinsics that read
        // data()+capacity see exactly the section.  A strided section has
        // gaps, so its buffer would NOT be the section — assert rather than
        // silently mis-read (the lowering's section fast path is guarded to
        // unit-stride sections; to_arr() is the general route).
        //
        // The start is the SUM of every dimension's offset, not _off[0]:
        // ``a({0,9}, 3)`` offsets 0 in dim 0 and 20 in dim 1 (column 3), so
        // _off[0] alone hands back column 1.  The per-dimension offsets are
        // additive because a unit-stride section is what the loop above
        // just asserted.
        int o = 0;
        for (int d = 0; d < R; ++d) {
            // A dimension of ONE element contributes no stride, so it is
            // contiguous whatever its step says — including the 0 a BARE
            // subscript carries (``range::scalar``), which is what tells a
            // scalar subscript from a one-element range.
            assert(_cnt[d] <= 1 || _step[d] == _flat_stride(d)
                   || (_step[d] == 0 && _cnt[d] == 1));
            o += _off[d];
        }
        return _p + o;
    }

    // The FIRST element in array element order, whatever the strides are.
    //
    // ``data()`` above hands out a BUFFER, which only a contiguous section
    // has; it asserts otherwise.  An IDENTITY question — does this designator
    // denote the same storage another designator does? (F2018 16.9.160, which
    // is what ``ASSOCIATED`` asks) — needs only the address of the element
    // the walk starts at, and a strided section has that as surely as a dense
    // one.  Same arithmetic as ``data()``: the start is the SUM of every
    // dimension's offset.
    T* first_elem() const {
        int o = 0;
        for (int d = 0; d < R; ++d) o += _off[d];
        return _p + o;
    }

    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 1) && (sizeof...(I) <= R)
                 && (std::is_integral_v<std::decay_t<I>> && ...), int> = 0>
    T& operator()(I... idx) const {
        if constexpr (sizeof...(I) == R) {
            int is[R] = {static_cast<int>(idx)...};
            int o = 0;
            for (int d = 0; d < R; ++d) o += _off[d] + (is[d] - 1) * _step[d];
            return _p[o];
        } else {
            int is[sizeof...(I)] = {static_cast<int>(idx)...};
            int o = 0;
            int k = 0;
            for (int d = 0; d < R; ++d) {
                o += _off[d];
                if (_step[d] != 0 && k < static_cast<int>(sizeof...(I))) {
                    o += (is[k++] - 1) * _step[d];
                }
            }
            return _p[o];
        }
    }
    T& flat_elem(int i) const { return _p[_flat(i)]; }

    // ── The SECTION's own rank and extents ────────────────────────────
    // A section is itself an array (F2018 9.5.3.2), and its rank is the
    // number of SUBSCRIPTED dimensions: a scalar subscript drops its
    // dimension, a triplet or vector subscript keeps it.  ``R`` above is the
    // PARENT's rank and is not the answer — ``a(3, 1:5)`` is rank one.
    //
    // The distinction is already recorded by the scan that built this object:
    // a scalar subscript is stored with step 0 and count 1 (``_sec_scan``),
    // while a kept dimension has the stride of the parent's storage.  That is
    // what makes the stride, not the count, the thing to ask.
    //
    // SHAPE / LBOUND / UBOUND report these two facts about a section, which
    // is why they are stated here rather than re-derived by each caller: a
    // caller holding only ``extent(d)`` would have to guess which of the
    // parent's dimensions the section kept.
    int section_rank() const {
        int n = 0;
        for (int d = 0; d < R; ++d) if (_step[d] != 0) ++n;
        return n;
    }
    // The k-th (1-based) KEPT dimension's extent — the section's own SHAPE
    // element.  Out of range answers 0, which is also what a kept dimension
    // whose range is empty answers (the standard's zero extent, not a
    // negative one).
    int section_extent(int k) const {
        for (int d = 0; d < R; ++d)
            if (_step[d] != 0 && --k == 0) return _cnt[d];
        return 0;
    }
    // The k-th (1-based) KEPT dimension's ELEMENT STEP, in the parent's
    // elements — the companion of ``section_extent`` and the same walk, so a
    // reader that needs the section's SHAPE and its ASSOCIATION reads one
    // convention.  A consumer that records the section as a pointer's
    // association needs both: the extents alone describe a DENSE run, and a
    // strided section is not one (``tgt(::2,::2)`` visits every other column
    // and every other row, two parent elements and eight apart).
    int section_step(int k) const {
        for (int d = 0; d < R; ++d)
            if (_step[d] != 0 && --k == 0) return _step[d];
        return 0;
    }

    // ── Lazy-expression protocol ──────────────────────────────────────
    // What the lazy nodes above call, and what a fused operator= walks.
    // ``_read(o)`` takes a FLAT storage offset — the thing an odometer
    // yields — not a logical element index, which is why the destination
    // can use it without paying _flat()'s per-element %-chain.
    template<std::size_t... Is>
    __attribute__((always_inline)) int _count_unrolled(std::index_sequence<Is...>) const {
        int n = 1;
        ((n *= _cnt[Is]), ...);
        return n;
    }
    __attribute__((always_inline)) int _count() const {
        return _count_unrolled(std::make_index_sequence<R>{});
    }
    T _read(int o) const { return _p[o]; }
    const int* _step_ptr() const { return _step; }
    const int* _cnt_ptr() const { return _cnt; }
    const int* _off_ptr() const { return _off; }

    // Whole-section write, from a scalar or from any array operand.
    //
    // F2018 10.2.1.3 splits the two cases by the OPERAND, not by what C++
    // happens to accept: an ARRAY expr assigns element by element, and only
    // a SCALAR expr is assigned to every element.  So the array question is
    // asked first, through the runtime's one array-operand hook (``to_arr()``
    // — see ``_has_to_arr`` above, the same predicate every element-wise
    // operator uses).
    //
    // Askability alone cannot answer it, and that is not hypothetical: a
    // derived type with an unconstrained structure constructor — emitted for
    // EVERY type that has an array component — is assignable from ANY array
    // value through that constructor.  Keying on assignability therefore
    // broadcast a whole array into every element through the constructor,
    // and the constructor's own component assignment then failed on the
    // element type (measured: gap_dg_pr115260's
    // ``fieldset(2,1:4) = <copy-in temp>``, "cannot convert 'const
    // field_type' to 'float'" from field_type's ``data`` component).
    //
    // A SCALAR rhs still needs no materialization — in particular a
    // CHARACTER literal (``w(:,:) = "abc"``), which is neither assignable
    // through the type-only test's ``const char(&)[M]`` binding nor an array
    // operand, and which F2018 10.2.1.3 broadcasts to every element
    // (gap_dg_char_length_8).
    template<typename V>
    __attribute__((noinline)) arrs_section& _assign_slow(const V& v) {
        if constexpr (_has_to_arr<std::decay_t<V>>::value) {
            decltype(auto) av = [&]() -> decltype(auto) {
                if constexpr (_is_arr_type<std::decay_t<V>>::value) return (v);
                else return v.to_arr();
            }();
            int n = _count();
            int ds = 0, dstep = 1;
            const int m = n < av.size() ? n : av.size();
            if (m > 0 && _linear(ds, dstep)) {
                T* d = _p + ds;
                const auto* sp = av.data();
                const std::uintptr_t d0 = reinterpret_cast<std::uintptr_t>(d);
                const std::uintptr_t d1 = reinterpret_cast<std::uintptr_t>(d + static_cast<std::ptrdiff_t>(m - 1) * dstep);
                const std::uintptr_t s0 = reinterpret_cast<std::uintptr_t>(sp);
                const std::uintptr_t s1 = reinterpret_cast<std::uintptr_t>(sp + (m - 1));
                const std::uintptr_t dlo = d0 < d1 ? d0 : d1, dhi = d0 < d1 ? d1 : d0;
                if (dhi < s0 || s1 < dlo) {
                    if (dstep == 1) { for (int i = 0; i < m; ++i) d[i] = sp[i]; }
                    else { for (int i = 0; i < m; ++i) d[static_cast<std::ptrdiff_t>(i) * dstep] = sp[i]; }
                    return *this;
                }
            }
            if constexpr (R == 2) {
                if (m > 0 && m == n) {
                    const auto* sp = av.data();
                    const std::ptrdiff_t s0 = _step[0], s1 = _step[1];
                    const int c0 = _cnt[0], c1 = _cnt[1];
                    const std::ptrdiff_t base = static_cast<std::ptrdiff_t>(_off[0]) + static_cast<std::ptrdiff_t>(_off[1]);
                    const std::ptrdiff_t e0_span = static_cast<std::ptrdiff_t>(c0 - 1) * s0;
                    const std::ptrdiff_t e1_span = static_cast<std::ptrdiff_t>(c1 - 1) * s1;
                    const std::ptrdiff_t omin = base + (e0_span < 0 ? e0_span : 0) + (e1_span < 0 ? e1_span : 0);
                    const std::ptrdiff_t omax = base + (e0_span > 0 ? e0_span : 0) + (e1_span > 0 ? e1_span : 0);
                    const std::uintptr_t dlo = reinterpret_cast<std::uintptr_t>(_p + omin);
                    const std::uintptr_t dhi = reinterpret_cast<std::uintptr_t>(_p + omax);
                    const std::uintptr_t slo = reinterpret_cast<std::uintptr_t>(sp);
                    const std::uintptr_t shi = reinterpret_cast<std::uintptr_t>(sp + (m - 1));
                    if (dhi < slo || shi < dlo) {
                        T* __restrict dcol = _p + base;
                        const auto* __restrict scol = sp;
                        if (s0 == 1) {
                            for (int j = 0; j < c1; ++j) {
                                for (int i = 0; i < c0; ++i) dcol[i] = scol[i];
                                dcol += s1;
                                scol += c0;
                            }
                        } else {
                            for (int j = 0; j < c1; ++j) {
                                for (int i = 0; i < c0; ++i) dcol[static_cast<std::ptrdiff_t>(i) * s0] = scol[i];
                                dcol += s1;
                                scol += c0;
                            }
                        }
                        return *this;
                    }
                }
            }
            for (int i = 0; i < n && i < av.size(); ++i) _p[_flat(i)] = av(i + 1);
        } else {
            int n = _count();
            int ds = 0, dstep = 1;
            if (_linear(ds, dstep)) {
                T* d = _p + ds;
                if (dstep == 1) { for (int i = 0; i < n; ++i) d[i] = v; }
                else { for (int i = 0; i < n; ++i) d[static_cast<std::ptrdiff_t>(i) * dstep] = v; }
            } else {
                for (int i = 0; i < n; ++i) _p[_flat(i)] = v;
            }
        }
        return *this;
    }

    template<typename, int> friend class arrs_section;

    template<typename U, int R2>
    __attribute__((always_inline)) bool _assign_section(const arrs_section<U, R2>& src) {
        if constexpr (std::is_arithmetic_v<T> && std::is_arithmetic_v<U>) {
            const int n = _count();
            if (n <= 0) return true;
            if (n != src._count()) return false;
            int ds = 0, dstep = 1, ss = 0, sstep = 1;
            if (_linear(ds, dstep) && src._linear(ss, sstep)) {
                T* d = _p + ds;
                const U* s = src._p + ss;
                const std::uintptr_t d0 = reinterpret_cast<std::uintptr_t>(d);
                const std::uintptr_t d1 = reinterpret_cast<std::uintptr_t>(d + static_cast<std::ptrdiff_t>(n - 1) * dstep);
                const std::uintptr_t s0 = reinterpret_cast<std::uintptr_t>(s);
                const std::uintptr_t s1 = reinterpret_cast<std::uintptr_t>(s + static_cast<std::ptrdiff_t>(n - 1) * sstep);
                const std::uintptr_t dlo = d0 < d1 ? d0 : d1, dhi = d0 < d1 ? d1 : d0;
                const std::uintptr_t slo = s0 < s1 ? s0 : s1, shi = s0 < s1 ? s1 : s0;
                if (dhi < slo || shi < dlo || (d0 == s0 && dstep == sstep)) {
                    if (dstep == 1 && sstep == 1) {
                        for (int i = 0; i < n; ++i) d[i] = static_cast<T>(s[i]);
                    } else if (dstep == 1) {
                        for (int i = 0; i < n; ++i) d[i] = static_cast<T>(s[static_cast<std::ptrdiff_t>(i) * sstep]);
                    } else if (sstep == 1) {
                        for (int i = 0; i < n; ++i) d[static_cast<std::ptrdiff_t>(i) * dstep] = static_cast<T>(s[i]);
                    } else {
                        for (int i = 0; i < n; ++i)
                            d[static_cast<std::ptrdiff_t>(i) * dstep] = static_cast<T>(s[static_cast<std::ptrdiff_t>(i) * sstep]);
                    }
                    return true;
                }
                return false;
            }
            if constexpr (R >= 2 && R2 >= 2) {
                T* db = nullptr;
                int dc0 = 0, ds0 = 0, dc1 = 0, ds1 = 0;
                U* sb = nullptr;
                int sc0 = 0, ss0 = 0, sc1 = 0, ss1 = 0;
                if (_plane2d(db, dc0, ds0, dc1, ds1) && src._plane2d(sb, sc0, ss0, sc1, ss1)
                    && dc0 == sc0 && dc1 == sc1) {
                    const long long dsp0 = static_cast<long long>(dc0 - 1) * ds0;
                    const long long dsp1 = static_cast<long long>(dc1 - 1) * ds1;
                    const long long dmn = (dsp0 < 0 ? dsp0 : 0) + (dsp1 < 0 ? dsp1 : 0);
                    const long long dmx = (dsp0 > 0 ? dsp0 : 0) + (dsp1 > 0 ? dsp1 : 0);
                    const long long ssp0 = static_cast<long long>(sc0 - 1) * ss0;
                    const long long ssp1 = static_cast<long long>(sc1 - 1) * ss1;
                    const long long smn = (ssp0 < 0 ? ssp0 : 0) + (ssp1 < 0 ? ssp1 : 0);
                    const long long smx = (ssp0 > 0 ? ssp0 : 0) + (ssp1 > 0 ? ssp1 : 0);
                    const std::uintptr_t dlo = reinterpret_cast<std::uintptr_t>(db + dmn);
                    const std::uintptr_t dhi = reinterpret_cast<std::uintptr_t>(db + dmx);
                    const std::uintptr_t slo = reinterpret_cast<std::uintptr_t>(sb + smn);
                    const std::uintptr_t shi = reinterpret_cast<std::uintptr_t>(sb + smx);
                    if (dhi < slo || shi < dlo || (reinterpret_cast<std::uintptr_t>(db) == reinterpret_cast<std::uintptr_t>(sb) && ds0 == ss0 && ds1 == ss1)) {
                        if (ds0 == 1 && ss0 == 1) {
                            for (int j = 0; j < dc1; ++j) {
                                T* __restrict dcol = db + static_cast<std::ptrdiff_t>(j) * ds1;
                                const U* __restrict scol = sb + static_cast<std::ptrdiff_t>(j) * ss1;
                                for (int i = 0; i < dc0; ++i) dcol[i] = static_cast<T>(scol[i]);
                            }
                        } else {
                            for (int j = 0; j < dc1; ++j) {
                                T* dcol = db + static_cast<std::ptrdiff_t>(j) * ds1;
                                const U* scol = sb + static_cast<std::ptrdiff_t>(j) * ss1;
                                for (int i = 0; i < dc0; ++i)
                                    dcol[static_cast<std::ptrdiff_t>(i) * ds0] = static_cast<T>(scol[static_cast<std::ptrdiff_t>(i) * ss0]);
                            }
                        }
                        return true;
                    }
                }
            }
        }
        return false;
    }

    template<typename U, int R2,
             std::enable_if_t<!(std::is_same_v<U, T> && R2 == R), int> = 0>
    __attribute__((always_inline))
    arrs_section& operator=(const arrs_section<U, R2>& v) {
        if (_assign_section(v)) return *this;
        return _assign_slow(v);
    }

    template<typename V,
             std::enable_if_t<!std::is_same_v<std::decay_t<V>, arrs_section>, int> = 0>
    __attribute__((always_inline))
    arrs_section& operator=(const V& v) {
        using DV = std::decay_t<V>;
        if constexpr (_is_ew_expr<DV>::value) {
            if (_assign_ew(v)) return *this;
            return _assign_slow(v);
        } else if constexpr (R >= 2 && is_f2c_array_v<DV>) {
            if constexpr (array_traits<DV>::has_data
                          && f2c_result_rank_v<DV> == 2
                          && _is_array_elem_v<T>
                          && _is_array_elem_v<std::decay_t<f2c_elem_t<DV>>>) {
                using Traits = array_traits<DV>;
                using U = std::decay_t<f2c_elem_t<DV>>;
                T* db = nullptr;
                int dc0 = 0, ds0 = 0, dc1 = 0, ds1 = 0;
                if (Traits::runtime_contiguous(v) && _plane2d(db, dc0, ds0, dc1, ds1)) {
                    const int n_src = static_cast<int>(Traits::size(v));
                    if (dc0 > 0 && dc1 > 0 && n_src == dc0 * dc1) {
                        const U* sb = Traits::data(v);
                        const std::ptrdiff_t dsp0 = static_cast<std::ptrdiff_t>(dc0 - 1) * ds0;
                        const std::ptrdiff_t dsp1 = static_cast<std::ptrdiff_t>(dc1 - 1) * ds1;
                        const std::ptrdiff_t dmn = (dsp0 < 0 ? dsp0 : 0) + (dsp1 < 0 ? dsp1 : 0);
                        const std::ptrdiff_t dmx = (dsp0 > 0 ? dsp0 : 0) + (dsp1 > 0 ? dsp1 : 0);
                        const std::uintptr_t dlo = reinterpret_cast<std::uintptr_t>(db + dmn);
                        const std::uintptr_t dhi = reinterpret_cast<std::uintptr_t>(db + dmx) + sizeof(T) - 1;
                        const std::uintptr_t slo = reinterpret_cast<std::uintptr_t>(sb);
                        const std::uintptr_t shi = reinterpret_cast<std::uintptr_t>(sb + n_src - 1) + sizeof(U) - 1;
                        if (dhi < slo || shi < dlo) {
                            if (ds0 == 1) {
                                for (int j = 0; j < dc1; ++j) {
                                    T* __restrict dcol = db + static_cast<std::ptrdiff_t>(j) * ds1;
                                    const U* __restrict scol = sb + static_cast<std::ptrdiff_t>(j) * dc0;
                                    if constexpr (std::is_same_v<T, U> && std::is_trivially_copyable_v<T>) {
                                        detail::raw_memcpy(dcol, scol, static_cast<std::size_t>(dc0) * sizeof(T));
                                    } else {
                                        for (int i = 0; i < dc0; ++i) dcol[i] = static_cast<T>(scol[i]);
                                    }
                                }
                            } else {
                                for (int j = 0; j < dc1; ++j) {
                                    T* dcol = db + static_cast<std::ptrdiff_t>(j) * ds1;
                                    const U* scol = sb + static_cast<std::ptrdiff_t>(j) * dc0;
                                    for (int i = 0; i < dc0; ++i)
                                        dcol[static_cast<std::ptrdiff_t>(i) * ds0] = static_cast<T>(scol[i]);
                                }
                            }
                            return *this;
                        }
                    }
                }
            }
            return _assign_slow(v);
        } else {
            return _assign_slow(v);
        }
    }
    // Whole-section write from an ARRAY CONSTRUCTOR (``a(1, 1:5, 2) =
    // (/1,2,3,4,5/)``).  Fortran distributes the constructor's elements
    // positionally over the section in column-major order — exactly the
    // order ``_flat(lin)`` walks — so the whole statement stays the single
    // readable line it is in the source, instead of dropping to the
    // ``raw_array_slice_write`` helper (which spells out extents, bounds,
    // lo/hi/step and a flattened element list, none of which appear in the
    // Fortran).  Without this overload the compiler's implicit copy
    // assignment would be the only candidate and the constructor could not
    // bind at all.
    arrs_section& operator=(std::initializer_list<T> il) {
        int n = _count();
        int i = 0;
        for (const T& v : il) {
            if (i >= n) break;
            _p[_flat(i++)] = v;
        }
        return *this;
    }
    arrs_section(const arrs_section&) = default;
    __attribute__((always_inline))
    arrs_section& operator=(const arrs_section& s) {
        if (this == &s) return *this;
        int n = _count() < s._count() ? _count() : s._count();
        // A destination that OVERLAPS its source must not be written in
        // place (Fortran evaluates the RHS first — see _sec_overlaps).
        // Only a genuine overlap pays for the temporary.
        if (_sec_overlaps<T, R>(_p, _off, _step, _cnt, _ext,
                                s._p, s._off, s._step, s._cnt, s._ext)) {
            std::vector<T> tmp((size_t)n);
            for (int i = 0; i < n; ++i) tmp[(size_t)i] = s._p[s._flat(i)];
            for (int i = 0; i < n; ++i) _p[_flat(i)] = tmp[(size_t)i];
            return *this;
        }
        int ds = 0, dstep = 1, ss = 0, sstep = 1;
        if (_linear(ds, dstep) && s._linear(ss, sstep)) {
            T* d = _p + ds;
            const T* sp = s._p + ss;
            if (dstep == 1 && sstep == 1) { for (int i = 0; i < n; ++i) d[i] = sp[i]; }
            else {
                for (int i = 0; i < n; ++i)
                    d[static_cast<std::ptrdiff_t>(i) * dstep] = sp[static_cast<std::ptrdiff_t>(i) * sstep];
            }
            return *this;
        }
        if constexpr (R == 2) {
            if (_cnt[0] == s._cnt[0] && _cnt[1] == s._cnt[1]) {
                const int c0 = _cnt[0], c1 = _cnt[1];
                const std::ptrdiff_t ds0 = _step[0], ds1 = _step[1];
                const std::ptrdiff_t ss0 = s._step[0], ss1 = s._step[1];
                T* __restrict dcol = _p + static_cast<std::ptrdiff_t>(_off[0]) + static_cast<std::ptrdiff_t>(_off[1]);
                const T* __restrict scol = s._p + static_cast<std::ptrdiff_t>(s._off[0]) + static_cast<std::ptrdiff_t>(s._off[1]);
                if (ds0 == 1 && ss0 == 1) {
                    for (int j = 0; j < c1; ++j) {
                        for (int i = 0; i < c0; ++i) dcol[i] = scol[i];
                        dcol += ds1;
                        scol += ss1;
                    }
                } else {
                    for (int j = 0; j < c1; ++j) {
                        for (int i = 0; i < c0; ++i)
                            dcol[static_cast<std::ptrdiff_t>(i) * ds0] = scol[static_cast<std::ptrdiff_t>(i) * ss0];
                        dcol += ds1;
                        scol += ss1;
                    }
                }
                return *this;
            }
        }
        for (int i = 0; i < n; ++i) _p[_flat(i)] = s._p[s._flat(i)];
        return *this;
    }

    // Read as a value in column-major order — the order slice() produced.
    //
    // The walk is the same nested-loop shape as the fused writes, and for the
    // same reason: _flat(i) reaches the same element but pays an R-deep %//
    // chain for it, once per element.  This is the materialization path every
    // context that READS a section takes (``b = b + sec*k``, an intrinsic
    // argument), so on MYSTRAN's MITC8_B — which does exactly that once per
    // integration point — the difference showed up as 7.7% of the whole run
    // in arrs_section<...>::to_arr self time, against 0.01% before the
    // section form was introduced.
    //
    // Both sides advance by a constant: the source by its own steps, the
    // destination by the flat strides of the contiguous result.  A captured
    // ``k++`` instead leaves the counter in memory and gives back most of the
    // win (measured on the (6, 6*elgp, 1) shape: 9.5ms via _flat, 6.7ms with
    // such a counter, 4.2ms walking both).
    arr<T, 1> to_arr() const {
        arr<T, 1> r(_count());
        // A section of an UNASSOCIATED array materializes empty instead of
        // walking it.  Reading through an unassociated pointer is undefined in
        // Fortran too, so any value here is as good as another — but a walk is
        // not: the base pointer is null, the flattened offsets are whatever the
        // subscripts computed, and dereferencing null is a SIGSEGV.
        //
        // Not hypothetical: tests/e2e_single/sizeRev.f declares a Cray pointer,
        // never assigns it, and slices it.  The generated code is
        // `sfdamvect1.set_ptr((f2c_r8*)(intptr_t)0, {3, 10, 0})` followed by
        // `uvect0({1,3}) = sfdamvect1({1,3}, icut, md)` with both scalar
        // subscripts 0 — offsets of -33 into a null base.  That program used to
        // survive only because its whole computation is dead (uvect0 is never
        // used) and g++ >= -O2 deleted the loop; at -O0 and -O1 it segfaulted.
        // Changing the array's storage moved it off the deletable path, and the
        // test then crashed at every level.
        if (_p == nullptr) return r;
        int dstep[R];
        int acc = 1;
        for (int d = 0; d < R; ++d) { dstep[d] = acc; acc *= _cnt[d]; }
        int so = 0;
        for (int d = 0; d < R; ++d) so += _off[d];
        _sec_walk2<R - 1>(_step, _cnt, so, dstep, _cnt, 0,
                          [&](int so2, int do2) { r._data.data()[do2] = _p[so2]; });
        return r;
    }
    operator arr<T, 1>() const { return to_arr(); }

    // ── Rank-PRESERVING materialization ───────────────────────────────
    // A section is itself an array (F2018 9.5.3.2) whose rank is the number
    // of SUBSCRIPTED dimensions — a scalar subscript drops its dimension —
    // and a context that consumes the value as an array of a known rank
    // needs that shape: an intrinsic with a DIM= argument needs a second
    // dimension to reduce over (``MINLOC(b(::2,::2), DIM=1)``), and a
    // POINTER association takes the section's own rank and extents
    // (``dla => dda(2:3, 1:3:-1, nf2, nf5:nf2:mf2)`` binds a rank-3
    // pointer, so a rank-1 temporary has no ``bind_to`` to land in — it did
    // not compile at all).  ``to_arr()`` above is deliberately the FLAT form
    // every assignment/read context wants; this is the same walk keeping the
    // section's own shape.
    //
    // ``SR`` is the SECTION's rank, which this class cannot state as a
    // constant: ``R`` is the PARENT's, and how many dimensions a section
    // keeps is a fact of the subscripts the caller wrote, not of the base.
    // The caller knows it (the lowering counts its own range subscripts), so
    // it is passed here.  ``section_rank()`` above is the same rule asked at
    // run time, and the two must agree — the kept dimensions ARE the ones
    // with a nonzero step.
    //
    // Omitting ``SR`` asks for the PARENT's rank, which is what a reader
    // that knows the operand only as "a section of a rank-R array" states
    // (``_cmp_common_rank`` compares ``_f2c_rank``, and that constant IS the
    // parent's): a scalar subscript then contributes a length-1 dimension
    // rather than dropping out, so the result still conforms to the other
    // side of the comparison.
    template<int SR = R>
    arr<T, SR> to_arr_ranked() const {
        std::array<int, SR> dims{};
        // The kept dimensions, in the order the section walks them.
        int kept = 0;
        for (int d = 0; d < R; ++d) if (_step[d] != 0) ++kept;
        const bool reduce = (SR == kept);
        if (reduce) {
            int k = 0;
            for (int d = 0; d < R && k < SR; ++d)
                if (_step[d] != 0) dims[k++] = _cnt[d];
        } else {
            for (int d = 0; d < R && d < SR; ++d) dims[d] = _cnt[d];
        }
        arr<T, SR> r(dims);
        if (_p == nullptr) return r;
        // The destination's flat stride per PARENT dimension: a kept
        // dimension advances by the product of the kept dimensions below it,
        // a dropped one contributes nothing.  Handing ``_sec_walk2`` this
        // array as its ``rs`` keeps ONE walk over the parent's shape for
        // both the reduced and the parent-ranked form.
        int dstep[R];
        int acc = 1;
        for (int d = 0; d < R; ++d) {
            if (reduce && _step[d] == 0) { dstep[d] = 0; continue; }
            dstep[d] = acc;
            acc *= _cnt[d];
        }
        int so = 0;
        for (int d = 0; d < R; ++d) so += _off[d];
        _sec_walk2<R - 1>(_step, _cnt, so, dstep, _cnt, 0,
                          [&](int so2, int do2) { r._data.data()[do2] = _p[so2]; });
        return r;
    }

    // ── Support for the lazy element-wise expressions (``_ew_*``) ──────
    // The section as the leaf of such a tree: itself, the address the walk
    // starts at, and — when the section is ONE arithmetic run of storage —
    // the (start, stride) pair a single counter can walk.  A section is such
    // a run when at most one dimension is longer than one element (``a(1,:)``,
    // ``a(:,j)``), or when every kept dimension's step is the running product
    // of the counts before it (a dense block).  Anything else answers false
    // and is walked through ``_flat``.
    const arrs_section& _leaf() const { return *this; }
    T _apply(T v) const { return v; }
    const T* _base() const { return _p; }
    int _flat_at(int i) const { return _flat(i); }
    template<std::size_t... Is>
    __attribute__((always_inline)) bool _linear_unrolled(
        int& start, int& stride, std::index_sequence<Is...>) const {
        start = 0; stride = 1;
        int active = 0, sdim = 0;
        long long run = 1;
        bool dense = true;
        bool has_empty = false;
        auto step_d = [&](int d) __attribute__((always_inline)) {
            start += _off[d];
            if (_cnt[d] == 0) { has_empty = true; return; }
            if (_cnt[d] > 1) {
                ++active; sdim = d;
                if (_step[d] != run) dense = false;
                run *= _cnt[d];
            }
        };
        (step_d(static_cast<int>(Is)), ...);
        if (has_empty) return true;
        if (active == 0) return true;
        if (active == 1) { stride = _step[sdim]; return true; }
        return dense;
    }
    __attribute__((always_inline)) bool _linear(int& start, int& stride) const {
        return _linear_unrolled(start, stride, std::make_index_sequence<R>{});
    }
    __attribute__((always_inline)) bool _linear_span(const T*& p0, std::ptrdiff_t& stride, int& cnt) const {
        int start = 0, st = 1;
        cnt = _count();
        if (cnt <= 0) { p0 = nullptr; stride = 1; return true; }
        if (!_linear(start, st)) return false;
        p0 = _p + start;
        stride = static_cast<std::ptrdiff_t>(st);
        return true;
    }
    // Lowest and highest element ADDRESS the section touches (inclusive);
    // lo > hi for an empty section.  Used to decide whether two operands of a
    // fused store can overlap at all.
    void _mem_range(std::uintptr_t& lo, std::uintptr_t& hi) const {
        long long base = 0, mn = 0, mx = 0;
        for (int d = 0; d < R; ++d) {
            base += _off[d];
            if (_cnt[d] == 0) { lo = 1; hi = 0; return; }
            const long long span = static_cast<long long>(_cnt[d] - 1) * _step[d];
            if (span < 0) mn += span; else mx += span;
        }
        lo = reinterpret_cast<std::uintptr_t>(_p + base + mn);
        hi = reinterpret_cast<std::uintptr_t>(_p + base + mx);
    }
    // Fused store of a lazy element-wise expression: one pass, no temporary.
    // Declines (false) when the destination is not one arithmetic run, or when
    // an operand's storage overlaps it other than element-for-element — the
    // caller then materializes the right-hand side first, which is always
    // correct.
    // Extract an exact 2-D sub-plane (base, c0, s0, c1, s1) when exactly 2
    // dimensions of this section are active (_step[d] != 0).  Covers both
    // rank-2 sub-blocks like a(1:m, 1:n) and rank-3+ slices like tot(1:m, 1:n, k).
    __attribute__((always_inline)) bool _plane2d(
        T*& base, int& c0, int& s0, int& c1, int& s1) const {
        if constexpr (R < 2) {
            (void)base; (void)c0; (void)s0; (void)c1; (void)s1;
            return false;
        } else {
            int active = 0;
            long long base_off = 0;
            int cc[2] = {0, 0}, ss[2] = {0, 0};
            for (int d = 0; d < R; ++d) {
                base_off += _off[d];
                if (_step[d] != 0) {
                    if (active >= 2) return false;
                    cc[active] = _cnt[d];
                    ss[active] = _step[d];
                    ++active;
                }
            }
            if (active != 2) return false;
            base = _p + base_off;
            c0 = cc[0]; s0 = ss[0]; c1 = cc[1]; s1 = ss[1];
            return true;
        }
    }

    template<typename V, typename = void>
    struct _ew_has_at2 : std::false_type {};
    template<typename V>
    struct _ew_has_at2<V, std::void_t<decltype(std::declval<const V&>()._at2(0, 0))>> : std::true_type {};

    template<typename V, typename = void>
    struct _ew_has_can_at2 : std::false_type {};
    template<typename V>
    struct _ew_has_can_at2<V, std::void_t<decltype(std::declval<const V&>()._can_at2(0, 0))>> : std::true_type {};

    template<typename V, typename = void>
    struct _ew_has_clash2d : std::false_type {};
    template<typename V>
    struct _ew_has_clash2d<V, std::void_t<decltype(std::declval<const V&>()._clash2d(
        std::uintptr_t{0}, std::uintptr_t{0}, std::uintptr_t{0}, 0, 0, 0, 0))>> : std::true_type {};

    template<typename V>
    __attribute__((always_inline)) bool _assign_ew(const V& e0) {
        if constexpr (R >= 2 && _ew_has_at2<V>::value && _ew_has_can_at2<V>::value) {
            T* base = nullptr;
            int c0 = 0, s0 = 0, c1 = 0, s1 = 0;
            if (_plane2d(base, c0, s0, c1, s1)) {
                if (c0 <= 0 || c1 <= 0) return true;
                if (e0._can_at2(c0, c1)) {
                    const long long sp0 = static_cast<long long>(c0 - 1) * s0;
                    const long long sp1 = static_cast<long long>(c1 - 1) * s1;
                    const long long mn = (sp0 < 0 ? sp0 : 0) + (sp1 < 0 ? sp1 : 0);
                    const long long mx = (sp0 > 0 ? sp0 : 0) + (sp1 > 0 ? sp1 : 0);
                    const std::uintptr_t lo = reinterpret_cast<std::uintptr_t>(base + mn);
                    const std::uintptr_t hi = reinterpret_cast<std::uintptr_t>(base + mx);
                    const std::uintptr_t bp = reinterpret_cast<std::uintptr_t>(base);
                    bool clash = false;
                    if constexpr (_ew_has_clash2d<V>::value) {
                        clash = e0._clash2d(lo, hi, bp, c0, s0, c1, s1);
                    } else {
                        clash = e0._clash(lo, hi, 0, 0);
                    }
                    if (!clash) {
                        const V e = e0;
                        if (s0 == 1) {
                            for (int j = 0; j < c1; ++j) {
                                T* col = base + static_cast<std::ptrdiff_t>(j) * s1;
                                for (int i = 0; i < c0; ++i)
                                    col[i] = static_cast<T>(e._at2(i, j));
                            }
                        } else {
                            for (int j = 0; j < c1; ++j) {
                                T* col = base + static_cast<std::ptrdiff_t>(j) * s1;
                                for (int i = 0; i < c0; ++i)
                                    col[static_cast<std::ptrdiff_t>(i) * s0] = static_cast<T>(e._at2(i, j));
                            }
                        }
                        return true;
                    }
                    return false;
                }
            }
        }
        int ds = 0, dstep = 1;
        if (!_linear(ds, dstep)) return false;
        const int n = _count();
        const V e = e0;
        const int m = n < e._n() ? n : e._n();
        if (m <= 0) return true;
        T* d = _p + ds;
        const std::uintptr_t first = reinterpret_cast<std::uintptr_t>(d);
        const std::uintptr_t last = reinterpret_cast<std::uintptr_t>(d + static_cast<long long>(m - 1) * dstep);
        if (e._clash(first < last ? first : last, first < last ? last : first, first, dstep))
            return false;
        if constexpr (R == 2 && _ew_has_at2<V>::value) {
            if (dstep == 1 && _step[0] == 1 && _step[1] == _cnt[0] && m == n) {
                const int c0 = _cnt[0], c1 = _cnt[1];
                for (int j = 0; j < c1; ++j) {
                    T* col = d + static_cast<std::ptrdiff_t>(j) * c0;
                    for (int i = 0; i < c0; ++i) col[i] = static_cast<T>(e._at2(i, j));
                }
                return true;
            }
        }
        if (e._lin()) {
            if (dstep == 1) {
                if (e._unit()) {
                    F2C_IVDEP
                    for (int i = 0; i < m; ++i) d[i] = static_cast<T>(e._at_u(i));
                } else {
                    F2C_IVDEP
                    for (int i = 0; i < m; ++i) d[i] = static_cast<T>(e._at(i));
                }
            } else {
                F2C_IVDEP
                for (int i = 0; i < m; ++i) d[static_cast<long long>(i) * dstep] = static_cast<T>(e._at(i));
            }
        } else {
            for (int i = 0; i < m; ++i) d[static_cast<long long>(i) * dstep] = static_cast<T>(e._atg(i));
        }
        return true;
    }

private:
    int _flat_stride(int d) const {
        int fs = 1;
        for (int q = 0; q < d; ++q) fs *= _ext[q];
        return fs;
    }
    int _flat(int i) const {
        int o = 0, rem = i;
        for (int d = 0; d < R; ++d) {
            int k = _cnt[d] ? rem % _cnt[d] : 0;
            rem = _cnt[d] ? rem / _cnt[d] : 0;
            o += _off[d] + k * _step[d];
        }
        return o;
    }
    T* _p;
    int _off[R], _step[R], _cnt[R], _ext[R];
};
// ═══════════════════════════════════════════════════════════════
//  Lazy element-wise section expressions  (the ``_ew_*`` family)
//
//  Every arithmetic (non-bool) section expression — ``sec * 0.5``,
//  ``2.0 - sec``, ``c1*bm_a(1,:) + c2*bm_b(1,:)`` — lowers straight to a
//  small by-value ``_ew_*`` tree without the old truncating
//  ``arrs_section_scalar_op`` intermediate chain.  Leaves store their
//  section geometry BY VALUE, so temporary sections never dangle if a node
//  is captured in an ``auto`` variable (Probe E / Probe I).
//
//  Node protocol (all const):
//    value_type           promoted element type of the expression
//    _f2c_rank            parent/storage rank of the expression
//    _n()                 element count (INT_MAX for a scalar leaf)
//    _lin()               every section leaf is ONE arithmetic run of storage
//    _at(i) / _atg(i)     element i by counter / by the general ``_flat``
//    _clash(lo,hi,b,s)    could a leaf's storage overlap [lo,hi] other than
//                         element-for-element with a destination (b, stride s)?
//    to_arr()             flat rank-1 one-pass materialization
//    to_arr_ranked<SR>()  rank-preserving one-pass materialization
// ═══════════════════════════════════════════════════════════════
template<typename X, typename = void>
struct _ew_node_has_at2 : std::false_type {};
template<typename X>
struct _ew_node_has_at2<X, std::void_t<decltype(std::declval<const X&>()._at2(0, 0))>> : std::true_type {};

template<typename X, typename = void>
struct _ew_node_has_can_at2 : std::false_type {};
template<typename X>
struct _ew_node_has_can_at2<X, std::void_t<decltype(std::declval<const X&>()._can_at2(0, 0))>> : std::true_type {};

template<typename X, typename = void>
struct _ew_node_has_clash2d : std::false_type {};
template<typename X>
struct _ew_node_has_clash2d<X, std::void_t<decltype(std::declval<const X&>()._clash2d(
    std::uintptr_t{0}, std::uintptr_t{0}, std::uintptr_t{0}, 0, 0, 0, 0))>> : std::true_type {};

template<typename X>
__attribute__((always_inline)) inline bool _ew_can_at2_of(const X& x, int c0, int c1) {
    if constexpr (_ew_node_has_can_at2<X>::value) return x._can_at2(c0, c1);
    else return false;
}

template<typename X>
__attribute__((always_inline)) inline bool _ew_clash2d_of(
    const X& x, std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
    int c0, int s0, int c1, int s1) {
    if constexpr (_ew_node_has_clash2d<X>::value) return x._clash2d(lo, hi, base, c0, s0, c1, s1);
    else return x._clash(lo, hi, 0, 0);
}

template<typename T, int R>
struct _ew_sec {
    using _f2c_ew_tag = void;
    using value_type = T;
    static constexpr int _f2c_rank = R;
    // Stored BY VALUE (tiny POD geometry + raw pointer to parent storage), so
    // temporary ``arrs_section`` objects never leave a dangling pointer.
    arrs_section<T, R> _lf;
    const T* _p0 = nullptr;     // first element of arithmetic run or 2D plane
    int _stride = 1, _cnt = 0;
    int _c0 = 0, _s0 = 0, _c1 = 0, _s1 = 0;
    bool _ln = false;
    bool _is2d = false;
    __attribute__((always_inline)) explicit _ew_sec(const arrs_section<T, R>& s) : _lf(s) {
        _cnt = _lf._count();
        int start = 0;
        _ln = _lf._linear(start, _stride);
        _p0 = _lf._base() + start;
        if constexpr (R >= 2) {
            T* base2 = nullptr;
            if (_lf._plane2d(base2, _c0, _s0, _c1, _s1)) {
                _is2d = true;
                if (!_ln) _p0 = base2;
            }
        }
    }
    __attribute__((always_inline)) bool _lin() const { return _ln; }
    __attribute__((always_inline)) bool _unit() const { return _ln && _stride == 1; }
    __attribute__((always_inline)) int _n() const { return _cnt; }
    __attribute__((always_inline)) int size() const { return _cnt; }
    __attribute__((always_inline)) int section_rank() const { return _lf.section_rank(); }
    __attribute__((always_inline)) int section_extent(int d1) const { return _lf.section_extent(d1); }
    __attribute__((always_inline)) int _parent_extent(int d) const {
        return (d >= 0 && d < R) ? _lf._cnt_ptr()[d] : 0;
    }
    __attribute__((always_inline)) bool _can_at2(int c0, int c1) const {
        if constexpr (R >= 2) return _is2d && _c0 == c0 && _c1 == c1;
        else { (void)c0; (void)c1; return false; }
    }
    __attribute__((always_inline)) T _at(int i) const { return _p0[static_cast<std::ptrdiff_t>(i) * _stride]; }
    __attribute__((always_inline)) T _at_u(int i) const { return alias_load<T>(_p0 + i); }
    __attribute__((always_inline)) T _at2(int i0, int i1) const {
        return _p0[static_cast<std::ptrdiff_t>(i0) * _s0 + static_cast<std::ptrdiff_t>(i1) * _s1];
    }
    T _atg(int i) const { return _lf._base()[_lf._flat_at(i)]; }
    __attribute__((always_inline)) T flat_elem(int i) const { return _ln ? _at(i) : _atg(i); }
    __attribute__((always_inline)) bool _clash(std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
                std::ptrdiff_t stride) const {
        if (_cnt <= 0) return false;
        std::uintptr_t l = 0, h = 0;
        if (_ln) {
            const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_p0);
            const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(
                _p0 + static_cast<std::ptrdiff_t>(_cnt - 1) * _stride);
            l = a < b ? a : b;
            h = a < b ? b : a;
        } else {
            _lf._mem_range(l, h);
        }
        if (l > h || h < lo || l > hi) return false;           // disjoint
        if (_ln && reinterpret_cast<std::uintptr_t>(_p0) == base && _stride == stride)
            return false;
        return true;
    }
    __attribute__((always_inline)) bool _clash2d(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        int c0, int s0, int c1, int s1) const {
        if (_cnt <= 0) return false;
        std::uintptr_t l = 0, h = 0;
        if constexpr (R >= 2) {
            if (_is2d) {
                const long long sp0 = static_cast<long long>(_c0 - 1) * _s0;
                const long long sp1 = static_cast<long long>(_c1 - 1) * _s1;
                const long long mn = (sp0 < 0 ? sp0 : 0) + (sp1 < 0 ? sp1 : 0);
                const long long mx = (sp0 > 0 ? sp0 : 0) + (sp1 > 0 ? sp1 : 0);
                l = reinterpret_cast<std::uintptr_t>(_p0 + mn);
                h = reinterpret_cast<std::uintptr_t>(_p0 + mx);
                if (h < lo || l > hi) return false;
                if (reinterpret_cast<std::uintptr_t>(_p0) == base
                    && _c0 == c0 && _s0 == s0 && _c1 == c1 && _s1 == s1)
                    return false;
                return true;
            }
        }
        _lf._mem_range(l, h);
        return !(l > h || h < lo || l > hi);
    }
    arr<T, 1> to_arr() const {
        arr<T, 1> r(typename arr<T, 1>::_uninit_tag{}, std::array<int, 1>{_cnt});
        T* o = r.data();
        if (_ln) { for (int i = 0; i < _cnt; ++i) o[i] = _at(i); }
        else     { for (int i = 0; i < _cnt; ++i) o[i] = _atg(i); }
        return r;
    }
    template<int SR = R>
    arr<T, SR> to_arr_ranked() const { return _lf.template to_arr_ranked<SR>(); }
    operator arr<T, 1>() const { return to_arr(); }
};

// ── Lazy leaf for flat contiguous/strided arrays (arr, farrs, farrs_view, section_view_1d) ──
template<typename T, int R>
struct _ew_flat {
    using _f2c_ew_tag = void;
    using value_type = T;
    static constexpr int _f2c_rank = R;
    const T* _p0 = nullptr;
    std::ptrdiff_t _stride = 1;
    int _cnt = 0;
    std::array<int, R> _dims{};
    __attribute__((always_inline)) bool _lin() const { return true; }
    __attribute__((always_inline)) bool _unit() const { return _stride == 1; }
    __attribute__((always_inline)) int _n() const { return _cnt; }
    __attribute__((always_inline)) int size() const { return _cnt; }
    __attribute__((always_inline)) int _parent_extent(int d) const {
        return (d >= 0 && d < R) ? _dims[d] : 0;
    }
    __attribute__((always_inline)) bool _can_at2(int c0, int c1) const {
        if constexpr (R == 2) return _dims[0] == c0 && _dims[1] == c1;
        else { (void)c0; (void)c1; return false; }
    }
    __attribute__((always_inline)) T _at(int i) const {
        return alias_load<T>(_p0 + static_cast<std::ptrdiff_t>(i) * _stride);
    }
    __attribute__((always_inline)) T _at_u(int i) const { return alias_load<T>(_p0 + i); }
    __attribute__((always_inline)) T _at2(int i0, int i1) const {
        const std::ptrdiff_t idx = static_cast<std::ptrdiff_t>(i0)
            + static_cast<std::ptrdiff_t>(i1) * static_cast<std::ptrdiff_t>(_dims[0]);
        return alias_load<T>(_p0 + idx * _stride);
    }
    __attribute__((always_inline)) T _atg(int i) const { return _at(i); }
    __attribute__((always_inline)) T flat_elem(int i) const { return _at(i); }
    __attribute__((always_inline)) T operator()(int i) const { return _at(i - 1); }
    __attribute__((always_inline)) bool _clash(std::uintptr_t lo, std::uintptr_t hi,
                std::uintptr_t base, std::ptrdiff_t stride) const {
        if (_cnt <= 0) return false;
        const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_p0);
        if (_stride == 1) {
            const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(_p0 + (_cnt - 1));
            if (b < lo || a > hi) return false;
            return !(a == base && stride == 1);
        }
        const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(
            _p0 + static_cast<std::ptrdiff_t>(_cnt - 1) * _stride);
        const std::uintptr_t l = a < b ? a : b;
        const std::uintptr_t h = a < b ? b : a;
        if (h < lo || l > hi) return false;
        if (_stride == stride) {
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
        const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_p0);
        const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(
            _p0 + static_cast<std::ptrdiff_t>(_cnt - 1) * _stride);
        const std::uintptr_t l = a < b ? a : b;
        const std::uintptr_t h = a < b ? b : a;
        if (h < lo || l > hi) return false;
        if constexpr (R == 2) {
            if (a == base && _dims[0] == c0 && _dims[1] == c1
                && s0 == _stride && s1 == static_cast<int>(_dims[0] * _stride))
                return false;
        }
        return true;
    }
    arr<T, R> to_arr() const {
        arr<T, R> r(typename arr<T, R>::_uninit_tag{}, _dims);
        T* o = r.data();
        if (_stride == 1) { for (int i = 0; i < _cnt; ++i) o[i] = _p0[i]; }
        else              { for (int i = 0; i < _cnt; ++i) o[i] = _at(i); }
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
            if (_stride == 1) { for (int i = 0; i < m; ++i) o[i] = _p0[i]; }
            else              { for (int i = 0; i < m; ++i) o[i] = _at(i); }
            return r;
        }
    }
    operator arr<T, R>() const { return to_arr(); }
};

// ── Lazy 1D -> 2D SPREAD expression leaf ──
template<typename T>
struct _ew_spread_1d {
    using _f2c_ew_tag = void;
    using value_type = T;
    static constexpr int _f2c_rank = 2;
    const T* _src = nullptr;
    std::ptrdiff_t _src_step = 1;
    int _src_n = 0;
    int _dim = 1;
    int _ncopies = 0;
    __attribute__((always_inline)) bool _lin() const { return true; }
    __attribute__((always_inline)) bool _unit() const { return false; }
    __attribute__((always_inline)) int _n() const {
        return (_ncopies > 0 && _src_n > 0 && (_dim == 1 || _dim == 2)) ? (_src_n * _ncopies) : 0;
    }
    __attribute__((always_inline)) int size() const { return _n(); }
    __attribute__((always_inline)) int capacity() const { return _n(); }
    __attribute__((always_inline)) int extent(int d) const { return _parent_extent(d); }
    __attribute__((always_inline)) int lbound(int) const { return 1; }
    __attribute__((always_inline)) int _parent_extent(int d) const {
        if (_ncopies <= 0 || _src_n <= 0 || (_dim != 1 && _dim != 2)) return 0;
        if (d == 0) return _dim == 1 ? _ncopies : _src_n;
        if (d == 1) return _dim == 1 ? _src_n : _ncopies;
        return 0;
    }
    __attribute__((always_inline)) T _at(int i) const {
        const int idx = _dim == 1 ? (i / _ncopies) : (i % _src_n);
        return _src[static_cast<std::ptrdiff_t>(idx) * _src_step];
    }
    __attribute__((always_inline)) T _at_u(int i) const { return _at(i); }
    __attribute__((always_inline)) bool _can_at2(int c0, int c1) const {
        return _parent_extent(0) == c0 && _parent_extent(1) == c1;
    }
    __attribute__((always_inline)) T _at2(int i0, int i1) const {
        const int idx = _dim == 1 ? i1 : i0;
        return _src[static_cast<std::ptrdiff_t>(idx) * _src_step];
    }
    __attribute__((always_inline)) bool _clash2d(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        int, int, int, int) const {
        return _clash(lo, hi, base, 1);
    }
    __attribute__((always_inline)) T _atg(int i) const { return _at(i); }
    __attribute__((always_inline)) T flat_elem(int i) const { return _at(i); }
    __attribute__((always_inline)) T operator()(int i, int j) const {
        const int idx = _dim == 1 ? (j - 1) : (i - 1);
        return _src[static_cast<std::ptrdiff_t>(idx) * _src_step];
    }
    __attribute__((always_inline)) bool _clash(std::uintptr_t lo, std::uintptr_t hi,
                std::uintptr_t, std::ptrdiff_t) const {
        if (_src_n <= 0 || _ncopies <= 0) return false;
        const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_src);
        const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(
            _src + static_cast<std::ptrdiff_t>(_src_n - 1) * _src_step);
        const std::uintptr_t l = a < b ? a : b;
        const std::uintptr_t h = a < b ? b : a;
        return !(h < lo || l > hi);
    }
    arr<T, 2> to_arr() const {
        const int e0 = _parent_extent(0), e1 = _parent_extent(1);
        arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{e0, e1});
        T* __restrict o = r.data();
        if (_dim == 1) {
            for (int j = 0; j < _src_n; ++j) {
                const T v = _src[static_cast<std::ptrdiff_t>(j) * _src_step];
                for (int i = 0; i < _ncopies; ++i) o[j * _ncopies + i] = v;
            }
        } else {
            for (int j = 0; j < _ncopies; ++j)
                for (int i = 0; i < _src_n; ++i)
                    o[j * _src_n + i] = _src[static_cast<std::ptrdiff_t>(i) * _src_step];
        }
        return r;
    }
    template<int SR = 2>
    arr<T, SR> to_arr_ranked() const {
        static_assert(SR == 2, "_ew_spread_1d has rank 2");
        return to_arr();
    }
    operator arr<T, 2>() const { return to_arr(); }
};

template<typename T, int N>
template<typename U, std::enable_if_t<_is_ew_elem_v<U>, int>>
__attribute__((always_inline)) inline _ew_flat<T, N> arr<T, N>::_ew_leaf() const {
    return {_is_view() ? _view_ptr : _data.data(),
            static_cast<std::ptrdiff_t>(_owns ? 1 : _step),
            capacity(), _dims};
}

template<typename T, int ParentRank, bool Contiguous>
template<typename U, std::enable_if_t<_is_ew_elem_v<U>, int>>
__attribute__((always_inline)) inline _ew_flat<T, 1> section_view_1d<T, ParentRank, Contiguous>::_ew_leaf() const {
    return {this->_start, static_cast<std::ptrdiff_t>(Contiguous ? 1 : this->_step()),
            this->_count, std::array<int, 1>{this->_count}};
}

template<typename T, int... Spec>
template<typename U, std::enable_if_t<_is_ew_elem_v<U>, int>>
__attribute__((always_inline)) inline _ew_flat<T, farrs<T, Spec...>::R> farrs<T, Spec...>::_ew_leaf() const {
    std::array<int, R> d{};
    for (int k = 0; k < R; ++k) d[k] = _spec[k];
    return {_buf, 1, _total, d};
}

template<typename T, int... Spec>
template<typename U, std::enable_if_t<_is_ew_elem_v<U>, int>>
__attribute__((always_inline)) inline _ew_flat<T, farrs_view<T, Spec...>::R> farrs_view<T, Spec...>::_ew_leaf() const {
    std::array<int, R> d{};
    for (int k = 0; k < R; ++k) d[k] = _spec[k];
    return {_p, 1, _total, d};
}

template<typename T, int R, bool OneBased>
template<typename U, std::enable_if_t<_is_ew_elem_v<U>, int>>
__attribute__((always_inline)) inline _ew_flat<T, R> dyn_view<T, R, OneBased>::_ew_leaf() const {
    return {_p, 1, size(), _dims_array()};
}

template<typename S>
struct _ew_scl {
    using _f2c_ew_tag = void;
    using value_type = S;
    S _v;
    __attribute__((always_inline)) bool _lin() const { return true; }
    __attribute__((always_inline)) bool _unit() const { return true; }
    __attribute__((always_inline)) int _n() const { return __INT_MAX__; }
    __attribute__((always_inline)) bool _can_at2(int, int) const { return true; }
    __attribute__((always_inline)) S _at(int) const { return _v; }
    __attribute__((always_inline)) S _at_u(int) const { return _v; }
    __attribute__((always_inline)) S _at2(int, int) const { return _v; }
    S _atg(int) const { return _v; }
    __attribute__((always_inline)) bool _clash(std::uintptr_t, std::uintptr_t, std::uintptr_t, std::ptrdiff_t) const { return false; }
    __attribute__((always_inline)) bool _clash2d(std::uintptr_t, std::uintptr_t, std::uintptr_t, int, int, int, int) const { return false; }
};

template<int Op, typename A, typename B>
__attribute__((always_inline)) inline auto _ew_apply(const A& a, const B& b) {
    if constexpr (has_fortran_common_type_v<A, B>) {
        // Exact F2018 10.1.5.2.1 Table 10.2 numeric promotion (i1+i2 -> i2,
        // r4+i8 -> r4, c8+r8 -> c16) without C++ integral promotion to int.
        using R = fortran_common_type_t<A, B>;
        const R ra = static_cast<R>(a);
        const R rb = static_cast<R>(b);
        if constexpr (Op == 0) return static_cast<R>(ra + rb);
        else if constexpr (Op == 1) return static_cast<R>(ra - rb);
        else if constexpr (Op == 2) return static_cast<R>(ra * rb);
        else return static_cast<R>(ra / rb);
    } else {
        if constexpr (Op == 0) return a + b;
        else if constexpr (Op == 1) return a - b;
        else if constexpr (Op == 2) return a * b;
        else return a / b;
    }
}

template<typename X>
inline int _ew_node_parent_extent(const X& x, int d) {
    if constexpr (is_f2c_array_v<X>) return x._parent_extent(d);
    else return 0;
}

template<typename L, typename Rt, int Op>
struct _ew_bin {
    using _f2c_ew_tag = void;
    using value_type = decltype(_ew_apply<Op>(std::declval<typename L::value_type>(),
                                              std::declval<typename Rt::value_type>()));
    static constexpr int _f2c_rank =
        is_f2c_array_v<L> ? f2c_parent_rank_v<L> : f2c_parent_rank_v<Rt>;
    L _l;
    Rt _r;
    __attribute__((always_inline)) bool _lin() const { return _l._lin() && _r._lin(); }
    __attribute__((always_inline)) bool _unit() const { return _l._unit() && _r._unit(); }
    __attribute__((always_inline)) int _n() const { return _l._n() < _r._n() ? _l._n() : _r._n(); }
    __attribute__((always_inline)) int size() const { return _n(); }
    __attribute__((always_inline)) int extent(int d) const {
        return static_cast<int>(array_traits<_ew_bin>::extent(*this, d));
    }
    __attribute__((always_inline)) int lbound(int) const { return 1; }
    __attribute__((always_inline)) int _parent_extent(int d) const {
        if constexpr (is_f2c_array_v<L>) return _ew_node_parent_extent(_l, d);
        else if constexpr (is_f2c_array_v<Rt>) return _ew_node_parent_extent(_r, d);
        else return 0;
    }
    __attribute__((always_inline)) value_type flat_elem(int i) const { return _lin() ? _at(i) : _atg(i); }
    template<int D, typename A0, typename... An>
    __attribute__((always_inline)) int _ew_idx(A0 a0, An... an) const {
        if constexpr (sizeof...(An) == 0) return static_cast<int>(a0) - 1;
        else return (static_cast<int>(a0) - 1) + _parent_extent(D) * _ew_idx<D + 1>(an...);
    }
    __attribute__((always_inline)) value_type operator()(int i) const { return flat_elem(i - 1); }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) value_type operator()(I... idx) const {
        return flat_elem(_ew_idx<0>(idx...));
    }
    __attribute__((always_inline)) bool _can_at2(int c0, int c1) const {
        return _ew_can_at2_of(_l, c0, c1) && _ew_can_at2_of(_r, c0, c1);
    }
    __attribute__((always_inline)) value_type _at(int i) const { return _ew_apply<Op>(_l._at(i), _r._at(i)); }
    __attribute__((always_inline)) value_type _at_u(int i) const { return _ew_apply<Op>(_l._at_u(i), _r._at_u(i)); }
    template<typename LL = L, typename RR = Rt,
             typename = std::void_t<decltype(std::declval<const LL&>()._at2(0, 0)),
                                    decltype(std::declval<const RR&>()._at2(0, 0))>>
    __attribute__((always_inline)) value_type _at2(int i0, int i1) const {
        return _ew_apply<Op>(_l._at2(i0, i1), _r._at2(i0, i1));
    }
    value_type _atg(int i) const { return _ew_apply<Op>(_l._atg(i), _r._atg(i)); }
    __attribute__((always_inline)) bool _clash(std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
                std::ptrdiff_t stride) const {
        return _l._clash(lo, hi, base, stride) || _r._clash(lo, hi, base, stride);
    }
    __attribute__((always_inline)) bool _clash2d(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        int c0, int s0, int c1, int s1) const {
        return _ew_clash2d_of(_l, lo, hi, base, c0, s0, c1, s1)
            || _ew_clash2d_of(_r, lo, hi, base, c0, s0, c1, s1);
    }
    static constexpr int _static_out_rank =
        (is_f2c_array_v<L> && f2c_result_rank_v<L> > 1)
            ? f2c_result_rank_v<L>
            : ((is_f2c_array_v<Rt> && f2c_result_rank_v<Rt> > 1)
                ? f2c_result_rank_v<Rt>
                : 1);
    arr<value_type, _static_out_rank> to_arr() const {
        if constexpr (_static_out_rank > 1) {
            return to_arr_ranked<_static_out_rank>();
        } else {
            const int n = _n();
            arr<value_type, 1> r(typename arr<value_type, 1>::_uninit_tag{}, std::array<int, 1>{n});
            value_type* o = r.data();
            if (_lin()) { for (int i = 0; i < n; ++i) o[i] = _at(i); }
            else        { for (int i = 0; i < n; ++i) o[i] = _atg(i); }
            return r;
        }
    }
    template<int SR = (_f2c_rank > 0 ? _f2c_rank : 1)>
    arr<value_type, SR> to_arr_ranked() const {
        std::array<int, SR> dims{};
        const int rr = array_traits<_ew_bin>::runtime_rank(*this);
        if (rr == SR) {
            for (int d = 0; d < SR; ++d)
                dims[d] = static_cast<int>(array_traits<_ew_bin>::extent(*this, d));
        } else {
            for (int d = 0; d < SR; ++d)
                dims[d] = _parent_extent(d);
        }
        arr<value_type, SR> r(typename arr<value_type, SR>::_uninit_tag{}, dims);
        const int n = _n();
        const int cap = r.capacity();
        const int m = n < cap ? n : cap;
        value_type* o = r.data();
        if (_lin()) { for (int i = 0; i < m; ++i) o[i] = _at(i); }
        else        { for (int i = 0; i < m; ++i) o[i] = _atg(i); }
        return r;
    }
    operator arr<value_type, _static_out_rank>() const { return to_arr(); }
};

template<typename E>
struct _ew_neg {
    using _f2c_ew_tag = void;
    using value_type = std::conditional_t<
        std::is_arithmetic_v<typename E::value_type>,
        typename E::value_type,
        decltype(-std::declval<typename E::value_type>())>;
    static constexpr int _f2c_rank = f2c_parent_rank_v<E>;
    E _e;
    __attribute__((always_inline)) bool _lin() const { return _e._lin(); }
    __attribute__((always_inline)) bool _unit() const { return _e._unit(); }
    __attribute__((always_inline)) int _n() const { return _e._n(); }
    __attribute__((always_inline)) int size() const { return _n(); }
    __attribute__((always_inline)) int extent(int d) const {
        return static_cast<int>(array_traits<_ew_neg>::extent(*this, d));
    }
    __attribute__((always_inline)) int lbound(int) const { return 1; }
    __attribute__((always_inline)) int _parent_extent(int d) const {
        if constexpr (is_f2c_array_v<E>) return _ew_node_parent_extent(_e, d);
        else return 0;
    }
    __attribute__((always_inline)) value_type flat_elem(int i) const { return _lin() ? _at(i) : _atg(i); }
    template<int D, typename A0, typename... An>
    __attribute__((always_inline)) int _ew_idx(A0 a0, An... an) const {
        if constexpr (sizeof...(An) == 0) return static_cast<int>(a0) - 1;
        else return (static_cast<int>(a0) - 1) + _parent_extent(D) * _ew_idx<D + 1>(an...);
    }
    __attribute__((always_inline)) value_type operator()(int i) const { return flat_elem(i - 1); }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) value_type operator()(I... idx) const {
        return flat_elem(_ew_idx<0>(idx...));
    }
    __attribute__((always_inline)) bool _can_at2(int c0, int c1) const {
        return _ew_can_at2_of(_e, c0, c1);
    }
    __attribute__((always_inline)) value_type _at(int i) const { return static_cast<value_type>(-_e._at(i)); }
    __attribute__((always_inline)) value_type _at_u(int i) const { return static_cast<value_type>(-_e._at_u(i)); }
    template<typename EE = E,
             typename = std::void_t<decltype(std::declval<const EE&>()._at2(0, 0))>>
    __attribute__((always_inline)) value_type _at2(int i0, int i1) const { return static_cast<value_type>(-_e._at2(i0, i1)); }
    value_type _atg(int i) const { return static_cast<value_type>(-_e._atg(i)); }
    __attribute__((always_inline)) bool _clash(std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
                std::ptrdiff_t stride) const {
        return _e._clash(lo, hi, base, stride);
    }
    __attribute__((always_inline)) bool _clash2d(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        int c0, int s0, int c1, int s1) const {
        return _ew_clash2d_of(_e, lo, hi, base, c0, s0, c1, s1);
    }
    static constexpr int _static_out_rank =
        (is_f2c_array_v<E> && f2c_result_rank_v<E> > 1) ? f2c_result_rank_v<E> : 1;
    arr<value_type, _static_out_rank> to_arr() const {
        if constexpr (_static_out_rank > 1) {
            return to_arr_ranked<_static_out_rank>();
        } else {
            const int n = _n();
            arr<value_type, 1> r(typename arr<value_type, 1>::_uninit_tag{}, std::array<int, 1>{n});
            value_type* o = r.data();
            if (_lin()) { for (int i = 0; i < n; ++i) o[i] = _at(i); }
            else        { for (int i = 0; i < n; ++i) o[i] = _atg(i); }
            return r;
        }
    }
    template<int SR = (_f2c_rank > 0 ? _f2c_rank : 1)>
    arr<value_type, SR> to_arr_ranked() const {
        std::array<int, SR> dims{};
        const int rr = array_traits<_ew_neg>::runtime_rank(*this);
        if (rr == SR) {
            for (int d = 0; d < SR; ++d)
                dims[d] = static_cast<int>(array_traits<_ew_neg>::extent(*this, d));
        } else {
            for (int d = 0; d < SR; ++d)
                dims[d] = _parent_extent(d);
        }
        arr<value_type, SR> r(typename arr<value_type, SR>::_uninit_tag{}, dims);
        const int n = _n();
        const int cap = r.capacity();
        const int m = n < cap ? n : cap;
        value_type* o = r.data();
        if (_lin()) { for (int i = 0; i < m; ++i) o[i] = _at(i); }
        else        { for (int i = 0; i < m; ++i) o[i] = _atg(i); }
        return r;
    }
    operator arr<value_type, _static_out_rank>() const { return to_arr(); }
};

template<typename T, int N>
struct _ew_own {
    using _f2c_ew_tag = void;
    using value_type = T;
    static constexpr int _f2c_rank = N;
    arr<T, N> _a;
    const T* _p;
    std::ptrdiff_t _stride;
    int _cnt;
    explicit _ew_own(arr<T, N>&& a) noexcept
        : _a(std::move(a)), _p(_a.data()),
          _stride(static_cast<std::ptrdiff_t>(_a._is_view() ? _a.elem_step() : 1)),
          _cnt(_a.capacity()) {}
    _ew_own(const _ew_own& o)
        : _a(o._a), _p(_a.data()),
          _stride(static_cast<std::ptrdiff_t>(_a._is_view() ? _a.elem_step() : 1)),
          _cnt(_a.capacity()) {}
    _ew_own(_ew_own&& o) noexcept
        : _a(std::move(o._a)), _p(_a.data()),
          _stride(static_cast<std::ptrdiff_t>(_a._is_view() ? _a.elem_step() : 1)),
          _cnt(_a.capacity()) {}
    __attribute__((always_inline)) bool _lin() const { return true; }
    __attribute__((always_inline)) bool _unit() const { return _stride == 1; }
    __attribute__((always_inline)) int _n() const { return _cnt; }
    __attribute__((always_inline)) int size() const { return _cnt; }
    __attribute__((always_inline)) int extent(int d) const { return _parent_extent(d); }
    __attribute__((always_inline)) int lbound(int) const { return 1; }
    __attribute__((always_inline)) int _parent_extent(int d) const {
        return (d >= 0 && d < N) ? _a._dims[static_cast<std::size_t>(d)] : 0;
    }
    __attribute__((always_inline)) bool _can_at2(int c0, int c1) const {
        if constexpr (N == 2) return _a._dims[0] == c0 && _a._dims[1] == c1;
        else { (void)c0; (void)c1; return false; }
    }
    __attribute__((always_inline)) T _at(int i) const {
        return _stride == 1 ? _p[i] : _p[static_cast<std::ptrdiff_t>(i) * _stride];
    }
    __attribute__((always_inline)) T _at_u(int i) const { return _p[i]; }
    __attribute__((always_inline)) T _at2(int i0, int i1) const {
        return _at(i0 + i1 * _a._dims[0]);
    }
    __attribute__((always_inline)) T _atg(int i) const { return _at(i); }
    __attribute__((always_inline)) T flat_elem(int i) const { return _at(i); }
    __attribute__((always_inline)) bool _clash(std::uintptr_t lo, std::uintptr_t hi,
                                               std::uintptr_t, std::ptrdiff_t) const {
        if (!_p || _cnt <= 0) return false;
        const std::uintptr_t a = reinterpret_cast<std::uintptr_t>(_p);
        const std::uintptr_t b = reinterpret_cast<std::uintptr_t>(
            _p + static_cast<std::ptrdiff_t>(_cnt - 1) * _stride);
        const std::uintptr_t l = a < b ? a : b;
        const std::uintptr_t h = a < b ? b : a;
        return !(h < lo || l > hi);
    }
    __attribute__((always_inline)) bool _clash2d(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        int, int, int, int) const {
        return _clash(lo, hi, base, 1);
    }
    arr<T, N> to_arr() const { return _a; }
    template<int SR = N>
    arr<T, SR> to_arr_ranked() const {
        if constexpr (SR == N) return _a;
        std::array<int, SR> dims{};
        for (int d = 0; d < SR; ++d) dims[d] = _parent_extent(d);
        arr<T, SR> r(typename arr<T, SR>::_uninit_tag{}, dims);
        const int cap = r.capacity();
        const int m = _cnt < cap ? _cnt : cap;
        T* o = r.data();
        for (int i = 0; i < m; ++i) o[i] = _at(i);
        return r;
    }
};

template<std::size_t I, typename... Ts>
constexpr std::size_t _ew_first_arr_idx() {
    if constexpr (I >= sizeof...(Ts)) return 0;
    else if constexpr (is_f2c_array_v<std::tuple_element_t<I, std::tuple<Ts...>>>) return I;
    else return _ew_first_arr_idx<I + 1, Ts...>();
}

template<int ExplicitRank, typename Fn, typename... Args>
struct _ew_map : private Fn {
    using _f2c_ew_tag = void;
    static constexpr std::size_t _lead_idx = _ew_first_arr_idx<0, Args...>();
    using _lead_t = std::tuple_element_t<_lead_idx, std::tuple<Args...>>;
    using value_type = std::decay_t<decltype(std::declval<const Fn&>()(
        std::declval<typename Args::value_type>()...))>;
    static constexpr int _f2c_rank =
        (ExplicitRank > 0) ? ExplicitRank : f2c_parent_rank_v<_lead_t>;
    static constexpr int _static_out_rank =
        (ExplicitRank > 0)
            ? ExplicitRank
            : ((is_f2c_array_v<_lead_t> && f2c_result_rank_v<_lead_t> > 1)
                ? f2c_result_rank_v<_lead_t>
                : 1);

    std::tuple<Args...> _args;

    __attribute__((always_inline)) _ew_map(Fn fn, std::tuple<Args...> args)
        : Fn(std::move(fn)), _args(std::move(args)) {}

    template<std::size_t... Is>
    __attribute__((always_inline)) bool _lin_impl(std::index_sequence<Is...>) const {
        return (... && std::get<Is>(_args)._lin());
    }
    __attribute__((always_inline)) bool _lin() const {
        return _lin_impl(std::index_sequence_for<Args...>{});
    }

    template<std::size_t... Is>
    __attribute__((always_inline)) bool _unit_impl(std::index_sequence<Is...>) const {
        return (... && std::get<Is>(_args)._unit());
    }
    __attribute__((always_inline)) bool _unit() const {
        return _unit_impl(std::index_sequence_for<Args...>{});
    }

    template<std::size_t... Is>
    __attribute__((always_inline)) int _n_impl(std::index_sequence<Is...>) const {
        int m = __INT_MAX__;
        ((m = std::get<Is>(_args)._n() < m ? std::get<Is>(_args)._n() : m), ...);
        return m;
    }
    __attribute__((always_inline)) int _n() const {
        return _n_impl(std::index_sequence_for<Args...>{});
    }
    __attribute__((always_inline)) int size() const { return _n(); }
    __attribute__((always_inline)) int extent(int d) const {
        return static_cast<int>(array_traits<_ew_map>::extent(*this, d));
    }
    __attribute__((always_inline)) int lbound(int) const { return 1; }
    __attribute__((always_inline)) int _parent_extent(int d) const {
        return _ew_node_parent_extent(std::get<_lead_idx>(_args), d);
    }

    template<std::size_t... Is>
    __attribute__((always_inline)) bool _can_at2_impl(int c0, int c1, std::index_sequence<Is...>) const {
        return (... && _ew_can_at2_of(std::get<Is>(_args), c0, c1));
    }
    __attribute__((always_inline)) bool _can_at2(int c0, int c1) const {
        return _can_at2_impl(c0, c1, std::index_sequence_for<Args...>{});
    }

    template<std::size_t... Is>
    __attribute__((always_inline)) value_type _at_impl(int i, std::index_sequence<Is...>) const {
        return static_cast<const Fn&>(*this)(std::get<Is>(_args)._at(i)...);
    }
    __attribute__((always_inline)) value_type _at(int i) const {
        return _at_impl(i, std::index_sequence_for<Args...>{});
    }

    template<std::size_t... Is>
    __attribute__((always_inline)) value_type _at_u_impl(int i, std::index_sequence<Is...>) const {
        return static_cast<const Fn&>(*this)(std::get<Is>(_args)._at_u(i)...);
    }
    __attribute__((always_inline)) value_type _at_u(int i) const {
        return _at_u_impl(i, std::index_sequence_for<Args...>{});
    }

    template<std::size_t... Is>
    __attribute__((always_inline)) value_type _at2_impl(int i0, int i1, std::index_sequence<Is...>) const {
        return static_cast<const Fn&>(*this)(std::get<Is>(_args)._at2(i0, i1)...);
    }
    template<bool Ok = (... && _ew_node_has_at2<Args>::value), std::enable_if_t<Ok, int> = 0>
    __attribute__((always_inline)) value_type _at2(int i0, int i1) const {
        return _at2_impl(i0, i1, std::index_sequence_for<Args...>{});
    }

    template<std::size_t... Is>
    value_type _atg_impl(int i, std::index_sequence<Is...>) const {
        return static_cast<const Fn&>(*this)(std::get<Is>(_args)._atg(i)...);
    }
    value_type _atg(int i) const {
        return _atg_impl(i, std::index_sequence_for<Args...>{});
    }

    __attribute__((always_inline)) value_type flat_elem(int i) const {
        return _lin() ? _at(i) : _atg(i);
    }
    template<int D, typename A0, typename... An>
    __attribute__((always_inline)) int _ew_idx(A0 a0, An... an) const {
        if constexpr (sizeof...(An) == 0) return static_cast<int>(a0) - 1;
        else return (static_cast<int>(a0) - 1) + _parent_extent(D) * _ew_idx<D + 1>(an...);
    }
    __attribute__((always_inline)) value_type operator()(int i) const { return flat_elem(i - 1); }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    __attribute__((always_inline)) value_type operator()(I... idx) const {
        return flat_elem(_ew_idx<0>(idx...));
    }

    template<std::size_t... Is>
    __attribute__((always_inline)) bool _clash_impl(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        std::ptrdiff_t stride, std::index_sequence<Is...>) const {
        return (... || std::get<Is>(_args)._clash(lo, hi, base, stride));
    }
    __attribute__((always_inline)) bool _clash(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        std::ptrdiff_t stride) const {
        return _clash_impl(lo, hi, base, stride, std::index_sequence_for<Args...>{});
    }
    template<std::size_t... Is>
    __attribute__((always_inline)) bool _clash2d_impl(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        int c0, int s0, int c1, int s1, std::index_sequence<Is...>) const {
        return (... || _ew_clash2d_of(std::get<Is>(_args), lo, hi, base, c0, s0, c1, s1));
    }
    __attribute__((always_inline)) bool _clash2d(
        std::uintptr_t lo, std::uintptr_t hi, std::uintptr_t base,
        int c0, int s0, int c1, int s1) const {
        return _clash2d_impl(lo, hi, base, c0, s0, c1, s1, std::index_sequence_for<Args...>{});
    }

    arr<value_type, _static_out_rank> to_arr() const {
        if constexpr (_static_out_rank > 1) {
            return to_arr_ranked<_static_out_rank>();
        } else {
            const int n = _n();
            arr<value_type, 1> r(typename arr<value_type, 1>::_uninit_tag{}, std::array<int, 1>{n});
            value_type* o = r.data();
            if (_lin()) { for (int i = 0; i < n; ++i) o[i] = _at(i); }
            else        { for (int i = 0; i < n; ++i) o[i] = _atg(i); }
            return r;
        }
    }
    template<int SR = (_f2c_rank > 0 ? _f2c_rank : 1)>
    arr<value_type, SR> to_arr_ranked() const {
        std::array<int, SR> dims{};
        const int rr = array_traits<_ew_map>::runtime_rank(*this);
        if (rr == SR) {
            for (int d = 0; d < SR; ++d)
                dims[d] = static_cast<int>(array_traits<_ew_map>::extent(*this, d));
        } else {
            for (int d = 0; d < SR; ++d)
                dims[d] = _parent_extent(d);
        }
        arr<value_type, SR> r(typename arr<value_type, SR>::_uninit_tag{}, dims);
        const int n = _n();
        const int cap = r.capacity();
        const int m = n < cap ? n : cap;
        value_type* o = r.data();
        if (_lin()) { for (int i = 0; i < m; ++i) o[i] = _at(i); }
        else        { for (int i = 0; i < m; ++i) o[i] = _atg(i); }
        return r;
    }
    operator arr<value_type, _static_out_rank>() const { return to_arr(); }
};

template<typename T, int N>
struct array_traits<_ew_own<T, N>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = N;
    static constexpr int static_result_rank = N;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = true;
    static constexpr array_value_policy value_policy =
        (N > 1) ? array_value_policy::materialize_own_rank : array_value_policy::materialize_at_rank;
    static int runtime_rank(const _ew_own<T, N>&) { return N; }
    static std::size_t size(const _ew_own<T, N>& a) {
        return a._cnt > 0 ? static_cast<std::size_t>(a._cnt) : 0;
    }
    static std::ptrdiff_t extent(const _ew_own<T, N>& a, int d) {
        return static_cast<std::ptrdiff_t>(a._parent_extent(d));
    }
    static std::ptrdiff_t lbound(const _ew_own<T, N>&, int) { return 1; }
    static bool runtime_contiguous(const _ew_own<T, N>& a) { return a._stride == 1; }
    static T flat_elem(const _ew_own<T, N>& a, std::size_t i) {
        return a._at(static_cast<int>(i));
    }
    static arr<T, 1> copy_owned_flat(const _ew_own<T, N>& a) {
        return a.template to_arr_ranked<1>();
    }
};

template<int ExplicitRank, typename Fn, typename... Args>
struct array_traits<_ew_map<ExplicitRank, Fn, Args...>> {
    using _M = _ew_map<ExplicitRank, Fn, Args...>;
    using _L = typename _M::_lead_t;
    static constexpr bool is_array = true;
    using value_type = typename _M::value_type;
    static constexpr int static_parent_rank = _M::_f2c_rank;
    static constexpr int static_result_rank =
        (ExplicitRank > 0) ? ExplicitRank : f2c_result_rank_v<_L>;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = true;
    static constexpr array_value_policy value_policy =
        (static_result_rank > 1)
            ? array_value_policy::materialize_own_rank
            : array_value_policy::materialize_at_rank;
    static int runtime_rank(const _M& a) {
        if constexpr (ExplicitRank > 0) return ExplicitRank;
        else if constexpr (is_f2c_array_v<_L>)
            return array_traits<std::decay_t<_L>>::runtime_rank(std::get<_M::_lead_idx>(a._args));
        else return 1;
    }
    static std::size_t size(const _M& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const _M& a, int d) {
        if constexpr (is_f2c_array_v<_L>)
            return array_traits<std::decay_t<_L>>::extent(std::get<_M::_lead_idx>(a._args), d);
        else return d == 0 ? static_cast<std::ptrdiff_t>(a.size()) : 0;
    }
    static std::ptrdiff_t lbound(const _M& a, int d) {
        if constexpr (is_f2c_array_v<_L>)
            return array_traits<std::decay_t<_L>>::lbound(std::get<_M::_lead_idx>(a._args), d);
        else return 1;
    }
    static bool runtime_contiguous(const _M&) { return false; }
    static value_type flat_elem(const _M& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<value_type, 1> copy_owned_flat(const _M& a) {
        return a.template to_arr_ranked<1>();
    }
};

// ── array_traits for arrs_section, vector_subscript_proxy, and _ew_* nodes ──
template<typename A, int Rank>
struct array_traits<vector_subscript_proxy<A, Rank>> {
    static constexpr bool is_array = true;
    using value_type = typename vector_subscript_proxy<A, Rank>::T;
    static constexpr int static_parent_rank = vector_subscript_proxy<A, Rank>::N;
    static constexpr int static_result_rank = dynamic_rank;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = true;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const vector_subscript_proxy<A, Rank>&) {
        return vector_subscript_proxy<A, Rank>::N;
    }
    static std::size_t size(const vector_subscript_proxy<A, Rank>& a) {
        const long long n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const vector_subscript_proxy<A, Rank>& a, int d) {
        if (d < 0 || d >= vector_subscript_proxy<A, Rank>::N) return 0;
        return static_cast<std::ptrdiff_t>(a.lists_[d].size());
    }
    static std::ptrdiff_t lbound(const vector_subscript_proxy<A, Rank>&, int) { return 1; }
    static bool runtime_contiguous(const vector_subscript_proxy<A, Rank>&) { return false; }
    static decltype(auto) flat_elem(const vector_subscript_proxy<A, Rank>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static decltype(auto) flat_elem_mut(vector_subscript_proxy<A, Rank>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<value_type, 1> copy_owned_flat(const vector_subscript_proxy<A, Rank>& a) {
        const int n = a.size() > 0 ? static_cast<int>(a.size()) : 0;
        arr<value_type, 1> r(std::array<int, 1>{n});
        for (int i = 0; i < n; ++i) r.data()[i] = a.flat_elem(i);
        return r;
    }
};

template<typename T, int R>
struct array_traits<arrs_section<T, R>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = R;
    static constexpr int static_result_rank = (R == 1 ? 1 : dynamic_rank);
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = true;
    static constexpr bool is_lazy_expr = false;
    static constexpr array_value_policy value_policy = array_value_policy::materialize_at_rank;
    static int runtime_rank(const arrs_section<T, R>& a) { return a.section_rank(); }
    __attribute__((always_inline)) static std::size_t size(const arrs_section<T, R>& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const arrs_section<T, R>& a, int d) {
        return static_cast<std::ptrdiff_t>(a.section_extent(d + 1));
    }
    static std::ptrdiff_t lbound(const arrs_section<T, R>&, int) { return 1; }
    static bool runtime_contiguous(const arrs_section<T, R>& a) { return a.contiguous(); }
    static T& flat_elem(const arrs_section<T, R>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static T& flat_elem_mut(arrs_section<T, R>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<T, 1> copy_owned_flat(const arrs_section<T, R>& a) { return a.to_arr(); }
};

template<typename T, int R>
struct array_traits<_ew_sec<T, R>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = R;
    static constexpr int static_result_rank = (R == 1 ? 1 : dynamic_rank);
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = true;
    static constexpr array_value_policy value_policy = array_value_policy::materialize_at_rank;
    static int runtime_rank(const _ew_sec<T, R>& a) {
        return a._lf.section_rank();
    }
    static std::size_t size(const _ew_sec<T, R>& a) {
        return a._cnt > 0 ? static_cast<std::size_t>(a._cnt) : 0;
    }
    static std::ptrdiff_t extent(const _ew_sec<T, R>& a, int d) {
        return static_cast<std::ptrdiff_t>(a._lf.section_extent(d + 1));
    }
    static std::ptrdiff_t lbound(const _ew_sec<T, R>&, int) { return 1; }
    static bool runtime_contiguous(const _ew_sec<T, R>&) { return false; }
    static T flat_elem(const _ew_sec<T, R>& a, std::size_t i) {
        return a._lin() ? a._at(static_cast<int>(i)) : a._atg(static_cast<int>(i));
    }
    static arr<T, 1> copy_owned_flat(const _ew_sec<T, R>& a) { return a.to_arr(); }
};

template<typename L, typename Rt, int Op>
struct array_traits<_ew_bin<L, Rt, Op>> {
    static constexpr bool is_array = true;
    using value_type = typename _ew_bin<L, Rt, Op>::value_type;
    static constexpr int static_parent_rank =
        is_f2c_array_v<L> ? f2c_parent_rank_v<L> : f2c_parent_rank_v<Rt>;
    static constexpr int static_result_rank =
        is_f2c_array_v<L> ? f2c_result_rank_v<L> : f2c_result_rank_v<Rt>;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = true;
    static constexpr array_value_policy value_policy =
        (static_result_rank > 1)
            ? array_value_policy::materialize_own_rank
            : array_value_policy::materialize_at_rank;
    static int runtime_rank(const _ew_bin<L, Rt, Op>& a) {
        if constexpr (is_f2c_array_v<L>) return array_traits<std::decay_t<L>>::runtime_rank(a._l);
        else if constexpr (is_f2c_array_v<Rt>) return array_traits<std::decay_t<Rt>>::runtime_rank(a._r);
        else return 1;
    }
    static std::size_t size(const _ew_bin<L, Rt, Op>& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const _ew_bin<L, Rt, Op>& a, int d) {
        if constexpr (is_f2c_array_v<L>) return array_traits<std::decay_t<L>>::extent(a._l, d);
        else if constexpr (is_f2c_array_v<Rt>) return array_traits<std::decay_t<Rt>>::extent(a._r, d);
        else return d == 0 ? static_cast<std::ptrdiff_t>(a.size()) : 0;
    }
    static std::ptrdiff_t lbound(const _ew_bin<L, Rt, Op>& a, int d) {
        if constexpr (is_f2c_array_v<L>) return array_traits<std::decay_t<L>>::lbound(a._l, d);
        else if constexpr (is_f2c_array_v<Rt>) return array_traits<std::decay_t<Rt>>::lbound(a._r, d);
        else return 1;
    }
    static bool runtime_contiguous(const _ew_bin<L, Rt, Op>& a) {
        if constexpr (is_f2c_array_v<L> && is_f2c_array_v<Rt>) {
            return array_traits<std::decay_t<L>>::runtime_contiguous(a._l)
                && array_traits<std::decay_t<Rt>>::runtime_contiguous(a._r);
        } else if constexpr (is_f2c_array_v<L>) {
            return array_traits<std::decay_t<L>>::runtime_contiguous(a._l);
        } else if constexpr (is_f2c_array_v<Rt>) {
            return array_traits<std::decay_t<Rt>>::runtime_contiguous(a._r);
        } else {
            return false;
        }
    }
    static value_type flat_elem(const _ew_bin<L, Rt, Op>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<value_type, 1> copy_owned_flat(const _ew_bin<L, Rt, Op>& a) { return a.to_arr(); }
};

template<typename E>
struct array_traits<_ew_neg<E>> {
    static constexpr bool is_array = true;
    using value_type = typename _ew_neg<E>::value_type;
    static constexpr int static_parent_rank = f2c_parent_rank_v<E>;
    static constexpr int static_result_rank = f2c_result_rank_v<E>;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = true;
    static constexpr array_value_policy value_policy =
        (static_result_rank > 1)
            ? array_value_policy::materialize_own_rank
            : array_value_policy::materialize_at_rank;
    static int runtime_rank(const _ew_neg<E>& a) {
        if constexpr (is_f2c_array_v<E>) return array_traits<std::decay_t<E>>::runtime_rank(a._e);
        else return 1;
    }
    static std::size_t size(const _ew_neg<E>& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const _ew_neg<E>& a, int d) {
        if constexpr (is_f2c_array_v<E>) return array_traits<std::decay_t<E>>::extent(a._e, d);
        else return d == 0 ? static_cast<std::ptrdiff_t>(a.size()) : 0;
    }
    static std::ptrdiff_t lbound(const _ew_neg<E>& a, int d) {
        if constexpr (is_f2c_array_v<E>) return array_traits<std::decay_t<E>>::lbound(a._e, d);
        else return 1;
    }
    static bool runtime_contiguous(const _ew_neg<E>& a) {
        if constexpr (is_f2c_array_v<E>) return array_traits<std::decay_t<E>>::runtime_contiguous(a._e);
        else return false;
    }
    static value_type flat_elem(const _ew_neg<E>& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<value_type, 1> copy_owned_flat(const _ew_neg<E>& a) { return a.to_arr(); }
};

template<typename T, int N, typename E, int Op>
struct array_traits<arr_accum_section<T, N, E, Op>> {
    static constexpr bool is_array = true;
    using value_type = typename arr_accum_section<T, N, E, Op>::value_type;
    static constexpr int static_parent_rank = N;
    static constexpr int static_result_rank = N;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = true;
    static constexpr array_value_policy value_policy = array_value_policy::materialize_own_rank;
    static int runtime_rank(const arr_accum_section<T, N, E, Op>&) { return N; }
    static std::size_t size(const arr_accum_section<T, N, E, Op>& a) {
        const int n = a._cap < a._count() ? a._cap : a._count();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const arr_accum_section<T, N, E, Op>& a, int d) {
        return (d >= 0 && d < N) ? static_cast<std::ptrdiff_t>(a._dim[d]) : 0;
    }
    static std::ptrdiff_t lbound(const arr_accum_section<T, N, E, Op>&, int) { return 1; }
    static bool runtime_contiguous(const arr_accum_section<T, N, E, Op>&) { return false; }
    static value_type flat_elem(const arr_accum_section<T, N, E, Op>& a, std::size_t i) {
        const auto av = a._dst[static_cast<std::ptrdiff_t>(i) * a._step];
        const auto v = a._rhs._lin() ? a._rhs._at(static_cast<int>(i))
                                     : a._rhs._atg(static_cast<int>(i));
        if constexpr (Op == 0) return av + v;
        else return av - v;
    }
    static arr<value_type, 1> copy_owned_flat(const arr_accum_section<T, N, E, Op>& a) {
        const std::size_t n = size(a);
        arr<value_type, 1> r(std::array<int, 1>{static_cast<int>(n)});
        for (std::size_t i = 0; i < n; ++i) r.data()[i] = flat_elem(a, i);
        return r;
    }
};

template<typename Func, typename T>
struct array_traits<
    implied_do<Func, T>,
    std::enable_if_t<!is_implied_do<std::decay_t<typename implied_do<Func, T>::value_type>>::value>> {
    static constexpr bool is_array = true;
    using value_type = typename implied_do<Func, T>::leaf_type;
    static constexpr int static_parent_rank = 1;
    static constexpr int static_result_rank = 1;
    static constexpr bool is_contiguous_static = true;
    static constexpr bool has_data = true;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = true;
    static int runtime_rank(const implied_do<Func, T>&) { return 1; }
    static std::size_t size(const implied_do<Func, T>& a) {
        const int n = a.capacity();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const implied_do<Func, T>& a, int d) {
        return d == 0 ? static_cast<std::ptrdiff_t>(a.capacity()) : 0;
    }
    static std::ptrdiff_t lbound(const implied_do<Func, T>&, int) { return 1; }
    static bool runtime_contiguous(const implied_do<Func, T>&) { return true; }
    static const value_type* data(const implied_do<Func, T>& a) { return a.data(); }
    static value_type flat_elem(const implied_do<Func, T>& a, std::size_t i) {
        return a.data()[i];
    }
    static arr<value_type, 1> copy_owned_flat(const implied_do<Func, T>& a) { return a.to_arr(); }
};

// Which operands build a tree.  Only arithmetic (non-bool) element types:
// COMPLEX and LOGICAL sections keep the eager operators, whose element rules
// differ.
//   1 = a tree node (_ew_*)   3 = a bare arrs_section (specialized above)
//   4 = a descriptor section (_ew_leaf())   0 = not ours
template<typename T, int R>
struct array_traits<_ew_flat<T, R>> {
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
    static int runtime_rank(const _ew_flat<T, R>&) { return R; }
    static std::size_t size(const _ew_flat<T, R>& a) {
        return a._cnt > 0 ? static_cast<std::size_t>(a._cnt) : 0;
    }
    static std::ptrdiff_t extent(const _ew_flat<T, R>& a, int d) {
        return static_cast<std::ptrdiff_t>(a._parent_extent(d));
    }
    static std::ptrdiff_t lbound(const _ew_flat<T, R>&, int) { return 1; }
    static bool runtime_contiguous(const _ew_flat<T, R>& a) { return a._stride == 1; }
    static T flat_elem(const _ew_flat<T, R>& a, std::size_t i) {
        return a._at(static_cast<int>(i));
    }
    static arr<T, 1> copy_owned_flat(const _ew_flat<T, R>& a) {
        return a.template to_arr_ranked<1>();
    }
};

template<typename T>
struct array_traits<_ew_spread_1d<T>> {
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = 2;
    static constexpr int static_result_rank = 2;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = true;
    static constexpr array_value_policy value_policy = array_value_policy::materialize_own_rank;
    static int runtime_rank(const _ew_spread_1d<T>&) { return 2; }
    static std::size_t size(const _ew_spread_1d<T>& a) {
        const int n = a._n();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const _ew_spread_1d<T>& a, int d) {
        return static_cast<std::ptrdiff_t>(a._parent_extent(d));
    }
    static std::ptrdiff_t lbound(const _ew_spread_1d<T>&, int) { return 1; }
    static bool runtime_contiguous(const _ew_spread_1d<T>&) { return false; }
    static T flat_elem(const _ew_spread_1d<T>& a, std::size_t i) {
        return a._at(static_cast<int>(i));
    }
    static arr<T, 1> copy_owned_flat(const _ew_spread_1d<T>& a) {
        const int n = a._n();
        arr<T, 1> r(n);
        T* o = r.data();
        for (int i = 0; i < n; ++i) o[i] = a._at(i);
        return r;
    }
};

// Zero-copy static-rank adapter for rank-erased array expressions (e.g. an
// arrs_section<T, 2> or a lazy _ew_map/_ew_bin/_ew_neg wrapping one, whose
// C++ type carries dynamic_rank even though Fortran statically knows its rank).
// Allows array_traits-driven DIM reductions (SUM/PRODUCT/MAXVAL/MINVAL/ALL/
// ANY/COUNT/IALL/IANY/IPARITY/REDUCE/NORM2/PARITY) to consume lazy section
// expressions with zero intermediate heap allocation.
template<int R, typename E>
struct _ew_ranked {
    using _E = std::decay_t<E>;
    using value_type = typename array_traits<_E>::value_type;
    static constexpr int _f2c_rank = R;
    E _e;

    arr<value_type, R> to_arr() const { return _e.template to_arr_ranked<R>(); }
    template<int SR = R>
    arr<value_type, SR> to_arr_ranked() const { return _e.template to_arr_ranked<SR>(); }

    // Forward lazy element-wise hooks when wrapping an _ew_* expression so
    // reductions like sum(as_rank<1>(...)) stay completely fused without
    // falling through to generic flat_elem().
    __attribute__((always_inline)) int _n() const { return _e._n(); }
    __attribute__((always_inline)) bool _lin() const { return _e._lin(); }
    __attribute__((always_inline)) bool _unit() const { return _e._unit(); }
    __attribute__((always_inline)) auto _at_u(int i) const { return _e._at_u(i); }
    __attribute__((always_inline)) auto _at(int i) const { return _e._at(i); }
    __attribute__((always_inline)) auto _atg(int i) const { return _e._atg(i); }
    __attribute__((always_inline)) bool _clash(std::uintptr_t lo, std::uintptr_t hi,
                                               std::uintptr_t db, std::ptrdiff_t ds) const {
        return _e._clash(lo, hi, db, ds);
    }
};

template<int R, typename E>
struct _is_ew_expr<_ew_ranked<R, E>> : _is_ew_expr<std::decay_t<E>> {};

template<int R, typename E>
struct array_traits<_ew_ranked<R, E>> {
    using _Base = array_traits<std::decay_t<E>>;
    static constexpr bool is_array = true;
    using value_type = typename _Base::value_type;
    static constexpr int static_parent_rank = _Base::static_parent_rank;
    static constexpr int static_result_rank = R;
    static constexpr bool is_contiguous_static = _Base::is_contiguous_static;
    static constexpr bool has_data = _Base::has_data;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = _Base::is_section;
    static constexpr bool is_lazy_expr = _Base::is_lazy_expr;
    static constexpr array_value_policy value_policy =
        (R > 1) ? array_value_policy::materialize_own_rank
                : array_value_policy::materialize_at_rank;
    static int runtime_rank(const _ew_ranked<R, E>&) { return R; }
    static std::size_t size(const _ew_ranked<R, E>& a) { return _Base::size(a._e); }
    static std::ptrdiff_t extent(const _ew_ranked<R, E>& a, int d) { return _Base::extent(a._e, d); }
    static std::ptrdiff_t lbound(const _ew_ranked<R, E>& a, int d) { return _Base::lbound(a._e, d); }
    static bool runtime_contiguous(const _ew_ranked<R, E>& a) { return _Base::runtime_contiguous(a._e); }
    template<typename B = _Base, std::enable_if_t<B::has_data, int> = 0>
    static const value_type* data(const _ew_ranked<R, E>& a) { return _Base::data(a._e); }
    static value_type flat_elem(const _ew_ranked<R, E>& a, std::size_t i) { return _Base::flat_elem(a._e, i); }
    static arr<value_type, 1> copy_owned_flat(const _ew_ranked<R, E>& a) { return _Base::copy_owned_flat(a._e); }
};

template<int R, typename E>
__attribute__((always_inline)) inline decltype(auto) as_rank(const E& e) {
    if constexpr (R >= 1 && is_f2c_array_v<E> && f2c_result_rank_v<E> == dynamic_rank) {
        return _ew_ranked<R, const E&>{e};
    } else {
        return (e);
    }
}
template<int R, typename E,
         std::enable_if_t<!std::is_lvalue_reference_v<E>, int> = 0>
__attribute__((always_inline)) inline auto as_rank(E&& e) {
    using D = std::decay_t<E>;
    if constexpr (R >= 1 && is_f2c_array_v<D> && f2c_result_rank_v<D> == dynamic_rank) {
        return _ew_ranked<R, D>{std::move(e)};
    } else {
        return std::move(e);
    }
}

template<typename T, int R> struct _ew_kind<_ew_sec<T, R>> { static constexpr int value = 1; };
template<typename T, int R> struct _ew_kind<_ew_flat<T, R>> { static constexpr int value = 1; };
template<typename T> struct _ew_kind<_ew_spread_1d<T>> { static constexpr int value = 1; };
template<typename S> struct _ew_kind<_ew_scl<S>> { static constexpr int value = 1; };
template<typename L, typename Rt, int Op> struct _ew_kind<_ew_bin<L, Rt, Op>> { static constexpr int value = 1; };
template<typename E> struct _ew_kind<_ew_neg<E>> { static constexpr int value = 1; };
template<typename T, int N> struct _ew_kind<_ew_own<T, N>> { static constexpr int value = 1; };
template<int ExplicitRank, typename Fn, typename... Args>
struct _ew_kind<_ew_map<ExplicitRank, Fn, Args...>> { static constexpr int value = 1; };

template<typename A, typename B>
struct _ew_pair_ok {
    static constexpr int a = _ew_kind<std::decay_t<A>>::value;
    static constexpr int b = _ew_kind<std::decay_t<B>>::value;
    static constexpr bool value = (a >= 1) && (b >= 1);
};

template<typename X, std::enable_if_t<_ew_kind<std::decay_t<X>>::value == 4, int> = 0>
__attribute__((always_inline)) inline auto _ew_wrap_sec(const X& x) {
    return x._ew_leaf();
}
template<typename T, int R>
__attribute__((always_inline)) inline _ew_sec<T, R> _ew_wrap_sec(const arrs_section<T, R>& x) {
    return _ew_sec<T, R>(x);
}
template<typename S>
inline constexpr bool _is_ew_scalar_v =
    std::is_arithmetic_v<typename detail::unwrap_common_ref<std::decay_t<S>>::type>
    || std::is_same_v<typename detail::unwrap_common_ref<std::decay_t<S>>::type, f2c_c8>
    || std::is_same_v<typename detail::unwrap_common_ref<std::decay_t<S>>::type, f2c_c16>;

template<typename X>
__attribute__((always_inline)) inline auto _ew_wrap(X&& x) {
    using D = std::decay_t<X>;
    if constexpr (_is_ew_scalar_v<D>) {
        using U = typename detail::unwrap_common_ref<D>::type;
        return _ew_scl<U>{static_cast<U>(x)};
    } else if constexpr (_is_ew_expr<D>::value) {
        return std::forward<X>(x);
    } else if constexpr (_is_arr_type<D>::value && !std::is_lvalue_reference_v<X>) {
        return _ew_own<typename D::value_type, D::_f2c_rank>(std::move(x));
    } else {
        return _ew_wrap_sec(x);
    }
}
template<int Op, typename A, typename B>
__attribute__((always_inline)) inline auto _ew_make(A&& a, B&& b) {
    auto wa = _ew_wrap(std::forward<A>(a));
    auto wb = _ew_wrap(std::forward<B>(b));
    return _ew_bin<decltype(wa), decltype(wb), Op>{std::move(wa), std::move(wb)};
}

#define F2C_EW_OPERATOR(SYM, OPN)                                                \
    template<typename A, typename B,                                             \
             std::enable_if_t<_ew_pair_ok<A, B>::value, int> = 0>                \
    __attribute__((always_inline)) inline auto operator SYM(A&& a, B&& b) {      \
        return _ew_make<OPN>(std::forward<A>(a), std::forward<B>(b));            \
    }                                                                            \
    template<typename A, typename S,                                             \
             std::enable_if_t<_ew_operand_v<A> && _is_ew_scalar_v<S>, int> = 0>  \
    __attribute__((always_inline)) inline auto operator SYM(A&& a, S s) {        \
        return _ew_make<OPN>(std::forward<A>(a), s);                             \
    }                                                                            \
    template<typename S, typename B,                                             \
             std::enable_if_t<_ew_operand_v<B> && _is_ew_scalar_v<S>, int> = 0>  \
    __attribute__((always_inline)) inline auto operator SYM(S s, B&& b) {        \
        return _ew_make<OPN>(s, std::forward<B>(b));                             \
    }
F2C_EW_OPERATOR(+, 0)
F2C_EW_OPERATOR(-, 1)
F2C_EW_OPERATOR(*, 2)
F2C_EW_OPERATOR(/, 3)
#undef F2C_EW_OPERATOR

// ── Generic lazy N-ary elemental map: f2c::ew_map<OutR>(fn, args...) ──
template<typename X>
inline constexpr bool _ew_map_arg_ok_v =
    _is_ew_scalar_v<std::decay_t<X>> || _ew_operand_v<std::decay_t<X>>;

template<typename X>
__attribute__((always_inline)) inline auto _ew_map_wrap(X&& x) {
    using D = std::decay_t<X>;
    if constexpr (_is_ew_scalar_v<D>) {
        using U = typename detail::unwrap_common_ref<D>::type;
        return _ew_scl<U>{static_cast<U>(x)};
    } else if constexpr (_is_ew_expr<D>::value) {
        return std::forward<X>(x);
    } else if constexpr (_is_arr_type<D>::value && !std::is_lvalue_reference_v<X>) {
        return _ew_own<typename D::value_type, D::_f2c_rank>(std::move(x));
    } else {
        return _ew_wrap_sec(x);
    }
}

template<typename X>
inline auto _ew_fallback_prep(X&& x) {
    using D = std::decay_t<X>;
    if constexpr (_is_ew_scalar_v<D>) {
        using U = typename detail::unwrap_common_ref<D>::type;
        return static_cast<U>(x);
    } else if constexpr (_is_arr_type<D>::value) return std::forward<X>(x);
    else return x.to_arr();
}

template<typename X>
inline auto _ew_fallback_elem(const X& x, int i) {
    using D = std::decay_t<X>;
    if constexpr (_is_ew_scalar_v<D>) {
        using U = typename detail::unwrap_common_ref<D>::type;
        return static_cast<U>(x);
    } else return x.flat_elem(i);
}

template<int OutR = 0, typename Fn, typename... Args>
__attribute__((always_inline)) inline auto ew_map(Fn&& fn, Args&&... args) {
    if constexpr ((_ew_map_arg_ok_v<Args> && ...)) {
        return _ew_map<OutR, std::decay_t<Fn>,
                       decltype(_ew_map_wrap(std::forward<Args>(args)))...>{
            std::forward<Fn>(fn),
            std::tuple<decltype(_ew_map_wrap(std::forward<Args>(args)))...>(
                _ew_map_wrap(std::forward<Args>(args))...)};
    } else {
        auto prepped = std::make_tuple(_ew_fallback_prep(std::forward<Args>(args))...);
        constexpr std::size_t LI = _ew_first_arr_idx<0, decltype(_ew_fallback_prep(std::forward<Args>(args)))...>();
        const auto& lead = std::get<LI>(prepped);
        constexpr int R = OutR > 0 ? OutR : std::decay_t<decltype(lead)>::_f2c_rank;
        using ValT = std::decay_t<decltype(fn(
            _ew_fallback_elem(std::declval<const decltype(_ew_fallback_prep(std::forward<Args>(args)))&>(), 0)...))>;
        std::array<int, R> dims{};
        for (int d = 0; d < R; ++d) dims[d] = lead.extent(d);
        arr<ValT, R> r(typename arr<ValT, R>::_uninit_tag{}, dims);
        const int n = lead.capacity();
        ValT* o = r.data();
        for (int i = 0; i < n; ++i) {
            o[i] = std::apply(
                [&](const auto&... xs) { return fn(_ew_fallback_elem(xs, i)...); }, prepped);
        }
        return r;
    }
}

// ── Lazy comparisons on _ew_* expressions (returns _ew_map<0, ..., f2c_l4>) ──
// Promotes numeric operands via fortran_common_type_t and excludes COMPLEX
// from ordering (<, <=, >, >=) per F2018 10.1.5.2.1.
template<typename X>
using _ew_scalar_or_elem_t = std::conditional_t<
    is_f2c_array_v<X>, f2c_elem_t<X>, std::decay_t<X>>;

#define F2C_EW_CMP_OP(SYM, NAME, IS_REL)                                                \
    struct _ew_cmp_##NAME {                                                             \
        template<typename X, typename Y>                                                \
        __attribute__((always_inline)) f2c_l4 operator()(const X& x, const Y& y) const {\
            if constexpr (has_fortran_common_type_v<X, Y>) {                            \
                using R = fortran_common_type_t<X, Y>;                                  \
                return static_cast<f2c_l4>(static_cast<R>(x) SYM static_cast<R>(y));    \
            } else {                                                                    \
                return static_cast<f2c_l4>(x SYM y);                                    \
            }                                                                           \
        }                                                                               \
    };                                                                                  \
    template<typename A, typename B,                                                    \
             std::enable_if_t<(_is_ew_expr<std::decay_t<A>>::value                      \
                               || _is_ew_expr<std::decay_t<B>>::value)                  \
                              && _ew_map_arg_ok_v<A> && _ew_map_arg_ok_v<B>             \
                              && (!IS_REL                                               \
                                  || (!detail::_is_fortran_complex_v<_ew_scalar_or_elem_t<A>> \
                                      && !detail::_is_fortran_complex_v<_ew_scalar_or_elem_t<B>>)), \
                              int> = 0>                                                 \
    __attribute__((always_inline)) inline auto operator SYM(A&& a, B&& b) {             \
        return f2c::ew_map<0>(_ew_cmp_##NAME{}, std::forward<A>(a), std::forward<B>(b));\
    }
F2C_EW_CMP_OP(<,  lt, true)
F2C_EW_CMP_OP(<=, le, true)
F2C_EW_CMP_OP(>,  gt, true)
F2C_EW_CMP_OP(>=, ge, true)
F2C_EW_CMP_OP(==, eq, false)
F2C_EW_CMP_OP(!=, ne, false)
#undef F2C_EW_CMP_OP

// ── Rvalue arr<T, N>&& operators ──────────────────────────────────────
// Binary ops on rvalue arr<T, N>&& are handled lazily via _ew_own<T, N>
// inside F2C_EW_OPERATOR above (owning the moved arr by value so expressions
// never dangle while fusing cleanly into 1D/2D _assign_ew without extra copies).

template<typename T, int N,
         std::enable_if_t<_ew_operand_v<arr<T, N>>, int> = 0>
__attribute__((always_inline)) inline arr<T, N> operator-(arr<T, N>&& a) {
    const int n = a.capacity();
    if (!a._is_view() && a.elem_step() == 1) {
        T* __restrict p = a.data();
        for (int i = 0; i < n; ++i) p[i] = static_cast<T>(-p[i]);
        return std::move(a);
    }
    arr<T, N> r(typename arr<T, N>::_uninit_tag{}, a.dims());
    const int st = a.elem_step();
    const T* ap = a.data();
    T* __restrict rp = r.data();
    if (st == 1) { for (int i = 0; i < n; ++i) rp[i] = static_cast<T>(-ap[i]); }
    else         { for (int i = 0; i < n; ++i) rp[i] = static_cast<T>(-ap[i * st]); }
    return r;
}

// ── scalar_ptr<T> paired with any array operand ────────────────────────
// A scalar POINTER / ALLOCATABLE denotes its pointee's value (F2018
// 10.1.4.1), but every array-vs-scalar operator template deduces S
// directly, so scalar_ptr's implicit ``operator const T&()`` never fires.
// Unwrapping once and delegating to the existing operator keeps every
// array family (arr, farrs, arrs_section, fortran_array, _ew_* trees)
// on a single rule and loads the pointee into the scalar leaf by value.
template<typename A>
inline constexpr bool _is_arr_or_ew_v =
    is_f2c_array_v<A> || _has_to_arr<std::decay_t<A>>::value || _ew_operand_v<std::decay_t<A>>;

#define F2C_SCALAR_PTR_ARRAY_OP(SYM)                                          \
    template<typename T, typename A,                                          \
             std::enable_if_t<_is_arr_or_ew_v<A>                              \
                              && !is_scalar_ptr<std::decay_t<A>>::value,      \
                              int> = 0>                                       \
    __attribute__((always_inline)) inline auto operator SYM(                  \
        const scalar_ptr<T>& s, const A& a)                                   \
        -> decltype(static_cast<const T&>(s) SYM a) {                         \
        return static_cast<const T&>(s) SYM a;                                \
    }                                                                         \
    template<typename A, typename T,                                          \
             std::enable_if_t<_is_arr_or_ew_v<A>                              \
                              && !is_scalar_ptr<std::decay_t<A>>::value,      \
                              int> = 0>                                       \
    __attribute__((always_inline)) inline auto operator SYM(                  \
        const A& a, const scalar_ptr<T>& s)                                   \
        -> decltype(a SYM static_cast<const T&>(s)) {                         \
        return a SYM static_cast<const T&>(s);                                \
    }
F2C_SCALAR_PTR_ARRAY_OP(+)
F2C_SCALAR_PTR_ARRAY_OP(-)
F2C_SCALAR_PTR_ARRAY_OP(*)
F2C_SCALAR_PTR_ARRAY_OP(/)
#undef F2C_SCALAR_PTR_ARRAY_OP

template<typename A, std::enable_if_t<_ew_operand_v<A>, int> = 0>
__attribute__((always_inline)) inline auto operator-(const A& a) {
    auto w = _ew_wrap(a);
    return _ew_neg<decltype(w)>{w};
}

// ── Materializing a lazy array expression at a call site ──────────────
// ``f2c::value_of(expr)`` is what generated code wraps an array EXPRESSION
// actual in: the callee needs an address, and a lazy tree owns no storage.
// More specialized than common.h's generic copy, so these win; an owning
// ``arr`` prvalue is moved, not copied.
template<typename T, int N>
inline arr<T, N> value_of(arr<T, N>&& v) { return std::move(v); }
template<typename L, typename Rt, int Op>
inline auto value_of(const _ew_bin<L, Rt, Op>& v) { return v.to_arr(); }
template<int ExplicitRank, typename Fn, typename... Args>
inline auto value_of(const _ew_map<ExplicitRank, Fn, Args...>& v) { return v.to_arr(); }
template<typename T, int N>
inline auto value_of(const _ew_own<T, N>& v) { return v.to_arr(); }
template<typename E>
inline auto value_of(const _ew_neg<E>& v) { return v.to_arr(); }
template<typename T, int R>
inline auto value_of(const _ew_sec<T, R>& v) { return v.to_arr(); }
template<typename T, int R>
inline auto value_of(const _ew_flat<T, R>& v) { return v.to_arr(); }
template<typename T>
inline auto value_of(const _ew_spread_1d<T>& v) { return v.to_arr(); }
template<typename T, int R>
inline auto value_of(const arrs_section<T, R>& v) { return v.to_arr(); }
template<typename T, int N, typename E, int Op>
inline auto value_of(const arr_accum_section<T, N, E, Op>& v) { return v.to_arr(); }

template<typename X> struct _is_borrow_view_v_impl : std::false_type {};
template<typename T, int R, bool OneBased>
struct _is_borrow_view_v_impl<dyn_view<T, R, OneBased>> : std::true_type {};
template<typename T, int... Spec>
struct _is_borrow_view_v_impl<farrs_view<T, Spec...>> : std::true_type {};

// Rank-preserving materialization for call sites that know the Fortran rank
// of an array expression or section (``arg.actual_rank``).  Dispatch is driven
// solely by ``array_traits<A>::value_policy`` (defaulting to
// ``borrow_or_copy`` so non-owning views like ``fortran_array::slice_view``,
// ``ptr_array``, ``dyn_view``, and ``farrs_view`` keep their backing storage,
// lower bounds, strides, and aliasing without heap copying).
template<int Rank, typename V>
__attribute__((always_inline)) inline auto value_of(V&& v) {
    constexpr auto policy = f2c_value_policy_v<V>;
    if constexpr (policy == array_value_policy::materialize_at_rank && Rank > 0) {
        return v.template to_arr_ranked<Rank>();
    } else if constexpr (policy == array_value_policy::materialize_own_rank) {
        return v.to_arr();
    } else if constexpr (_is_borrow_view_v_impl<std::decay_t<V>>::value) {
        return v;
    } else {
        return value_of(std::forward<V>(v));
    }
}

template<typename T, int N, typename E, int Op>
inline arr<typename arr_accum_section<T, N, E, Op>::value_type, N>
arr_accum_section<T, N, E, Op>::to_arr() const {
    std::array<int, N> dims;
    for (int d = 0; d < N; ++d) dims[d] = _dim[d];
    arr<value_type, N> res(dims);
    res = *this;
    return res;
}

// Turn section arguments into (offset, step, count) per dimension, in FLAT
// elements.  ``shape`` supplies this array's extent/lbound per dimension
// (see each class's ``_shape_of``), so one scan serves arr and farrs_view.
// A brace is a range (0 in lo/hi means "the array's own bound"); a fixed
// subscript contributes one element and folds into the offset.
template<typename Shape, typename = void>
struct _shape_has_dim_stride : std::false_type {};
template<typename Shape>
struct _shape_has_dim_stride<Shape, std::void_t<decltype(
    std::declval<const Shape&>().dim_stride(0))>> : std::true_type {};

template<typename Shape>
inline int _shape_dim_stride(const Shape& shape, int d) {
    if constexpr (_shape_has_dim_stride<Shape>::value) {
        return shape.dim_stride(d);
    } else {
        int fs = 1;
        for (int q = 0; q < d; ++q) fs *= shape.ext(q);
        return fs;
    }
}

template<int D, typename Shape>
__attribute__((always_inline)) inline int _shape_dim_stride_c(const Shape& shape) {
    if constexpr (_shape_has_dim_stride<Shape>::value) {
        return shape.dim_stride(D);
    } else {
        int fs = 1;
        for (int q = 0; q < D; ++q) fs *= shape.ext(q);
        return fs;
    }
}

template<int R, typename Shape, std::size_t... Is>
__attribute__((always_inline)) inline void _sec_scan_ext(
    const Shape& shape, int* ext, std::index_sequence<Is...>) {
    ((ext[Is] = shape.ext(static_cast<int>(Is))), ...);
}

template<int R, typename Shape>
__attribute__((always_inline)) inline void _sec_scan(const Shape& shape, int* /*off*/, int* /*step*/, int* /*cnt*/, int* ext) {
    _sec_scan_ext<R>(shape, ext, std::make_index_sequence<R>{});
}

template<int R, typename Shape, typename A0, typename... An>
__attribute__((always_inline)) inline void _sec_scan(const Shape& shape, int* off, int* step, int* cnt,
                      int* ext, A0 a0, An... an) {
    constexpr int d = R - 1 - static_cast<int>(sizeof...(An));
    const int fs = _shape_dim_stride_c<d>(shape);
    const int lb = shape.lb(d), ub = lb + shape.ext(d) - 1;
    using AT = std::decay_t<A0>;
    int lo, hi, st;
    // A BARE subscript drops its dimension (F2018 9.5.3.2).  ``step`` is
    // what ``section_rank`` reads for that, so it must be 0 here.
    bool bare = false;
    // Each form is its own branch, dispatched on TYPE at compile time.  An
    // elided bound is a tag, so no subscript value is ever read as "elided"
    // (the 0 sentinel read Z(-5:0) as a whole-dimension section).
    if constexpr (std::is_same_v<AT, range>) {
        lo = a0.start; hi = a0.end; st = a0.step ? a0.step : 1;
        bare = a0.scalar;
        // The ELIDED marker survives the brace -> range conversion
        // (``_as_range``), so it is resolved HERE against the array's own
        // bounds — the same rule the initializer_list branch below states.
        // Without it a whole-dimension slot in a multi-dimensional brace
        // section addressed offset (INT_MIN - lb): measured,
        // gap_dg_matmul_10's ``a({sec_elided, sec_elided}, {1, 4})``.
        if (lo == sec_elided) lo = lb;
        if (hi == sec_elided) hi = ub;
    } else if constexpr (std::is_same_v<AT, all_bound>) {
        lo = lb; hi = ub; st = 1;
    } else if constexpr (std::is_same_v<AT, upto_bound>) {
        lo = lb; hi = a0.hi; st = 1;
    } else if constexpr (std::is_same_v<AT, from_bound>) {
        lo = a0.lo; hi = ub; st = 1;
    } else if constexpr (std::is_same_v<AT, std::initializer_list<int>>) {
        auto it = a0.begin();
        lo = (a0.size() >= 1) ? it[0] : lb;
        hi = (a0.size() >= 2) ? it[1] : ub;
        st = (a0.size() >= 3 && it[2]) ? it[2] : 1;
        // The ELIDED marker, same rule as the descriptor's sections: the
        // array resolves it against its own bounds (a literal 0 would be a
        // real subscript).
        if (lo == sec_elided) lo = lb;
        if (hi == sec_elided) hi = ub;
    } else {
        off[d] = (int(a0) - lb) * fs; step[d] = 0; cnt[d] = 1;
        _sec_scan<R>(shape, off, step, cnt, ext, an...);
        return;
    }
    off[d] = (lo - lb) * fs;
    step[d] = bare ? 0 : st * fs;
    cnt[d] = section_count(lo, hi, st);
    _sec_scan<R>(shape, off, step, cnt, ext, an...);
}

// ── ALLOCATE(..., SOURCE=expr / MOLD=expr): the operand's SHAPE ────────
// F2018 9.7.1.2 gives the allocation object the shape of the source-expr, so
// an alloc-opt with an array-valued operand must size the object to that
// operand's extents.  Those extents are a run-time property of the operand,
// not an expression: an assumed-shape dummy (``subroutine s(b); real :: b(:)``)
// has extents only its descriptor knows, and even an explicit-shape name would
// have to be spelled out one dimension at a time.
//
// ``resize_like`` is that operation — the ALLOCATE-side counterpart of the
// whole-array assignment.  It is also the DIMENSIONS and never the element
// count: a rank-N operand must size the object to N dimensions, where a rank-1
// ``resize(total)`` would leave ``_dims`` one-dimensional and corrupt every
// later subscript.
//
// One free function over two member implementations, each beside the type it
// sizes (``arr`` here, ``fortran_array`` in fortran_descriptor.h).  There is
// deliberately NO fallback overload: a destination that cannot be sized from
// an extent list must fail to compile rather than silently allocate something
// of the wrong shape.
template<typename D, typename A>
inline int resize_like(D& dst, const A& a) { return dst.resize_like(a); }

// ── The pointer-array section (declared in f2c_ptr_array.h) ───────────// ``p({lo, hi[, st]})`` is a Fortran section of a POINTER/allocatable alias.
// A unit stride is the same non-owning run the pointer itself addresses; a
// STEPPED one is a non-contiguous section, which the standard associates
// through a temporary wherever it is used as a value (F2018 15.5.5.2) — so
// it materializes, through the ONE element-count rule (``section_count``)
// every other section spelling in this header reads.
template<typename T>
inline arr<T, 1> ptr_array_section(T* base, std::size_t size,
                                   int lo, int hi, int st, int lb, int es) {
    // ``0`` markers: an ELIDED bound, resolved against this object's own
    // span — the same contract ``f2c::arr``'s section uses, and the reason
    // ``p(l:)`` / ``p(:u)`` reach here as a literal zero.
    if (lo == sec_elided) lo = lb;
    if (hi == sec_elided) hi = lb + static_cast<int>(size) - 1;
    if (st == 1) {
        assert(lo >= lb && hi <= lb + static_cast<int>(size) - 1
               && "pointer-array section out of bounds");
        // ``es`` is the association's stride: the pointer's element k lives
        // at ``base[k * es]``, so a contiguous run of pointer elements is a
        // run of storage only when ``es == 1`` — otherwise it still has to
        // be gathered, which is the walk below.
        if (es == 1) return arr<T, 1>(base + (lo - lb), hi - lo + 1);
        int n1 = hi - lo + 1;
        return arr<T, 1>(base + static_cast<std::ptrdiff_t>(lo - lb) * es,
                         std::array<int, 1>{n1}, std::array<int, 1>{1}, es);
    }
    int n = section_count(lo, hi, st);
    arr<T, 1> r(n);
    for (int i = 0; i < n; ++i)
        r.data()[i] = base[((lo - lb) + i * st) * es];
    return r;
}

// The open-bound tag form of the same operation: the elided bound is THIS
// object's own, resolved exactly the way ``arr``'s ``_bound_of`` resolves it.
//
// ``lb`` is the POINTER's own lower bound, and it is what the elided bound is
// resolved against (F2018 9.5.3.3): a pointer allocated ``t(-1:5)`` spans
// -1..5, so ``t(:)`` is [(-1):5] and ``t(0:)`` is [0:5].  Passing the literal
// 1 here made every open section of a non-unity-bound pointer both
// out-of-bounds (``t(0:)`` tripped the section assert) and offset by the
// bound difference.
//
// The ASSOCIATION's own stride travels too (``st``): the bounds above are
// indices into the pointer, so the walk that reaches the storage must step
// the association's stride, exactly as the brace form does.
template<typename T>
inline arr<T, 1> ptr_array_open_section_impl(const T* base, std::size_t size,
                                             all_bound, int lb = 1,
                                             int st = 1) {
    return ptr_array_section(const_cast<T*>(base), size,
                             lb, lb + static_cast<int>(size) - 1, 1, lb, st);
}
template<typename T>
inline arr<T, 1> ptr_array_open_section_impl(const T* base, std::size_t size,
                                             upto_bound t, int lb = 1,
                                             int st = 1) {
    return ptr_array_section(const_cast<T*>(base), size, lb, t.hi, 1, lb, st);
}
template<typename T>
inline arr<T, 1> ptr_array_open_section_impl(const T* base, std::size_t size,
                                             from_bound t, int lb = 1,
                                             int st = 1) {
    return ptr_array_section(const_cast<T*>(base), size, t.lo,
                             lb + static_cast<int>(size) - 1, 1, lb, st);
}

// The pointer-to-a-section-of-a-pointer association (declared in
// f2c_ptr_array.h).  ``tp => tt(lo:hi:st)`` where ``tt`` is itself a
// POINTER array: the object of the statement is the SECTION as a
// DESIGNATOR (F2018 9.7.1 R927), not the section as a value — so no
// temporary is involved and the pointer designates the first element the
// section names, walking with the SECTION's step composed with ``tt``'s own.
//
// This is the association the section accessor cannot express: ``tt({lo,
// hi, st})`` is the section as a VALUE, which 15.5.5.2 materializes, and a
// materialized value is exactly what a pointer may not outlive.  Measured
// on gap_dg_is_contiguous_4: routing the designator through the accessor
// gathered the elements into a fresh owning array and the bind refused it
// ("pointer assignment to a materialized array value"), while the
// reference compiler keeps ``size(tp)`` at the section's count and answers
// ``is_contiguous(tp)`` FALSE for a step of 3.
//
// Bounds are expressed in ``tt``'s own elements, like every other section
// spelling here; ``0`` markers are ELIDED bounds resolved against ``tt``'s
// span (the same contract ``ptr_array_section`` states).
template<typename T, int R1, int R2>
inline void ptr_array_bind_ptr_section(ptr_array<T, R1>& p,
                                       const ptr_array<T, R2>& t,
                                       int lo, int hi, int st) {
    const int lb = t.lbound(0);
    if (lo == sec_elided) lo = lb;
    if (hi == sec_elided) hi = lb + static_cast<int>(t.size()) - 1;
    if (st == 0) st = 1;
    const int n = section_count(lo, hi, st);
    assert((n == 0 || (lo >= lb && hi <= lb + static_cast<int>(t.size()) - 1))
           && "pointer-array section out of bounds");
    // The section's own bounds default to 1 (F2018 9.7.1.1), and its
    // elements are a run of ``n`` pointers apart by the composed step.  A
    // ZERO-SIZED section is still an ASSOCIATION (16.9.160 p1), so the
    // status is set whatever the count — only the address is withheld.
    p.data_ = n > 0 ? const_cast<T*>(t.data()) + (lo - lb) * t.elem_stride()
                    : nullptr;
    p.size_ = static_cast<std::size_t>(n);
    p.owns_ = false;
    p.assoc_ = true;
    p.stride_ = st * t.elem_stride();
    p.lb_ = 1;
    p.lbs_[0] = 1;
    int _e[7] = {0, 0, 0, 0, 0, 0, 0};
    _e[0] = n;
    p.set_shape(1, _e);
}

// The open-bound tag form of the same operation: the elided bound is
// ``tt``'s own, resolved exactly the way ``arr``'s section resolves it.
template<typename T, int R1, int R2>
inline void ptr_array_bind_ptr_section(ptr_array<T, R1>& p,
                                       const ptr_array<T, R2>& t,
                                       all_bound, int st = 1) {
    const int lb = t.lbound(0);
    ptr_array_bind_ptr_section(
        p, t, lb, lb + static_cast<int>(t.size()) - 1, st);
}
template<typename T, int R1, int R2>
inline void ptr_array_bind_ptr_section(ptr_array<T, R1>& p,
                                       const ptr_array<T, R2>& t,
                                       upto_bound u, int st = 1) {
    ptr_array_bind_ptr_section(
        p, t, t.lbound(0), u.hi, st);
}
template<typename T, int R1, int R2>
inline void ptr_array_bind_ptr_section(ptr_array<T, R1>& p,
                                       const ptr_array<T, R2>& t,
                                       from_bound f, int st = 1) {
    const int lb = t.lbound(0);
    ptr_array_bind_ptr_section(
        p, t, f.lo, lb + static_cast<int>(t.size()) - 1, st);
}

// Fortran array pointer to a SECTION value: ``p => a(lo:)``.  The section
// lowers to an ``arr`` over the SAME storage (a non-owning view), which is
// what makes the association legal: the pointer takes its buffer and length,
// and the target's own storage keeps them alive.  A MATERIALIZED section (a
// stepped one, or a value) owns the buffer it hands over and would leave the
// pointer dangling, so it is refused — loudly, at the call site.
template<typename T, int Rank, int N>
inline void ptr_array_bind_section(ptr_array<T, Rank>& p, const arr<T, N>& target) {
    if (!target._is_view() && target.capacity() > 0)
        throw std::invalid_argument(
            "pointer assignment to a materialized array value: the "
            "association would outlive the temporary it designates");
    p.data_ = const_cast<T*>(target.data());
    p.size_ = static_cast<std::size_t>(target.capacity());
    p.owns_ = false;
    // A SECTION of a target is an ASSOCIATION, and the status is its own fact
    // rather than ``data_ != nullptr`` (F2018 16.9.160 p1: a zero-SIZED target
    // is associated and has no element address).  Without this every
    // ``p => a(...)`` left ``associated(p)`` false — the section binds set
    // the storage and the stride and never the status, so the one inquiry
    // every pointer program asks answered FALSE for a live association.
    p.assoc_ = true;
    p.stride_ = 1;
    // A section's own bounds default to 1 (F2018 9.7.1.1).
    p.lb_ = 1;
    int _e[7] = {0, 0, 0, 0, 0, 0, 0};
    for (int k = 0; k < N && k < 7; ++k) _e[k] = target.extent(k);
    p.set_shape(N, _e);
}

// ── The SECTION as a DESIGNATOR (``p => a(lo:hi:st[, ...])``) ───────────
//
// The overload above takes a MATERIALIZED ``arr``, so it can only serve a
// target whose section form is already a view of the base.  An ``arr``'s
// brace section is not: ``arrs_section`` is a LAZY HANDLE over the parent's
// offsets and steps, and its ``to_arr()``/``to_arr_ranked()`` — the only
// things a pointer binder could previously reach — build an OWNING DENSE
// temporary (F2018 15.5.5.2's copy-in, which is what a VALUE wants).  A
// pointer may not outlive that copy, and binding it would place the
// association in memory nothing else can reach.
//
// F2018 9.7.1 R927 makes the statement an association with the SECTION, not
// with a copy of it: the pointer designates the section's first element and
// walks it with the section's own steps, so ``ASSOCIATED(p, base_section)``
// answers TRUE — the two designators start at the same storage — while
// ``ASSOCIATED(p, base)`` stays FALSE because the section is not the whole
// array.  Both answers are impossible if ``p`` sits on a temporary, which is
// what this binder exists to prevent (measured: gap_dg_associated_target_2's
// ``TLA2L => TDA2R(2:1:-2, 3:1:-2)``, whose ``ASSOCIATED(TLA2L1,
// TDA2R(2:2,3:1:-2))`` must be TRUE and answered FALSE — the pointer was on
// a copy).
//
// The SHAPE a pointer records is its own (rank 1 here, the flat walk), so a
// rank-N association keeps ``size`` and the flat stride between consecutive
// elements in array element order — the distance between the second and the
// first selected element, which for a stepped section IS its stride.  The
// general rank-N form keeps one entry per dimension instead, so a consumer
// that asks ``extent(d)`` gets the section's.
template<typename T, int Rank, int N>
inline void ptr_array_bind_sec_designator(ptr_array<T, Rank>& p,
                                          const arrs_section<T, N>& target) {
    // The section's own SHAPE: one entry per KEPT dimension, in the order the
    // section walks them (a scalar subscript's dimension is dropped, F2018
    // 9.5.3.2).  ``section_rank``/``section_extent`` state exactly that.
    const int rank = target.section_rank() > 0 ? target.section_rank() : 1;
    int _e[7] = {0, 0, 0, 0, 0, 0, 0};
    for (int k = 0; k < rank && k < 7; ++k) _e[k] = target.section_extent(k + 1);
    const int n = static_cast<int>(target.size());
    p.data_ = n > 0 ? const_cast<T*>(target.first_elem()) : nullptr;
    p.size_ = static_cast<std::size_t>(n);
    p.owns_ = false;
    // A ZERO-SIZED section is still an ASSOCIATION (F2018 16.9.160 p1).
    p.assoc_ = true;
    // The distance from one element to the NEXT in array element order.  The
    // walk is column-major from dimension 0, so the first dimension that
    // contributes more than one element is the one that advances between the
    // first two elements — its step IS that distance (a dropped dimension has
    // count 1 and contributes nothing to the walk).
    const int* st = target._step_ptr();
    const int* cn = target._cnt_ptr();
    p.stride_ = 1;
    for (int d = 0; d < N; ++d) {
        if (cn[d] > 1) { p.stride_ = st[d] != 0 ? st[d] : 1; break; }
    }
    p.lb_ = 1;
    for (int k = 0; k < 7; ++k) p.lbs_[k] = 1;
    p.set_shape(rank, _e);
    // The PER-DIMENSION steps are part of the association (F2018 9.7.1
    // R927: the pointer walks the section, it does not gather it).  The flat
    // ``stride_`` above answers only for a rank-1 association — it is the
    // distance between the FIRST two elements — and a rank-N section's
    // dimensions are not one run: ``tgt(::2,::2)`` visits every other
    // element of a column and then skips two columns, so its dimension 1
    // step is the parent's stride TIMES the section's.  Recording just the
    // flat step made every element walk read a dense run at that step
    // (measured: gap_dg_internal_pack_13's ``p => tgt(::2,::2)``, whose
    // ``p%i`` printed 1 9 2 10 where the reference prints 1 9 3 11).
    for (int k = 0; k < rank && k < 7; ++k)
        p.steps_[k] = target.section_step(k + 1);
}

template<typename T, int Rank, int N>
inline void ptr_array_bind_section(ptr_array<T, Rank>& p,
                                   const arrs_section<T, N>& target) {
    ptr_array_bind_sec_designator(p, target);
}

// The same association written as a BRACE SECTION: ``p => a(lo:hi)`` lowers
// its target to ``a({lo, hi})``, whose type is the container's own
// ``slice_proxy`` — not an ``arr``, so the overload above is not a candidate
// at all ("no matching function for call to 'ptr_array_bind_section(...,
// arr<T,N>::slice_proxy)'", measured on f90_pointer_slice).  A slice_proxy
// is the SECTION designator itself: it holds the section's own start, count
// and stride, and its storage is the parent array's, which is exactly the
// non-owning association a pointer to a section needs.
//
// A STEPPED section (``p => a(1:9:2)``) designates every ``stride``-th
// element, and F2018 9.7.1 makes that a perfectly good association target.
// The proxy STATES the stride — the same field ``slice_stride`` produced —
// so the association records it rather than refusing the program.  Measured
// by the reference compiler: ``p => a(1:9:2)`` gives ``size(p) == 5`` with
// ``is_contiguous(p)`` false, i.e. the pointer keeps the section's stride.
template<typename T, int Rank, int PR, bool C>
inline void ptr_array_bind_section(
        ptr_array<T, Rank>& p, section_view_1d<T, PR, C> target) {
    p.data_ = target._start;
    p.size_ = static_cast<std::size_t>(target._count);
    p.owns_ = false;
    p.assoc_ = true;   // see the arr overload above: the status is its own fact
    p.stride_ = target._step();
    // A section's own bounds default to 1 (F2018 9.7.1.1).
    p.lb_ = 1;
    p.set_shape(1, &target._count);
}

// ── A POINTER association handed to a dummy that binds its ELEMENTS ──────
//
// An assumed-size or explicit-shape array dummy is associated with the
// actual's elements DIRECTLY only when the actual is simply contiguous
// (F2018 15.5.5.2); otherwise the processor associates it through a
// contiguous temporary.  A POINTER's target is exactly such an actual, and
// whether it is contiguous is a RUN-TIME fact (``p => tgt(::2,::2)`` records
// per-dimension steps no declaration states), so the decision belongs here
// rather than at the call site.
//
// ONE return type, because the call site cannot branch on it: the elements
// in array element order are a rank-1 ``arr`` either way — a NON-OWNING view
// over the association's own storage when it is contiguous, an owning dense
// copy when it is not.  The value is a prvalue at the call site, so it lives
// for exactly the full call expression, which is the lifetime the temporary
// needs.
//
// Measured: gap_dg_internal_pack_13's ``call bar(p)`` with
// ``type(t) :: x(*)`` — the callee read the dense run from the association's
// first element (1 5 9 13) where gfortran's internal pack gives
// 1 9 3 11.
template<typename T, int Rank>
inline arr<T, 1> pointer_actual_elems(const ptr_array<T, Rank>& p) {
    if (p.size() == 0) return arr<T, 1>();
    if (p.contiguous()) {
        arr<T, 1> v(const_cast<T*>(p.data()),
                    std::array<int, 1>{static_cast<int>(p.size())});
        return v;
    }
    return p.to_arr_flat();
}

// Fortran array pointer to a WHOLE section of every dimension
// (``p => a(:,:)`` / ``p => a(:)``): the section denotes every element, so
// the association's storage IS the array's and no copy is involved.  Its
// bounds are the section's own, i.e. 1 in each dimension (F2018 9.7.1.1) —
// NOT the base array's, which is what distinguishes this from ``p => a``
// (F2018 9.7.1.2, ``bind_to``).  Emitting the association as
// ``to_arr()`` + ``bind_to`` materialized a temporary the pointer outlived,
// which the materialized-value guard below refuses by design
// (measured: gap_dg_pointer_assign_4's ``ptr => b(:,:,:)``).
template<typename T, int Rank, typename A,
         typename = decltype(std::declval<const A&>().data()),
         typename = decltype(std::declval<const A&>().capacity()),
         typename = decltype(std::declval<const A&>().extent(0))>
inline void ptr_array_bind_whole(ptr_array<T, Rank>& p, const A& target) {
    p.data_ = const_cast<T*>(target.data());
    p.size_ = static_cast<std::size_t>(target.capacity());
    p.assoc_ = true;
    p.owns_ = false;
    p.stride_ = 1;
    p.lb_ = 1;
    p.lbs_[0] = 1;
    int _e[7] = {0, 0, 0, 0, 0, 0, 0};
    constexpr int _r = std::decay_t<A>::_f2c_rank;
    for (int k = 0; k < _r && k < 7; ++k) {
        _e[k] = target.extent(k);
        p.lbs_[k] = 1;
    }
    p.set_shape(_r, _e);
}

// The DESCRIPTOR form of the same statement: an assumed-shape /
// ALLOCATABLE actual is the compiler's descriptor (``fortran_array``), whose
// element pointer is ``base()`` and whose extents are ``extent(k)`` — its
// ``data`` member is the descriptor field, not the storage.  Stated
// separately because this header is included before the descriptor's, so
// the shape is matched structurally, exactly as ``ptr_array::bind_to``'s
// descriptor overload does.
template<typename T, int Rank, typename A,
         typename = decltype(std::declval<const A&>().base()),
         typename = decltype(std::declval<const A&>().extent(0))>
inline void ptr_array_bind_whole(ptr_array<T, Rank>& p, const A& target) {
    p.data_ = const_cast<T*>(target.base());
    p.size_ = static_cast<std::size_t>(target.size());
    p.assoc_ = true;
    p.owns_ = false;
    p.stride_ = 1;
    p.lb_ = 1;
    p.lbs_[0] = 1;
    int _e[7] = {0, 0, 0, 0, 0, 0, 0};
    constexpr int _r = std::decay_t<A>::_f2c_rank;
    for (int k = 0; k < _r && k < 7; ++k) {
        _e[k] = target.extent(k);
        p.lbs_[k] = 1;
    }
    p.set_shape(_r, _e);
}

template<typename T, int Rank>
inline arr<T, 1> ptr_array<T, Rank>::operator()(all_bound t) const {
    return ptr_array_open_section_impl(data_, size_, t, lb_, stride_);
}
template<typename T, int Rank>
inline arr<T, 1> ptr_array<T, Rank>::operator()(upto_bound t) const {
    return ptr_array_open_section_impl(data_, size_, t, lb_, stride_);
}
template<typename T, int Rank>
inline arr<T, 1> ptr_array<T, Rank>::operator()(from_bound t) const {
    return ptr_array_open_section_impl(data_, size_, t, lb_, stride_);
}

// The rank-N section (declared in f2c_ptr_array.h).  The scan is the ONE
// implemented by ``arr`` (``_sec_scan``), fed this pointer's own recorded
// shape and per-dimension signed element strides so non-contiguous and
// reversed multi-rank associations (e.g. SELECT TYPE views over a(1:2,:))
// address the parent's true elements.
template<typename T, int Rank>
struct _ptr_array_shape {
    const ptr_array<T, Rank>* p;
    int ext(int d) const { return p->extent(d); }
    int lb(int d) const { return p->lbound(d); }
    int dim_stride(int d) const { return static_cast<int>(p->elem_stride(d)); }
};

template<typename T, int R, int Rank, typename... Sels>
inline arrs_section<T, R> _ptr_array_sec(const ptr_array<T, Rank>& p, Sels... sel) {
    if constexpr (R == 2 && sizeof...(Sels) == 2
                  && (std::is_same_v<std::decay_t<Sels>, all_bound> && ...)) {
        const int e0 = p.extent(0);
        const int e1 = p.extent(1);
        const int s0 = p.steps_[0] != 0 ? p.steps_[0] : p.stride_;
        const int s1 = p.steps_[1] != 0 ? p.steps_[1] : e0 * p.stride_;
        const int _o[2] = {0, 0};
        const int _s[2] = {s0, s1};
        const int _c[2] = {e0, e1};
        const int _e[2] = {e0, e1};
        return arrs_section<T, 2>(const_cast<T*>(p.data()), _o, _s, _c, _e);
    } else {
        int _o[R], _s[R], _c[R], _e[R];
        _sec_scan<R>(_ptr_array_shape<T, Rank>{&p}, _o, _s, _c, _e,
                     arr<T, R>::_as_range(sel)...);
        return arrs_section<T, R>(const_cast<T*>(p.data()), _o, _s, _c, _e);
    }
}

template<typename T, int Rank>
inline arrs_section<T, 2> ptr_array<T, Rank>::operator()(
        std::initializer_list<int> x1, std::initializer_list<int> x2) const {
    return _ptr_array_sec<T, 2>(*this, x1, x2);
}
template<typename T, int Rank>
template<typename A2>
inline arrs_section<T, 2> ptr_array<T, Rank>::operator()(
        std::initializer_list<int> x1, A2 x2) const {
    return _ptr_array_sec<T, 2>(*this, x1, x2);
}
template<typename T, int Rank>
template<typename A1>
inline arrs_section<T, 2> ptr_array<T, Rank>::operator()(
        A1 x1, std::initializer_list<int> x2) const {
    return _ptr_array_sec<T, 2>(*this, x1, x2);
}
template<typename T, int Rank>
inline arrs_section<T, 3> ptr_array<T, Rank>::operator()(
        std::initializer_list<int> x1, std::initializer_list<int> x2,
        std::initializer_list<int> x3) const {
    return _ptr_array_sec<T, 3>(*this, x1, x2, x3);
}
template<typename T, int Rank>
template<typename A3>
inline arrs_section<T, 3> ptr_array<T, Rank>::operator()(
        std::initializer_list<int> x1, std::initializer_list<int> x2,
        A3 x3) const {
    return _ptr_array_sec<T, 3>(*this, x1, x2, x3);
}
template<typename T, int Rank>
template<typename A2>
inline arrs_section<T, 3> ptr_array<T, Rank>::operator()(
        std::initializer_list<int> x1, A2 x2,
        std::initializer_list<int> x3) const {
    return _ptr_array_sec<T, 3>(*this, x1, x2, x3);
}
template<typename T, int Rank>
template<typename A1>
inline arrs_section<T, 3> ptr_array<T, Rank>::operator()(
        A1 x1, std::initializer_list<int> x2,
        std::initializer_list<int> x3) const {
    return _ptr_array_sec<T, 3>(*this, x1, x2, x3);
}
template<typename T, int Rank>
template<typename A2, typename A3>
inline arrs_section<T, 3> ptr_array<T, Rank>::operator()(
        std::initializer_list<int> x1, A2 x2, A3 x3) const {
    return _ptr_array_sec<T, 3>(*this, x1, x2, x3);
}
template<typename T, int Rank>
template<typename A1, typename A3>
inline arrs_section<T, 3> ptr_array<T, Rank>::operator()(
        A1 x1, std::initializer_list<int> x2, A3 x3) const {
    return _ptr_array_sec<T, 3>(*this, x1, x2, x3);
}
template<typename T, int Rank>
template<typename A1, typename A2>
inline arrs_section<T, 3> ptr_array<T, Rank>::operator()(
        A1 x1, A2 x2, std::initializer_list<int> x3) const {
    return _ptr_array_sec<T, 3>(*this, x1, x2, x3);
}
template<typename T, int Rank>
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
                 || std::is_same_v<std::decay_t<A2>, from_bound>), int>>
inline arrs_section<T, 2> ptr_array<T, Rank>::operator()(A1 x1, A2 x2) const {
    return _ptr_array_sec<T, 2>(*this, x1, x2);
}
template<typename T, int Rank>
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
                 || std::is_same_v<std::decay_t<A3>, from_bound>), int>>
inline arrs_section<T, 3> ptr_array<T, Rank>::operator()(A1 x1, A2 x2, A3 x3) const {
    return _ptr_array_sec<T, 3>(*this, x1, x2, x3);
}
template<typename T, int Rank>
inline arrs_section<T, 4> ptr_array<T, Rank>::operator()(
        std::initializer_list<int> x1, std::initializer_list<int> x2,
        std::initializer_list<int> x3, std::initializer_list<int> x4) const {
    return _ptr_array_sec<T, 4>(*this, x1, x2, x3, x4);
}
template<typename T, int Rank>
template<typename A3, typename A4>
inline arrs_section<T, 4> ptr_array<T, Rank>::operator()(
        std::initializer_list<int> x1, std::initializer_list<int> x2,
        A3 x3, A4 x4) const {
    return _ptr_array_sec<T, 4>(*this, x1, x2, x3, x4);
}
template<typename T, int Rank>
template<typename A4>
inline arrs_section<T, 4> ptr_array<T, Rank>::operator()(
        std::initializer_list<int> x1, std::initializer_list<int> x2,
        std::initializer_list<int> x3, A4 x4) const {
    return _ptr_array_sec<T, 4>(*this, x1, x2, x3, x4);
}
template<typename T, int Rank>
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
                 || std::is_same_v<std::decay_t<A4>, from_bound>), int>>
inline arrs_section<T, 4> ptr_array<T, Rank>::operator()(A1 x1, A2 x2, A3 x3, A4 x4) const {
    return _ptr_array_sec<T, 4>(*this, x1, x2, x3, x4);
}

// The pointer-valued form of the same statement (declared in
// f2c_ptr_array.h): ``a%vect = b%vect`` writes the elements the target
// designates, never re-associating ``a%vect`` with ``b%vect``'s buffer.
template<typename T, int Rank>
template<int R2>
inline void ptr_array<T, Rank>::assign_elements(const ptr_array<T, R2>& v) {
    assign_elements(v.to_arr_flat());
}

// Two things the standard states here that C++ conversion-construction does
// not: the value is ASSIGNED to the target element (so the target's own
// assignment operator decides), and for a CHARACTER element the target's
// LENGTH type parameter is taken from the SOURCE.  A deferred-length element
// therefore has to take the source's length first, or a freshly allocated
// (zero-wide) element stores nothing — the rule the descriptor form applies
// in ``fortran_array::_store_arr_values``.
//
// Asked structurally: a target that can be resized to a run-time length (a
// fixed ``fstring<N>`` and every arithmetic type state their width in the
// type) and a source that states its length through ``capacity()``.
template<typename D, typename S, typename = void>
struct _elem_takes_src_len : std::false_type {};
template<typename D, typename S>
struct _elem_takes_src_len<D, S, std::void_t<
    decltype(std::declval<D&>().resize(std::size_t{})),
    decltype(std::declval<const S&>().capacity())>> : std::true_type {};

// One element of an INTRINSIC array assignment (F2018 10.2.1.3).
//
// ```fstring_view`` is a REFERENCE, not storage: its ``operator=`` is the
// Character assignment ("write these characters into MY buffer"), and a
// default-constructed view has none — so storing a view into a fresh slot
// with ``=`` silently wrote nothing and left a zero-length view (measured:
// ``ptr_array<fstring_view>::to_arr()`` returned blanks, and
// gap_dg_auto_pointer_array_result_1's ``explicit_result = join_1(source)``
// produced two all-blank strings).  The VALUE of a view is the
// (address, length) pair it denotes, so storing one REBINDS the
// destination.  Every other destination keeps Character/assignment
// semantics, which is what the standard says an element store is.
// The VIEW shape, stated structurally: a destination that can be REBOUND to
// the source is a reference, not storage.  Asked this way rather than
// against a named type because the CHARACTER view class is declared by a
// header this one is included from.
template<typename D, typename S, typename = void>
struct _elem_is_view : std::false_type {};
template<typename D, typename S>
struct _elem_is_view<D, S, std::void_t<
    decltype(std::declval<D&>().bind_to(std::declval<const S&>()))>>
    : std::true_type {};

template<typename D, typename S>
inline void _assign_elem(D& d, const S& s) {
    if constexpr (_elem_is_view<D, S>::value) {
        d.bind_to(s);
    } else if constexpr (_elem_takes_src_len<D, S>::value) {
        d.resize(static_cast<std::size_t>(s.capacity()));
        d = s;
    } else {
        d = s;
    }
}

// The same store where the DESTINATION element is a VALUE, not an lvalue.
// ``ptr_array<T>`` hands out an ``fstring_view`` by value for a run-time-width
// CHARACTER element (``_elem_at``'s packed arm: the element's bytes live at a
// byte offset inside the pointer's storage, so what denotes it is a view the
// accessor builds).  Binding that to ``D&`` in ``_assign_elem`` above is
// ill-formed — a non-const lvalue reference cannot bind an rvalue — so every
// ``ptr_array<fstring<0>>::assign_elements`` failed to compile, and with it
// consecutive assignment to a deferred-length CHARACTER pointer array
// (measured: gap_dg_deferred_character_32's ``z.assign_elements(z)``).
//
// The distinction is not cosmetic: the value arm can only ASSIGN THROUGH the
// view (a local view object cannot be rebound by ``bind_to``), which is what
// writing an element means anyway.  A view's assignment reaches the storage it
// designates — see ``fstring_view::operator=``.
template<typename D, typename S,
         typename = std::enable_if_t<!std::is_lvalue_reference_v<D>>>
inline void _assign_elem(D&& d, const S& s) {
    if constexpr (_elem_takes_src_len<D, S>::value) {
        d.resize(static_cast<std::size_t>(s.capacity()));
    }
    d = s;
}

// The pointer array's materialization (declared in f2c_ptr_array.h): a copy
// of its elements as the ordinary array value, which is what every consumer
// of ``to_arr()`` — whole-array assignment, element-wise operators, the
// section scan — expects an array-shaped operand to hand back.
// ``ptr_array<T>::to_arr`` lives in fortran_string.h: its VALUE type is
// ``_ptr_to_arr_type<T>``, which the runtime-length CHARACTER arm can only
// name where the string family is complete.  Every translation unit that
// reaches this header also includes fortran_string.h through common.h, and a
// template member's body is instantiated at the end of the TU.

// Intrinsic assignment to a pointer object: the statement's variable IS the
// pointer, so the value lands in the storage the association designates
// (F2018 10.2.1.3, 7.4.1.3) rather than re-associating it.  Only a
// DISASSOCIATED pointer — or one whose extent cannot hold the value — takes
// new storage, which is Fortran's conformability requirement failing visibly
// instead of writing out of bounds.
template<typename T, int Rank>
template<typename U, int M>
inline void ptr_array<T, Rank>::assign_elements(const arr<U, M>& a) {
    const int n = a.capacity();
    const bool _can_write_in_place =
        data_ != nullptr && (owns_ || static_cast<int>(size_) == n);
    if (!_can_write_in_place) {
        if (owns_) delete[] data_;
        data_ = new (std::nothrow) T[n > 0 ? n : 1]();
        owns_ = data_ != nullptr;
        size_ = data_ ? static_cast<std::size_t>(n) : 0;
        // The pointer now owns a fresh contiguous buffer, so the previous
        // association's stride no longer describes it — it would walk this
        // new storage by a step that only the OLD target had.
        stride_ = 1;
        lb_ = 1;
        for (int k = 0; k < 7; ++k) {
            lbs_[k] = 1;
            steps_[k] = 0;
        }
    }
    if (data_) {
        // The source's run may be a VIEW over the very storage this pointer
        // designates: ``d(1:5) = t%data(3:7)`` with ``d`` associated with
        // ``t%data(5:9)``.  Fortran evaluates the right-hand side in full
        // before the left-hand side defines any element (F2018 10.2.1.3 with
        // 7.2.1.3), so the forward store must not read storage it has
        // already written — see ``_assign_run_at``.  The destination's span
        // comes from THIS association's own stride, which may be strided.
        const int m = n < static_cast<int>(size_) ? n
                                                  : static_cast<int>(size_);
        const ptrdiff_t a_step = a.elem_step();
        uintptr_t lo, hi, slo, shi;
        _run_span(data_, m, stride_, lo, hi);
        _run_span(a.data(), m, static_cast<int>(a_step), slo, shi);
        const bool hits = (m > 0) && (lo < shi + sizeof(U) && slo < hi + sizeof(T));
        if (!hits) {
            bool has_steps = false;
            for (int k = 0; k < 7; ++k) {
                if (steps_[k] != 0) { has_steps = true; break; }
            }
            if (!has_steps && stride_ == 1 && a_step == 1) {
                if constexpr (std::is_same_v<T, U> && _is_array_elem_v<T>
                              && !std::is_same_v<T, bool>
                              && std::is_trivially_copyable_v<T>) {
                    if (m > 0)
                        detail::raw_memcpy(static_cast<void*>(data_),
                                           static_cast<const void*>(a.data()),
                                           static_cast<std::size_t>(m) * sizeof(T));
                } else {
                    for (int i = 0; i < m; ++i)
                        _assign_elem(data_[i], a.data()[i]);
                }
            } else if (a_step == 1) {
                for (int i = 0; i < m; ++i)
                    _assign_elem(flat_elem(static_cast<std::size_t>(i)),
                                 a.data()[i]);
            } else {
                for (int i = 0; i < m; ++i)
                    _assign_elem(flat_elem(static_cast<std::size_t>(i)),
                                 a.flat_elem(i));
            }
            return;
        }
        // Overlapping: the value is taken first, element by element (each
        // element's own store may rebind a view or resize a string, so this
        // copies through the same ``_assign_elem`` the direct path uses).
        std::vector<U> tmp;
        tmp.reserve(static_cast<std::size_t>(m));
        for (int i = 0; i < m; ++i)
            tmp.push_back(a_step == 1 ? a.data()[i] : a.flat_elem(i));
        for (int i = 0; i < m; ++i)
            _assign_elem(flat_elem(static_cast<std::size_t>(i)),
                         tmp[static_cast<std::size_t>(i)]);
    }
}

// ── A SECTION actual to a dummy bound as a plain element pointer ────────
// Fortran's argument association binds an array SECTION to an explicit-shape
// or assumed-size dummy element by element.  F2018 15.5.2.4 associates the
// actual's own elements DIRECTLY when the section is simply contiguous (one
// storage run the callee can address); only a section that is NOT — the
// triplet-with-stride shape (``a(1:3:2)``), a partial row of a column-major
// array, any section of a strided association — is associated through a
// copy-in temporary, with the CALLEE's definitions copied back after it
// (what gfortran does).  Passing a non-contiguous section's first element
// instead made the callee read and write the PARENT's neighbours: measured,
// ``call sub(i1(1:3:2))`` on ``(/−1,1,−3/)`` delivered (1, −3) instead of
// (−1, −3) and left the parent unchanged (gap_dg_internal_pack_1).
//
// Whether a section IS simply contiguous is a RUNTIME fact — it depends on
// the parent's actual strides and on which subscripts the source wrote
// (``h%coef(:,:,:,j)`` is one run; a section of an assumed-shape dummy or a
// pointer association is only known when the call runs).  So the decision
// belongs here, in one place, and the lowering states only "this actual is
// a section, adapt it".  Measured: packing every section made
// ``stack_size_test_oo`` copy a 90³ slab per call, >120 s against the
// reference's 0.13 s (benchmark 026, stem bspline_oo_module; the
// discriminating case is gap_contiguous_section_packed_per_call, whose
// strided half pins that the pack path keeps working).
//
// The wrapper therefore ALIASES the parent's storage when the section
// answers ``contiguous()`` (data() is the section's first element, no copy,
// no copy-back) and otherwise copies in — and copies back after the call
// when the dummy may define the actual.  Both halves are a RUNTIME lifetime
// fact: the temporary must outlive the call and its copy-back must run after
// it.  A prvalue bound to ``f2c_arg``'s forwarding reference lives exactly
// that long, so the destructor IS the copy-back — one object, and the two
// halves cannot get out of step.
//
// ``data()`` is what ``f2c_arg`` hands the callee (a pointer-returning
// data() is its array-view accept), and ``size()``/``capacity()`` keep the
// object acceptable anywhere an array view is, so the wrapper is invisible
// to every other consumer.
template<typename P, typename = void>
struct _section_arg_elem {
    using type = std::remove_cv_t<std::remove_pointer_t<
        decltype(std::declval<P&>().data())>>;
};
template<typename P>
struct _section_arg_elem<P, std::void_t<typename P::value_type>> {
    using type = std::remove_cv_t<typename P::value_type>;
};

// The SHAPE of the section a ``section_arg`` copies in and back, stated by
// the section itself.
//
// A section spells its kept-dimension extents in one of two ways, because the
// two section families were written at different times: a brace section
// (``arrs_section``) states them per KEPT dimension through
// ``section_extent(k)`` — 1-based — while a native descriptor's
// ``slice_view`` states them through ``extent(k)``, 0-based, already counting
// only the range subscripts.  Both are the object's own answer; this trait
// asks whichever one the object has instead of re-deriving a count from the
// parent's extents (the exact re-derivation that makes two readers disagree).
template<typename P, typename = void>
struct _section_arg_kept_extents : std::false_type {};
template<typename P>
struct _section_arg_kept_extents<
    P, std::void_t<decltype(std::declval<const P&>().section_extent(1))>>
    : std::true_type {};

template<typename P>
inline int _section_arg_extent(const P& p, int k) {
    if constexpr (_section_arg_kept_extents<P>::value) {
        return p.section_extent(k + 1);
    } else {
        return p.extent(k);
    }
}

// Whether the section can state its OWN contiguity (F2018 16.9.96's
// question, which every section family answers through ``contiguous()``),
// expose its elements as lvalues so the first one can be addressed directly,
// AND is a section-shaped (non-owning) view rather than an owning container.
//
// The last requirement matters because the wrapper stores ``P`` BY VALUE: an
// owning ``arr`` also answers ``contiguous()`` and an lvalue ``flat_elem``,
// but aliasing it would point into the wrapper's own deep copy and discard
// the callee's writes.  A section designator states the marker
// ``_f2c_is_array_section`` (``arrs_section``, ``slice_proxy``,
// ``slice_view``); a whole owning container does not.
//
// A family that states no contiguity (``part_ref_view``: its elements sit
// ``elem_stride`` apart inside the base's) is never aliased either — it takes
// the copy path, which is correct for it by construction.
template<typename P, typename = void>
struct _has_array_section_marker : std::false_type {};
template<typename P>
struct _has_array_section_marker<P, std::void_t<decltype(P::_f2c_is_array_section)>>
    : std::true_type {};

template<typename P, typename = void>
struct _has_descriptor_view_marker : std::false_type {};
template<typename P>
struct _has_descriptor_view_marker<P, std::void_t<decltype(P::_f2c_is_descriptor_view)>>
    : std::true_type {};

template<typename P>
struct _section_arg_is_view
    : std::integral_constant<bool,
          _has_array_section_marker<P>::value
          || _has_descriptor_view_marker<P>::value> {};

template<typename P, typename = void>
struct _section_arg_aliasable : std::false_type {};
template<typename P>
struct _section_arg_aliasable<P, std::void_t<
    decltype(std::declval<const P&>().contiguous()),
    decltype(std::declval<P&>().flat_elem(0))>>
    : std::integral_constant<bool,
          _section_arg_is_view<std::decay_t<P>>::value
          && std::is_convertible_v<decltype(std::declval<const P&>().contiguous()), bool>
          && std::is_lvalue_reference_v<decltype(std::declval<P&>().flat_elem(0))>> {};

// A section whose elements may be WIDER than ``sizeof(T)`` (a native
// descriptor's ``slice_view``: a derived type with a runtime native size, a
// CHARACTER array whose width is a runtime value) addresses its elements
// through the parent's recorded span, so a raw ``T*`` walk over ``data()``
// would step by ``sizeof(T)`` and read the wrong bytes.  Such a family states
// the span through ``elem_len_bytes()``; aliasing is only sound when that
// span equals ``sizeof(T)``, which is checked at run time in the constructor.
template<typename P, typename = void>
struct _section_arg_has_elem_len : std::false_type {};
template<typename P>
struct _section_arg_has_elem_len<
    P, std::void_t<decltype(std::declval<const P&>().elem_len_bytes())>>
    : std::true_type {};


template<typename P, typename = void>
struct _section_arg_has_assoc_base : std::false_type {};
template<typename P>
struct _section_arg_has_assoc_base<
    P, std::void_t<decltype(std::declval<P&>().assoc_base_nonempty())>>
    : std::true_type {};

template<typename T>
struct _section_arg_buf_of {
    static constexpr bool is_sbo =
        _is_array_elem_v<T> && !std::is_same_v<T, bool>
        && std::is_trivially_copyable_v<T>;
    using type = std::conditional_t<
        is_sbo,
        _small_buffer<T, (sizeof(T) <= 8 ? 8 : 4)>,
        std::vector<T>>;
};


template<typename P>
class section_arg {
public:
    // The element type is the CONTAINER's own statement when it states one
    // (every array-shaped type here except the lazy ``arrs_section`` says
    // ``value_type``), and otherwise the storage its ``data()`` points at.
    // A native-descriptor SECTION is a strided view with NO ``data()`` at
    // all (its elements are not one run), and it is exactly the shape this
    // wrapper must copy in and back — deriving only from ``data()`` made
    // such a section a substitution failure inside the wrapper's own body
    // (measured: gap_dg_class_dummy_11's ``call d1(f(np3:1:-1), np3)``).
    using T = typename _section_arg_elem<P>::type;
    // ``copy_back`` is the caller's statement of whether the dummy may
    // define the actual (INTENT(OUT) / INTENT(INOUT) / unspecified, and the
    // actual is a definable variable).  A read-only actual is copied in but
    // never written back, so a section of a temporary cannot be scribbled
    // on after the callee returns.
    __attribute__((always_inline)) explicit section_arg(const P& p, bool copy_back = true)
        : _p(p), _buf(), _alias(nullptr), _copy_back(copy_back), _copied_back(false) {
        if constexpr (is_abi_descriptor<std::decay_t<P>>::value) {
            if (!_p.is_allocated()) return;
        }
        const std::ptrdiff_t n = static_cast<std::ptrdiff_t>(_p.size());
        if (n <= 0) return;
        if constexpr (_section_arg_aliasable<P>::value) {
            bool span_ok = true;
            if constexpr (_section_arg_has_elem_len<P>::value) {
                span_ok = _p.elem_len_bytes()
                          == static_cast<decltype(_p.elem_len_bytes())>(sizeof(T));
            }
            if (span_ok && _p.contiguous()) {
                // Simply contiguous: the callee's element list IS the
                // parent's run, so hand that run over (F2018 15.5.2.4).
                if constexpr (_section_arg_has_assoc_base<P>::value) {
                    _alias = _p.assoc_base_nonempty();
                } else if constexpr (_is_section_view_1d_v<std::decay_t<P>>) {
                    _alias = _p.first_elem();
                } else {
                    _alias = &_p.flat_elem(0);
                }
                return;
            }
        }
        if constexpr (_section_arg_buf_of<T>::is_sbo) {
            _buf.resize_uninit(static_cast<std::size_t>(n));
        } else {
            _buf.resize(static_cast<std::size_t>(n));
        }
        T* dst = _buf.data();
        if constexpr (_is_section_view_1d_v<std::decay_t<P>>) {
            const T* src = _p.first_elem();
            const std::ptrdiff_t st = static_cast<std::ptrdiff_t>(_p.elem_stride(0));
            for (std::ptrdiff_t i = 0; i < n; ++i) dst[i] = src[i * st];
        } else if constexpr (_section_arg_has_assoc_base<P>::value && P::_f2c_rank == 1) {
            const char* sb = reinterpret_cast<const char*>(_p.assoc_base_nonempty());
            const std::ptrdiff_t sb0 = _p.assoc_stride_bytes(0);
            for (std::ptrdiff_t i = 0; i < n; ++i)
                dst[i] = *reinterpret_cast<const T*>(sb + i * sb0);
        } else {
            for (std::ptrdiff_t i = 0; i < n; ++i)
                dst[i] = _p.flat_elem(static_cast<int>(i));
        }
    }
    __attribute__((always_inline)) ~section_arg() { copy_back(); }
    // Write the callee's definitions back to the parent's elements.  The
    // DESTRUCTOR calls it as the automatic copy-back (the legacy ABI path
    // relies on that); the lowering may also call it EXPLICITLY right after
    // the call, because in a guarded call this wrapper is hoisted into a
    // named local whose scope ends later than the call — an explicit call
    // keeps the copy-back ordered before the next statement reads the
    // actual.  Idempotent, so both spellings coexist.
    __attribute__((always_inline)) void copy_back() {
        if (_copied_back || _alias != nullptr || !_copy_back) return;
        _copied_back = true;
        const int n = _p.size();
        const int m = static_cast<int>(_buf.size());
        const int k = n < m ? n : m;
        const T* src = _buf.data();
        if constexpr (_is_section_view_1d_v<std::decay_t<P>>) {
            T* dst = _p.first_elem();
            const std::ptrdiff_t st = static_cast<std::ptrdiff_t>(_p.elem_stride(0));
            for (int i = 0; i < k; ++i) dst[static_cast<std::ptrdiff_t>(i) * st] = src[i];
        } else if constexpr (_section_arg_has_assoc_base<P>::value && P::_f2c_rank == 1) {
            if (k > 0) {
                char* db = reinterpret_cast<char*>(_p.assoc_base_nonempty());
                const std::ptrdiff_t db0 = _p.assoc_stride_bytes(0);
                for (int i = 0; i < k; ++i)
                    *reinterpret_cast<T*>(db + static_cast<std::ptrdiff_t>(i) * db0) = src[i];
            }
        } else {
            for (int i = 0; i < k; ++i) _p.flat_elem(i) = src[i];
        }
    }
    section_arg(const section_arg&) = delete;
    section_arg& operator=(const section_arg&) = delete;
    T* data() { return _alias != nullptr ? _alias : _buf.data(); }
    const T* data() const { return _alias != nullptr ? _alias : _buf.data(); }
    int size() const { return _alias != nullptr ? _p.size() : static_cast<int>(_buf.size()); }
    int capacity() const { return size(); }
    const T& flat_elem(int i) const {
        return _alias != nullptr ? _alias[i] : _buf.data()[static_cast<std::size_t>(i)];
    }
    // The k-th (0-based) KEPT dimension's extent — the section's own shape,
    // which is what a descriptor built over this temporary must state.  Read
    // from the section (see ``_section_arg_extent``), never from ``size()``:
    // the element count says nothing about how it distributes over the dims,
    // and a caller that guessed a rank-1 shape would hand the callee a
    // different index space than the source section denotes.
    int extent(int k) const { return _section_arg_extent(_p, k); }
private:
    P _p;
    typename _section_arg_buf_of<T>::type _buf;
    T* _alias;         // non-null: the section's own (contiguous) storage
    bool _copy_back;
    bool _copied_back; // explicit/destructor copy-back already ran
};

template<typename P>
__attribute__((always_inline)) inline section_arg<P> arg_section(const P& p, bool copy_back = true) {
    return section_arg<P>(p, copy_back);
}

// Materialize an array expression into independent storage while retaining
// its actual rank.  An arr copy can preserve a non-owning view, so a
// parenthesized Fortran actual must not rely on its copy constructor.
template<int Rank, typename Src>
inline auto copy_array_value(const Src& src, const std::array<int, Rank>& extents) {
    using Elem = std::decay_t<decltype(src.flat_elem(0))>;
    arr<Elem, Rank> result(extents);
    for (int i = 0; i < result.capacity(); ++i) result.flat_elem(i) = src.flat_elem(i);
    return result;
}

} // namespace f2c
