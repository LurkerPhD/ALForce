// alforce runtime — Array Intrinsic Functions (v2)
#pragma once
#include "array_v2.h"
#include <cmath>
#include <algorithm>
#include <limits>
#include <cstring>

namespace f2c {

// ── ABS ─────────────────────────────────────────────────────────
#ifndef F2C_ABS_RESULT_DEFINED
#define F2C_ABS_RESULT_DEFINED
template<typename T> struct _abs_result { using type = T; };
template<> struct _abs_result<f2c_c8> { using type = f2c_r4; };
template<> struct _abs_result<f2c_c16> { using type = f2c_r8; };
#endif

struct _ew_abs_fn {
    template<typename T>
    __attribute__((always_inline)) auto operator()(const T& x) const {
        if constexpr (std::is_same_v<T, f2c_c8> || std::is_same_v<T, f2c_c16>) {
            return std::hypot(x.r, x.i);
        } else {
            return std::abs(x);
        }
    }
};

template<typename A,
         std::enable_if_t<_ew_operand_v<std::decay_t<A>>, int> = 0>
__attribute__((always_inline)) inline auto abs(A&& a) {
    return f2c::ew_map<0>(_ew_abs_fn{}, std::forward<A>(a));
}

template<typename T, int N,
         std::enable_if_t<!_is_ew_elem_v<T>, int> = 0>
inline arr<typename _abs_result<T>::type, N> abs(const arr<T, N>& a) {
    using R = typename _abs_result<T>::type;
    arr<R, N> r; int n = a.capacity();
    r._resize_data_uninit(static_cast<std::size_t>(n)); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) {
        if constexpr (std::is_same_v<T, f2c_c8> || std::is_same_v<T, f2c_c16>) {
            r._data.data()[i] = std::hypot(a.data()[i].r, a.data()[i].i);
        } else {
            r._data.data()[i] = std::abs(a.data()[i]);
        }
    }
    return r;
}
template<typename V,
         std::enable_if_t<!_ew_operand_v<std::decay_t<V>>
                          && _has_to_arr<std::decay_t<V>>::value
                          && !_is_arr_type<std::decay_t<V>>::value, int> = 0>
inline auto abs(const V& e) { return abs(e.to_arr()); }

// ── MASKL / MASKR ────────────────────────────────────────────────
// Both are ELEMENTAL (F2018 16.9.126/16.9.127), so an array argument gives an
// array of the per-element masks — the DIRECT group's rule, the one ABS above
// states: the array form lives in the runtime, so no lowering expansion is
// involved and the result is an ``arr`` that every whole-array operator
// accepts.  The IMPLIED_DO group cannot serve here: its expansion yields a
// generator (``f2c::ido``), which has no operators, so the arithmetic these
// masks appear in — ``z = maskl(y, 4) + 1`` (gap_dg_maskl_1) — does not
// compile.  A KIND selector is accepted and ignored, exactly as the scalar
// overload in common.h does.
template<typename T, int N>
inline arr<T, N> maskl(const arr<T, N>& a) {
    arr<T, N> r; int n = a.capacity();
    r._resize_data_uninit(static_cast<std::size_t>(n)); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data.data()[i] = maskl(a.data()[i]);
    return r;
}
template<typename T, int N>
inline arr<T, N> maskr(const arr<T, N>& a) {
    arr<T, N> r; int n = a.capacity();
    r._resize_data_uninit(static_cast<std::size_t>(n)); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data.data()[i] = maskr(a.data()[i]);
    return r;
}
template<typename T, int N, typename S>
inline arr<T, N> maskl(const arr<T, N>& a, S) { return f2c::maskl(a); }
template<typename T, int N, typename S>
inline arr<T, N> maskr(const arr<T, N>& a, S) { return f2c::maskr(a); }

// ── CONJG (and DCONJG) ───────────────────────────────────────────
// The complex conjugate is ELEMENTAL (F2018 13.8.3), so `CONJG(a)` on an
// array is an array of the element-wise conjugates — LAPACK's
// ``A(KWTOP:KWBOT,KWTOP-1) = A(KWTOP,KWTOP-1)*CONJG(QC(1,1:JW-ND))``
// (claqz2) is exactly that, and it reached the scalar-only
// ``f2c::conjg(const f2c_c8&)``:
//
//   claqz2.cpp:194: error: no matching function for call to
//     'conjg(f2c::arr<f2c_c8, 1>)'
//
// A direct array overload is the precedent ABS already sets (see the note
// at the SQRT/ABS dispatch in ``expr_hir``): the runtime owns the array
// form, so no lowering expansion is involved and a section argument works
// unchanged.  DCONJG is the same operation at the wider kind, so it shares
// the implementation.
template<typename T, int N>
inline arr<T, N> conjg(const arr<T, N>& a) {
    arr<T, N> r; int n = a.capacity();
    r._resize_data_uninit(static_cast<std::size_t>(n)); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data.data()[i] = conjg(a.data()[i]);
    return r;
}

template<typename T, int N>
inline arr<T, N> dconjg(const arr<T, N>& a) { return conjg(a); }

// The same generic forward the other array intrinsics carry (matmul,
// transpose, abs): keyed on to_arr(), so a view or a section reaches the
// arr implementation.  CONJG(section) is a real corpus site (claqz2),
// where the section is a 1-D window of a complex row.
template<typename A>
inline auto conjg(const A& a) -> decltype(f2c::conjg(a.to_arr())) {
    return f2c::conjg(a.to_arr());
}
template<typename A>
inline auto dconjg(const A& a) -> decltype(f2c::dconjg(a.to_arr())) {
    return f2c::dconjg(a.to_arr());
}

// ── AIMAG / DIMAG ────────────────────────────────────────────────
// AIMAG is ELEMENTAL (F2018 16.9.13), so an array argument gives an array of
// the element-wise imaginary parts, exactly as CONJG above does.  Its scalar
// helper in intrinsics.h takes only a complex value, so the array form must
// live here: ``any(aimag(c4) /= 0._4)`` reached the scalar-only overload and
// the file did not compile (gap_dg_internal_pack_1).  The result's element
// type is the scalar overload's own result type, not a hardcoded width:
// AIMAG of a COMPLEX(4) is a REAL(4) and of a COMPLEX(8) a REAL(8).
template<typename T, int N>
inline arr<std::remove_cv_t<decltype(aimag(std::declval<T>()))>, N>
aimag(const arr<T, N>& a) {
    using R = std::remove_cv_t<decltype(aimag(std::declval<T>()))>;
    arr<R, N> r; int n = a.capacity();
    r._resize_data_uninit(static_cast<std::size_t>(n)); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data.data()[i] = aimag(a.data()[i]);
    return r;
}
template<typename A,
         std::enable_if_t<_has_to_arr<A>::value && !_is_arr_type<std::decay_t<A>>::value, int> = 0>
inline auto aimag(const A& a) {
    return aimag(a.to_arr());
}
template<typename T, int N>
inline arr<std::remove_cv_t<decltype(dimag(std::declval<T>()))>, N>
dimag(const arr<T, N>& a) {
    using R = std::remove_cv_t<decltype(dimag(std::declval<T>()))>;
    arr<R, N> r; int n = a.capacity();
    r._resize_data_uninit(static_cast<std::size_t>(n)); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data.data()[i] = dimag(a.data()[i]);
    return r;
}

// ── Array-kind accepts ───────────────────────────────────────────
// Every rank-1 array runtime class exposes data()/capacity(), so the
// element-wise intrinsics below are written once over that shape instead
// of once per container.  f2c::ptr_array gained the same accessors
// (round-26 audit O2): a POINTER array had NO overloads at all, so
// `sum(p)` failed to compile even though the converter emitted it
// correctly.  `array_v2` classes (arr<T,N>) have capacity();
// the ptr_array shim reports its single dimension through it too.
//
// The trait itself is declared in common.h, ahead of the runtime includes:
// the SCALAR/whole-object overloads in intrinsics.h must be its exact
// complement, and a rule stated twice in two headers overlaps instead of
// partitioning (see the note on f2c::is_array_like there).

// ═══ The optional DIM and MASK arguments of the reductions ═══════
//
// Every reduction is spelled NAME(ARRAY [, DIM] [, MASK]) in the standard
// (F2018 16.9.121 SUM, 16.9.123 MAXLOC, 16.9.133 PRODUCT, ...), and the
// lowering emits those arguments POSITIONALLY, in the order the source wrote
// them — the standard's own order.  So `SUM(A, 1, M)` reaches the runtime as
// ``f2c::sum(a, 1, m)`` and one overload per written form is the whole of the
// answer.  Two facts shape the set below:
//
//   * DIM is INTEGER and MASK is LOGICAL, so the two optional arguments are
//     told apart by TYPE and never by a flag: `sum(a, 1)` cannot be the masked
//     form and `sum(a, .true.)` cannot be the DIM form.  IALL's five forms
//     already rest on the same fact; these are that precedent applied to the
//     reductions that return a VALUE.
//
//   * DIM changes the RESULT's shape.  Absent, a reduction gives a scalar of
//     ARRAY's element type; present, it gives ARRAY's shape with that
//     dimension removed — which for a rank-1 ARRAY is STILL the scalar
//     (16.9.121: "if DIM is present and ARRAY has rank one, the result is
//     scalar").  RANK is what decides that, so `reduce_shape` states the rule
//     once and every DIM form reads its result type from it.  Rank is also
//     the one thing the ``array_like_rank1`` shape cannot hand back, which is
//     why the DIM forms below are written per rank while the whole-array and
//     MASK forms stay open over the array-like shape.
//
// A MASK is conformable with ARRAY (same shape), so the two share one element
// order and the selector is a FLAT INDEX — exactly as bit_fold_masked takes
// it, and for the reason bit_fold_dim_walk records: a nullable mask pointer
// tested with ``p == nullptr || p[i]`` is undefined even when guarded, because
// the compiler may fold the guard away and evaluate the dereference anyway
// (measured: the unmasked form SIGSEGV'd with this = 0x0).

// The identity of each VALUE fold, on the array's own element type.  Explicit
// rather than default-constructed because the standard fixes these RESULTS:
// SUM over nothing is 0, PRODUCT is 1, MAXVAL is -HUGE and MINVAL is +HUGE
// (16.9.121 / 16.9.133 / 16.9.122 / 16.9.124).
//
// For an INTEGER type the "negative number of the largest magnitude" is the
// type's own MINIMUM, not the negation of its maximum: two's complement has
// one more negative value than positive, and -HUGE(I1) = -127 is not it.
// Measured on gfortran 15.2 (all-masked MAXVAL, DIM= form):
//   INTEGER(1) -> -128      INTEGER(2) -> -32768   INTEGER(4) -> -2147483648
// (MINVAL is symmetric and already right: +HUGE is the type's maximum.)  A
// REAL identity stays -HUGE — gfortran returns -3.40282347E+38, not -inf.
template<typename T> inline T reduce_ident_sum()     { return T(0); }
template<typename T> inline T reduce_ident_product() { return T(1); }
// The EXTREME identity of a non-arithmetic comparable element type.
//
// A reduction over an empty selection answers the identity value, which for
// MINVAL is the LARGEST value of the element type and for MAXVAL the
// smallest.  Arithmetic types state both with ``numeric_limits``; CHARACTER
// states them in its own representation, which this header cannot name (the
// string types are declared AFTER it).  So the question is asked as a
// dependent call: the primary below is the "no ordering information" answer,
// and the header that OWNS a comparable element type overloads it — that is
// where the answer is defined, and ADL finds it at instantiation time.
template<typename T>
inline T reduce_ident_extreme_for(T) { return T{}; }
template<typename T> inline T reduce_ident_minval_full() {
    return reduce_ident_extreme_for(true, T{});
}
template<typename T> inline T reduce_ident_maxval_full() {
    return reduce_ident_extreme_for(false, T{});
}

template<typename T> inline T reduce_ident_maxval() {
    // The identity is the type's own LOWEST value — for an integer that is
    // ``-HUGE-1`` (two's complement has one more negative value), and for a
    // REAL it is ``-HUGE``, which IS ``lowest()``.  A COMPARABLE but
    // non-arithmetic element (CHARACTER) has no numeric identity; its own
    // smallest value is what a zero-element reduction must answer there
    // (measured: gap_dg_maxval_parameter_1's character constants).
    if constexpr (std::is_arithmetic_v<T>)
        return static_cast<T>(std::numeric_limits<T>::lowest());
    else
        return reduce_ident_maxval_full<T>();
}
template<typename T> inline T reduce_ident_minval()  {
    if constexpr (std::is_arithmetic_v<T>)
        return static_cast<T>(std::numeric_limits<T>::max());
    else
        return reduce_ident_minval_full<T>();
}

// The folds, named once each so that one reduction's whole-array, DIM and MASK
// forms cannot disagree about what it does.
template<typename T> inline T reduce_fold_sum(T x, T y)     { return x + y; }
template<typename T> inline T reduce_fold_product(T x, T y) { return x * y; }

// ── The NaN-aware extreme ───────────────────────────────────────
//
// ARRAY may contain a NaN.  The standard leaves the result of an extreme in
// that case processor-dependent (16.9.122/16.9.123/16.9.124: the result "is
// not defined" when the ordering is not total), so the reference compiler's
// answer IS the definition here — and it is one total rule shared by all four
// of MAXVAL/MINVAL/MAXLOC/MINLOC, not a per-site guess.  Measured on
// gfortran 15.2 (probe over .true./.false.-masked forms, all four): a NaN
// ELEMENT never beats anything, and a NaN INCUMBENT is beaten by any non-NaN
// element; when every element that can be selected is a NaN the FIRST one
// stands.
//
//     MAXLOC([NaN, -Inf, Inf]) = 3      MINLOC([NaN, -Inf, Inf]) = 2
//     MAXLOC([NaN,  NaN, Inf]) = 3      MINLOC([NaN,  NaN, Inf]) = 3
//     MAXLOC([NaN,  NaN, NaN]) = 1      MINLOC([NaN,  NaN, NaN]) = 1
//
// The two predicates are written once and read by every extreme, which is
// what stops the value and index spellings of one question from diverging
// (the shape this file's F2C_VALUE_REDUCTION note already requires).
template<typename T> inline bool reduce_gt(T cand, T cur) {
    if constexpr (std::is_floating_point<T>::value) {
        if (cand != cand) return false;   // a NaN element never wins
        if (cur != cur) return true;      // any real beats a NaN incumbent
    }
    return cand > cur;
}
template<typename T> inline bool reduce_lt(T cand, T cur) {
    if constexpr (std::is_floating_point<T>::value) {
        if (cand != cand) return false;
        if (cur != cur) return true;
    }
    return cand < cur;
}

// A SCALAR MASK arrives at BOTH spellings the lowering produces: the C++ bool
// a `.true.`/`.false.` literal becomes, and the f2c_l4/f2c_l8 a LOGICAL has
// when it crossed the ABI (`sum(input, mask)` with ``logical :: mask`` —
// gap_dg_optional_absent_4).  The second is a class with an EXPLICIT
// operator bool, so it can never reach a ``bool`` parameter on its own;
// admitting both here explicitly is what keeps this overload disjoint from the
// ARRAY-MASK one beside it.  is_f2c_logical is the runtime's one statement of
// what a LOGICAL is — reused, not restated.
//
// LOGICAL has four widths and a MASK may be declared at any of them
// (``logical(kind=2) :: m`` is `f2c_l2`, which aliases int16_t exactly as the
// 1- and 2-byte ARRAY elements do — see ``is_logical_elem`` below, the one
// statement of that set); the scalar admit reads the same four.
template<typename M> struct is_scalar_mask
    : std::integral_constant<bool, std::is_same<M, bool>::value ||
                                   is_f2c_logical<M>::value ||
                                   std::is_same<M, f2c_l1>::value ||
                                   std::is_same<M, f2c_l2>::value> {};

// ── ARRAY OPERAND: ANY array representation ─────────────────────
// An ARRAY argument (and a MASK, which is conformable with it — F2018
// 16.9.116 p3) may be spelled in any representation the runtime gives one.
// ``array_like_rank1`` (data()+capacity()) covers the containers and views,
// but NOT the native-Fortran DESCRIPTOR: a ``fortran_array`` has a ``data``
// FIELD (the gfortran layout) and addresses its elements through
// ``flat_elem``, so an ALLOCATABLE / assumed-shape array had no candidate at
// all in every intrinsic whose parameter was spelled that way (measured:
// ``reshape(x, {9})`` over an ALLOCATABLE, ``maxloc(a, mask=m)`` with an
// assumed-shape mask).
//
// ``is_array_operand_v`` is the ONE statement of "this is an array value" and
// the two accessors below are the one way an element and the element COUNT
// are read from it.  A walk written in terms of them serves every
// representation and cannot disagree with another walk about which element an
// index names.
//
// A PART REFERENCE VIEW (``a%c`` / ``z%re`` over an array base, the runtime's
// ``part_ref_view``) is the third representation with neither a ``data()``
// nor an ABI descriptor's layout: it is a strided walk through the base's
// accessor, and part_ref.h itself states that it IS an array (F2018 9.4.2).
// It was outside this predicate, so every rank-1 array intrinsic spelled with
// one took the SCALAR overload — ``SIZE(cmp%re)`` answered 1 where gfortran
// answers 3, and an elemental expansion of ``nint(cmp%re)`` therefore
// materialized one element (measured: gap_dg_allocate_with_source_28's
// STOP 22).  The shape it is recognized by is the one it shares with the
// descriptor mirror: the rank marker every array representation carries, a
// ``flat_elem`` walk and its own ``size``.
template<typename A, typename = void>
struct _f2c_traits_has_flat_elem : std::false_type {};
template<typename A>
struct _f2c_traits_has_flat_elem<
    A, std::void_t<decltype(array_traits<std::decay_t<A>>::flat_elem(
           std::declval<const std::decay_t<A>&>(), std::size_t{0}))>>
    : std::true_type {};

template<typename A>
inline decltype(auto) array_operand_at(const A& a, int i) {
    if constexpr (std::is_same_v<std::decay_t<A>, fstrs_view>) {
        // The element of a runtime-length CHARACTER array is a CHARACTER
        // VALUE, not the ``char`` at that offset.
        using _fstr_dyn_t = std::conditional_t<std::is_void_v<A>, void, fstring_dyn>;
        _fstr_dyn_t d(a.size());
        d = a.flat_elem(i);
        return d;
    } else if constexpr (is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value) {
        using Traits = array_traits<std::decay_t<A>>;
        const auto idx = static_cast<std::size_t>(i);
        if constexpr (Traits::has_data) {
            if constexpr (Traits::is_contiguous_static) {
                return Traits::data(a)[idx];
            } else if constexpr (
                std::is_lvalue_reference_v<decltype(Traits::flat_elem(a, idx))>
                && std::is_same_v<std::decay_t<decltype(Traits::flat_elem(a, idx))>,
                                  std::decay_t<decltype(Traits::data(a)[idx])>>) {
                using ElemT = std::decay_t<decltype(Traits::data(a)[idx])>;
                const ElemT& r = Traits::runtime_contiguous(a)
                    ? static_cast<const ElemT&>(Traits::data(a)[idx])
                    : static_cast<const ElemT&>(Traits::flat_elem(a, idx));
                return r;
            } else {
                return Traits::flat_elem(a, idx);
            }
        } else {
            return Traits::flat_elem(a, idx);
        }
    } else {
        return a.flat_elem(i);
    }
}

// "This is the representation of an ABSENT argument" — the value the lowering
// passes for an OPTIONAL dummy the caller omitted (F2018 15.5.2.12: an absent
// optional actual is as if the argument were not present).  Presence is a
// run-time fact, so the argument cannot be dropped statically; the lowering
// passes the dummy type's default-constructed value instead, and THAT is what
// this asks about.  The test has to be "no storage", not "no elements": a
// value-initialised Fortran descriptor has zero lower AND upper bounds in
// every dimension, and the extent formula ``ubound - lbound + 1`` reads that
// as 1 — measured, ``f2c::array<f2c_l4,3,f2c::abi>{}`` answers
// ``size() == 1`` with a null ``data``.
template<typename A>
inline bool array_operand_absent(const A& a) {
    if constexpr (is_abi_descriptor<std::decay_t<A>>::value) {
        return a._data_ptr() == nullptr;
    } else if constexpr (is_f2c_array_v<A>) {
        using Traits = array_traits<std::decay_t<A>>;
        if constexpr (Traits::has_data) {
            if (Traits::data(a) == nullptr) return true;
        }
        return Traits::size(a) == 0;
    } else {
        return a.capacity() <= 0;
    }
}

// The MASK admit is the array protocol registry.
template<typename M>
inline constexpr bool is_mask_array_v = is_f2c_array_v<M>;

template<typename M>
using mask_like = std::enable_if_t<is_mask_array_v<M>>;

// ``m`` may also be the representation of an ABSENT MASK: an OPTIONAL dummy
// that the caller omitted is, for an intrinsic, "as if the argument were not
// present" (F2018 15.5.2.12), and every intrinsic's documented default for an
// omitted MASK is ALL ELEMENTS SELECTED (16.9.123 p3).  A conforming ARRAY's
// MASK is conformable with it (16.9.116 p3) and therefore non-empty whenever
// ARRAY is, so answering "selected" for an absent mask cannot be observed by
// a standard-conforming program: it is exactly the omitted-mask answer, and
// for an empty ARRAY the reduction has no elements either way.  Measured:
// gap_dg_maxloc_8's absent-OPTIONAL mask path SEGV'd dereferencing the absent
// descriptor's null storage.
template<typename M>
inline bool mask_at(const M& m, int i) {
    if (array_operand_absent(m)) return true;
    return static_cast<bool>(array_operand_at(m, i));
}

// LOGICAL has four widths, and ANY/ALL/COUNT accept an array of any of them:
// f2c_l4 and f2c_l8 are the classes, f2c_l1/f2c_l2 the int8_t/int16_t the 1-
// and 2-byte widths alias (``logical*1`` is emitted as ``signed char``).
// Constraining on the ELEMENT type is what lets the whole-array form be
// declared over the array-like shape instead of for one container: a POINTER
// array and a section view carry a LOGICAL too.
template<typename T> struct is_logical_elem
    : std::integral_constant<bool, is_f2c_logical<T>::value ||
                                   std::is_same<T, f2c_l1>::value ||
                                   std::is_same<T, f2c_l2>::value> {};

// The shape DIM produces: ARRAY's own with that dimension removed, and the
// SCALAR for a rank-1 ARRAY (16.9.121's explicit case).  Written over the
// RESULT element type R, which differs from the array's for the INDEX
// reductions (MAXLOC gives an integer, ANY gives a LOGICAL).
template<typename R, int N> struct reduce_shape { using type = arr<R, N - 1>; };
template<typename R>         struct reduce_shape<R, 1> { using type = R; };

// The INDEX reductions' accumulator: the best value seen so far and its
// 1-based position, position 0 meaning "nothing selected yet".  The position
// is what makes an all-false MASK answer 0 without needing an ordering
// IDENTITY for the element type — which a CHARACTER array has not got
// (MAXLOC over a character array is what gap_dg_pr97272 exercises).
template<typename T> struct reduce_best { T value; int pos; };

// The MAXVAL/MINVAL accumulator.  It is a reduce_best — the value plus the
// same "nothing selected yet" flag — because the ±HUGE IDENTITY may not be
// the starting value: a NaN ARRAY and an EMPTY one both arrived at the
// identity, so ``MAXVAL(all-NaN)`` answered -HUGE where gfortran answers NaN.
// The first SELECTED element initializes the accumulator, each later element
// is judged by the NaN-aware order above, and the identity survives only for
// an EMPTY selection (16.9.122/16.9.124's -HUGE/+HUGE for zero size — the
// same answer an all-false MASK gets).
//: The element type a reduction ACCUMULATES is ``T``, but the element a
//: container HANDS OUT may be a view of it: a ``fortran_array<fstring<0>,N>``
//: answers ``flat_elem(i)`` with an ``fstring_view`` (the element's bytes live
//: at a computed offset, so what denotes one is a view the descriptor builds).
//: Spelling the step's parameter as exactly ``T`` rejected every such call —
//: "no matching function for call to reduce_step_max(reduce_best<fstring<0>>&,
//: fstring_view, int)" (measured: gap_dg_deferred_character_37).  The
//: parameter is therefore "anything that CONVERTS to T", and the conversion
//: happens on assignment into the accumulator, which is where Fortran's own
//: value semantics put it.
template<typename T, typename V>
inline reduce_best<T> reduce_step_max(reduce_best<T> b, const V& v, int) {
    const T cv = static_cast<T>(v);
    if (b.pos == 0 || reduce_gt(cv, b.value)) { b.value = cv; b.pos = 1; }
    return b;
}
template<typename T, typename V>
inline reduce_best<T> reduce_step_min(reduce_best<T> b, const V& v, int) {
    const T cv = static_cast<T>(v);
    if (b.pos == 0 || reduce_lt(cv, b.value)) { b.value = cv; b.pos = 1; }
    return b;
}
template<typename T> inline T reduce_finish_max(reduce_best<T> b) {
    return b.pos ? b.value : reduce_ident_maxval<T>();
}
template<typename T> inline T reduce_finish_min(reduce_best<T> b) {
    return b.pos ? b.value : reduce_ident_minval<T>();
}

// Reduce ARRAY along ``dim``, admitting only the elements ``selected``
// accepts.  T is the array's element type and R the RESULT's — they differ for
// the index and logical reductions — so both are named at the call.
//
// Storage is column-major with stride[d] the product of the extents below d,
// the same flat index ``arr::operator()`` computes, so the rank-N walk is a
// plain odometer over the RESULT's indices with the reduced dimension
// enumerated inside it; bit_fold_dim_walk is the same walk.  A rank-1 ARRAY
// has no such walk: the reduced dimension IS the whole array, so that arm
// collapses to one pass and the standard's scalar result falls out of
// reduce_shape rather than being written twice.
// Unified element-type and packed-CHARACTER guards for pilot reductions
// (SUM, PRODUCT, MAXVAL, MINVAL, NORM2).
template<typename T>
inline constexpr bool _is_numeric_reduction_elem_v =
    (std::is_arithmetic_v<std::decay_t<T>> && !std::is_same_v<std::decay_t<T>, bool>)
    || std::is_same_v<std::decay_t<T>, f2c_c8>
    || std::is_same_v<std::decay_t<T>, f2c_c16>;

template<typename T>
inline constexpr bool _is_ordered_reduction_elem_v =
    !std::is_same_v<std::decay_t<T>, f2c_c8>
    && !std::is_same_v<std::decay_t<T>, f2c_c16>
    && !is_f2c_logical<std::decay_t<T>>::value;

template<typename A>
struct _is_packed_char_desc : std::false_type {};
template<int Rank>
struct _is_packed_char_desc<fortran_array<fstring<0>, Rank>> : std::true_type {};
template<int Rank>
struct _is_packed_char_desc<fortran_array_alloc<fstring<0>, Rank>> : std::true_type {};
template<typename A>
inline constexpr bool _is_packed_char_desc_v = _is_packed_char_desc<std::decay_t<A>>::value;

// Unified ``reduce_dim`` driven strictly by ``array_traits<A>``.
// Fast raw-pointer indexing is taken ONLY when ``Traits::has_data`` AND
// ``Traits::runtime_contiguous(a)`` hold; every strided/view/section/lazy
// representation walks ``Traits::flat_elem(a, i)`` (Probes A/K, Audit R3).
template<typename R, typename A, typename Acc, typename Step,
         typename Finish, typename Sel,
         std::enable_if_t<is_f2c_array_v<A> && (f2c_result_rank_v<A> >= 1), int> = 0>
inline typename reduce_shape<R, f2c_result_rank_v<A>>::type
reduce_dim(const A& a, int dim, Acc init, Step step, Finish finish,
           Sel selected) {
    using Traits = array_traits<std::decay_t<A>>;
    constexpr int N = f2c_result_rank_v<A>;
    if constexpr (N == 1) {
        (void)dim;   // the only dimension IS the one DIM selects
        Acc acc = init;
        const std::size_t n = Traits::size(a);
        if constexpr (Traits::has_data) {
            if (Traits::runtime_contiguous(a)) {
                const auto* d = Traits::data(a);
                for (std::size_t i = 0; i < n; ++i)
                    if (selected(static_cast<int>(i)))
                        acc = step(acc, d[i], static_cast<int>(i));
                return finish(acc);
            }
        }
        for (std::size_t i = 0; i < n; ++i)
            if (selected(static_cast<int>(i)))
                acc = step(acc, Traits::flat_elem(a, i), static_cast<int>(i));
        return finish(acc);
    } else {
        std::array<int, N - 1> rdims{};
        int k = 0;
        for (int d = 0; d < N; ++d)
            if (d != dim - 1) rdims[k++] = static_cast<int>(Traits::extent(a, d));
        arr<R, N - 1> r(rdims);
        int stride[N];
        {
            int s = 1;
            for (int d = 0; d < N; ++d) {
                stride[d] = s;
                s *= static_cast<int>(Traits::extent(a, d));
            }
        }
        const int span = static_cast<int>(Traits::extent(a, dim - 1));
        const int stepx = stride[dim - 1];
        std::array<int, N - 1> ridx{};
        const int rn = static_cast<int>(r.capacity());
        if constexpr (Traits::has_data) {
            if (Traits::runtime_contiguous(a)) {
                const auto* d = Traits::data(a);
                for (int q = 0; q < rn; ++q) {
                    int base = 0, kk = 0;
                    for (int dd = 0; dd < N; ++dd) {
                        if (dd == dim - 1) continue;
                        base += ridx[kk++] * stride[dd];
                    }
                    Acc acc = init;
                    for (int j = 0; j < span; ++j) {
                        const int p = base + j * stepx;
                        if (selected(p)) acc = step(acc, d[p], j);
                    }
                    r.data()[q] = finish(acc);
                    for (int dd = 0; dd < N - 1; ++dd) {
                        if (++ridx[dd] < rdims[dd]) break;
                        ridx[dd] = 0;
                    }
                }
                return r;
            }
        }
        for (int q = 0; q < rn; ++q) {
            int base = 0, kk = 0;
            for (int dd = 0; dd < N; ++dd) {
                if (dd == dim - 1) continue;
                base += ridx[kk++] * stride[dd];
            }
            Acc acc = init;
            for (int j = 0; j < span; ++j) {
                const int p = base + j * stepx;
                if (selected(p))
                    acc = step(acc, Traits::flat_elem(a, static_cast<std::size_t>(p)), j);
            }
            r.data()[q] = finish(acc);
            for (int dd = 0; dd < N - 1; ++dd) {
                if (++ridx[dd] < rdims[dd]) break;
                ridx[dd] = 0;
            }
        }
        return r;
    }
}

// Unified VALUE reductions (SUM, PRODUCT) over ``array_traits<A>``.
// DIM overloads require a statically known ``static_result_rank >= 1``;
// ``dynamic_rank`` operands are explicitly deleted so rank-erased 2D sections
// and ``_ew_*`` expressions never silently convert to rank 1 and drop rank.
#define F2C_VALUE_REDUCTION(NAME, IDENT, FOLD)                                 \
    /* MASK alone, as an ARRAY conformable with ARRAY */                       \
    template<typename A, typename Am,                                          \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_numeric_reduction_elem_v<f2c_elem_t<A>>   \
                              && (is_f2c_array_v<Am> || is_mask_array_v<Am>),  \
                              int> = 0>                                        \
    inline auto NAME(const A& a, const Am& m) {                                \
        using Traits = array_traits<std::decay_t<A>>;                          \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        T acc = IDENT<T>();                                                    \
        const std::size_t n = Traits::size(a);                                 \
        if constexpr (Traits::has_data) {                                      \
            if (Traits::runtime_contiguous(a)) {                               \
                const auto* d = Traits::data(a);                               \
                for (std::size_t i = 0; i < n; ++i)                            \
                    if (mask_at(m, static_cast<int>(i)))                       \
                        acc = FOLD(acc, static_cast<T>(d[i]));                 \
                return acc;                                                    \
            }                                                                  \
        }                                                                      \
        for (std::size_t i = 0; i < n; ++i)                                    \
            if (mask_at(m, static_cast<int>(i)))                               \
                acc = FOLD(acc, static_cast<T>(Traits::flat_elem(a, i)));      \
        return acc;                                                            \
    }                                                                          \
    /* MASK alone, as a SCALAR */                                              \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_numeric_reduction_elem_v<f2c_elem_t<A>>   \
                              && is_scalar_mask<M>::value, int> = 0>           \
    inline auto NAME(const A& a, M m) {                                        \
        using Traits = array_traits<std::decay_t<A>>;                          \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        T acc = IDENT<T>();                                                    \
        if (!static_cast<bool>(m)) return acc;                                 \
        const std::size_t n = Traits::size(a);                                 \
        if constexpr (Traits::has_data) {                                      \
            if (Traits::runtime_contiguous(a)) {                               \
                const auto* d = Traits::data(a);                               \
                for (std::size_t i = 0; i < n; ++i)                            \
                    acc = FOLD(acc, static_cast<T>(d[i]));                     \
                return acc;                                                    \
            }                                                                  \
        }                                                                      \
        for (std::size_t i = 0; i < n; ++i)                                    \
            acc = FOLD(acc, static_cast<T>(Traits::flat_elem(a, i)));          \
        return acc;                                                            \
    }                                                                          \
    /* DIM (known static_result_rank >= 1) */                                  \
    template<typename A,                                                       \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_numeric_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1), int> = 0>        \
    inline auto NAME(const A& a, int dim) {                                    \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        return reduce_dim<T>(a, dim, IDENT<T>(),                               \
                             [](T x, const auto& v, int) {                     \
                                 return FOLD(x, static_cast<T>(v)); },         \
                             [](T x) { return x; },                            \
                             [](int) { return true; });                        \
    }                                                                          \
    /* DIM + MASK as an ARRAY (known static_result_rank >= 1) */               \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_numeric_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1)                   \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),    \
                              int> = 0>                                        \
    inline auto NAME(const A& a, int dim, const M& m) {                        \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        return reduce_dim<T>(a, dim, IDENT<T>(),                               \
                             [](T x, const auto& v, int) {                     \
                                 return FOLD(x, static_cast<T>(v)); },         \
                             [](T x) { return x; },                            \
                             [&m](int i) { return mask_at(m, i); });           \
    }                                                                          \
    /* DIM + MASK as a SCALAR (known static_result_rank >= 1) */               \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_numeric_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1)                   \
                              && is_scalar_mask<M>::value, int> = 0>           \
    inline auto NAME(const A& a, int dim, M m) {                               \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_dim<T>(a, dim, IDENT<T>(),                               \
                             [](T x, const auto& v, int) {                     \
                                 return FOLD(x, static_cast<T>(v)); },         \
                             [](T x) { return x; },                            \
                             [s](int) { return s; });                          \
    }                                                                          \
    /* Rank-erased DIM guards (Probe A P0 gate) */                             \
    template<typename A,                                                       \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_numeric_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank),       \
                              int> = 0>                                        \
    auto NAME(const A&, int) = delete;                                         \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_numeric_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),    \
                              int> = 0>                                        \
    auto NAME(const A&, int, const M&) = delete;                               \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_numeric_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && is_scalar_mask<M>::value, int> = 0>           \
    auto NAME(const A&, int, M) = delete;

F2C_VALUE_REDUCTION(sum,     reduce_ident_sum,     reduce_fold_sum)
F2C_VALUE_REDUCTION(product, reduce_ident_product, reduce_fold_product)
#undef F2C_VALUE_REDUCTION

// Unified EXTREME reductions (MAXVAL, MINVAL) over ``array_traits<A>``.
// Packed CHARACTER descriptors (``fortran_array<fstring<0>, Rank>``) remain
// owned by ``F2C_CHAR_DESC_REDUCTION`` below.
#define F2C_BEST_REDUCTION(NAME, STEP, FINISH)                                 \
    /* MASK alone, as an ARRAY conformable with ARRAY */                       \
    template<typename A, typename Am,                                          \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && !_is_packed_char_desc_v<A>                    \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (is_f2c_array_v<Am> || is_mask_array_v<Am>),  \
                              int> = 0>                                        \
    inline auto NAME(const A& a, const Am& m) {                                \
        using Traits = array_traits<std::decay_t<A>>;                          \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        reduce_best<T> acc{T(), 0};                                            \
        const std::size_t n = Traits::size(a);                                 \
        if constexpr (Traits::has_data) {                                      \
            if (Traits::runtime_contiguous(a)) {                               \
                const auto* d = Traits::data(a);                               \
                for (std::size_t i = 0; i < n; ++i)                            \
                    if (mask_at(m, static_cast<int>(i)))                       \
                        acc = STEP(acc, d[i], static_cast<int>(i));            \
                return FINISH(acc);                                            \
            }                                                                  \
        }                                                                      \
        for (std::size_t i = 0; i < n; ++i)                                    \
            if (mask_at(m, static_cast<int>(i)))                               \
                acc = STEP(acc, Traits::flat_elem(a, i), static_cast<int>(i)); \
        return FINISH(acc);                                                    \
    }                                                                          \
    /* MASK alone, as a SCALAR */                                              \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && !_is_packed_char_desc_v<A>                    \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && is_scalar_mask<M>::value, int> = 0>           \
    inline auto NAME(const A& a, M m) {                                        \
        using Traits = array_traits<std::decay_t<A>>;                          \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        reduce_best<T> acc{T(), 0};                                            \
        if (!static_cast<bool>(m)) return FINISH(acc);                         \
        const std::size_t n = Traits::size(a);                                 \
        if constexpr (Traits::has_data) {                                      \
            if (Traits::runtime_contiguous(a)) {                               \
                const auto* d = Traits::data(a);                               \
                for (std::size_t i = 0; i < n; ++i)                            \
                    acc = STEP(acc, d[i], static_cast<int>(i));                \
                return FINISH(acc);                                            \
            }                                                                  \
        }                                                                      \
        for (std::size_t i = 0; i < n; ++i)                                    \
            acc = STEP(acc, Traits::flat_elem(a, i), static_cast<int>(i));     \
        return FINISH(acc);                                                    \
    }                                                                          \
    /* DIM (known static_result_rank >= 1) */                                  \
    template<typename A,                                                       \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && !_is_packed_char_desc_v<A>                    \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1), int> = 0>        \
    inline auto NAME(const A& a, int dim) {                                    \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        return reduce_dim<T>(a, dim, reduce_best<T>{T(), 0},                   \
                             [](reduce_best<T> b, const auto& v, int j) {      \
                                 return STEP(b, v, j); },                      \
                             [](reduce_best<T> b) { return FINISH(b); },       \
                             [](int) { return true; });                        \
    }                                                                          \
    /* DIM + MASK as an ARRAY (known static_result_rank >= 1) */               \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && !_is_packed_char_desc_v<A>                    \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1)                   \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),    \
                              int> = 0>                                        \
    inline auto NAME(const A& a, int dim, const M& m) {                        \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        return reduce_dim<T>(a, dim, reduce_best<T>{T(), 0},                   \
                             [](reduce_best<T> b, const auto& v, int j) {      \
                                 return STEP(b, v, j); },                      \
                             [](reduce_best<T> b) { return FINISH(b); },       \
                             [&m](int i) { return mask_at(m, i); });           \
    }                                                                          \
    /* DIM + MASK as a SCALAR (known static_result_rank >= 1) */               \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && !_is_packed_char_desc_v<A>                    \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1)                   \
                              && is_scalar_mask<M>::value, int> = 0>           \
    inline auto NAME(const A& a, int dim, M m) {                               \
        using T = std::decay_t<f2c_elem_t<A>>;                                 \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_dim<T>(a, dim, reduce_best<T>{T(), 0},                   \
                             [](reduce_best<T> b, const auto& v, int j) {      \
                                 return STEP(b, v, j); },                      \
                             [](reduce_best<T> b) { return FINISH(b); },       \
                             [s](int) { return s; });                          \
    }                                                                          \
    /* Rank-erased DIM guards (Probe A P0 gate) */                             \
    template<typename A,                                                       \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && !_is_packed_char_desc_v<A>                    \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank),       \
                              int> = 0>                                        \
    auto NAME(const A&, int) = delete;                                         \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && !_is_packed_char_desc_v<A>                    \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),    \
                              int> = 0>                                        \
    auto NAME(const A&, int, const M&) = delete;                               \
    template<typename A, typename M,                                           \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && !_is_packed_char_desc_v<A>                    \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && is_scalar_mask<M>::value, int> = 0>           \
    auto NAME(const A&, int, M) = delete;

F2C_BEST_REDUCTION(maxval, reduce_step_max, reduce_finish_max)
F2C_BEST_REDUCTION(minval, reduce_step_min, reduce_finish_min)
#undef F2C_BEST_REDUCTION

// ── REDUCE — F2018 16.9.161 ──────────────────────────────────────
//
// ``REDUCE(ARRAY, OPERATION [, DIM, MASK, IDENTITY, ORDERED])`` is the
// GENERAL reduction: ARRAY is folded with OPERATION — a pure function of two
// scalars of ARRAY's element type — over the whole array, or along DIM.
// Every other reduction declared above (SUM, PRODUCT, MAXVAL, MINVAL) is
// this one with the operation and identity fixed by the standard; REDUCE
// takes them from the program.
//
// OPERATION arrives as a TYPED function pointer.  The opaque ``void*``
// calling convention — every argument by address — is the LOWERING's fact,
// and it states it by casting at the call site, exactly as a call through a
// procedure pointer is emitted.  So this header calls a real C++ function and
// never reinterprets a raw slot itself: the ABI shape stays in the layer that
// knows the signature.
//
// ARRAY is any array OPERAND, not only ``arr``: a ``class(t)`` dummy is a
// native descriptor (``fortran_array``), and a kernel written for ``arr``
// alone had no candidate for one (measured: gap_dg_reduce_1's
// ``reduce(tarray, t_op, dim=3, ...)``, "no matching function for call to
// reduce(f2c::array<s, 3, f2c::abi>&, ...)").  Element access goes through
// ``array_operand_at``/``array_operand_count`` — the pair every other
// element-reading intrinsic here already uses — and the shape through
// ``extent(d)`` and ``_f2c_rank``, which every representation spells alike.
//
// The fold starts from the FIRST selected element rather than from an
// identity: REDUCE has no universal identity, and F2018 16.9.161 p3 makes a
// result defined only for a nonempty selection — or when IDENTITY is present.
// An empty selection therefore answers IDENTITY where one was given and
// ``T{}`` otherwise, never a silently invented value.
template<typename A>
using reduce_elem_t = std::decay_t<f2c_elem_t<A>>;

// The whole-array fold: ``selected(i)`` decides which elements participate.
// Returns whether anything was selected, so the caller can supply IDENTITY.
template<typename A, typename Op, typename Sel>
inline bool _reduce_all(const A& a, Op op,
                        reduce_elem_t<A>& acc, Sel selected) {
    using Traits = array_traits<std::decay_t<A>>;
    using T = reduce_elem_t<A>;
    const int n = static_cast<int>(Traits::size(a));
    bool have = false;
    for (int i = 0; i < n; ++i) {
        if (!selected(i)) continue;
        T v = array_operand_at(a, i);
        if (!have) { acc = v; have = true; }
        else {
            if constexpr (std::is_pointer_v<std::decay_t<Op>>) acc = op(&acc, &v);
            else acc = op(acc, v);
        }
    }
    return have;
}

// The DIM fold: same rule along one dimension, with that dimension dropped
// from the result's shape (F2018 16.9.161's DIM form).
template<typename A, typename Op, typename Sel>
inline arr<reduce_elem_t<A>, f2c_result_rank_v<A> - 1>
_reduce_dim(const A& a, Op op, int dim,
            reduce_elem_t<A> ident, Sel selected) {
    using Traits = array_traits<std::decay_t<A>>;
    using T = reduce_elem_t<A>;
    constexpr int N = f2c_result_rank_v<A>;
    std::array<int, N - 1> rdims{};
    int k = 0;
    for (int d = 0; d < N; ++d)
        if (d != dim - 1) rdims[k++] = static_cast<int>(Traits::extent(a, d));
    arr<T, N - 1> r(rdims);
    int stride[N];
    {
        int sd = 1;
        for (int d = 0; d < N; ++d) {
            stride[d] = sd;
            sd *= static_cast<int>(Traits::extent(a, d));
        }
    }
    const int span = static_cast<int>(Traits::extent(a, dim - 1));
    const int stepx = stride[dim - 1];
    std::array<int, N - 1> ridx{};
    const int rn = static_cast<int>(r.capacity());
    for (int q = 0; q < rn; ++q) {
        int base = 0, kk = 0;
        for (int d = 0; d < N; ++d) {
            if (d == dim - 1) continue;
            base += ridx[kk++] * stride[d];
        }
        T acc{};
        bool have = false;
        for (int j = 0; j < span; ++j) {
            const int p = base + j * stepx;
            if (!selected(p)) continue;
            T v = array_operand_at(a, p);
            if (!have) { acc = v; have = true; }
            else {
                if constexpr (std::is_pointer_v<std::decay_t<Op>>) acc = op(&acc, &v);
                else acc = op(acc, v);
            }
        }
        r.data()[q] = have ? acc : ident;
        for (int d = 0; d < N - 1; ++d) { if (++ridx[d] < rdims[d]) break; ridx[d] = 0; }
    }
    return r;
}

template<typename A>
inline constexpr bool _reduce_array_ok_v =
    is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value;

// Whole array, no MASK.
template<typename A, typename Op,
         std::enable_if_t<_reduce_array_ok_v<A>, int> = 0>
inline reduce_elem_t<A> reduce(const A& a, Op op) {
    reduce_elem_t<A> acc{};
    _reduce_all(a, op, acc, [](int) { return true; });
    return acc;
}

// Whole array with a MASK and an IDENTITY.
template<typename A, typename Op, typename M, typename I,
         std::enable_if_t<_reduce_array_ok_v<A>, int> = 0,
         typename = mask_like<M>>
inline reduce_elem_t<A> reduce(const A& a, Op op, const M& m, I ident) {
    reduce_elem_t<A> acc{};
    if (!_reduce_all(a, op, acc, [&m](int i) { return mask_at(m, i); }))
        return static_cast<reduce_elem_t<A>>(ident);
    return acc;
}

template<typename A, typename Op, typename M, typename I,
         std::enable_if_t<_reduce_array_ok_v<A> && is_scalar_mask<M>::value, int> = 0>
inline reduce_elem_t<A> reduce(const A& a, Op op, M m, I ident) {
    const bool s = static_cast<bool>(m);
    reduce_elem_t<A> acc{};
    if (!_reduce_all(a, op, acc, [s](int) { return s; }))
        return static_cast<reduce_elem_t<A>>(ident);
    return acc;
}

// Whole array with a MASK and no IDENTITY: defined whenever anything is
// selected, and ``T{}`` otherwise (an undefined result the program must not
// read — F2018 16.9.161 p3 without IDENTITY).
template<typename A, typename Op, typename M,
         std::enable_if_t<_reduce_array_ok_v<A>, int> = 0,
         typename = mask_like<M>>
inline reduce_elem_t<A> reduce(const A& a, Op op, const M& m) {
    reduce_elem_t<A> acc{};
    _reduce_all(a, op, acc, [&m](int i) { return mask_at(m, i); });
    return acc;
}

template<typename A, typename Op, typename M,
         std::enable_if_t<_reduce_array_ok_v<A> && is_scalar_mask<M>::value, int> = 0>
inline reduce_elem_t<A> reduce(const A& a, Op op, M m) {
    const bool s = static_cast<bool>(m);
    reduce_elem_t<A> acc{};
    _reduce_all(a, op, acc, [s](int) { return s; });
    return acc;
}

// DIM on a rank-one ARRAY: the only dimension IS the one DIM selects, so the
// result is a SCALAR — the rule every other reduction's DIM form follows.
template<typename A, typename Op,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == 1), int> = 0>
inline reduce_elem_t<A> reduce(const A& a, Op op, int dim) {
    (void)dim;
    return reduce(a, op);
}

// DIM on a rank>1 ARRAY.
template<typename A, typename Op,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> > 1), int> = 0>
inline arr<reduce_elem_t<A>, f2c_result_rank_v<A> - 1>
reduce(const A& a, Op op, int dim) {
    return _reduce_dim(a, op, dim, reduce_elem_t<A>{},
                       [](int) { return true; });
}

// DIM + MASK without IDENTITY.
template<typename A, typename Op, typename M,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> > 1), int> = 0,
         typename = mask_like<M>>
inline arr<reduce_elem_t<A>, f2c_result_rank_v<A> - 1>
reduce(const A& a, Op op, int dim, const M& m) {
    return _reduce_dim(a, op, dim, reduce_elem_t<A>{},
                       [&m](int i) { return mask_at(m, i); });
}

template<typename A, typename Op, typename M,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> > 1) && is_scalar_mask<M>::value, int> = 0>
inline arr<reduce_elem_t<A>, f2c_result_rank_v<A> - 1>
reduce(const A& a, Op op, int dim, M m) {
    const bool s = static_cast<bool>(m);
    return _reduce_dim(a, op, dim, reduce_elem_t<A>{}, [s](int) { return s; });
}

template<typename A, typename Op, typename M,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == 1), int> = 0,
         typename = mask_like<M>>
inline reduce_elem_t<A> reduce(const A& a, Op op, int dim, const M& m) {
    (void)dim;
    return reduce(a, op, m);
}

template<typename A, typename Op, typename M,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == 1) && is_scalar_mask<M>::value, int> = 0>
inline reduce_elem_t<A> reduce(const A& a, Op op, int dim, M m) {
    (void)dim;
    return reduce(a, op, m);
}

// DIM + MASK + IDENTITY.
template<typename A, typename Op, typename M, typename I,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> > 1), int> = 0,
         typename = mask_like<M>>
inline arr<reduce_elem_t<A>, f2c_result_rank_v<A> - 1>
reduce(const A& a, Op op, int dim, const M& m, I ident) {
    return _reduce_dim(a, op, dim, static_cast<reduce_elem_t<A>>(ident),
                       [&m](int i) { return mask_at(m, i); });
}

template<typename A, typename Op, typename M, typename I,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> > 1) && is_scalar_mask<M>::value, int> = 0>
inline arr<reduce_elem_t<A>, f2c_result_rank_v<A> - 1>
reduce(const A& a, Op op, int dim, M m, I ident) {
    const bool s = static_cast<bool>(m);
    return _reduce_dim(a, op, dim, static_cast<reduce_elem_t<A>>(ident),
                       [s](int) { return s; });
}

template<typename A, typename Op, typename M, typename I,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == 1), int> = 0,
         typename = mask_like<M>>
inline reduce_elem_t<A> reduce(const A& a, Op op, int dim, const M& m, I ident) {
    (void)dim;
    return reduce(a, op, m, ident);
}

template<typename A, typename Op, typename M, typename I,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == 1) && is_scalar_mask<M>::value, int> = 0>
inline reduce_elem_t<A> reduce(const A& a, Op op, int dim, M m, I ident) {
    (void)dim;
    return reduce(a, op, m, ident);
}


// dynamic_rank DIM guards: REDUCE with DIM must know result rank statically.
template<typename A, typename Op,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == dynamic_rank), int> = 0>
auto reduce(const A&, Op, int) = delete;
template<typename A, typename Op, typename M,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == dynamic_rank), int> = 0,
         typename = mask_like<M>>
auto reduce(const A&, Op, int, const M&) = delete;
template<typename A, typename Op, typename M,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == dynamic_rank) && is_scalar_mask<M>::value, int> = 0>
auto reduce(const A&, Op, int, M) = delete;
template<typename A, typename Op, typename M, typename I,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == dynamic_rank), int> = 0,
         typename = mask_like<M>>
auto reduce(const A&, Op, int, const M&, I) = delete;
template<typename A, typename Op, typename M, typename I,
         std::enable_if_t<_reduce_array_ok_v<A> && (f2c_result_rank_v<A> == dynamic_rank) && is_scalar_mask<M>::value, int> = 0>
auto reduce(const A&, Op, int, M, I) = delete;

// ═══ The same forms over the DESCRIPTOR representation ══════════
//
// ``f2c::array<T,N,f2c::abi>`` IS ``f2c::fortran_array<T,N>``
// (array_dispatch.h), the byte-exact mirror of a native Fortran descriptor,
// and it is a DIFFERENT CLASS from ``arr<T,N>``.  Nothing above reaches it:
// the concept-based forms ask for data()+capacity() and it has base()+size(),
// and the DIM forms are written for the concrete ``arr<T,N>``.  So an
// ALLOCATABLE local — which the generator emits as this descriptor, correctly
// — could not be passed to SUM/MAXVAL/SHAPE at all.
//
// fortran_descriptor.h already states the rule these follow — "mirror every
// operation on BOTH array types (audit 3.14/3.14a)" — and already carries the
// whole-array mirrors for SIZE / SUM / PRODUCT / MAXVAL / MINVAL / MAXLOC /
// MINLOC.  What was missing is the standard's OPTIONAL arguments and the
// inquiry functions, so ``SUM(A, 1, M)`` and ``SHAPE(A)`` on a descriptor had
// no overload.  They are declared HERE rather than beside those mirrors
// because the walk, the result shapes and the folds they are written in terms
// of all live in this file, and a second spelling of the same five forms is
// exactly how one of them drifts.  This header is included after
// fortran_descriptor.h (see common.h), so the descriptor type is complete by
// the time these are declared.

// The walk, mirrored.  Element access goes through ``flat_elem`` — the
// descriptor's OWN spelling for a flat column-major element, the same walk
// ``fill`` uses — so this and the whole-array mirrors cannot disagree about
// which index names which element.  The extents are the descriptor's own, so
// a non-1 lower bound set by ALLOCATE is irrelevant to the walk (it changes
// no element's POSITION) and correct in the bounds intrinsics below.
// Descriptor reductions now flow through the unified ``array_traits<A>``
// ``reduce_dim`` and ``F2C_VALUE_REDUCTION`` / ``F2C_BEST_REDUCTION`` above.

// MAXLOC / MINLOC over a descriptor: the same index fold, with
// reduce_best carrying the position so an all-false MASK answers 0 and a tie
// keeps the first occurrence (16.9.123).
//
// GT is a PREDICATE — ``GT(candidate, incumbent)`` = "the candidate wins" —
// not the VALUE fold of the same name.  The two were one argument until the
// five forms below were read as what they are: ``FOLD(v, cur)`` returns the
// winning VALUE, so using it as a condition answered "is the winning value
// nonzero", which is true for almost every array of positive numbers and
// therefore replaced the incumbent almost every time.  ``MINLOC([5,3,9], 1)``
// answered 3 instead of 2 for exactly that reason.  Passing the comparison
// instead of the fold is what makes these forms the standard's, and it is why
// `reduce_gt`/`reduce_lt` are named once and shared with the whole-array
// spellings.
// The two whole-array MASK forms below are the RANK-ONE answer: from rank two
// up, MAXLOC/MINLOC with DIM absent give a rank-one array of SUBSCRIPTS
// (16.9.123), which the block at the end of this section serves.  The
// constraint is what keeps the two sets disjoint — their parameter lists are
// identical, so an enable_if is the only thing that can separate them.
// Unified MAXLOC / MINLOC over ``array_traits<A>`` and ``reduce_dim``.
// Concrete 1-arg ``fortran_array`` mirrors in fortran_descriptor.h keep
// winning partial ordering for direct descriptor-only TUs.
#define F2C_INDEX_REDUCTION_UNIFIED(NAME, GT)                                  \
    /* DIM absent, no MASK */                                                  \
    template<typename R = f2c_i4, typename A,                                  \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>,  \
                              int> = 0>                                        \
    inline arr<R, 1> NAME(const A& a) {                                        \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr());                                        \
        else                                                                   \
            return reduce_extreme_subscripts<R>(                               \
                a, [](const auto& x, const auto& y) { return GT(x, y); },      \
                [](int) { return true; }, false);                              \
    }                                                                          \
    /* DIM absent, array MASK */                                               \
    template<typename R = f2c_i4, typename A, typename M,                      \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),    \
                              int> = 0>                                        \
    inline arr<R, 1> NAME(const A& a, const M& m) {                            \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr(), m);                                     \
        else                                                                   \
            return reduce_extreme_subscripts<R>(                               \
                a, [](const auto& x, const auto& y) { return GT(x, y); },      \
                [&m](int i) { return mask_at(m, i); }, false);                 \
    }                                                                          \
    /* DIM absent, scalar MASK */                                              \
    template<typename R = f2c_i4, typename A, typename M,                      \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && is_scalar_mask<M>::value, int> = 0>           \
    inline arr<R, 1> NAME(const A& a, M m) {                                   \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr(), m);                                     \
        else {                                                                 \
            const bool s = static_cast<bool>(m);                               \
            return reduce_extreme_subscripts<R>(                               \
                a, [](const auto& x, const auto& y) { return GT(x, y); },      \
                [s](int) { return s; }, false);                                \
        }                                                                      \
    }                                                                          \
    /* DIM absent, array MASK + BACK */                                        \
    template<typename R = f2c_i4, typename A, typename M, typename B,          \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>)     \
                              && is_scalar_mask<B>::value, int> = 0>           \
    inline arr<R, 1> NAME(const A& a, const M& m, B back) {                    \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr(), m, back);                               \
        else                                                                   \
            return reduce_extreme_subscripts<R>(                               \
                a, [](const auto& x, const auto& y) { return GT(x, y); },      \
                [&m](int i) { return mask_at(m, i); },                         \
                static_cast<bool>(back));                                      \
    }                                                                          \
    /* DIM absent, scalar MASK + BACK */                                       \
    template<typename R = f2c_i4, typename A, typename M, typename B,          \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && is_scalar_mask<M>::value                      \
                              && is_scalar_mask<B>::value, int> = 0>           \
    inline arr<R, 1> NAME(const A& a, M m, B back) {                           \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr(), m, back);                               \
        else {                                                                 \
            const bool s = static_cast<bool>(m);                               \
            return reduce_extreme_subscripts<R>(                               \
                a, [](const auto& x, const auto& y) { return GT(x, y); },      \
                [s](int) { return s; }, static_cast<bool>(back));              \
        }                                                                      \
    }                                                                          \
    /* DIM present, no MASK */                                                 \
    template<typename R = f2c_i4, typename A,                                  \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1), int> = 0>        \
    inline auto NAME(const A& a, int dim) {                                    \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr(), dim);                                   \
        else {                                                                 \
            using T = std::decay_t<f2c_elem_t<A>>;                             \
            return reduce_dim<R>(                                              \
                a, dim, reduce_best<T>{T(), 0},                                \
                [](reduce_best<T> b, const auto& v, int j) {                   \
                    const T cv = static_cast<T>(v);                            \
                    if (b.pos == 0 || GT(cv, b.value))                         \
                        { b.value = cv; b.pos = j + 1; }                       \
                    return b; },                                               \
                [](reduce_best<T> b) { return static_cast<R>(b.pos); },        \
                [](int) { return true; });                                     \
        }                                                                      \
    }                                                                          \
    /* DIM present, array MASK */                                              \
    template<typename R = f2c_i4, typename A, typename M,                      \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1)                   \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),    \
                              int> = 0>                                        \
    inline auto NAME(const A& a, int dim, const M& m) {                        \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr(), dim, m);                                \
        else {                                                                 \
            using T = std::decay_t<f2c_elem_t<A>>;                             \
            return reduce_dim<R>(                                              \
                a, dim, reduce_best<T>{T(), 0},                                \
                [](reduce_best<T> b, const auto& v, int j) {                   \
                    const T cv = static_cast<T>(v);                            \
                    if (b.pos == 0 || GT(cv, b.value))                         \
                        { b.value = cv; b.pos = j + 1; }                       \
                    return b; },                                               \
                [](reduce_best<T> b) { return static_cast<R>(b.pos); },        \
                [&m](int i) { return mask_at(m, i); });                        \
        }                                                                      \
    }                                                                          \
    /* DIM present, scalar MASK */                                             \
    template<typename R = f2c_i4, typename A, typename M,                      \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1)                   \
                              && is_scalar_mask<M>::value, int> = 0>           \
    inline auto NAME(const A& a, int dim, M m) {                               \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr(), dim, m);                                \
        else {                                                                 \
            using T = std::decay_t<f2c_elem_t<A>>;                             \
            const bool s = static_cast<bool>(m);                               \
            return reduce_dim<R>(                                              \
                a, dim, reduce_best<T>{T(), 0},                                \
                [](reduce_best<T> b, const auto& v, int j) {                   \
                    const T cv = static_cast<T>(v);                            \
                    if (b.pos == 0 || GT(cv, b.value))                         \
                        { b.value = cv; b.pos = j + 1; }                       \
                    return b; },                                               \
                [](reduce_best<T> b) { return static_cast<R>(b.pos); },        \
                [s](int) { return s; });                                       \
        }                                                                      \
    }                                                                          \
    /* DIM present, array MASK + BACK */                                       \
    template<typename R = f2c_i4, typename A, typename M, typename B,          \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1)                   \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>)     \
                              && is_scalar_mask<B>::value, int> = 0>           \
    inline auto NAME(const A& a, int dim, const M& m, B back) {                \
        if (!static_cast<bool>(back)) return NAME<R>(a, dim, m);               \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr(), dim, m, back);                          \
        else {                                                                 \
            using T = std::decay_t<f2c_elem_t<A>>;                             \
            return reduce_dim<R>(                                              \
                a, dim, reduce_best<T>{T(), 0},                                \
                [](reduce_best<T> b, const auto& v, int j) {                   \
                    const T cv = static_cast<T>(v);                            \
                    if (b.pos == 0 || !GT(b.value, cv))                        \
                        { b.value = cv; b.pos = j + 1; }                       \
                    return b; },                                               \
                [](reduce_best<T> b) { return static_cast<R>(b.pos); },        \
                [&m](int i) { return mask_at(m, i); });                        \
        }                                                                      \
    }                                                                          \
    /* DIM present, scalar MASK + BACK */                                      \
    template<typename R = f2c_i4, typename A, typename M, typename B,          \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> >= 1)                   \
                              && is_scalar_mask<M>::value                      \
                              && is_scalar_mask<B>::value, int> = 0>           \
    inline auto NAME(const A& a, int dim, M m, B back) {                       \
        if (!static_cast<bool>(back)) return NAME<R>(a, dim, m);               \
        if constexpr (_is_packed_char_desc_v<A>)                               \
            return NAME<R>(a.to_arr(), dim, m, back);                          \
        else {                                                                 \
            using T = std::decay_t<f2c_elem_t<A>>;                             \
            const bool s = static_cast<bool>(m);                               \
            return reduce_dim<R>(                                              \
                a, dim, reduce_best<T>{T(), 0},                                \
                [](reduce_best<T> b, const auto& v, int j) {                   \
                    const T cv = static_cast<T>(v);                            \
                    if (b.pos == 0 || !GT(b.value, cv))                        \
                        { b.value = cv; b.pos = j + 1; }                       \
                    return b; },                                               \
                [](reduce_best<T> b) { return static_cast<R>(b.pos); },        \
                [s](int) { return s; });                                       \
        }                                                                      \
    }                                                                          \
    /* Rank-erased DIM guards */                                               \
    template<typename R = f2c_i4, typename A,                                  \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank),       \
                              int> = 0>                                        \
    auto NAME(const A&, int) = delete;                                         \
    template<typename R = f2c_i4, typename A, typename M,                      \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),    \
                              int> = 0>                                        \
    auto NAME(const A&, int, const M&) = delete;                               \
    template<typename R = f2c_i4, typename A, typename M,                      \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && is_scalar_mask<M>::value, int> = 0>           \
    auto NAME(const A&, int, M) = delete;                                      \
    template<typename R = f2c_i4, typename A, typename M, typename B,          \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>)     \
                              && is_scalar_mask<B>::value, int> = 0>           \
    auto NAME(const A&, int, const M&, B) = delete;                            \
    template<typename R = f2c_i4, typename A, typename M, typename B,          \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_ordered_reduction_elem_v<f2c_elem_t<A>>   \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && is_scalar_mask<M>::value                      \
                              && is_scalar_mask<B>::value, int> = 0>           \
    auto NAME(const A&, int, M, B) = delete;

F2C_INDEX_REDUCTION_UNIFIED(maxloc, reduce_gt)
F2C_INDEX_REDUCTION_UNIFIED(minloc, reduce_lt)
#undef F2C_INDEX_REDUCTION_UNIFIED

// ── MAXLOC / MINLOC with DIM ABSENT: the SUBSCRIPT VECTOR ═══════
//
// F2018 16.9.123 gives MAXLOC's result, when DIM is absent, the rank-one
// integer ARRAY of size RANK(ARRAY) holding the SUBSCRIPTS of the first
// occurrence of the extreme — not its flat 1-based POSITION.  The two are the
// same number only for a rank-one ARRAY, and the whole-array overloads above
// (written over the ``array_like_rank1`` shape, which is exactly the "array
// with no rank in its type" spelling) answer the flat position, which is why
// they are correct for rank one and wrong for anything else.  Measured on
// gfortran 15.2: the maximum of a 3x3 sitting at (1,3) is (/1, 3/), where the
// flat position is 7; the same measurement on a rank-3 gives three subscripts.
//
// Rank is what the result's shape needs, and it is the one thing that shape
// cannot hand back — hence a rank TRAIT, stated once, over the four array
// representations (see the note on DIM and the result shape above).  Every
// other fact these forms need — the element count, the extent of a dimension,
// flat element access — is on all four under the same name, so the decode
// itself is written ONCE below and the per-representation spellings are thin
// wrappers around it.
//
// The subscripts are counted from 1 in every dimension, NOT from the array's
// own lower bound: measured on gfortran 15.2, an array declared a(5:7, 2:4)
// whose maximum is at (7,4) gives MAXLOC(a) = (/3, 3/) and MAXLOC(a,1) =
// (/1,1,3/) — both spellings of the index are offsets from the lower bound,
// so the decode is a plain column-major odometer with no lbound arithmetic.
// (ifort 2021.4 answers the same, which is what makes this a case a fix may
// rest on.)
// (Declared here and used by fortran_descriptor.h as well; that header
// forward-declares this alias and the helper below, the same way it
// forward-declares reduce_gt/reduce_lt.)
template<typename A, typename = void> struct reduce_rank {
    static constexpr int value = 1;   // section proxy, ptr_array, ...
};
// std::enable_if_t's two-argument spelling cannot appear inside a macro body
// (a macro argument ends at a comma), so the rank conditions below name it
// through this one-argument alias.
template<bool B> using reduce_enable = std::enable_if_t<B, int>;
template<typename T, int N>
struct reduce_rank<arr<T, N>> { static constexpr int value = N; };
template<typename T, int N>
struct reduce_rank<alias_view<T, N>> { static constexpr int value = N; };
// "This IS the owning container" — needed by the materializing forwards
// below, which key on ``to_arr()`` and would otherwise bind the container
// itself and recurse (``arr`` is its own materialization).
template<typename A> struct _is_owning_arr : std::false_type {};
template<typename T, int N> struct _is_owning_arr<arr<T, N>> : std::true_type {};
template<typename T, int N> struct _is_owning_arr<alias_view<T, N>> : std::true_type {};
template<typename T, int N>
struct reduce_rank<fortran_array<T, N>> { static constexpr int value = N; };
template<typename T, int N>
struct reduce_rank<fortran_array_alloc<T, N>> { static constexpr int value = N; };
template<typename T, int... Spec>
struct reduce_rank<farrs<T, Spec...>> {
    static constexpr int value = (int)sizeof...(Spec) / 2;
};
template<typename T, int... Spec>
struct reduce_rank<farrs_view<T, Spec...>> {
    static constexpr int value = (int)sizeof...(Spec) / 2;
};
template<typename T, int R, bool OneBased>
struct reduce_rank<dyn_view<T, R, OneBased>> {
    static constexpr int value = R;
};

// The subscript vector of the first element ``wins`` accepts, over any of the
// array representations: ``size()`` / ``extent(d)`` / ``flat_elem(i)`` are the
// accessors all four share (a descriptor spells its count ``size()`` where an
// ``arr`` spells it ``capacity()``, and those two are the only divergence).
// Nothing selected — an all-false MASK, or a zero-size ARRAY — answers zeros,
// the same "nothing selected" answer the position forms give.
template<typename R, typename A, typename GT, typename Sel>
inline arr<R, 1> reduce_extreme_subscripts(const A& a, GT wins, Sel selected,
                                           bool back) {
    using Traits = array_traits<std::decay_t<A>>;
    const int Rank = Traits::runtime_rank(a);
    const std::array<int, 1> dims{{Rank}};
    arr<R, 1> pos(dims);
    int idx = -1;
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i) {
                if (!selected(static_cast<int>(i))) continue;
                if (idx < 0 || (back ? !wins(d[idx], d[i])
                                     : wins(d[i], d[idx])))
                    idx = static_cast<int>(i);
            }
            if (idx < 0) {
                for (int dd = 0; dd < Rank; ++dd) pos.data()[dd] = 0;
                return pos;
            }
            int rem = idx;
            for (int dd = 0; dd < Rank; ++dd) {
                const int e = static_cast<int>(Traits::extent(a, dd));
                pos.data()[dd] = (e > 0) ? rem % e + 1 : 0;
                rem = (e > 0) ? rem / e : 0;
            }
            return pos;
        }
    }
    if constexpr (_f2c_traits_has_flat_elem<A>::value) {
        using T = std::decay_t<f2c_elem_t<A>>;
        T best{};
        for (std::size_t i = 0; i < n; ++i) {
            if (!selected(static_cast<int>(i))) continue;
            const T cur = static_cast<T>(Traits::flat_elem(a, i));
            if (idx < 0 || (back ? !wins(best, cur) : wins(cur, best))) {
                idx = static_cast<int>(i);
                best = cur;
            }
        }
    } else {
        for (std::size_t i = 0; i < n; ++i) {
            if (!selected(static_cast<int>(i))) continue;
            if (idx < 0 || (back ? !wins(a.flat_elem(idx), a.flat_elem(static_cast<int>(i)))
                                 : wins(a.flat_elem(static_cast<int>(i)), a.flat_elem(idx))))
                idx = static_cast<int>(i);
        }
    }
    if (idx < 0) {
        for (int dd = 0; dd < Rank; ++dd) pos.data()[dd] = 0;
        return pos;
    }
    int rem = idx;
    for (int dd = 0; dd < Rank; ++dd) {
        const int e = static_cast<int>(Traits::extent(a, dd));
        pos.data()[dd] = (e > 0) ? rem % e + 1 : 0;
        rem = (e > 0) ? rem / e : 0;
    }
    return pos;
}

// ── FINDLOC (F2018 16.9.76) — unified over array_traits<A> ──────
template<typename R = f2c_i4, typename A, typename V, typename Sel>
inline arr<R, 1> _findloc_subscripts(const A& a, const V& v, Sel selected,
                                     bool back) {
    using Traits = array_traits<std::decay_t<A>>;
    const int Rank = Traits::runtime_rank(a);
    const std::array<int, 1> dims{{Rank}};
    arr<R, 1> pos(dims);
    int idx = -1;
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i) {
                if (!selected(static_cast<int>(i))) continue;
                if (d[i] == v) {
                    idx = static_cast<int>(i);
                    if (!back) break;
                }
            }
            if (idx < 0) {
                for (int dd = 0; dd < Rank; ++dd) pos.data()[dd] = 0;
                return pos;
            }
            int rem = idx;
            for (int dd = 0; dd < Rank; ++dd) {
                const int e = static_cast<int>(Traits::extent(a, dd));
                pos.data()[dd] = (e > 0) ? rem % e + 1 : 0;
                rem = (e > 0) ? rem / e : 0;
            }
            return pos;
        }
    }
    for (std::size_t i = 0; i < n; ++i) {
        if (!selected(static_cast<int>(i))) continue;
        if (Traits::flat_elem(a, i) == v) {
            idx = static_cast<int>(i);
            if (!back) break;
        }
    }
    if (idx < 0) {
        for (int dd = 0; dd < Rank; ++dd) pos.data()[dd] = 0;
        return pos;
    }
    int rem = idx;
    for (int dd = 0; dd < Rank; ++dd) {
        const int e = static_cast<int>(Traits::extent(a, dd));
        pos.data()[dd] = (e > 0) ? rem % e + 1 : 0;
        rem = (e > 0) ? rem / e : 0;
    }
    return pos;
}

template<typename R = f2c_i4, typename A, typename V, typename Sel>
inline auto _findloc_dim(const A& a, const V& v, int dim, Sel selected,
                         bool back) {
    using T = std::decay_t<f2c_elem_t<A>>;
    return reduce_dim<R>(
        a, dim, reduce_best<T>{T(), 0},
        [&v, back](reduce_best<T> b, const auto& x, int j) {
            if (back ? (x == v) : (b.pos == 0 && x == v)) b.pos = j + 1;
            return b;
        },
        [](reduce_best<T> b) { return static_cast<R>(b.pos); },
        selected);
}

// Unified FINDLOC: DIM absent (2/3/4 args) and DIM present (3/4/5 args).
template<typename R = f2c_i4, typename A, typename V,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value, int> = 0>
inline arr<R, 1> findloc(const A& a, const V& v) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v);
    else return _findloc_subscripts<R>(a, v, [](int) { return true; }, false);
}
template<typename R = f2c_i4, typename A, typename V, typename M,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value
                          && (is_f2c_array_v<M> || is_mask_array_v<M>), int> = 0>
inline arr<R, 1> findloc(const A& a, const V& v, const M& m) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v, m);
    else return _findloc_subscripts<R>(a, v, [&m](int i) { return mask_at(m, i); }, false);
}
template<typename R = f2c_i4, typename A, typename V, typename M,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value
                          && is_scalar_mask<M>::value, int> = 0>
inline arr<R, 1> findloc(const A& a, const V& v, M m) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v, m);
    else {
        const bool s = static_cast<bool>(m);
        return _findloc_subscripts<R>(a, v, [s](int) { return s; }, false);
    }
}
template<typename R = f2c_i4, typename A, typename V, typename M, typename B,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value
                          && (is_f2c_array_v<M> || is_mask_array_v<M>)
                          && is_scalar_mask<B>::value, int> = 0>
inline arr<R, 1> findloc(const A& a, const V& v, const M& m, B back) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v, m, back);
    else return _findloc_subscripts<R>(a, v, [&m](int i) { return mask_at(m, i); },
                                       static_cast<bool>(back));
}
template<typename R = f2c_i4, typename A, typename V, typename M, typename B,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value
                          && is_scalar_mask<M>::value
                          && is_scalar_mask<B>::value, int> = 0>
inline arr<R, 1> findloc(const A& a, const V& v, M m, B back) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v, m, back);
    else {
        const bool s = static_cast<bool>(m);
        return _findloc_subscripts<R>(a, v, [s](int) { return s; },
                                       static_cast<bool>(back));
    }
}
template<typename R = f2c_i4, typename A, typename V,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value
                          && (f2c_result_rank_v<A> >= 1), int> = 0>
inline auto findloc(const A& a, const V& v, int dim) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v, dim);
    else return _findloc_dim<R>(a, v, dim, [](int) { return true; }, false);
}
template<typename R = f2c_i4, typename A, typename V, typename M,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value
                          && (f2c_result_rank_v<A> >= 1)
                          && (is_f2c_array_v<M> || is_mask_array_v<M>), int> = 0>
inline auto findloc(const A& a, const V& v, int dim, const M& m) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v, dim, m);
    else return _findloc_dim<R>(a, v, dim, [&m](int i) { return mask_at(m, i); }, false);
}
template<typename R = f2c_i4, typename A, typename V, typename M,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value
                          && (f2c_result_rank_v<A> >= 1)
                          && is_scalar_mask<M>::value, int> = 0>
inline auto findloc(const A& a, const V& v, int dim, M m) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v, dim, m);
    else {
        const bool s = static_cast<bool>(m);
        return _findloc_dim<R>(a, v, dim, [s](int) { return s; }, false);
    }
}
template<typename R = f2c_i4, typename A, typename V, typename M, typename B,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value
                          && (f2c_result_rank_v<A> >= 1)
                          && (is_f2c_array_v<M> || is_mask_array_v<M>)
                          && is_scalar_mask<B>::value, int> = 0>
inline auto findloc(const A& a, const V& v, int dim, const M& m, B back) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v, dim, m, back);
    else return _findloc_dim<R>(a, v, dim, [&m](int i) { return mask_at(m, i); },
                                static_cast<bool>(back));
}
template<typename R = f2c_i4, typename A, typename V, typename M, typename B,
         std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value
                          && (f2c_result_rank_v<A> >= 1)
                          && is_scalar_mask<M>::value
                          && is_scalar_mask<B>::value, int> = 0>
inline auto findloc(const A& a, const V& v, int dim, M m, B back) {
    if constexpr (_is_packed_char_desc_v<A>) return findloc<R>(a.to_arr(), v, dim, m, back);
    else {
        const bool s = static_cast<bool>(m);
        return _findloc_dim<R>(a, v, dim, [s](int) { return s; },
                                static_cast<bool>(back));
    }
}
// Rank-erased DIM guards for FINDLOC.
template<typename R = f2c_i4, typename A, typename V,
         std::enable_if_t<is_f2c_array_v<A> && (f2c_result_rank_v<A> == dynamic_rank), int> = 0>
auto findloc(const A&, const V&, int) = delete;
template<typename R = f2c_i4, typename A, typename V, typename M,
         std::enable_if_t<is_f2c_array_v<A> && (f2c_result_rank_v<A> == dynamic_rank)
                          && (is_f2c_array_v<M> || is_mask_array_v<M>), int> = 0>
auto findloc(const A&, const V&, int, const M&) = delete;
template<typename R = f2c_i4, typename A, typename V, typename M,
         std::enable_if_t<is_f2c_array_v<A> && (f2c_result_rank_v<A> == dynamic_rank)
                          && is_scalar_mask<M>::value, int> = 0>
auto findloc(const A&, const V&, int, M) = delete;
template<typename R = f2c_i4, typename A, typename V, typename M, typename B,
         std::enable_if_t<is_f2c_array_v<A> && (f2c_result_rank_v<A> == dynamic_rank)
                          && (is_f2c_array_v<M> || is_mask_array_v<M>)
                          && is_scalar_mask<B>::value, int> = 0>
auto findloc(const A&, const V&, int, const M&, B) = delete;
template<typename R = f2c_i4, typename A, typename V, typename M, typename B,
         std::enable_if_t<is_f2c_array_v<A> && (f2c_result_rank_v<A> == dynamic_rank)
                          && is_scalar_mask<M>::value
                          && is_scalar_mask<B>::value, int> = 0>
auto findloc(const A&, const V&, int, M, B) = delete;

// ── The inquiry functions over a descriptor ─────────────────────
template<typename R = f2c_i4, typename T, int Rank>
inline arr<R, 1> shape(const fortran_array<T, Rank>& a) {
    const int n = a.rank();
    arr<R, 1> r(std::array<int, 1>{n});
    for (int d = 0; d < n; ++d) r.data()[d] = a.extent(d);
    return r;
}

template<typename R = f2c_i4, typename T, int Rank>
inline arr<R, 1> lbound(const fortran_array<T, Rank>& a) {
    const int n = a.rank();
    arr<R, 1> r(std::array<int, 1>{n});
    for (int d = 0; d < n; ++d) r.data()[d] = static_cast<R>(a.lbound(d));
    return r;
}

template<typename R = f2c_i4, typename T, int Rank>
inline arr<R, 1> ubound(const fortran_array<T, Rank>& a) {
    const int n = a.rank();
    arr<R, 1> r(std::array<int, 1>{n});
    for (int d = 0; d < n; ++d)
        r.data()[d] = static_cast<R>(a.lbound(d) + a.extent(d) - 1);
    return r;
}

// ── The same three inquiries over a SECTION ─────────────────────
// A section IS an array, so these report the SECTION's own rank and extents
// (F2018 16.9.109 / 16.9.168 / 16.9.196) — its rank being the number of
// SUBSCRIPTED dimensions, since a scalar subscript drops one.  They are not
// a property of the values read out of the section, which is why the
// materialization every value-reading intrinsic needs (``.to_arr()``, a flat
// rank-1 temporary) must not be applied on the way in: measured,
// ``SHAPE(a(1:1, i:j:1))`` answered ``(0)`` — the element count of that
// temporary — where gfortran answers ``(1, 0)``.
//
// The section states both facts itself (``section_rank`` / ``section_extent``,
// array_v2.h), so the two are read rather than re-derived.  LBOUND of a
// section is 1 in every dimension and UBOUND is the extent: a section is an
// expression that is not a whole array (F2018 16.9.109), so it is 1-based
// however its parent was declared — the same convention every ``arr`` here
// already carries.
template<typename T, int R>
inline arr<int, 1> shape(const arrs_section<T, R>& a) {
    const int n = a.section_rank();
    arr<int, 1> r(std::array<int, 1>{n});
    for (int k = 1; k <= n; ++k) r.data()[k - 1] = a.section_extent(k);
    return r;
}

template<typename R = f2c_i4, typename T, int N>
inline arr<R, 1> lbound(const arrs_section<T, N>& a) {
    const int n = a.section_rank();
    arr<R, 1> r(std::array<int, 1>{n});
    for (int k = 0; k < n; ++k) r.data()[k] = static_cast<R>(1);
    return r;
}

template<typename R = f2c_i4, typename A>
inline arr<R, 1> lbound_expr(const A& a) {
    auto sh = shape<R>(a);
    for (int k = 0; k < sh.capacity(); ++k) sh.data()[k] = static_cast<R>(1);
    return sh;
}
template<typename R = f2c_i4, typename A>
inline R lbound_expr(const A&, int) {
    return static_cast<R>(1);
}

template<typename R = f2c_i4, typename T, int N>
inline arr<R, 1> ubound(const arrs_section<T, N>& a) {
    const int n = a.section_rank();
    arr<R, 1> r(std::array<int, 1>{n});
    for (int k = 1; k <= n; ++k)
        r.data()[k - 1] = static_cast<R>(a.section_extent(k));
    return r;
}

// The DIM forms, over the same two facts: ``dim`` counts the section's OWN
// dimensions, so ``UBOUND(a(3, 1:5), 1)`` is 5 and not the parent's first
// extent.  They are more specialized than the ``array_like_bounds`` pair
// below, which would otherwise answer the PARENT's dim-th bound.
template<typename R = f2c_i4, typename T, int N>
inline R lbound(const arrs_section<T, N>& /*a*/, int /*dim*/) {
    return static_cast<R>(1);
}

template<typename R = f2c_i4, typename T, int N>
inline R ubound(const arrs_section<T, N>& a, int dim) {
    return static_cast<R>(a.section_extent(dim));
}

// Descriptor-only any/all/count moved to the unified ``array_traits<A>``
// family below.

// ── SUM (unified over array_traits<A>) ──────────────────────────
template<typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _is_numeric_reduction_elem_v<f2c_elem_t<A>>,
                          int> = 0>
__attribute__((always_inline)) inline auto sum(const A& a) {
    using DA = std::decay_t<A>;
    using Traits = array_traits<DA>;
    using T = std::decay_t<f2c_elem_t<A>>;
    T s = reduce_ident_sum<T>();
    if constexpr (_is_ew_expr<DA>::value) {
        const int en = a._n();
        if (a._lin()) {
            if (a._unit()) {
                for (int i = 0; i < en; ++i) s += static_cast<T>(a._at_u(i));
            } else {
                for (int i = 0; i < en; ++i) s += static_cast<T>(a._at(i));
            }
            return s;
        }
        for (int i = 0; i < en; ++i) s += static_cast<T>(a._atg(i));
        return s;
    }
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i) s += static_cast<T>(d[i]);
            return s;
        }
    }
    for (std::size_t i = 0; i < n; ++i) s += static_cast<T>(Traits::flat_elem(a, i));
    return s;
}

// ── SHAPE(a) — shape of an array (Fortran inquiry function) ──
// Fortran standard: SHAPE returns a rank-1 integer array whose elements
// are the extents of each dimension of a (length == RANK(a)), e.g.
// SHAPE(ROWS(3,3)) == [3, 3].
template<typename R = f2c_i4, typename T, int N>
inline arr<R, 1> shape(const arr<T, N>& a) {
    arr<R, 1> r(std::array<int, 1>{N});
    const auto& dims = a.shape();
    for (int i = 0; i < N; i++) r.data()[i] = static_cast<R>(dims[i]);
    return r;
}

template<typename A, typename = void>
struct _f2c_has_rank_fn : std::false_type {};
template<typename A>
struct _f2c_has_rank_fn<A, std::void_t<decltype(
        std::declval<const A&>().rank())>> : std::true_type {};

// SHAPE of ANY array-shaped operand that states its rank — a native
// descriptor, a view, a part reference.  The container overload above stays
// more specialized and keeps its calls; this one serves the representations
// it does not name (measured: gap_dg_shape_6 on an ALLOCATABLE rank-2).
template<typename R = f2c_i4, typename A,
         typename = std::enable_if_t<(_rank_of<A>() > 0 || _f2c_has_rank_fn<A>::value)>,
         typename = decltype(std::declval<const A&>().extent(0))>
inline arr<R, 1> shape(const A& a) {
    const int N = _f2c_array_rank(a);
    arr<R, 1> r(std::array<int, 1>{N});
    for (int i = 0; i < N; ++i) r.data()[i] = static_cast<R>(a.extent(i));
    return r;
}

// SHAPE of a SCALAR is a ZERO-SIZED array (F2018 16.9.189: the result has
// SIZE = RANK(SOURCE), and a scalar has rank 0).  A scalar argument had no
// candidate at all, and the fixture that asks about one is a compiler
// conformance test whose point is that the call is legal
// (measured: gap_dg_shape_3's ``shape(n)`` with ``integer :: n``).
template<typename R = f2c_i4, typename T,
         typename = std::enable_if_t<std::is_arithmetic<T>::value>>
inline arr<R, 1> shape(T) {
    return arr<R, 1>(0);
}

// ── RANK(a) — the number of dimensions (F2018 16.9.163) ─────────
// A compile-time fact for every array representation whose rank is part of
// its C++ type, and the descriptor header's own field for the rank-erased
// form an assumed-rank dummy binds (``fortran_array<T, 0>``; see its
// ``rank()``).  The descriptor overload therefore reads ``a.rank()`` rather
// than the template parameter, so one body answers both.
template<typename T, int Rank>
inline int rank(const fortran_array<T, Rank>& a) { return a.rank(); }
template<typename T, int N>
inline int rank(const arr<T, N>&) { return N; }
template<typename T, int N>
inline int rank(const arrs_section<T, N>& a) { return a.section_rank(); }
template<typename T, int Rank>
inline int rank(const ptr_array<T, Rank>& a) { return a.rank(); }

// ── PRODUCT (unified over array_traits<A>) ──────────────────────
template<typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _is_numeric_reduction_elem_v<f2c_elem_t<A>>,
                          int> = 0>
inline auto product(const A& a) {
    using Traits = array_traits<std::decay_t<A>>;
    using T = std::decay_t<f2c_elem_t<A>>;
    T p = reduce_ident_product<T>();
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i) p *= static_cast<T>(d[i]);
            return p;
        }
    }
    for (std::size_t i = 0; i < n; ++i) p *= static_cast<T>(Traits::flat_elem(a, i));
    return p;
}

// ── MAXVAL / MINVAL (unified over array_traits<A>) ──────────────
template<typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && !_is_packed_char_desc_v<A>
                          && _is_ordered_reduction_elem_v<f2c_elem_t<A>>,
                          int> = 0>
inline auto maxval(const A& a) {
    using Traits = array_traits<std::decay_t<A>>;
    using T = std::decay_t<f2c_elem_t<A>>;
    const std::size_t n = Traits::size(a);
    if (n == 0) return reduce_ident_maxval<T>();
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            T m = static_cast<T>(d[0]);
            for (std::size_t i = 1; i < n; ++i) {
                const T v = static_cast<T>(d[i]);
                if (reduce_gt(v, m)) m = v;
            }
            return m;
        }
    }
    T m = static_cast<T>(Traits::flat_elem(a, 0));
    for (std::size_t i = 1; i < n; ++i) {
        const T v = static_cast<T>(Traits::flat_elem(a, i));
        if (reduce_gt(v, m)) m = v;
    }
    return m;
}
template<typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && !_is_packed_char_desc_v<A>
                          && _is_ordered_reduction_elem_v<f2c_elem_t<A>>,
                          int> = 0>
inline auto minval(const A& a) {
    using Traits = array_traits<std::decay_t<A>>;
    using T = std::decay_t<f2c_elem_t<A>>;
    const std::size_t n = Traits::size(a);
    if (n == 0) return reduce_ident_minval<T>();
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            T m = static_cast<T>(d[0]);
            for (std::size_t i = 1; i < n; ++i) {
                const T v = static_cast<T>(d[i]);
                if (reduce_lt(v, m)) m = v;
            }
            return m;
        }
    }
    T m = static_cast<T>(Traits::flat_elem(a, 0));
    for (std::size_t i = 1; i < n; ++i) {
        const T v = static_cast<T>(Traits::flat_elem(a, i));
        if (reduce_lt(v, m)) m = v;
    }
    return m;
}

// ── MAXVAL / MINVAL of a PACKED CHARACTER array ──────────────────
//
// A runtime-length CHARACTER array's element is not a stored object: its
// descriptor's element type is the zero-width marker ``fstring<0>``, which
// says "a CHARACTER of the length the container records" and carries no
// length of its own.  Every descriptor reduction above is typed by that
// element type, so on this one array they accumulate ZERO-WIDTH values and
// the answer is an empty string (measured: gap_dg_deferred_character_37's
// ``res = minval(array)``, which answered LEN 0 where the reference answers
// ``aa``).
//
// The value form of such an array is ``to_arr()`` — the owning dynamic
// strings, which is the ONE element-materialization hook this runtime has
// for a packed CHARACTER array (``_value_elem_t``) — and the arr forms above
// already reduce CHARACTER values correctly.  Each overload below therefore
// states the materialization and delegates; none of them re-implements a
// fold, so the mask, tie and empty-array rules stay the arr forms'.
//
// They are keyed on the ELEMENT TYPE, not on a name or a call site: any
// descriptor whose element is the CHARACTER marker is this array, and no
// other array is.
// The result element type is a DEFAULTED template parameter rather than a
// spelled ``fstring_dyn``: this header is included before
// ``fortran_string.h``, where that class is only forward-declared, so naming
// it in a signature would require it complete here.  A defaulted parameter
// makes the type dependent, and the body is instantiated at the call site,
// where everything is complete — the same device ``ac_char_len`` above uses.
#define F2C_CHAR_DESC_REDUCTION(NAME)                                          \
    template<int Rank, typename D = fstring_dyn>                               \
    inline D NAME(const fortran_array<fstring<0>, Rank>& a)                    \
        { return f2c::NAME(a.to_arr()); }                                      \
    template<int Rank, typename M, typename = mask_like<M>,                    \
             typename D = fstring_dyn>                                         \
    inline D NAME(const fortran_array<fstring<0>, Rank>& a, const M& m)        \
        { return f2c::NAME(a.to_arr(), m); }                                   \
    template<int Rank, typename M,                                             \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0,     \
             typename D = fstring_dyn>                                         \
    inline D NAME(const fortran_array<fstring<0>, Rank>& a, M m)               \
        { return f2c::NAME(a.to_arr(), m); }                                   \
    template<int Rank, typename D = fstring_dyn>                               \
    inline typename reduce_shape<D, Rank>::type NAME(                          \
            const fortran_array<fstring<0>, Rank>& a, int dim)                 \
        { return f2c::NAME(a.to_arr(), dim); }                                 \
    template<int Rank, typename M, typename = mask_like<M>,                    \
             typename D = fstring_dyn>                                         \
    inline typename reduce_shape<D, Rank>::type NAME(                          \
            const fortran_array<fstring<0>, Rank>& a, int dim, const M& m)     \
        { return f2c::NAME(a.to_arr(), dim, m); }                              \
    template<int Rank, typename M,                                             \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0,     \
             typename D = fstring_dyn>                                         \
    inline typename reduce_shape<D, Rank>::type NAME(                          \
            const fortran_array<fstring<0>, Rank>& a, int dim, M m)            \
        { return f2c::NAME(a.to_arr(), dim, m); }

F2C_CHAR_DESC_REDUCTION(maxval)
F2C_CHAR_DESC_REDUCTION(minval)
#undef F2C_CHAR_DESC_REDUCTION

// MAXLOC / MINLOC overloads are unified via F2C_INDEX_REDUCTION_UNIFIED above.

// SHAPE of a POINTER ARRAY: its result length is RANK(a), which for a
// pointer is a property of the ASSOCIATION rather than of the C++ type —
// ``ptr_array<T>`` is ONE type whatever rank it was last bound to
// (``ndim_``), so the answer is read off the object (``extent(d)``), never
// off a compile-time constant.  Answering the flat element count in a
// one-element result gave ``SHAPE(p)`` a rank it does not have
// (measured: gap_dg_bound_6's ``REAL DLA(:,:,:,:)``, whose four-element
// target kept its remaining zeros and tripped the fixture's own check).
// The generic ``_f2c_rank`` forms do not serve this type — its constant is
// 1 — which is why this overload exists at all, and why it must ask the
// object like they do.
template<typename R = f2c_i4, typename T, int Rank>
inline arr<R, 1> shape(const ptr_array<T, Rank>& a) {
    const int N = a.rank() > 0 ? a.rank() : 1;
    arr<R, 1> r(std::array<int, 1>{N});
    for (int d = 0; d < N; ++d) r.data()[d] = static_cast<R>(a.extent(d));
    return r;
}

// ── SIZE ────────────────────────────────────────────────────────
// The count is read through ``array_operand_count`` — the runtime's ONE
// statement of "how many elements does this array value have" — so every
// representation the operand trait admits (container, view, native
// descriptor, and a strided SECTION of one) answers the same question the
// same way.  Spelling ``a.capacity()`` here instead sent a descriptor
// section to the SCALAR overload, which answered 1 (measured:
// gap_dg_maxloc_with_mask_1's ``SIZE(a(1,1,:))`` on a 3-element section).
template<typename R = f2c_i4, typename A, std::enable_if_t<is_f2c_array_v<A>, int> = 0>
inline R size(const A& a, int dim = 0) {
    using Traits = array_traits<std::decay_t<A>>;
    return dim > 0 ? static_cast<R>(Traits::extent(a, dim - 1))
                   : static_cast<R>(Traits::size(a));
}

// ── SIZE of a SCALAR ────────────────────────────────────────────
// F2018 16.9.189: SIZE(ARRAY) is the extent, and a scalar has none — but
// gfortran accepts a scalar as the (non-standard, documented) extension and
// answers 1, which is also the consistent reading of RANK-0 as "one element".
// The generic array form above needs data()/capacity(), so a scalar operand
// had no candidate at all (measured: gap_dg_PR96726's ``SIZE(a)`` on a
// scalar dummy).  Constrained to exactly the types the ARRAY form cannot
// take, so every real array keeps the array answer.
template<typename R = f2c_i4, typename T,
         typename std::enable_if_t<!is_f2c_array_v<T>, int> = 0>
inline R size(const T&, int dim = 0) {
    return dim <= 1 ? R(1) : R(0);
}

// ── NORM2 / IALL / IANY / IPARITY — the ARRAY REDUCTIONS ─────────
//
// These four FOLD ARRAY — minus the elements MASK rejects — into ONE value
// (F2018 16.9.87 / 16.9.90 / 16.9.116 / 16.9.136).  With DIM absent (or on a
// rank-1 array with DIM present) the result is a scalar of the ARRAY's
// element type; reducing dimension `dim` of a rank-N array gives rank N-1.
//
// They are REDUCTIONS, not elementals, and that is why neither elemental
// route can serve them: ELEMENTAL_ARRAY_DIRECT and ELEMENTAL_ARRAY_IMPLIED_DO
// each answer ELEMENT BY ELEMENT, so routing these through either would be a
// WRONG ANSWER rather than an absent one — a generator where the standard
// requires a fold.  SUM/PRODUCT/MAXVAL are the precedent followed here: one
// runtime call per form, the body owning the reduction, with DIM arriving
// positionally as the int the lowering emits (``f2c::sum(a, 1)``).
//
// The argument order these overloads serve is the STANDARD's: IALL(ARRAY[,
// DIM][, MASK]) (F2018 16.9.116), so a second argument of LOGICAL kind can
// only be the MASK — DIM is INTEGER — and the masked forms are separate
// overloads rather than a flag.
//
// NOT served: a keyword call whose WRITTEN order differs from that positional
// order.  The lowering emits arguments in the order the source wrote them
// (measured: ``iall(dim=1, mask=[.true.,.true.], array=[35,-74])`` becomes
// ``f2c::iall(1, {true,true}, {35,-74})``).  That is a question about the
// call's arguments — the authority is the intrinsic's positional order, not
// the caller's spelling — so it is not answered by adding a reversed
// overload here, which would be a proxy for the reordering rather than the
// reordering.

// The fold and its IDENTITY, both stated on the UNSIGNED type of the
// element's width, because bit operations are what the standard names.  It is
// also what makes IALL's identity ``-1`` (all bits set) instead of a signed
// special case: IALL over an array whose MASK is everywhere false — or over a
// zero-length array — is -1, while IANY and IPARITY are 0 (measured via
// gfortran on iall_masked.f90, whose first two checks are exactly that).
enum class bit_fold { all, any, parity };

template<bit_fold F, typename T>
inline T bit_fold_ident() {
    using U = typename std::make_unsigned<T>::type;
    return static_cast<T>(F == bit_fold::all ? static_cast<U>(~U(0))
                                             : static_cast<U>(0));
}

template<bit_fold F, typename T>
inline T bit_fold_apply(T acc, T v) {
    using U = typename std::make_unsigned<T>::type;
    const U x = static_cast<U>(acc);
    const U y = static_cast<U>(v);
    return static_cast<T>(F == bit_fold::all ? static_cast<U>(x & y)
                        : F == bit_fold::any ? static_cast<U>(x | y)
                                             : static_cast<U>(x ^ y));
}

template<typename T>
inline constexpr bool _is_bit_reduction_elem_v =
    std::is_integral_v<std::decay_t<T>> && !std::is_same_v<std::decay_t<T>, bool>;

// Every element, in array-element order (unified over array_traits<A>).
template<bit_fold F, typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_bit_reduction_elem_v<f2c_elem_t<A>>,
                          int> = 0>
inline auto bit_fold_all(const A& a) {
    using Traits = array_traits<std::decay_t<A>>;
    using T = std::decay_t<f2c_elem_t<A>>;
    T acc = bit_fold_ident<F, T>();
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i)
                acc = bit_fold_apply<F>(acc, static_cast<T>(d[i]));
            return acc;
        }
    }
    for (std::size_t i = 0; i < n; ++i)
        acc = bit_fold_apply<F>(acc, static_cast<T>(Traits::flat_elem(a, i)));
    return acc;
}

// Every MASK-selected element (unified over array_traits<A>).
template<bit_fold F, typename A, typename Am,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_bit_reduction_elem_v<f2c_elem_t<A>>
                          && (is_f2c_array_v<Am> || is_mask_array_v<Am>),
                          int> = 0>
inline auto bit_fold_masked(const A& a, const Am& mask) {
    using Traits = array_traits<std::decay_t<A>>;
    using T = std::decay_t<f2c_elem_t<A>>;
    T acc = bit_fold_ident<F, T>();
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i)
                if (mask_at(mask, static_cast<int>(i)))
                    acc = bit_fold_apply<F>(acc, static_cast<T>(d[i]));
            return acc;
        }
    }
    for (std::size_t i = 0; i < n; ++i)
        if (mask_at(mask, static_cast<int>(i)))
            acc = bit_fold_apply<F>(acc, static_cast<T>(Traits::flat_elem(a, i)));
    return acc;
}

template<bit_fold F, typename A, typename M,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_bit_reduction_elem_v<f2c_elem_t<A>>
                          && is_scalar_mask<M>::value,
                          int> = 0>
inline auto bit_fold_masked_scalar(const A& a, M m) {
    using T = std::decay_t<f2c_elem_t<A>>;
    if (!static_cast<bool>(m)) return bit_fold_ident<F, T>();
    return bit_fold_all<F>(a);
}

// Unified IALL / IANY / IPARITY over ``array_traits<A>`` and ``reduce_dim``.
#define F2C_BIT_REDUCTION(NAME, FOLD)                                         \
    template<typename A,                                                      \
             std::enable_if_t<is_f2c_array_v<A>                               \
                              && _f2c_traits_has_flat_elem<A>::value          \
                              && _is_bit_reduction_elem_v<f2c_elem_t<A>>,     \
                              int> = 0>                                       \
    inline auto NAME(const A& a) { return bit_fold_all<FOLD>(a); }            \
    template<typename A, typename Am,                                         \
             std::enable_if_t<is_f2c_array_v<A>                               \
                              && _f2c_traits_has_flat_elem<A>::value          \
                              && _is_bit_reduction_elem_v<f2c_elem_t<A>>      \
                              && (is_f2c_array_v<Am> || is_mask_array_v<Am>), \
                              int> = 0>                                       \
    inline auto NAME(const A& a, const Am& mask)                              \
        { return bit_fold_masked<FOLD>(a, mask); }                            \
    template<typename A, typename M,                                          \
             std::enable_if_t<is_f2c_array_v<A>                               \
                              && _f2c_traits_has_flat_elem<A>::value          \
                              && _is_bit_reduction_elem_v<f2c_elem_t<A>>      \
                              && is_scalar_mask<M>::value, int> = 0>          \
    inline auto NAME(const A& a, M m)                                         \
        { return bit_fold_masked_scalar<FOLD>(a, m); }                        \
    template<typename A,                                                      \
             std::enable_if_t<is_f2c_array_v<A>                               \
                              && _f2c_traits_has_flat_elem<A>::value          \
                              && _is_bit_reduction_elem_v<f2c_elem_t<A>>      \
                              && (f2c_result_rank_v<A> >= 1), int> = 0>       \
    inline auto NAME(const A& a, int dim) {                                   \
        using T = std::decay_t<f2c_elem_t<A>>;                                \
        return reduce_dim<T>(                                                 \
            a, dim, bit_fold_ident<FOLD, T>(),                                \
            [](T acc, const auto& v, int) {                                   \
                return bit_fold_apply<FOLD>(acc, static_cast<T>(v)); },       \
            [](T acc) { return acc; },                                        \
            [](int) { return true; });                                        \
    }                                                                         \
    template<typename A, typename M,                                          \
             std::enable_if_t<is_f2c_array_v<A>                               \
                              && _f2c_traits_has_flat_elem<A>::value          \
                              && _is_bit_reduction_elem_v<f2c_elem_t<A>>      \
                              && (f2c_result_rank_v<A> >= 1)                  \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),   \
                              int> = 0>                                       \
    inline auto NAME(const A& a, int dim, const M& m) {                       \
        using T = std::decay_t<f2c_elem_t<A>>;                                \
        return reduce_dim<T>(                                                 \
            a, dim, bit_fold_ident<FOLD, T>(),                                \
            [](T acc, const auto& v, int) {                                   \
                return bit_fold_apply<FOLD>(acc, static_cast<T>(v)); },       \
            [](T acc) { return acc; },                                        \
            [&m](int i) { return mask_at(m, i); });                           \
    }                                                                         \
    template<typename A, typename M,                                          \
             std::enable_if_t<is_f2c_array_v<A>                               \
                              && _f2c_traits_has_flat_elem<A>::value          \
                              && _is_bit_reduction_elem_v<f2c_elem_t<A>>      \
                              && (f2c_result_rank_v<A> >= 1)                  \
                              && is_scalar_mask<M>::value, int> = 0>          \
    inline auto NAME(const A& a, int dim, M m) {                              \
        using T = std::decay_t<f2c_elem_t<A>>;                                \
        const bool s = static_cast<bool>(m);                                  \
        return reduce_dim<T>(                                                 \
            a, dim, bit_fold_ident<FOLD, T>(),                                \
            [](T acc, const auto& v, int) {                                   \
                return bit_fold_apply<FOLD>(acc, static_cast<T>(v)); },       \
            [](T acc) { return acc; },                                        \
            [s](int) { return s; });                                          \
    }                                                                         \
    template<typename A,                                                      \
             std::enable_if_t<is_f2c_array_v<A>                               \
                              && _is_bit_reduction_elem_v<f2c_elem_t<A>>      \
                              && (f2c_result_rank_v<A> == dynamic_rank),      \
                              int> = 0>                                       \
    auto NAME(const A&, int) = delete;                                        \
    template<typename A, typename M,                                          \
             std::enable_if_t<is_f2c_array_v<A>                               \
                              && _is_bit_reduction_elem_v<f2c_elem_t<A>>      \
                              && (f2c_result_rank_v<A> == dynamic_rank)       \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),   \
                              int> = 0>                                       \
    auto NAME(const A&, int, const M&) = delete;                              \
    template<typename A, typename M,                                          \
             std::enable_if_t<is_f2c_array_v<A>                               \
                              && _is_bit_reduction_elem_v<f2c_elem_t<A>>      \
                              && (f2c_result_rank_v<A> == dynamic_rank)       \
                              && is_scalar_mask<M>::value, int> = 0>          \
    auto NAME(const A&, int, M) = delete;

F2C_BIT_REDUCTION(iall,    bit_fold::all)
F2C_BIT_REDUCTION(iany,    bit_fold::any)
F2C_BIT_REDUCTION(iparity, bit_fold::parity)
#undef F2C_BIT_REDUCTION

#define F2C_BIT_REDUCTION_LIST(NAME, FOLD)                                    \
    template<typename T>                                                      \
    inline T NAME(std::initializer_list<T> a)                                 \
        { arr<T, 1> v(a); return bit_fold_all<FOLD>(v); }                     \
    template<typename T>                                                      \
    inline T NAME(std::initializer_list<T> a, int dim)                        \
        { arr<T, 1> v(a); return NAME(v, dim); }

F2C_BIT_REDUCTION_LIST(iall,    bit_fold::all)
F2C_BIT_REDUCTION_LIST(iany,    bit_fold::any)
F2C_BIT_REDUCTION_LIST(iparity, bit_fold::parity)
#undef F2C_BIT_REDUCTION_LIST

// ── NORM2(ARRAY) — Euclidean norm of an array ───────────────────
// F2018 16.9.136: SQRT(SUM(ARRAY**2)), but "computed without unnecessary
// overflow or underflow" — a naive sum of squares overflows to INF for an
// array whose entries are merely large, so the scale factor below is the
// standard's requirement and not an optimisation.  The accumulation stays at
// the ARRAY's element type: gfortran answers 3.1622776985168457E+00 for ten
// 1.0 real(4) values and 3.1622776601683795E+00 for real(8), so the two
// widths really are different computations and one shared double body would
// print the wrong answer for the narrow one.
// F2018 16.9.142 Case (i): the result is SCALAR of the same type as X and
// the generalized L2 norm of X, whatever X's rank — written "NORM2(X)",
// with DIM absent, there is no rank restriction on the argument.  The walk
// therefore goes through the runtime's one pair for reading any array
// representation (``array_operand_count`` / ``array_operand_at``), not
// ``data()``/``capacity()``: the latter excludes the native descriptor
// (``fortran_array``, the shape an assumed-shape rank-2 dummy like
// ``real :: g(:, :)`` is emitted as), which ``data`` as a FIELD and addresses
// its elements through ``flat_elem`` — measured as "no matching function
// for call to norm2(f2c::array<f2c_r4, 2, f2c::abi>&)".
// ── NORM2 (unified over array_traits<A>) ────────────────────────
template<typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && std::is_floating_point_v<f2c_elem_t<A>>,
                          int> = 0>
inline auto norm2(const A& a) {
    using Traits = array_traits<std::decay_t<A>>;
    using T = std::decay_t<f2c_elem_t<A>>;
    const std::size_t n = Traits::size(a);
    T scale = T(0);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            // Fast single-pass sum-of-squares (0 divisions) when result stays
            // strictly inside the safe IEEE-754 non-underflow/non-overflow band;
            // zero, subnormal, huge, Inf, and NaN fall through to scaled 2-pass.
            T s_fast = T(0);
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC unroll 4
#elif defined(__clang__)
#pragma unroll 4
#endif
            for (std::size_t i = 0; i < n; ++i) {
                const T v = static_cast<T>(d[i]);
                s_fast += v * v;
            }
            constexpr T min_safe = sizeof(T) >= 8 ? static_cast<T>(1e-290) : static_cast<T>(1e-30);
            constexpr T max_safe = sizeof(T) >= 8 ? static_cast<T>(1e290) : static_cast<T>(1e30);
            if (__builtin_expect(s_fast > min_safe && s_fast < max_safe, 1)) {
                return static_cast<T>(std::sqrt(s_fast));
            }
            for (std::size_t i = 0; i < n; ++i) {
                const T v = std::abs(static_cast<T>(d[i]));
                if (v > scale || std::isnan(v)) scale = v;
            }
            if (scale == T(0) || std::isinf(scale) || std::isnan(scale)) return scale;
            T s = T(0);
            for (std::size_t i = 0; i < n; ++i) {
                const T q = static_cast<T>(d[i]) / scale;
                s += q * q;
            }
            return static_cast<T>(scale * std::sqrt(s));
        }
    }
    for (std::size_t i = 0; i < n; ++i) {
        const T v = std::abs(static_cast<T>(Traits::flat_elem(a, i)));
        if (v > scale || std::isnan(v)) scale = v;
    }
    if (scale == T(0) || std::isinf(scale) || std::isnan(scale)) return scale;
    T s = T(0);
    for (std::size_t i = 0; i < n; ++i) {
        const T q = static_cast<T>(Traits::flat_elem(a, i)) / scale;
        s += q * q;
    }
    return static_cast<T>(scale * std::sqrt(s));
}

template<typename T, std::enable_if_t<std::is_floating_point_v<T>, int> = 0>
inline T norm2(std::initializer_list<T> a) {
    arr<T, 1> v(a);
    return norm2(v);
}

template<typename T>
struct norm2_acc {
    T scale{};
    T sum{};
};
template<typename T>
inline norm2_acc<T> norm2_step(norm2_acc<T> a, T v, int) {
    const T av = std::abs(v);
    if (av == T(0)) return a;
    if (a.scale < av) {
        const T q = (a.scale == T(0)) ? T(0) : a.scale / av;
        a.sum = a.sum * q * q + T(1);
        a.scale = av;
    } else {
        const T q = av / a.scale;
        a.sum += q * q;
    }
    return a;
}
template<typename T>
inline T norm2_finish(norm2_acc<T> a) {
    return a.scale == T(0) ? T(0)
                           : static_cast<T>(a.scale * std::sqrt(a.sum));
}

template<typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && std::is_floating_point_v<f2c_elem_t<A>>
                          && (f2c_result_rank_v<A> >= 1),
                          int> = 0>
inline auto norm2(const A& a, int dim) {
    using T = std::decay_t<f2c_elem_t<A>>;
    return reduce_dim<T>(a, dim, norm2_acc<T>{},
                         [](norm2_acc<T> x, const auto& v, int i) {
                             return norm2_step<T>(x, static_cast<T>(v), i); },
                         [](norm2_acc<T> x) { return norm2_finish<T>(x); },
                         [](int) { return true; });
}

// Rank-erased DIM guard (Probe A P0 gate)
template<typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && std::is_floating_point_v<f2c_elem_t<A>>
                          && (f2c_result_rank_v<A> == dynamic_rank),
                          int> = 0>
auto norm2(const A&, int) = delete;

// ── DOT_PRODUCT ─────────────────────────────────────────────────
inline f2c_c8 _dot_lhs(f2c_c8 v) { return {v.r, -v.i}; }
inline f2c_c16 _dot_lhs(f2c_c16 v) { return {v.r, -v.i}; }
template<typename T> inline T _dot_lhs(T v) { return v; }

// ── DOT_PRODUCT (unified over array_traits<A>, array_traits<B>) ──
template<typename A, typename Elem, typename = void>
struct _has_linear_span_1d : std::false_type {};
template<typename A, typename Elem>
struct _has_linear_span_1d<
    A, Elem,
    std::void_t<decltype(std::declval<const A&>()._linear_span(
        std::declval<const Elem*&>(),
        std::declval<std::ptrdiff_t&>(),
        std::declval<int&>()))>> : std::true_type {};

template<typename A, typename Elem>
__attribute__((always_inline)) inline bool
_try_linear_span_1d(const A& a, const Elem*& ptr, std::ptrdiff_t& stride) {
    using D = std::decay_t<A>;
    using Traits = array_traits<D>;
    if constexpr (_has_linear_span_1d<D, Elem>::value) {
        int cnt = 0;
        return a._linear_span(ptr, stride, cnt);
    } else if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            ptr = Traits::data(a);
            stride = 1;
            return true;
        }
        return false;
    } else {
        return false;
    }
}

template<typename A, typename B>
using _dot_slow_arg_t = std::conditional_t<
    std::is_trivially_copyable_v<std::decay_t<A>> && (sizeof(std::decay_t<A>) <= 128),
    std::decay_t<A>,
    const A&>;

template<typename A, typename B>
__attribute__((noinline)) inline auto
_dot_product_slow(_dot_slow_arg_t<A, B> a, _dot_slow_arg_t<B, A> b, std::size_t n) {
    using TraitsA = array_traits<std::decay_t<A>>;
    using TraitsB = array_traits<std::decay_t<B>>;
    using TA = std::decay_t<f2c_elem_t<A>>;
    using TB = std::decay_t<f2c_elem_t<B>>;
    if constexpr (is_logical_elem<TA>::value) {
        for (std::size_t i = 0; i < n; ++i)
            if (static_cast<bool>(TraitsA::flat_elem(a, i))
                    && static_cast<bool>(TraitsB::flat_elem(b, i)))
                return TA(F2C_LOGICAL_TRUE_4);
        return TA(0);
    } else {
        using T = decltype(TA(0) * TB(0));
        T s = T(0);
        for (std::size_t i = 0; i < n; ++i)
            s += _dot_lhs(static_cast<TA>(TraitsA::flat_elem(a, i)))
                 * static_cast<TB>(TraitsB::flat_elem(b, i));
        return s;
    }
}

template<typename A, typename B,
         std::enable_if_t<
             is_f2c_array_v<A> && is_f2c_array_v<B>
             && _f2c_traits_has_flat_elem<A>::value
             && _f2c_traits_has_flat_elem<B>::value
             && ((is_logical_elem<std::decay_t<f2c_elem_t<A>>>::value
                  && is_logical_elem<std::decay_t<f2c_elem_t<B>>>::value)
                 || (_is_numeric_reduction_elem_v<f2c_elem_t<A>>
                     && _is_numeric_reduction_elem_v<f2c_elem_t<B>>)),
             int> = 0>
__attribute__((always_inline)) inline auto dot_product(const A& a, const B& b) {
    using TraitsA = array_traits<std::decay_t<A>>;
    using TraitsB = array_traits<std::decay_t<B>>;
    using TA = std::decay_t<f2c_elem_t<A>>;
    using TB = std::decay_t<f2c_elem_t<B>>;
    const std::size_t na = TraitsA::size(a);
    const std::size_t nb = TraitsB::size(b);
    const std::size_t n = na < nb ? na : nb;
    const TA* pa = nullptr;
    const TB* pb = nullptr;
    std::ptrdiff_t sa = 1, sb = 1;
    if (_try_linear_span_1d(a, pa, sa) && _try_linear_span_1d(b, pb, sb)) {
        if constexpr (is_logical_elem<TA>::value) {
            if (sa == 1 && sb == 1) {
                for (std::size_t i = 0; i < n; ++i)
                    if (static_cast<bool>(pa[i]) && static_cast<bool>(pb[i]))
                        return TA(F2C_LOGICAL_TRUE_4);
                return TA(0);
            }
            for (std::size_t i = 0; i < n; ++i)
                if (static_cast<bool>(pa[static_cast<std::ptrdiff_t>(i) * sa])
                        && static_cast<bool>(pb[static_cast<std::ptrdiff_t>(i) * sb]))
                    return TA(F2C_LOGICAL_TRUE_4);
            return TA(0);
        } else {
            using T = decltype(TA(0) * TB(0));
            T s = T(0);
            if (sa == 1 && sb == 1) {
                for (std::size_t i = 0; i < n; ++i)
                    s += _dot_lhs(static_cast<TA>(pa[i])) * static_cast<TB>(pb[i]);
                return s;
            }
            for (std::size_t i = 0; i < n; ++i)
                s += _dot_lhs(static_cast<TA>(pa[static_cast<std::ptrdiff_t>(i) * sa]))
                     * static_cast<TB>(pb[static_cast<std::ptrdiff_t>(i) * sb]);
            return s;
        }
    }
    return _dot_product_slow<A, B>(a, b, n);
}

// ── MATMUL ──────────────────────────────────────────────────────
// Fortran's MATMUL is generic over INTEGER, REAL, COMPLEX and LOGICAL
// element types (gfortran accepts all four; CHARACTER and derived types are
// rejected).  BLAS implements exactly four of those kinds — s/d/c/z — so the
// dispatch is by element type:
//
//   f2c_r4/f2c_r8/f2c_c8/f2c_c16  ->  cblas_sgemm/dgemm/cgemm/zgemm
//   everything else              ->  the portable loop below
//
// CBLAS rather than the Fortran entry points on purpose.  A corpus that ships
// its own BLAS defines `dgemm_` (MYSTRAN and LAPACK both compile the netlib
// reference into their binaries), and a definition in an object file always
// wins the link over one in a library — silently, with no diagnostic.  The
// CBLAS names are a different symbol namespace and no corpus builds CBLAS
// (`cblas_dgemm` is defined nowhere in any of the three), so the call can only
// resolve to the BLAS we link.  CBLAS is also a C ABI: by-value ints and enum
// constants instead of Fortran's by-reference args and hidden character
// lengths.  Prototypes are declared here rather than by including cblas.h, so
// the runtime stays header-only and needs no -I for the BLAS.
//
// The BLAS is an OPTIONAL link dependency.  Nothing under f2c::matmul is
// ODR-used unless generated code actually calls MATMUL, so a build whose
// sources never mention it does not link the BLAS at all (measured: NASTRAN
// and LAPACK emit zero matmul/transpose calls; MYSTRAN emits nine).

#if defined(F2C_NO_BLAS)
// A build that has no BLAS at all: every element type takes the portable
// kernel.  Same results, lower throughput; nothing else changes.
#define F2C_HAS_CBLAS 0
#else
#define F2C_HAS_CBLAS 1
extern "C" {
// CBLAS_LAYOUT / CBLAS_TRANSPOSE values from the CBLAS standard, not from a
// header: CblasColMajor == 102, CblasNoTrans == 111.  Declared for C++ so the
// names are not mangled (without the extern "C" the call fails to LINK, with
// undefined references to cblas_dgemm(int,int,...) — which is how this was
// found, and is at least a loud failure rather than the silent netlib trap).
//
// CBLAS_INT is `int` in the reference interface.  An ILP64 build renames its
// entry points (`cblas_dgemm64_`) rather than changing this one's width, and
// neither OpenBLAS build here exports the 64-bit spelling, so `int` is right;
// `openblas_get_config()` reporting no USE64BITINT is the check for that.
void cblas_sgemm(int, int, int, int, int, int, float, const float*, int,
                 const float*, int, float, float*, int);
void cblas_dgemm(int, int, int, int, int, int, double, const double*, int,
                 const double*, int, double, double*, int);
void cblas_cgemm(int, int, int, int, int, int, const void*, const void*, int,
                 const void*, int, const void*, void*, int);
void cblas_zgemm(int, int, int, int, int, int, const void*, const void*, int,
                 const void*, int, const void*, void*, int);
}
#endif

// ── The two element operations a matrix product is built from ──
// F2018 16.9.110 gives MATMUL a definition per element type, and for LOGICAL
// the product is ``.AND.`` and the sum is ``.OR.`` (there is no LOGICAL
// MULTIPLY, so ``*``/``+`` are not available at all).  Every kernel in this
// file builds its result out of these two operations, so the rule is stated
// once and no kernel can be right for one element type and wrong for another.
//
// The default is ARITHMETIC: ``is_logical_elem<T>`` cannot answer for the
// LOGICAL kinds whose storage aliases an INTEGER (``f2c_l1`` IS ``f2c_i1``),
// so asking it turned every INTEGER*1/INTEGER*2 MATMUL into a boolean product
// — ``matmul(a,a)`` on ``integer(kind=1) :: a(2,2)`` answered 1 where gfortran
// answers 7 (measured: gap_dg_intrinsic_intkinds_1, STOP 5).  The Fortran
// DECLARATION is the authority, the lowering knows it, and it states a
// LOGICAL MATMUL by calling ``matmul_logical`` (below).
template<typename T, bool = false>
struct _mm_ops {
    static T mul(const T& a, const T& b) { return a * b; }
    static T add(const T& a, const T& b) { return a + b; }
};
template<typename T>
struct _mm_ops<T, true> {
    // ``T(true)`` / ``T(0)``, never a literal: a LOGICAL's canonical TRUE is
    // the TARGET COMPILER's pattern (1 for gfortran, -1 for ifort), and
    // these values cross the ABI.
    static T mul(const T& a, const T& b) {
        return (static_cast<bool>(a) && static_cast<bool>(b)) ? T(true) : T(0);
    }
    static T add(const T& a, const T& b) {
        return (static_cast<bool>(a) || static_cast<bool>(b)) ? T(true) : T(0);
    }
};

// ── The portable kernel: C(m,n) = A(m,k) * B(k,n), all column-major ──
// This is the fallback for the element types BLAS does not cover (INTEGER,
// LOGICAL, REAL*16, COMPLEX*32), and the only kernel when F2C_NO_BLAS is
// defined.  A plain ikj triple loop: it walks both operands and the
// destination by their contiguous index, so it needs no blocking to be
// memory-friendly, and it is trivially correct for element types that have
// only * and + — or, for LOGICAL, only ``.AND.`` and ``.OR.`` (_mm_ops).
//
// ``LOGICAL`` is a TEMPLATE argument, not the defaulted one, because the
// type cannot always answer it: ``f2c_l1``/``f2c_l2`` ARE ``f2c_i1``/``f2c_i2``
// (the aliased LOGICAL kinds), so ``is_logical_elem<int8_t>`` is true for an
// INTEGER*1 array too and the defaulted ops turned every INTEGER*1 MATMUL into
// a boolean product — ``matmul(a,a)`` on ``integer(kind=1) :: a(2,2)`` answered
// 1 where gfortran answers 7 (measured: gap_dg_intrinsic_intkinds_1, STOP 5).
// The caller that KNOWS the semantic type states it (``matmul_logical``).
template<typename T, bool LOGICAL = false>
__attribute__((noinline))
inline void _mm_portable_large(T* __restrict c, const T* __restrict a,
                               const T* __restrict b, int m, int k, int n) {
    using O = _mm_ops<T, LOGICAL>;
    for (int i = 0; i < m * n; ++i) c[i] = T(0);
    for (int l = 0; l < k; ++l) {
        const T* __restrict ap = a + (size_t)l * m;
        for (int j = 0; j < n; ++j) {
            const T bv = b[(size_t)l + (size_t)j * k];
            T* __restrict cp = c + (size_t)j * m;
            for (int i = 0; i < m; ++i)
                cp[i] = O::add(cp[i], O::mul(ap[i], bv));
        }
    }
}

template<int M, int K, int N, typename T>
inline void _mm_fixed(T* __restrict c, const T* __restrict a,
                      const T* __restrict b) {
    for (int j = 0; j < N; ++j) {
        const T* __restrict bp = b + j * K;
        T* __restrict cp = c + j * M;
        for (int i = 0; i < M; ++i) {
            T s = a[i] * bp[0];
            for (int l = 1; l < K; ++l)
                s += a[i + l * M] * bp[l];
            cp[i] = s;
        }
    }
}

template<typename T, bool LOGICAL = false>
inline void _mm_portable(T* __restrict c, const T* __restrict a,
                         const T* __restrict b, int m, int k, int n) {
    if constexpr (!LOGICAL && std::is_floating_point_v<T>) {
        if (m == 6 && k == 6 && n == 6) { _mm_fixed<6, 6, 6>(c, a, b); return; }
        if (m == 4 && k == 4 && n == 4) { _mm_fixed<4, 4, 4>(c, a, b); return; }
        if (m == 3 && k == 3 && n == 3) { _mm_fixed<3, 3, 3>(c, a, b); return; }
        if (m == 2 && k == 2 && n == 2) { _mm_fixed<2, 2, 2>(c, a, b); return; }
        if (m > 0 && k > 0 && n > 0 && m <= 16 && k <= 16 && n <= 16) {
            int j = 0;
            for (; j + 2 <= n; j += 2) {
                const T* __restrict bp0 = b + static_cast<size_t>(j) * k;
                const T* __restrict bp1 = bp0 + k;
                T* __restrict cp0 = c + static_cast<size_t>(j) * m;
                T* __restrict cp1 = cp0 + m;
                int i = 0;
                for (; i + 4 <= m; i += 4) {
                    T c00 = T(0), c10 = T(0), c20 = T(0), c30 = T(0);
                    T c01 = T(0), c11 = T(0), c21 = T(0), c31 = T(0);
                    for (int l = 0; l < k; ++l) {
                        const T b0 = bp0[l];
                        const T b1 = bp1[l];
                        const T* __restrict ap = a + static_cast<size_t>(l) * m + i;
                        const T a0 = ap[0], a1 = ap[1], a2 = ap[2], a3 = ap[3];
                        c00 += a0 * b0; c10 += a1 * b0; c20 += a2 * b0; c30 += a3 * b0;
                        c01 += a0 * b1; c11 += a1 * b1; c21 += a2 * b1; c31 += a3 * b1;
                    }
                    cp0[i] = c00; cp0[i + 1] = c10; cp0[i + 2] = c20; cp0[i + 3] = c30;
                    cp1[i] = c01; cp1[i + 1] = c11; cp1[i + 2] = c21; cp1[i + 3] = c31;
                }
                for (; i < m; ++i) {
                    T s0 = T(0), s1 = T(0);
                    for (int l = 0; l < k; ++l) {
                        const T av = a[i + static_cast<size_t>(l) * m];
                        s0 += av * bp0[l];
                        s1 += av * bp1[l];
                    }
                    cp0[i] = s0;
                    cp1[i] = s1;
                }
            }
            for (; j < n; ++j) {
                const T* __restrict bp = b + static_cast<size_t>(j) * k;
                T* __restrict cp = c + static_cast<size_t>(j) * m;
                int i = 0;
                for (; i + 4 <= m; i += 4) {
                    T c0 = T(0), c1 = T(0), c2 = T(0), c3 = T(0);
                    for (int l = 0; l < k; ++l) {
                        const T bv = bp[l];
                        const T* __restrict ap = a + static_cast<size_t>(l) * m + i;
                        c0 += ap[0] * bv;
                        c1 += ap[1] * bv;
                        c2 += ap[2] * bv;
                        c3 += ap[3] * bv;
                    }
                    cp[i] = c0;
                    cp[i + 1] = c1;
                    cp[i + 2] = c2;
                    cp[i + 3] = c3;
                }
                for (; i < m; ++i) {
                    T s = T(0);
                    for (int l = 0; l < k; ++l)
                        s += a[i + static_cast<size_t>(l) * m] * bp[l];
                    cp[i] = s;
                }
            }
            return;
        }
    }
    _mm_portable_large<T, LOGICAL>(c, a, b, m, k, n);
}

#if F2C_HAS_CBLAS
// The four BLAS-covered kinds.  Each maps straight onto its CBLAS entry
// point; the COMPLEX structs are two like-typed members in standard layout,
// so their address is the address of the interleaved real/imaginary pair the
// CBLAS interface expects (asserted below).
inline void _mm_blas(float* c, const float* a, const float* b, int m, int k, int n) {
    cblas_sgemm(102, 111, 111, m, n, k, 1.0f, a, m, b, k, 0.0f, c, m);
}
inline void _mm_blas(double* c, const double* a, const double* b, int m, int k, int n) {
    cblas_dgemm(102, 111, 111, m, n, k, 1.0, a, m, b, k, 0.0, c, m);
}
inline void _mm_blas(f2c_c8* c, const f2c_c8* a, const f2c_c8* b, int m, int k, int n) {
    const f2c_r4 one = 1.0f, zero = 0.0f;
    cblas_cgemm(102, 111, 111, m, n, k, &one, a, m, b, k, &zero, c, m);
}
inline void _mm_blas(f2c_c16* c, const f2c_c16* a, const f2c_c16* b, int m, int k, int n) {
    const f2c_r8 one = 1.0, zero = 0.0;
    cblas_zgemm(102, 111, 111, m, n, k, &one, a, m, b, k, &zero, c, m);
}
#endif

// The dispatch: the generic form takes the portable kernel, and the four
// BLAS-covered kinds have an exact-match overload that takes the BLAS one.
// Overload resolution — not a `if constexpr` on the element type — because
// the kernel is selected on the POINTER type, which is what the call has.
template<typename T>
inline void _mm_kernel(T* c, const T* a, const T* b, int m, int k, int n) {
    _mm_portable(c, a, b, m, k, n);
}
#if F2C_HAS_CBLAS
inline void _mm_kernel(float* c, const float* a, const float* b, int m, int k, int n) {
    _mm_blas(c, a, b, m, k, n);
}
inline void _mm_kernel(double* c, const double* a, const double* b, int m, int k, int n) {
    _mm_blas(c, a, b, m, k, n);
}
inline void _mm_kernel(f2c_c8* c, const f2c_c8* a, const f2c_c8* b, int m, int k, int n) {
    _mm_blas(c, a, b, m, k, n);
}
inline void _mm_kernel(f2c_c16* c, const f2c_c16* a, const f2c_c16* b, int m, int k, int n) {
    _mm_blas(c, a, b, m, k, n);
}
// The COMPLEX structs must be usable as the interleaved pair CBLAS reads and
// writes.  If a member is ever added to either, matmul would silently read
// the padding as data — so the layout is asserted here, not assumed.
static_assert(sizeof(f2c_c8) == 2 * sizeof(f2c_r4) &&
              offsetof(f2c_c8, i) == sizeof(f2c_r4),
              "f2c_c8 must stay an interleaved COMPLEX*8 for cblas_cgemm");
static_assert(sizeof(f2c_c16) == 2 * sizeof(f2c_r8) &&
              offsetof(f2c_c16, i) == sizeof(f2c_r8),
              "f2c_c16 must stay an interleaved COMPLEX*16 for cblas_zgemm");
#endif

// C(m,n) = A(m,k) * B(k,n).  Column-major, 1-based bounds restored on the
// result; the operand bounds do not enter the product (a section's own lower
// bound is baked into the pointer the caller passes).
template<typename T>
__attribute__((always_inline)) inline arr<T, 2> _matmul_2d(const arr<T, 2>& a, const arr<T, 2>& b) {
    const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
    arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
    if constexpr (std::is_floating_point_v<T>) {
        if (m == 3 && k == 3 && n == 3) {
            _mm_fixed<3, 3, 3>(r._data.data(), a.data(), b.data());
            return r;
        }
        if (m == 6 && k == 6 && n == 6) {
            _mm_fixed<6, 6, 6>(r._data.data(), a.data(), b.data());
            return r;
        }
    }
    _mm_kernel(r._data.data(), a.data(), b.data(), m, k, n);
    return r;
}

// Fortran MATMUL(matrix, vector) -> vector: A(m,n) * x(n) = y(m).
template<typename T>
__attribute__((always_inline)) inline arr<T, 1> _matmul_mv(const arr<T, 2>& a, const arr<T, 1>& b) {
    const int m = a.extent(0), n = a.extent(1);
    arr<T, 1> r(typename arr<T, 1>::_uninit_tag{}, std::array<int, 1>{m});
    if constexpr (std::is_floating_point_v<T>) {
        if (m > 0 && n > 0 && m <= 6 && n <= 6) {
            T* __restrict rp = r._data.data();
            const T* __restrict ap = a.data();
            const T* __restrict bp = b.data();
            for (int i = 0; i < m; ++i) {
                T s = ap[i] * bp[0];
                for (int l = 1; l < n; ++l)
                    s += ap[i + static_cast<size_t>(l) * m] * bp[l];
                rp[i] = s;
            }
            return r;
        }
    }
    // A * x is A * (x as an n x 1 matrix); the destination is m x 1, so the
    // same column-major kernel serves it with no copy of either operand.
    _mm_kernel(r._data.data(), a.data(), b.data(), m, n, 1);
    return r;
}

// Fortran MATMUL(vector, matrix) -> vector: x(1,n) * A(n,m) = y(m).
// y(j) = sum_i x(i) * A(i,j).  This is A transposed times x, which the
// column-major kernel cannot express directly (it computes A*B, not Aᵀ*B), so
// the dot product is written out: it walks A by column, which is A's
// contiguous direction.
template<typename T>
__attribute__((always_inline)) inline arr<T, 1> _matmul_vm(const arr<T, 1>& a, const arr<T, 2>& b) {
    using O = _mm_ops<T>;
    const int n = a.extent(0), m = b.extent(1);
    arr<T, 1> r(typename arr<T, 1>::_uninit_tag{}, std::array<int, 1>{m});
    T* __restrict rp = r._data.data();
    for (int j = 0; j < m; ++j) {
        const T* __restrict bp = b.data() + (size_t)j * n;
        T s = T(0);
        for (int i = 0; i < n; ++i) s = O::add(s, O::mul(a.data()[i], bp[i]));
        rp[j] = s;
    }
    return r;
}

// The three public overloads.  These keep their names and signatures; only
// the body changed, so no call site is affected.
template<typename T>
inline arr<T, 2> matmul(const arr<T, 2>& a, const arr<T, 2>& b) { return _matmul_2d(a, b); }
template<typename T>
inline arr<T, 1> matmul(const arr<T, 2>& a, const arr<T, 1>& b) { return _matmul_mv(a, b); }
template<typename T>
inline arr<T, 1> matmul(const arr<T, 1>& a, const arr<T, 2>& b) { return _matmul_vm(a, b); }

// ── MATMUL over LOGICAL operands — the semantic type stated by the CALLER ──
// F2018 16.9.127 gives a LOGICAL MATMUL ``.AND.``/``.OR.`` semantics, and a
// LOGICAL*1 or LOGICAL*2 array is the same C++ type as INTEGER*1 / INTEGER*2,
// so the element type cannot select the operations (see ``_mm_portable``).
// The Fortran DECLARATION is the authority, and the lowering knows it, so it
// emits these spellings instead.  Same three shapes as ``matmul``.
template<typename T>
inline arr<T, 2> _matmul_2d_logical(const arr<T, 2>& a, const arr<T, 2>& b) {
    const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
    arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
    _mm_portable<T, true>(r._data.data(), a.data(), b.data(), m, k, n);
    return r;
}

template<typename T>
inline arr<T, 1> _matmul_mv_logical(const arr<T, 2>& a, const arr<T, 1>& b) {
    const int m = a.extent(0), n = a.extent(1);
    arr<T, 1> r(typename arr<T, 1>::_uninit_tag{}, std::array<int, 1>{m});
    _mm_portable<T, true>(r._data.data(), a.data(), b.data(), m, n, 1);
    return r;
}

template<typename T>
inline arr<T, 1> _matmul_vm_logical(const arr<T, 1>& a, const arr<T, 2>& b) {
    using O = _mm_ops<T, true>;
    const int n = a.extent(0), m = b.extent(1);
    arr<T, 1> r(typename arr<T, 1>::_uninit_tag{}, std::array<int, 1>{m});
    T* __restrict rp = r._data.data();
    for (int j = 0; j < m; ++j) {
        const T* __restrict bp = b.data() + (size_t)j * n;
        T s = T(0);
        for (int i = 0; i < n; ++i) s = O::add(s, O::mul(a.data()[i], bp[i]));
        rp[j] = s;
    }
    return r;
}

template<typename T>
inline arr<T, 2> matmul_logical(const arr<T, 2>& a, const arr<T, 2>& b) {
    return _matmul_2d_logical(a, b);
}
template<typename T>
inline arr<T, 1> matmul_logical(const arr<T, 2>& a, const arr<T, 1>& b) {
    return _matmul_mv_logical(a, b);
}
template<typename T>
inline arr<T, 1> matmul_logical(const arr<T, 1>& a, const arr<T, 2>& b) {
    return _matmul_vm_logical(a, b);
}

// ── MATMUL between arrays of DIFFERENT element types ───────────
// F2018 16.9.127 does not require the two operands to share a type: the
// multiplication is the intrinsic one, so the result's type follows the usual
// type rules (``integer :: b(2,2)`` times ``real :: x(2)`` is REAL).  The
// same-T kernels above cannot express that — one ``T`` binds both operands —
// so a mixed pair had no candidate at all (measured:
// gap_dg_allocatable_function_8).  ``std::common_type_t`` is C++'s answer for
// the pair, which is the same promotion Fortran asks for, and the portable
// kernel serves it because no BLAS has a mixed-type entry point.
// The RESULT element type of a MIXED-type MATMUL.
//
// ``std::common_type_t`` is C++'s promotion for the pair, but it is the wrong
// answer once a COMPLEX operand is involved: both complex types convert to
// and from the real ones, so the conditional-operator test common_type uses
// is ambiguous (or, worse, settles on the REAL type and silently keeps only
// the real part).  Fortran's own intrinsic multiplication is the authority
// here — a COMPLEX times a REAL is COMPLEX (F2018 10.1.5, the same rule the
// scalar operators follow) and the component width is the wider of the two.
// gfortran accepts this mixed MATMUL as an extension and promotes exactly so
// (gap_dg_inline_matmul_19's ``MATMUL(TRANSPOSE(CONJG(R)), M)``).
template<typename A, typename B>
struct _matmul_promote {
    using type = std::common_type_t<A, B>;
};
template<typename B> struct _matmul_promote<f2c_c8, B>  { using type = f2c_c8; };
template<typename B> struct _matmul_promote<f2c_c16, B> { using type = f2c_c16; };
template<typename A> struct _matmul_promote<A, f2c_c8>  { using type = f2c_c8; };
template<typename A> struct _matmul_promote<A, f2c_c16> { using type = f2c_c16; };
// Both complex: the WIDER component wins.
template<> struct _matmul_promote<f2c_c8, f2c_c16>  { using type = f2c_c16; };
template<> struct _matmul_promote<f2c_c16, f2c_c8>  { using type = f2c_c16; };

template<typename T, typename U, int NA, int NB>
inline arr<typename _matmul_promote<T, U>::type, (NA == 2 && NB == 2) ? 2 : 1>
_matmul_mixed(const arr<T, NA>& a, const arr<U, NB>& b) {
    using R = typename _matmul_promote<T, U>::type;
    // The shared kernel's shape, over two element types.
    if constexpr (NA == 2 && NB == 2) {
        const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
        arr<R, 2> r(typename arr<R, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
        R* __restrict c = r.data();
        for (int i = 0; i < m * n; ++i) c[i] = R(0);
        for (int l = 0; l < k; ++l) {
            const T* ap = a.data() + static_cast<std::size_t>(l) * m;
            for (int j = 0; j < n; ++j) {
                const R bv = R(b.data()[(std::size_t)l + (std::size_t)j * k]);
                R* cp = c + static_cast<std::size_t>(j) * m;
                for (int i = 0; i < m; ++i) cp[i] += R(ap[i]) * bv;
            }
        }
        return r;
    } else if constexpr (NA == 2 && NB == 1) {
        const int m = a.extent(0), k = a.extent(1);
        arr<R, 1> r(typename arr<R, 1>::_uninit_tag{}, std::array<int, 1>{m});
        R* __restrict c = r.data();
        for (int i = 0; i < m; ++i) c[i] = R(0);
        for (int l = 0; l < k; ++l) {
            const R bv = R(b.data()[l]);
            const T* ap = a.data() + static_cast<std::size_t>(l) * m;
            for (int i = 0; i < m; ++i) c[i] += R(ap[i]) * bv;
        }
        return r;
    } else {
        static_assert(NA == 1 && NB == 2,
                      "MATMUL takes a matrix and a vector, a vector and a "
                      "matrix, or two matrices");
        const int k = a.extent(0), n = b.extent(1);
        arr<R, 1> r(typename arr<R, 1>::_uninit_tag{}, std::array<int, 1>{n});
        R* __restrict c = r.data();
        for (int j = 0; j < n; ++j) {
            R s = R(0);
            const U* bp = b.data() + static_cast<std::size_t>(j) * k;
            for (int i = 0; i < k; ++i) s += R(a.data()[i]) * R(bp[i]);
            c[j] = s;
        }
        return r;
    }
}

template<typename T, typename U, int NA, int NB,
         std::enable_if_t<!std::is_same_v<T, U>, int> = 0>
inline auto matmul(const arr<T, NA>& a, const arr<U, NB>& b) {
    return _matmul_mixed<T, U, NA, NB>(a, b);
}

// ── MATMUL over any materializable array operand (descriptor slices) ──
// A section of a deferred-shape module array (XEL(:ELGP,1:3)) is a
// fortran_array::slice_view<R>, not an f2c::arr, so the arr overloads above
// do not match (gap_matmul_slice_view / MYSTRAN JAC3D).  Materialize every
// operand through to_arr() — arr returns itself, slice views materialize
// shape-preserving in column-major element order, the same layout the arr
// overloads read — then dispatch to the arr overloads.
//
// Operands with array_value_policy::materialize_at_rank (arrs_section,
// _ew_sec, _ew_bin, _ew_neg, slice_view::_ew_leaf_t) flatten to rank 1 in
// to_arr(), which would silently turn a matrix operand into a vector and
// dispatch to _matmul_mv / _matmul_vm (gap_matmul_section_scalar_expr).
// Refuse them on the unranked fallback; callers pass compile-time Fortran
// ranks through f2c::matmul_operand<Rank>(arg) while keeping the un-templated
// f2c::matmul(a, b) / f2c::matmul_logical(a, b) call spelling.
template<typename V>
constexpr bool _is_mm_ranked_ptr2_v = false;
template<typename T, int R>
constexpr bool _is_mm_ranked_ptr2_v<ptr_array<T, R>> =
    (R == 2) && _is_array_elem_v<T> && !_ptr_runtime_char_v<T>;

template<typename V>
constexpr bool _is_mm_unranked_ptr_v = false;
template<typename T, int R>
constexpr bool _is_mm_unranked_ptr_v<ptr_array<T, R>> = (R == 0);

template<typename T>
inline bool _mm_ptr2_is_contig(const ptr_array<T, 2>& p) noexcept {
    return p.stride_ == 1 && p.data_ != nullptr
        && (p.steps_[0] | p.steps_[1] | p.steps_[2] | p.steps_[3]
            | p.steps_[4] | p.steps_[5] | p.steps_[6]) == 0;
}

template<typename T>
__attribute__((noinline))
inline arr<T, 2> _mm_ptr2_copy_slow(const ptr_array<T, 2>& p) {
    return p.template to_arr_ranked<2>();
}

template<typename T>
__attribute__((always_inline)) inline bool _mm_ptr2_col_contig(const ptr_array<T, 2>& p) noexcept {
    return p.stride_ == 1 && p.data_ != nullptr
        && (p.steps_[0] == 0 || p.steps_[0] == 1)
        && (p.steps_[2] | p.steps_[3] | p.steps_[4] | p.steps_[5] | p.steps_[6]) == 0;
}

template<typename T>
__attribute__((always_inline)) inline std::ptrdiff_t _mm_ptr2_ld(const ptr_array<T, 2>& p) noexcept {
    return p.steps_[1] != 0 ? static_cast<std::ptrdiff_t>(p.steps_[1])
                            : static_cast<std::ptrdiff_t>(p.extent(0));
}

template<typename T>
__attribute__((always_inline)) inline void _mm_strided_small(
    T* __restrict c, const T* __restrict a, std::ptrdiff_t lda,
    const T* __restrict b, std::ptrdiff_t ldb, int m, int k, int n) noexcept {
    for (int j = 0; j < n; ++j) {
        const T* __restrict bp = b + static_cast<std::ptrdiff_t>(j) * ldb;
        T* __restrict cp = c + static_cast<std::ptrdiff_t>(j) * m;
        for (int i = 0; i < m; ++i) cp[i] = T(0);
        for (int l = 0; l < k; ++l) {
            const T bv = bp[l];
            const T* __restrict ap = a + static_cast<std::ptrdiff_t>(l) * lda;
            for (int i = 0; i < m; ++i) cp[i] += ap[i] * bv;
        }
    }
}

template<typename T, std::enable_if_t<_is_array_elem_v<T> && !_ptr_runtime_char_v<T>, int> = 0>
inline arr<T, 2> matmul(const ptr_array<T, 2>& a, const ptr_array<T, 2>& b) {
    if (_mm_ptr2_is_contig(a) && _mm_ptr2_is_contig(b)) {
        const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
        arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
        _mm_kernel(r._data.data(), a.data_, b.data_, m, k, n);
        return r;
    }
    if (_mm_ptr2_col_contig(a) && _mm_ptr2_col_contig(b)) {
        const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
        if (m > 0 && k > 0 && n > 0 && m <= 16 && k <= 16 && n <= 16) {
            arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
            _mm_strided_small(r._data.data(), a.data_, _mm_ptr2_ld(a),
                              b.data_, _mm_ptr2_ld(b), m, k, n);
            return r;
        }
    }
    return matmul(_mm_ptr2_copy_slow(a), _mm_ptr2_copy_slow(b));
}

template<typename T, std::enable_if_t<_is_array_elem_v<T> && !_ptr_runtime_char_v<T>, int> = 0>
inline arr<T, 2> matmul(const arr<T, 2>& a, const ptr_array<T, 2>& b) {
    if (_mm_ptr2_is_contig(b)) {
        const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
        arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
        _mm_kernel(r._data.data(), a.data(), b.data_, m, k, n);
        return r;
    }
    if (a.contiguous() && _mm_ptr2_col_contig(b)) {
        const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
        if (m > 0 && k > 0 && n > 0 && m <= 16 && k <= 16 && n <= 16) {
            arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
            _mm_strided_small(r._data.data(), a.data(), static_cast<std::ptrdiff_t>(m),
                              b.data_, _mm_ptr2_ld(b), m, k, n);
            return r;
        }
    }
    return matmul(a, _mm_ptr2_copy_slow(b));
}

template<typename T, std::enable_if_t<_is_array_elem_v<T> && !_ptr_runtime_char_v<T>, int> = 0>
inline arr<T, 2> matmul(const ptr_array<T, 2>& a, const arr<T, 2>& b) {
    if (_mm_ptr2_is_contig(a)) {
        const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
        arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
        _mm_kernel(r._data.data(), a.data_, b.data(), m, k, n);
        return r;
    }
    if (_mm_ptr2_col_contig(a) && b.contiguous()) {
        const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
        if (m > 0 && k > 0 && n > 0 && m <= 16 && k <= 16 && n <= 16) {
            arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
            _mm_strided_small(r._data.data(), a.data_, _mm_ptr2_ld(a),
                              b.data(), static_cast<std::ptrdiff_t>(k), m, k, n);
            return r;
        }
    }
    return matmul(_mm_ptr2_copy_slow(a), b);
}

template<int Rank, typename V>
inline decltype(auto) matmul_operand(V&& v) {
    using DV = std::decay_t<V>;
    constexpr auto policy = f2c_value_policy_v<V>;
    if constexpr (Rank == 2 && _is_mm_ranked_ptr2_v<DV>) {
        if constexpr (std::is_lvalue_reference_v<V>) {
            return (v);
        } else {
            return DV(std::forward<V>(v));
        }
    } else if constexpr (_is_mm_unranked_ptr_v<DV> && Rank > 0) {
        return v.template to_arr_ranked<Rank>();
    } else if constexpr (policy == array_value_policy::materialize_at_rank && Rank > 0) {
        return v.template to_arr_ranked<Rank>();
    } else if constexpr (policy == array_value_policy::materialize_own_rank) {
        return v.to_arr();
    } else if constexpr (std::is_lvalue_reference_v<V>) {
        return (v);
    } else {
        return static_cast<V&&>(v);
    }
}

template <typename A, typename B,
          std::enable_if_t<
              f2c_value_policy_v<A> != array_value_policy::materialize_at_rank
              && f2c_value_policy_v<B> != array_value_policy::materialize_at_rank,
              int> = 0>
__attribute__((always_inline)) inline auto matmul(const A& a, const B& b)
    -> decltype(f2c::matmul(a.to_arr(), b.to_arr())) {
    if constexpr (is_f2c_array_v<A> && is_f2c_array_v<B>) {
        using TA = array_traits<std::decay_t<A>>;
        using TB = array_traits<std::decay_t<B>>;
        using EA = std::decay_t<f2c_elem_t<A>>;
        using EB = std::decay_t<f2c_elem_t<B>>;
        constexpr int RA = TA::static_result_rank;
        constexpr int RB = TB::static_result_rank;
        if constexpr (TA::has_data && TB::has_data
                      && std::is_same_v<EA, EB>
                      && std::is_floating_point_v<EA>
                      && ((RA == 2 && RB == 2) || (RA == 2 && RB == 1) || (RA == 1 && RB == 2))) {
            auto span_ok = [](const auto& x) __attribute__((always_inline)) -> bool {
                using X = std::decay_t<decltype(x)>;
                if constexpr (_section_arg_has_elem_len<X>::value) {
                    return x.elem_len_bytes()
                           == static_cast<decltype(x.elem_len_bytes())>(sizeof(EA));
                }
                return true;
            };
            if (span_ok(a) && span_ok(b)
                && TA::runtime_contiguous(a) && TB::runtime_contiguous(b)) {
                const EA* ap = TA::data(a);
                const EA* bp = TB::data(b);
                if constexpr (RA == 2 && RB == 2) {
                    const int m = static_cast<int>(TA::extent(a, 0));
                    const int k = static_cast<int>(TA::extent(a, 1));
                    const int n = static_cast<int>(TB::extent(b, 1));
                    arr<EA, 2> r(typename arr<EA, 2>::_uninit_tag{}, std::array<int, 2>{m, n});
                    if (m == 3 && k == 3 && n == 3) { _mm_fixed<3, 3, 3>(r._data.data(), ap, bp); return r; }
                    if (m == 6 && k == 6 && n == 6) { _mm_fixed<6, 6, 6>(r._data.data(), ap, bp); return r; }
                    _mm_kernel(r._data.data(), ap, bp, m, k, n);
                    return r;
                } else if constexpr (RA == 2 && RB == 1) {
                    const int m = static_cast<int>(TA::extent(a, 0));
                    const int n = static_cast<int>(TA::extent(a, 1));
                    arr<EA, 1> r(typename arr<EA, 1>::_uninit_tag{}, std::array<int, 1>{m});
                    if (m > 0 && n > 0 && m <= 6 && n <= 6) {
                        EA* __restrict rp = r._data.data();
                        for (int i = 0; i < m; ++i) {
                            EA s = ap[i] * bp[0];
                            for (int l = 1; l < n; ++l)
                                s += ap[i + static_cast<size_t>(l) * m] * bp[l];
                            rp[i] = s;
                        }
                        return r;
                    }
                    _mm_kernel(r._data.data(), ap, bp, m, n, 1);
                    return r;
                } else {
                    const int n = static_cast<int>(TA::extent(a, 0));
                    const int m = static_cast<int>(TB::extent(b, 1));
                    arr<EA, 1> r(typename arr<EA, 1>::_uninit_tag{}, std::array<int, 1>{m});
                    EA* __restrict rp = r._data.data();
                    for (int j = 0; j < m; ++j) {
                        const EA* __restrict bpj = bp + static_cast<size_t>(j) * n;
                        EA s = EA(0);
                        for (int i = 0; i < n; ++i) s += ap[i] * bpj[i];
                        rp[j] = s;
                    }
                    return r;
                }
            }
        }
    }
    return f2c::matmul(a.to_arr(), b.to_arr());
}

template <typename A, typename B,
          std::enable_if_t<
              f2c_value_policy_v<A> != array_value_policy::materialize_at_rank
              && f2c_value_policy_v<B> != array_value_policy::materialize_at_rank,
              int> = 0>
inline auto matmul_logical(const A& a, const B& b)
    -> decltype(f2c::matmul_logical(a.to_arr(), b.to_arr())) {
    return f2c::matmul_logical(a.to_arr(), b.to_arr());
}

// ── TRANSPOSE (unified over array_traits<A>) ────────────────────
template<typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && (f2c_result_rank_v<A> == 2
                              || f2c_result_rank_v<A> == dynamic_rank),
                          int> = 0>
inline arr<std::decay_t<f2c_elem_t<A>>, 2> transpose(const A& a) {
    if constexpr (_is_packed_char_desc_v<A>) {
        return transpose(a.to_arr());
    } else {
        using Traits = array_traits<std::decay_t<A>>;
        using T = std::decay_t<f2c_elem_t<A>>;
        const int m = static_cast<int>(Traits::extent(a, 0));
        const int n = static_cast<int>(Traits::extent(a, 1));
        arr<T, 2> r(typename arr<T, 2>::_uninit_tag{}, std::array<int, 2>{n, m});
        T* __restrict rp = r._data.data();
        if constexpr (_is_mm_ranked_ptr2_v<std::decay_t<A>>) {
            if (_mm_ptr2_col_contig(a)) {
                const T* ap = a.data_;
                const std::ptrdiff_t lda = _mm_ptr2_ld(a);
                for (int j = 0; j < m; ++j)
                    for (int i = 0; i < n; ++i)
                        rp[static_cast<std::size_t>(i) + static_cast<std::size_t>(j) * n] =
                            ap[static_cast<std::ptrdiff_t>(j) + static_cast<std::ptrdiff_t>(i) * lda];
                return r;
            }
        }
        if constexpr (Traits::has_data) {
            if (Traits::runtime_contiguous(a)) {
                const auto* ap = Traits::data(a);
                for (int j = 0; j < m; ++j)
                    for (int i = 0; i < n; ++i)
                        rp[static_cast<std::size_t>(i) + static_cast<std::size_t>(j) * n] =
                            static_cast<T>(ap[static_cast<std::size_t>(j) + static_cast<std::size_t>(i) * m]);
                return r;
            }
        }
        for (int j = 0; j < m; ++j)
            for (int i = 0; i < n; ++i)
                rp[static_cast<std::size_t>(i) + static_cast<std::size_t>(j) * n] =
                    static_cast<T>(Traits::flat_elem(
                        a, static_cast<std::size_t>(j) + static_cast<std::size_t>(i) * m));
        return r;
    }
}

// ── SPREAD (unified over array_traits<A>) ───────────────────────
// Eager 1D SPREAD for rvalue arr<T, 1>&& so temporary sources never dangle.
template<typename T, typename D, typename C,
         std::enable_if_t<std::is_arithmetic_v<T>
                          && !std::is_same_v<T, bool>
                          && std::is_integral_v<D>
                          && std::is_integral_v<C>, int> = 0>
inline arr<T, 2> spread(arr<T, 1>&& source, D dim, C ncopies) {
    const int n = static_cast<int>(ncopies);
    const int d = static_cast<int>(dim);
    const int sn = source.capacity();
    return _ew_spread_1d<T>{source.data(), static_cast<std::ptrdiff_t>(source.elem_step()), sn, d, n}.to_arr();
}

// Lazy 1D -> 2D SPREAD over an lvalue linear arithmetic array (no allocation).
template<typename A, typename D, typename C,
         std::enable_if_t<is_f2c_array_v<A>
                          && f2c_result_rank_v<A> == 1
                          && array_traits<std::decay_t<A>>::has_data
                          && std::is_arithmetic_v<std::decay_t<f2c_elem_t<A>>>
                          && !std::is_same_v<std::decay_t<f2c_elem_t<A>>, bool>
                          && !_is_packed_char_desc_v<A>
                          && std::is_integral_v<D>
                          && std::is_integral_v<C>, int> = 0>
__attribute__((always_inline)) inline auto
spread(const A& source, D dim, C ncopies) {
    using DA = std::decay_t<A>;
    using Traits = array_traits<DA>;
    using T = std::decay_t<f2c_elem_t<A>>;
    const int n = static_cast<int>(ncopies);
    const int d = static_cast<int>(dim);
    const int sn = static_cast<int>(Traits::size(source));
    std::ptrdiff_t st = 1;
    if constexpr (_is_arr_type<DA>::value) {
        st = static_cast<std::ptrdiff_t>(source.elem_step());
    }
    return _ew_spread_1d<T>{Traits::data(source), st, sn, d, n};
}

template<typename A, typename D, typename C,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && (f2c_result_rank_v<A> >= 1)
                          && !(f2c_result_rank_v<A> == 1
                               && array_traits<std::decay_t<A>>::has_data
                               && std::is_arithmetic_v<std::decay_t<f2c_elem_t<A>>>
                               && !std::is_same_v<std::decay_t<f2c_elem_t<A>>, bool>
                               && !_is_packed_char_desc_v<A>)
                          && std::is_integral_v<D>
                          && std::is_integral_v<C>, int> = 0>
inline arr<std::decay_t<f2c_elem_t<A>>, f2c_result_rank_v<A> + 1>
spread(const A& source, D dim, C ncopies) {
    if constexpr (_is_packed_char_desc_v<A>) {
        return spread(source.to_arr(), dim, ncopies);
    } else {
        using Traits = array_traits<std::decay_t<A>>;
        using T = std::decay_t<f2c_elem_t<A>>;
        constexpr int N = f2c_result_rank_v<A>;
        arr<T, N + 1> r;
        const int n = static_cast<int>(ncopies);
        if (n <= 0) return r;
        const int d = static_cast<int>(dim) - 1;
        if (d < 0 || d > N) return r;
        std::array<int, N + 1> rdims{};
        for (int k = 0; k < d; ++k) rdims[k] = static_cast<int>(Traits::extent(source, k));
        rdims[d] = n;
        for (int k = d; k < N; ++k) rdims[k + 1] = static_cast<int>(Traits::extent(source, k));
        long long total = 1;
        for (int k = 0; k <= N; ++k) total *= rdims[k];
        r._dims = rdims;
        r._lb.fill(1);
        r._resize_data_uninit(static_cast<std::size_t>(total));
        r._p = r._data.data();
        if (total == 0) return r;
        long long sstr[N];
        sstr[0] = 1;
        for (int k = 1; k < N; ++k)
            sstr[k] = sstr[k - 1] * static_cast<long long>(Traits::extent(source, k - 1));
        T* __restrict rp = r._data.data();
        if constexpr (Traits::has_data) {
            if (Traits::runtime_contiguous(source)) {
                const auto* src = Traits::data(source);
                for (long long lin = 0; lin < total; ++lin) {
                    long long rem = lin, off = 0;
                    for (int k = 0; k <= N; ++k) {
                        const int coord = static_cast<int>(rem % rdims[k]);
                        rem /= rdims[k];
                        if (k < d) off += static_cast<long long>(coord) * sstr[k];
                        else if (k > d) off += static_cast<long long>(coord) * sstr[k - 1];
                    }
                    rp[lin] = static_cast<T>(src[off]);
                }
                return r;
            }
        }
        for (long long lin = 0; lin < total; ++lin) {
            long long rem = lin, off = 0;
            for (int k = 0; k <= N; ++k) {
                const int coord = static_cast<int>(rem % rdims[k]);
                rem /= rdims[k];
                if (k < d) off += static_cast<long long>(coord) * sstr[k];
                else if (k > d) off += static_cast<long long>(coord) * sstr[k - 1];
            }
            rp[lin] = static_cast<T>(Traits::flat_elem(source, static_cast<std::size_t>(off)));
        }
        return r;
    }
}

// Rank-erased SPREAD guard: flattening a rank-2 section would emit rank 2 instead of rank 3.
template<typename A, typename D, typename C,
         std::enable_if_t<is_f2c_array_v<A>
                          && (f2c_result_rank_v<A> == dynamic_rank)
                          && std::is_integral_v<D>
                          && std::is_integral_v<C>, int> = 0>
auto spread(const A&, D, C) = delete;

// Scalar source (RANK(SOURCE) == 0).
template<typename T, typename D, typename C,
         std::enable_if_t<!is_f2c_array_v<T>
                          && !_has_to_arr<std::decay_t<T>>::value
                          && std::is_integral_v<D>
                          && std::is_integral_v<C>, int> = 0>
inline arr<T, 1> spread(const T& source, D dim, C ncopies) {
    (void)dim;  // RANK(SOURCE) == 0 ⇒ the standard fixes DIM to 1
    const int n = static_cast<int>(ncopies);
    arr<T, 1> r;
    if (n <= 0) return r;
    r._dims[0] = n;
    r._lb.fill(1);
    r._resize_data_uninit(static_cast<std::size_t>(n));
    r._p = r._data.data();
    for (int i = 0; i < n; ++i) r._data.data()[i] = source;
    return r;
}

// CHARACTER literal source.
template<std::size_t M, typename D, typename C,
         std::enable_if_t<std::is_integral_v<D> && std::is_integral_v<C>, int> = 0>
inline arr<fstring<M - 1>, 1> spread(const char (&source)[M], D dim, C ncopies) {
    (void)dim;
    const int n = static_cast<int>(ncopies);
    arr<fstring<M - 1>, 1> r;
    if (n <= 0) return r;
    r._dims[0] = n;
    r._lb.fill(1);
    r._resize_data_uninit(static_cast<std::size_t>(n));
    r._p = r._data.data();
    const fstring<M - 1> v(source);
    for (int i = 0; i < n; ++i) r._data.data()[i] = v;
    return r;
}

// ── The ELEMENT type of an array-like value ──────────────────────
// What the two LOGICAL-only reductions below have to constrain on.  Stated
// once, over the accessor the array-like shape is defined by, so a container
// that carries a LOGICAL through any spelling (``arr``, ``farrs_view``, the
// POINTER-array shim, a section view) is covered by the same clause.
template<typename A>
using array_elem_t = std::remove_cv_t<std::remove_pointer_t<
    decltype(std::declval<const A&>().data())>>;

// ── ANY / ALL / COUNT / PARITY (unified over array_traits<A>) ───
template<typename T>
inline constexpr bool _is_any_logical_elem_v =
    is_logical_elem<std::decay_t<T>>::value || std::is_same_v<std::decay_t<T>, bool>;

template<typename R = f2c_l4, typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>,
                          int> = 0>
inline R any(const A& a) {
    using Traits = array_traits<std::decay_t<A>>;
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i)
                if (static_cast<bool>(d[i])) return R(F2C_LOGICAL_TRUE_4);
            return R(0);
        }
    }
    for (std::size_t i = 0; i < n; ++i)
        if (static_cast<bool>(Traits::flat_elem(a, i))) return R(F2C_LOGICAL_TRUE_4);
    return R(0);
}
template<typename R = f2c_l4, typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>,
                          int> = 0>
inline R all(const A& a) {
    using Traits = array_traits<std::decay_t<A>>;
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i)
                if (!static_cast<bool>(d[i])) return R(0);
            return R(F2C_LOGICAL_TRUE_4);
        }
    }
    for (std::size_t i = 0; i < n; ++i)
        if (!static_cast<bool>(Traits::flat_elem(a, i))) return R(0);
    return R(F2C_LOGICAL_TRUE_4);
}
template<typename R = f2c_i4, typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>,
                          int> = 0>
inline R count(const A& a) {
    using Traits = array_traits<std::decay_t<A>>;
    const std::size_t n = Traits::size(a);
    R c = 0;
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i)
                if (static_cast<bool>(d[i])) ++c;
            return c;
        }
    }
    for (std::size_t i = 0; i < n; ++i)
        if (static_cast<bool>(Traits::flat_elem(a, i))) ++c;
    return c;
}

template<typename A, typename Am,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (is_f2c_array_v<Am> || is_mask_array_v<Am>),
                          int> = 0>
inline bool any(const A& a, const Am& m) {
    using Traits = array_traits<std::decay_t<A>>;
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i)
                if (mask_at(m, static_cast<int>(i)) && static_cast<bool>(d[i])) return true;
            return false;
        }
    }
    for (std::size_t i = 0; i < n; ++i)
        if (mask_at(m, static_cast<int>(i)) && static_cast<bool>(Traits::flat_elem(a, i)))
            return true;
    return false;
}
template<typename A, typename M,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && is_scalar_mask<M>::value, int> = 0>
inline bool any(const A& a, M m) {
    return static_cast<bool>(m) ? static_cast<bool>(any(a)) : false;
}
template<typename A, typename Am,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (is_f2c_array_v<Am> || is_mask_array_v<Am>),
                          int> = 0>
inline bool all(const A& a, const Am& m) {
    using Traits = array_traits<std::decay_t<A>>;
    const std::size_t n = Traits::size(a);
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i)
                if (mask_at(m, static_cast<int>(i)) && !static_cast<bool>(d[i])) return false;
            return true;
        }
    }
    for (std::size_t i = 0; i < n; ++i)
        if (mask_at(m, static_cast<int>(i)) && !static_cast<bool>(Traits::flat_elem(a, i)))
            return false;
    return true;
}
template<typename A, typename M,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && is_scalar_mask<M>::value, int> = 0>
inline bool all(const A& a, M m) {
    return static_cast<bool>(m) ? static_cast<bool>(all(a)) : true;
}
template<typename R = f2c_i4, typename A, typename Am,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (is_f2c_array_v<Am> || is_mask_array_v<Am>),
                          int> = 0>
inline R count(const A& a, const Am& m) {
    using Traits = array_traits<std::decay_t<A>>;
    const std::size_t n = Traits::size(a);
    R c = 0;
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i)
                if (mask_at(m, static_cast<int>(i)) && static_cast<bool>(d[i])) ++c;
            return c;
        }
    }
    for (std::size_t i = 0; i < n; ++i)
        if (mask_at(m, static_cast<int>(i)) && static_cast<bool>(Traits::flat_elem(a, i)))
            ++c;
    return c;
}
template<typename R = f2c_i4, typename A, typename M,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && is_scalar_mask<M>::value, int> = 0>
inline R count(const A& a, M m) {
    return static_cast<bool>(m) ? count<R>(a) : R(0);
}

template<typename R = f2c_l4, typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (f2c_result_rank_v<A> >= 1), int> = 0>
inline auto any(const A& a, int dim) {
    return reduce_dim<R>(
        a, dim, R(0),
        [](R c, const auto& v, int) { return c || R(static_cast<bool>(v)); },
        [](R c) { return c; }, [](int) { return true; });
}
template<typename R = f2c_l4, typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (f2c_result_rank_v<A> >= 1), int> = 0>
inline auto all(const A& a, int dim) {
    return reduce_dim<R>(
        a, dim, R(F2C_LOGICAL_TRUE_4),
        [](R c, const auto& v, int) { return c && R(static_cast<bool>(v)); },
        [](R c) { return c; }, [](int) { return true; });
}
template<typename R = f2c_i4, typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (f2c_result_rank_v<A> >= 1), int> = 0>
inline auto count(const A& a, int dim) {
    return reduce_dim<R>(
        a, dim, R(0),
        [](R c, const auto& v, int) { return c + R(static_cast<bool>(v) ? 1 : 0); },
        [](R c) { return c; }, [](int) { return true; });
}

template<typename R = f2c_l4, typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>,
                          int> = 0>
inline R parity(const A& a) {
    using Traits = array_traits<std::decay_t<A>>;
    const std::size_t n = Traits::size(a);
    bool odd = false;
    if constexpr (Traits::has_data) {
        if (Traits::runtime_contiguous(a)) {
            const auto* d = Traits::data(a);
            for (std::size_t i = 0; i < n; ++i)
                if (static_cast<bool>(d[i])) odd = !odd;
            return R(odd);
        }
    }
    for (std::size_t i = 0; i < n; ++i)
        if (static_cast<bool>(Traits::flat_elem(a, i))) odd = !odd;
    return R(odd);
}
template<typename R = f2c_l4, typename A,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (f2c_result_rank_v<A> >= 1), int> = 0>
inline auto parity(const A& a, int dim) {
    return reduce_dim<R>(
        a, dim, R(0),
        [](R c, const auto& v, int) {
            return R(static_cast<bool>(c) != static_cast<bool>(v));
        },
        [](R c) { return c; }, [](int) { return true; });
}

template<typename R = f2c_l4, typename A, typename M,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (f2c_result_rank_v<A> >= 1)
                          && (is_f2c_array_v<M> || is_mask_array_v<M>),
                          int> = 0>
inline auto any(const A& a, int dim, const M& m) {
    return reduce_dim<R>(
        a, dim, R(0),
        [](R c, const auto& v, int) { return c || R(static_cast<bool>(v)); },
        [](R c) { return c; },
        [&m](int i) { return mask_at(m, i); });
}
template<typename R = f2c_l4, typename A, typename M,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (f2c_result_rank_v<A> >= 1)
                          && (is_f2c_array_v<M> || is_mask_array_v<M>),
                          int> = 0>
inline auto all(const A& a, int dim, const M& m) {
    return reduce_dim<R>(
        a, dim, R(F2C_LOGICAL_TRUE_4),
        [](R c, const auto& v, int) { return c && R(static_cast<bool>(v)); },
        [](R c) { return c; },
        [&m](int i) { return mask_at(m, i); });
}
template<typename R = f2c_i4, typename A, typename M,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && _is_any_logical_elem_v<f2c_elem_t<A>>
                          && (f2c_result_rank_v<A> >= 1)
                          && (is_f2c_array_v<M> || is_mask_array_v<M>),
                          int> = 0>
inline auto count(const A& a, int dim, const M& m) {
    return reduce_dim<R>(
        a, dim, R(0),
        [](R c, const auto& v, int) { return c + R(static_cast<bool>(v) ? 1 : 0); },
        [](R c) { return c; },
        [&m](int i) { return mask_at(m, i); });
}

#define F2C_LOGICAL_DIM_SCALAR(NAME, RESULT, IDENT, STEP)                      \
    template<typename R = f2c_i4, typename A, typename M,                      \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _f2c_traits_has_flat_elem<A>::value           \
                              && _is_any_logical_elem_v<f2c_elem_t<A>>         \
                              && (f2c_result_rank_v<A> >= 1)                   \
                              && is_scalar_mask<M>::value, int> = 0>           \
    inline auto NAME(const A& a, int dim, M m) {                               \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_dim<RESULT>(a, dim, IDENT, STEP,                         \
                                  [](RESULT c) { return c; },                  \
                                  [s](int) { return s; });                     \
    }

F2C_LOGICAL_DIM_SCALAR(any, f2c_l4, f2c_l4(0),
                       [](f2c_l4 c, const auto& v, int) {
                           return c || f2c_l4(static_cast<bool>(v)); })
F2C_LOGICAL_DIM_SCALAR(all, f2c_l4, f2c_l4(F2C_LOGICAL_TRUE_4),
                       [](f2c_l4 c, const auto& v, int) {
                           return c && f2c_l4(static_cast<bool>(v)); })
F2C_LOGICAL_DIM_SCALAR(count, R, R(0),
                       [](R c, const auto& v, int) {
                           return c + R(static_cast<bool>(v) ? 1 : 0); })
#undef F2C_LOGICAL_DIM_SCALAR

// Rank-erased DIM guards for ANY / ALL / COUNT / PARITY.
#define F2C_LOGICAL_DYN_GUARD(NAME)                                            \
    template<typename R = f2c_l4, typename A,                                  \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_any_logical_elem_v<f2c_elem_t<A>>         \
                              && (f2c_result_rank_v<A> == dynamic_rank),       \
                              int> = 0>                                        \
    auto NAME(const A&, int) = delete;
F2C_LOGICAL_DYN_GUARD(any)
F2C_LOGICAL_DYN_GUARD(all)
F2C_LOGICAL_DYN_GUARD(count)
F2C_LOGICAL_DYN_GUARD(parity)
#undef F2C_LOGICAL_DYN_GUARD

#define F2C_LOGICAL_DYN_MASK_GUARD(NAME)                                       \
    template<typename R = f2c_l4, typename A, typename M,                      \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_any_logical_elem_v<f2c_elem_t<A>>         \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && (is_f2c_array_v<M> || is_mask_array_v<M>),    \
                              int> = 0>                                        \
    auto NAME(const A&, int, const M&) = delete;                               \
    template<typename R = f2c_l4, typename A, typename M,                      \
             std::enable_if_t<is_f2c_array_v<A>                                \
                              && _is_any_logical_elem_v<f2c_elem_t<A>>         \
                              && (f2c_result_rank_v<A> == dynamic_rank)        \
                              && is_scalar_mask<M>::value, int> = 0>           \
    auto NAME(const A&, int, M) = delete;
F2C_LOGICAL_DYN_MASK_GUARD(any)
F2C_LOGICAL_DYN_MASK_GUARD(all)
F2C_LOGICAL_DYN_MASK_GUARD(count)
#undef F2C_LOGICAL_DYN_MASK_GUARD

// ── CSHIFT (circular shift) ─────────────────────────────────────
// No-DIM form (Fortran default DIM=1): legal for any rank.
template<typename T, int N>
inline arr<T, N> cshift(const arr<T, N>& a, f2c_i4 shift) {
    return cshift(a, shift, 1);
}

// A shift count carrying the file's default INTEGER width (f2c_i8 under -i8)
// or a plain literal: the fixed i4 form accepts neither by deduction.
template<typename T, int N, typename S,
         typename std::enable_if<std::is_integral<S>::value &&
                                 !std::is_same<S, f2c_i4>::value, int>::type = 0>
inline arr<T, N> cshift(const arr<T, N>& a, S shift) {
    return cshift(a, static_cast<f2c_i4>(shift));
}

// Multi-dimensional CSHIFT along ``dim`` (Fortran allows any rank): the
// ``dim``-coordinate of every element is shifted by the scalar ``shift``,
// wrapping around the dimension's extent.  Implemented generically over N
// via column-major linear decode — no per-rank overloads.
//
// The RESULT's lower bound is 1 in every dimension, not the operand's
// (F2018 16.9.50: CSHIFT's result has the shape of ARRAY, and a function
// result's bounds are 1 unless the standard says otherwise — measured on
// gfortran 15, ``LBOUND(CSHIFT(a,-1))`` on ``a(-1:1,-1:1)`` answers (1,1),
// where copying the operand's bounds answered (-1,-1)).  The same rule
// applies to EOSHIFT, PACK's VECTOR form and UNPACK, whose result bounds
// each implementation below states the same way.
template<typename T, int N>
inline arr<T, N> cshift(const arr<T, N>& a, f2c_i4 shift, int dim) {
    arr<T, N> r;
    r._dims = a.dims(); r._lb.fill(1);
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    // An ABSENT optional INTEGER actual arrives as 0 (the lowering's
    // default for a missing argument), and 0 is not a legal DIM: it is
    // therefore the spelling of \"DIM not present\", whose default is 1
    // (F2018 16.9.50 / 16.9.71).
    if (dim == 0) dim = 1;
    int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    int n = a._dims[d];
    if (n <= 0) return r;
    shift = ((shift % n) + n) % n;
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k-1] * a._dims[k-1];
    const T* src = a.data();
    const int a_step = a.elem_step();
    long long total = a.capacity();
    for (long long lin = 0; lin < total; ++lin) {
        long long rem = lin;
        int coords[N];
        for (int k = 0; k < N; ++k) { coords[k] = (int)(rem % a._dims[k]); rem /= a._dims[k]; }
        int src_d = (coords[d] + (int)shift) % n;
        long long src_off = 0;
        for (int k = 0; k < N; ++k) {
            int c = (k == d) ? src_d : coords[k];
            src_off += (long long)c * stride[k];
        }
        r._data.data()[lin] = src[src_off * a_step];
    }
    return r;
}

// Same widening for the DIM form.
template<typename T, int N, typename S,
         typename std::enable_if<std::is_integral<S>::value &&
                                 !std::is_same<S, f2c_i4>::value, int>::type = 0>
inline arr<T, N> cshift(const arr<T, N>& a, S shift, int dim) {
    return cshift(a, static_cast<f2c_i4>(shift), dim);
}

// CSHIFT over an ABI DESCRIPTOR operand (an ALLOCATABLE / assumed-shape
// array, or a whole array passed as an actual).  Those bodies are written
// against ``arr<T, N>`` — the rank is a TEMPLATE parameter, which the
// descriptor's own type also carries — but a descriptor has no ``data()``
// and no ``_dims``, so it binds none of them.  ``to_arr()`` is the runtime's
// one materialization hook (``fortran_array::to_arr`` gives an owning
// ``arr<T, Rank>`` in the same column-major order), so the answer is the
// arr form over the materialized value: one rule, every representation.
// Measured: ``cshift(a, i, k)`` on an ALLOCATABLE ``a`` had no candidate.
template<typename A, typename S,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && std::is_integral<S>::value, int> = 0>
inline auto cshift(const A& a, S shift) {
    return cshift(a.to_arr(), static_cast<f2c_i4>(shift));
}

template<typename A, typename S,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && std::is_integral<S>::value, int> = 0>
inline auto cshift(const A& a, S shift, int dim) {
    return cshift(a.to_arr(), static_cast<f2c_i4>(shift), dim);
}

// CSHIFT with a per-slice shift array: SHIFT's elements are the per-slice
// shifts in ARRAY ELEMENT ORDER, and the shape the standard gives it is
// ARRAY's with DIM removed (F2018 16.9.50) — rank N-1, so for a rank-3 ARRAY
// with DIM=2 it is rank TWO and for a rank-1 ARRAY it is a scalar.  The
// previously rank-ONE-only spelling therefore bound almost none of the
// standard's calls: ``cshift(a, shift, 2)`` on a rank-3 ARRAY, whose SHIFT is
// ``integer(kind=1) :: shift(2,4)`` (gfortran.dg/char_cshift_2.f90), had no
// candidate at all.  The walk reads SHIFT flat, which is the same
// column-major element order for every rank, so the rank only changes the
// SIGNATURE — hence a rank template parameter rather than a second body.
template<typename T, int N, int M>
inline arr<T, N> cshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift,
                        int dim) {
    arr<T, N> r;
    r._dims = a.dims(); r._lb.fill(1);
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    // An ABSENT optional INTEGER actual arrives as 0 (the lowering's
    // default for a missing argument), and 0 is not a legal DIM: it is
    // therefore the spelling of \"DIM not present\", whose default is 1
    // (F2018 16.9.50 / 16.9.71).
    if (dim == 0) dim = 1;
    int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    int n = a._dims[d];
    if (n <= 0) return r;
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k-1] * a._dims[k-1];
    const T* src = a.data();
    const int a_step = a.elem_step();
    const f2c_i4* sh = shift.data();
    const int sh_step = shift.elem_step();
    long long total = a.capacity();
    for (long long lin = 0; lin < total; ++lin) {
        long long rem = lin;
        int coords[N];
        for (int k = 0; k < N; ++k) { coords[k] = (int)(rem % a._dims[k]); rem /= a._dims[k]; }
        long long col = 0, cs = 1;
        for (int k = 0; k < N; ++k) {
            if (k == d) continue;
            col += (long long)coords[k] * cs;
            cs *= a._dims[k];
        }
        f2c_i4 s = sh[col * sh_step];
        int src_d = (int)(((coords[d] + s) % n + n) % n);
        long long src_off = 0;
        for (int k = 0; k < N; ++k) {
            int c = (k == d) ? src_d : coords[k];
            src_off += (long long)c * stride[k];
        }
        r._data.data()[lin] = src[src_off * a_step];
    }
    return r;
}

template<typename T, int N, int M, typename I,
         typename std::enable_if<!std::is_same<I, f2c_i4>::value, int>::type = 0>
inline arr<T, N> cshift(const arr<T, N>& a, const arr<I, M>& shift, int dim) {
    arr<f2c_i4, 1> s4;
    s4._dims = {static_cast<int>(shift.capacity())}; s4._lb = {1};
    s4._data.resize((int)shift.capacity()); s4._p = s4._data.data();
    for (long long i = 0; i < (long long)shift.capacity(); ++i)
        s4._data.data()[i] = static_cast<f2c_i4>(shift.flat_elem(static_cast<int>(i)));
    return cshift(a, s4, dim);
}

// CSHIFT over a DESCRIPTOR array with a per-slice SHIFT array — the same
// pairing as above, where only the ARRAY crosses as a descriptor (an
// ALLOCATABLE / assumed-shape array whose SHIFT is an ordinary value).  The
// omitted DIM defaults to 1 (F2018 16.9.50), which is why both arities exist.
template<typename A, typename Sh,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && is_f2c_array_v<Sh>, int> = 0>
inline auto cshift(const A& a, const Sh& shift) {
    return cshift(a.to_arr(), shift, 1);
}

template<typename A, typename Sh,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && is_f2c_array_v<Sh>, int> = 0>
inline auto cshift(const A& a, const Sh& shift, int dim) {
    return cshift(a.to_arr(), shift, dim);
}

// The SAME pair where the ARRAY is an owning ``arr`` and SHIFT is a per-slice
// INTEGER array of ANY other width.  The rank template above spells SHIFT as
// ``arr<I, M>`` with ``I`` excluded from ``f2c_i4``, but it has NO DIM-less
// arity — and the DIM-less form is Fortran's default DIM=1 (F2018 16.9.50).
// Measured (gfortran.dg/shift-kind.f90: ``b = cshift(a, sh1)`` on a rank-2
// ``a`` with ``integer(kind=1) :: sh1(3)``).  A ``f2c_i4`` SHIFT needs no
// rule here: the DIM-less scalar/``arr<f2c_i4, M>`` forms above already
// answer it.
template<typename T, int N, int M, typename I,
         typename std::enable_if_t<
             !std::is_same<I, f2c_i4>::value, int> = 0>
inline arr<T, N> cshift(const arr<T, N>& a, const arr<I, M>& shift) {
    return cshift(a, shift, 1);
}
template<typename T, int N, int M>
inline arr<T, N> cshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift) {
    return cshift(a, shift, 1);
}

// The same pair where the SHIFT array crosses as ANY other array operand and
// the ARRAY itself is an owning ``arr``.  The rank template above requires
// SHIFT to be an ``arr`` too, and the bridge above requires ARRAY to be a
// non-owning view, so a call with both an owning ARRAY and a native-descriptor
// SHIFT — ``cshift(a, sh1, 1)`` where ``a`` is a fixed-shape array and ``sh1``
// an ALLOCATABLE ``integer :: sh1(:,:)`` — had no candidate at all
// (measured: gap_dg_cshift_2).  The shift walk reads SHIFT's elements in
// column-major order (``shift.data()[k]`` is the same order for every
// representation that answers data()), so it only needs the operand's flat
// element count and pointer — which is exactly what ``array_operand_*``
// states for every array kind in this runtime.
template<typename A, typename Sh,
         typename std::enable_if_t<
             _is_owning_arr<std::decay_t<A>>::value
             && _has_to_arr<std::decay_t<Sh>>::value
             && !_is_arr_type<std::decay_t<Sh>>::value, int> = 0>
inline auto cshift(const A& a, const Sh& shift, int dim) {
    return cshift(a, shift.to_arr(), dim);
}

// ── EOSHIFT (end-off shift) ─────────────────────────────────────
// The DEFAULT BOUNDARY of EOSHIFT (F2018 16.9.71: "zero if ARRAY is of type
// integer, real, or complex; .FALSE. if logical; blank if character").  The
// element type states it, and for a type whose value this header cannot name
// (CHARACTER) the owning header overloads the hook — the same dependent-call
// pattern ``reduce_ident_extreme_for`` uses, and for the same reason.
// ``T{}`` is the answer for every arithmetic and LOGICAL element (``f2c_l4``
// value-initializes to .FALSE.); it is also the CHARACTER answer's fallback
// shape, which the string header replaces with blanks (measured on gfortran
// 15.2: ``eoshift(a, 1)`` over CHARACTER(3) leaves three blanks, not three
// NULs).
//
// It is declared BEFORE the first EOSHIFT overload: the DIM-less forms below
// supply this default, and they used to spell it ``T(0)`` — which is not a
// value at all for a CHARACTER element (``fstring<N>(0)`` is an ambiguous
// constructor call, measured: gap_dg_cshift_bounds_1's ``eoshift(b, 1)`` over
// ``character(len=3)``).
template<typename T> inline T eoshift_boundary_for(T) { return T{}; }
template<typename T> inline T eoshift_default_boundary() {
    return eoshift_boundary_for(T{});
}

// The default BOUNDARY as a value CONFORMABLE with *a*'s elements.
//
// EOSHIFT's result "has the same type and type parameters as ARRAY"
// (F2018 16.9.71), and the default BOUNDARY is a blank CHARACTER — so for a
// runtime-length CHARACTER element the blank is as WIDE as the array's
// elements.  That width is not in the element type: ``fstring_dyn`` states
// "a CHARACTER" and nothing about its length, so the array is what says how
// wide the blank must be (``char_array_elem_len``).
//
// Hence this takes the ARRAY.  For every element type whose width its C++
// type states, the answer is the type's own (the primary template); the
// runtime-length CHARACTER form is defined beside ``fstring_dyn`` in
// fortran_string.h, where both the class and the element-length reader are
// complete.  Measured: gap_dg_deferred_character_37's
// ``res2 = eoshift(res1, -1)`` produced a ZERO-WIDTH first element where the
// reference produces ``'  '``, and the packed result then recorded element
// length 0 for the whole array (STOP 14).
template<typename T, int N>
inline T eoshift_default_boundary_of(const arr<T, N>& a) {
    static_cast<void>(a);
    return eoshift_default_boundary<T>();
}

// ── "BOUNDARY was not written" as a VALUE ────────────────────────────────
//
// EOSHIFT's optional arguments are ``[BOUNDARY] [, DIM]`` (F2018 16.9.71), so
// a call that writes DIM by keyword may omit BOUNDARY — and the C++
// spelling the lowering emits is POSITIONAL.  There, a third argument that
// is an INTEGER is ambiguous by construction: ``eoshift(a, shift, 3)`` is
// "DIM = 3" when BOUNDARY is absent and "BOUNDARY = 3" when it is not, and
// the runtime's BOUNDARY parameter has no tag to tell them apart.  Dropping
// the absent slot produced exactly that short call, and an INTEGER element
// BOUNDARY could then be read as DIM (measured: gap_dg_shift-kind_2 and
// gap_dg_optional_dim_3 both shifted along dimension 0).
//
// So the lowering fills the slot instead, with THIS value: the element
// type's default boundary, as a type that converts to whatever the callee's
// BOUNDARY parameter is.  One value, no overload and no table of element
// types — ``eoshift_default_boundary<T>()`` is the single authority for
// "what an absent BOUNDARY means", and it is already overloaded per element
// family (the string header replaces ``T{}`` with blanks).
struct default_boundary_t {
    template<typename T>
    operator T() const { return eoshift_default_boundary<T>(); }
};
inline constexpr default_boundary_t default_boundary{};

// ── "this actual IS the BOUNDARY" as a fact of the TYPE ──────────────────
//
// The position of EOSHIFT's BOUNDARY is only ambiguous when the C++ call is
// POSITIONAL and BOUNDARY could be read as DIM.  The overloads below tell the
// two apart by type — "BOUNDARY is not INTEGER" — which is true for every
// element type EXCEPT INTEGER, and INTEGER is a perfectly legal element type:
// ``eoshift([1,2,3], 4, boundary=42)`` has an INTEGER BOUNDARY and no DIM at
// all.  Every candidate with three arguments reads its third as DIM, so the
// call bound ``42`` to DIM, found the dimension out of range, and returned
// the array unchanged (measured; and the same call with FOUR arguments read
// ``eoshift(c, 1, 33, 1)`` as DIM=33 — the standard's ``BOUNDARY`` first).
//
// The lowering therefore STATES which actual is the boundary, through this
// wrapper, whenever it emits one.  A wrapped boundary can never be mistaken
// for DIM: it is not an integer type, so every "BOUNDARY is not INTEGER"
// overload matches it exactly while the DIM-taking ones need a conversion
// this type does not offer.  The element type is not part of the tag — the
// implementation already converts the boundary to the array's element type
// (``static_cast<T>``), exactly as ``default_boundary_t`` relies on.
template<typename B>
struct eoshift_boundary_t {
    B value;
};

// Whether a type IS a tagged boundary.  Every generic ``B boundary``
// overload excludes it, so a tagged actual has exactly ONE candidate — the
// tagged overload written for its argument order.  Without the exclusion a
// tag is a non-integral, non-array type like any other and the generic arm
// for the same argument list matched it too, which is an ambiguity rather
// than a fix.
template<typename B>
struct is_eoshift_boundary : std::false_type {};
template<typename B>
struct is_eoshift_boundary<eoshift_boundary_t<B>> : std::true_type {};

template<typename B>
inline eoshift_boundary_t<std::decay_t<B>> eoshift_boundary(B&& v) {
    return eoshift_boundary_t<std::decay_t<B>>{std::forward<B>(v)};
}

// The VALUE behind a boundary actual, tagged or not.  Overloaded on the
// wrapper rather than tested with ``if constexpr`` at each use, so a walk
// that reads ``boundary`` stays a single expression.
template<typename B>
inline const B& _eoshift_unwrap(const B& v) { return v; }
template<typename B>
inline const B& _eoshift_unwrap(const eoshift_boundary_t<B>& v) {
    return v.value;
}

// The TAG's only route to the implementation.  Every tagged overload
// forwards here rather than to another ``eoshift`` overload: re-entering
// overload resolution with an unwrapped value landed on the element-typed
// ``(a, shift, dim, B)`` form, whose ``static_cast<T>(boundary)`` is not a
// conversion the tag offers — an error the compiler reported as
// "invalid static_cast from f2c::eoshift_boundary_t<int> to int".  Which of
// the two implementations runs is decided by the boundary's SHAPE, the same
// ``_has_to_arr`` test the untagged overloads use.
template<typename T, int N, typename B,
         typename std::enable_if_t<!_has_to_arr<std::decay_t<B>>::value,
                                   int> = 0>
inline arr<T, N> _eoshift_dispatch(const arr<T, N>& a, f2c_i4 shift, int dim,
                                   const eoshift_boundary_t<B>& boundary) {
    return _eoshift_impl(a, shift, dim, static_cast<T>(boundary.value));
}

template<typename T, int N, typename B,
         typename std::enable_if_t<_has_to_arr<std::decay_t<B>>::value, int> = 0>
inline arr<T, N> _eoshift_dispatch(const arr<T, N>& a, f2c_i4 shift, int dim,
                                   const eoshift_boundary_t<B>& boundary) {
    return _eoshift_impl(a, shift, dim, boundary.value);
}


// No-DIM form (Fortran default DIM=1): legal for any rank.
template<typename T, int N>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift) {
    return eoshift(a, shift, 1, eoshift_default_boundary_of(a));
}

// A SHIFT of any other INTEGER width is the same value.  SHIFT is a scalar
// INTEGER (F2018 16.9.72), and which C++ width the compiler picked for it is
// a property of the DECLARATION, not of the argument — a `LOGICAL(1)`-sized
// door, `INTEGER*1`, or an 8-byte INTEGER under ``-i8`` all reach here as
// different C++ types.  Without this widening an EOSHIFT whose SHIFT is not
// exactly ``f2c_i4`` had no candidate at all, while the CSHIFT beside it
// did (see the same overload there) — one intrinsic working and its
// neighbour not, for identical argument shapes.
template<typename T, int N, typename S,
         typename std::enable_if<std::is_integral<S>::value &&
                                 !std::is_same<S, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, S shift) {
    return eoshift(a, static_cast<f2c_i4>(shift), 1,
                   eoshift_default_boundary_of(a));
}

// Multi-dimensional EOSHIFT along ``dim``: out(i) = in(i + shift) with the
// vacated tail filled by ``boundary`` (default 0).  Generic over N via
// column-major linear decode.
// The ``(shift, DIM, BOUNDARY)`` order, kept because the lowering also
// emits arguments in the order a caller wrote them.  BOUNDARY is recognised
// as "not an INTEGER", which is exactly the test that tells the two
// argument orders apart — without it BOTH spellings are equally good
// candidates for the standard order and the call is ambiguous (measured:
// ``eoshift(a, 1, logical_bound, integer_dim)``).
template<typename T, int N>
inline arr<T, N> _eoshift_impl(const arr<T, N>& a, f2c_i4 shift, int dim,
                               T boundary) {
    arr<T, N> r;
    r._dims = a.dims(); r._lb.fill(1);
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    // An ABSENT optional INTEGER actual arrives as 0 (the lowering's
    // default for a missing argument), and 0 is not a legal DIM: it is
    // therefore the spelling of \"DIM not present\", whose default is 1
    // (F2018 16.9.50 / 16.9.71).
    if (dim == 0) dim = 1;
    int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    int n = a._dims[d];
    if (n <= 0) return r;
    std::fill(r._data.begin(), r._data.end(), boundary);
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k-1] * a._dims[k-1];
    const T* src = a.data();
    const int a_step = a.elem_step();
    long long total = a.capacity();
    for (long long lin = 0; lin < total; ++lin) {
        long long rem = lin;
        int coords[N];
        for (int k = 0; k < N; ++k) { coords[k] = (int)(rem % a._dims[k]); rem /= a._dims[k]; }
        int src_d = coords[d] + (int)shift;
        if (src_d < 0 || src_d >= n) continue;  // boundary already filled
        long long src_off = 0;
        for (int k = 0; k < N; ++k) {
            int c = (k == d) ? src_d : coords[k];
            src_off += (long long)c * stride[k];
        }
        r._data.data()[lin] = src[src_off * a_step];
    }
    return r;
}
// ── BOUNDARY as an ARRAY ─────────────────────────────────────────────
// F2018 16.9.71: BOUNDARY "shall have a rank one less than ARRAY", and its
// elements correspond to the ARRAY subscripts other than DIM.  The source
// may spell it as a pointer array, a section or an assumed-shape view, so
// the runtime reaches it through the same ``to_arr()`` hook every other
// array operand uses and walks it in column-major order — which is the
// order its storage already has, because the dimensions it keeps are the
// ARRAY's, minus DIM.  BOUNDARY is read once per element the shift pushes
// out of range, so each boundary element applies to its whole slice.
template<typename T, int N, typename B,
         typename std::enable_if_t<_has_to_arr<std::decay_t<B>>::value
                                   && (N >= 2), int> = 0>
inline arr<T, N> _eoshift_impl(const arr<T, N>& a, f2c_i4 shift, int dim,
                               const B& boundary) {
    arr<T, N> r;
    r._dims = a.dims(); r._lb.fill(1);
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    if (dim == 0) dim = 1;
    const int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    const int n = a._dims[d];
    if (n <= 0) return r;
    const auto bv = boundary.to_arr();
    const auto* bd = bv.data();
    const long long bsize = (long long)bv.capacity();
    // The boundary's shape in the ARRAY's subscript order with DIM
    // dropped, and its column-major strides.
    int bdims[N]; int nb = 0;
    for (int k = 0; k < N; ++k) if (k != d) bdims[nb++] = a._dims[k];
    long long bs[N]; bs[0] = 1;
    for (int k = 1; k < nb; ++k) bs[k] = bs[k - 1] * bdims[k - 1];
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k - 1] * a._dims[k - 1];
    const T* src = a.data();
    const int a_step = a.elem_step();
    const long long total = a.capacity();
    for (long long lin = 0; lin < total; ++lin) {
        long long rem = lin;
        int coords[N];
        for (int k = 0; k < N; ++k) { coords[k] = (int)(rem % a._dims[k]); rem /= a._dims[k]; }
        const int src_d = coords[d] + (int)shift;
        if (src_d >= 0 && src_d < n) {
            long long src_off = 0;
            for (int k = 0; k < N; ++k) {
                const int c = (k == d) ? src_d : coords[k];
                src_off += (long long)c * stride[k];
            }
            r._data.data()[lin] = src[src_off * a_step];
        } else {
            long long bo = 0; int j = 0;
            for (int k = 0; k < N; ++k)
                if (k != d) bo += (long long)coords[k] * bs[j++];
            r._data.data()[lin] = (bo >= 0 && bo < bsize) ? bd[bo] : T{};
        }
    }
    return r;
}

// The two BOUNDARY spellings dispatch to the one implementation above rather
// than to each other.  Forwarding ``static_cast<T>(boundary)`` re-entered
// overload resolution, and when ``T`` is itself INTEGER (``f2c_i4``) it
// selected this same ``f2c_i4 boundary`` overload again — unbounded recursion,
// measured as SIGSEGV in ``gap_dg_bound_7``'s ``eoshift(i, -1)`` on an
// ``integer`` array.
template<typename T, int N, typename B,
         typename std::enable_if_t<!std::is_integral<B>::value
                                   && !_has_to_arr<std::decay_t<B>>::value
                                   && !is_eoshift_boundary<
                                          std::decay_t<B>>::value,
                                   int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift, int dim,
                         B boundary) {
    return _eoshift_impl(a, shift, dim, static_cast<T>(boundary));
}

template<typename T, int N, typename B,
         typename std::enable_if_t<_has_to_arr<std::decay_t<B>>::value, int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift, int dim,
                         const B& boundary) {
    return _eoshift_impl(a, shift, dim, boundary);
}

// An ARRAY boundary with an ARRAY shift, DIM-less: the two boundary shapes
// the walk takes are independent of the SHIFT's shape, so this only
// supplies the DIM default (F2018 16.9.71) and forwards to the
// ``(shift, dim, boundary)`` walk whose boundary arm is selected by
// ``_has_to_arr`` — the same arms the scalar-shift forms use.
template<typename T, int N, int M, typename B,
         typename std::enable_if_t<_has_to_arr<std::decay_t<B>>::value,
                                   int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift,
                         const B& boundary) {
    return eoshift(a, shift, 1, boundary);
}

template<typename T, int N>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift, int dim,
                         f2c_i4 boundary) {
    return _eoshift_impl(a, shift, dim, static_cast<T>(boundary));
}

template<typename T, int N>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift, int dim) {
    return eoshift(a, shift, dim, eoshift_default_boundary_of(a));
}

// ── A TAGGED BOUNDARY (see ``eoshift_boundary_t``) ──────────────────────
//
// The tag makes "this actual is the BOUNDARY" a fact of the TYPE, which is
// what the positional spelling needs: the element-typed overloads below tell
// the two orders apart by "BOUNDARY is not INTEGER", and that test is FALSE
// for an INTEGER array — the very case these overloads exist for.  An exact
// match on ``eoshift_boundary_t`` also outranks every converting candidate,
// so the tag cannot be read as DIM.
//
// All four spellings the source may write are covered: BOUNDARY alone (DIM
// defaults to 1), the standard order BOUNDARY-then-DIM, and the tagged value
// as the fourth argument after an explicit DIM.  Both a scalar and an array
// BOUNDARY are tagged; which implementation runs is decided by
// ``_has_to_arr`` exactly as for the untagged forms.
template<typename T, int N, typename B,
         typename std::enable_if_t<!_has_to_arr<std::decay_t<B>>::value,
                                   int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift, int dim,
                         const eoshift_boundary_t<B>& boundary) {
    return _eoshift_dispatch(a, shift, dim, boundary);
}

template<typename T, int N, typename B,
         typename std::enable_if_t<_has_to_arr<std::decay_t<B>>::value, int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift, int dim,
                         const eoshift_boundary_t<B>& boundary) {
    return _eoshift_dispatch(a, shift, dim, boundary);
}

// ``eoshift(a, shift, boundary)`` — DIM absent, so it defaults to 1
// (F2018 16.9.71).  Without this arm the three-argument call matched the
// ``(a, shift, int dim)`` overload instead, with the BOUNDARY read as DIM:
// ``eoshift([1,2,3], 4, boundary=42)`` shifted along dimension 42, found it
// out of range, and returned its argument unchanged (measured: STOP 4 of
// gap_dg_simplify_eoshift_1, where every shifted element must become 42).
template<typename T, int N, typename S, typename B,
         typename std::enable_if_t<std::is_integral<S>::value, int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, S shift,
                         const eoshift_boundary_t<B>& boundary) {
    return _eoshift_dispatch(a, static_cast<f2c_i4>(shift), 1, boundary);
}

// ``eoshift(a, shift, boundary, dim)`` — the standard's own order
// (F2018 16.9.71 lists BOUNDARY first), which is the order a positional
// call writes.
template<typename T, int N, typename S, typename B,
         typename std::enable_if_t<std::is_integral<S>::value, int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, S shift,
                         const eoshift_boundary_t<B>& boundary, int dim) {
    return _eoshift_dispatch(a, static_cast<f2c_i4>(shift), dim, boundary);
}

// EOSHIFT's optional arguments are ``[BOUNDARY] [, DIM]`` (F2018 16.9.71) —
// BOUNDARY comes FIRST.  The lowering emits them in the order the source
// wrote them, so ``eoshift(a, sh, boundary, dim)`` is the standard spelling
// and ``(shift, dim, boundary)`` is the other order a caller may write.  The
// two are told apart by TYPE: BOUNDARY has the array's ELEMENT type, DIM is
// INTEGER.  Without the standard-order overload the call bound the existing
// ``(shift, int dim, B boundary)`` instead, with BOUNDARY read as DIM —
// measured: ``eoshift(lotto, 1, bound, dimmy)`` returned its argument
// unchanged and stopped the fixture at its first check.
template<typename T, int N, typename S, typename B,
         typename std::enable_if_t<std::is_integral<S>::value
                                   && !std::is_integral<B>::value
                                   && !is_eoshift_boundary<
                                          std::decay_t<B>>::value, int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, S shift, B boundary, int dim) {
    return eoshift(a, static_cast<f2c_i4>(shift), dim, boundary);
}
// `EOSHIFT(A, SHIFT, DIM, BOUNDARY)` — F2018 16.9.72's full argument list —
// reaches, where the BOUNDARY is the element type or a CHARACTER string).
template<typename T, int N, typename S,
         typename std::enable_if<std::is_integral<S>::value &&
                                 !std::is_same<S, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, S shift, int dim) {
    // The default BOUNDARY is the element type's own (see
    // ``eoshift_default_boundary``): zero for a number, .FALSE. for a
    // LOGICAL, blank for CHARACTER.
    return eoshift(a, static_cast<f2c_i4>(shift), dim,
                   eoshift_default_boundary_of(a));
}

template<typename T, int N, typename S, typename B,
         typename std::enable_if<std::is_integral<S>::value &&
                                 !std::is_same<S, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, S shift, int dim, B boundary) {
    return eoshift(a, static_cast<f2c_i4>(shift), dim, boundary);
}

// The DIM-less form with a per-slice SHIFT array — DIM defaults to 1
// (F2018 16.9.71), so ``eoshift(a, shift_array)`` is legal and had no
// candidate (gap_dg_simplify_eoshift_1's ``eoshift(c, shift=[-1,-1,-1])``).
template<typename T, int N, int M>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift) {
    return eoshift(a, shift, 1, eoshift_default_boundary_of(a));
}
template<typename T, int N, int M, typename I,
         typename std::enable_if<!std::is_same<I, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<I, M>& shift) {
    return eoshift(a, shift, 1, eoshift_default_boundary_of(a));
}

// EOSHIFT with a per-slice shift array (same column-index convention as
// the CSHIFT array overload).  SHIFT's rank is N-1 (F2018 16.9.71), and the
// walk reads it FLAT — the same column-major order for every rank — so the
// rank only changes the signature: one body over a rank template parameter,
// exactly as CSHIFT does it.  A rank-ONE-only spelling bound none of the
// standard's higher-rank calls (measured: ``eoshift(a, shift1, 'foo', 2)``
// with a rank-3 ARRAY and ``integer(kind=1) :: shift1(2,4)``,
// gap_dg_char_eoshift_2).
template<typename T, int N, int M, typename B,
         typename std::enable_if_t<
             !_has_to_arr<std::decay_t<B>>::value
             && !_is_owning_arr<std::decay_t<B>>::value, int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift,
                         int dim, B boundary) {
    // A TAGGED boundary states "this is the BOUNDARY, not DIM" (see
    // ``eoshift_boundary_t``); unwrap it here so the walk below keeps
    // working on the value, exactly as the untagged spelling does.
    const auto& _bnd = _eoshift_unwrap(boundary);
    arr<T, N> r;
    r._dims = a.dims(); r._lb.fill(1);
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    // An ABSENT optional INTEGER actual arrives as 0 (the lowering's
    // default for a missing argument), and 0 is not a legal DIM: it is
    // therefore the spelling of \"DIM not present\", whose default is 1
    // (F2018 16.9.50 / 16.9.71).
    if (dim == 0) dim = 1;
    int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    int n = a._dims[d];
    if (n <= 0) return r;
    // BOUNDARY has two SHAPES and they fill differently.  A SCALAR fills
    // every vacated element with itself; an ARRAY is rank one less than
    // ARRAY (F2018 16.9.71), with one element per slice, selected by the
    // subscripts other than DIM in column-major order.  One lambda so the
    // body below reads the value it needs at one place, and so neither
    // shape is approximated by the other.
    const auto _bnd_at = [&](const int (&coords)[N]) -> T {
        if constexpr (_has_to_arr<std::decay_t<decltype(_bnd)>>::value) {
            const auto _bv = _bnd.to_arr();
            long long bo = 0, bs = 1;
            for (int k = 0; k < N; ++k) {
                if (k == d) continue;
                bo += (long long)coords[k] * bs;
                bs *= a._dims[k];
            }
            return (bo >= 0 && bo < (long long)_bv.capacity())
                   ? static_cast<T>(_bv.data()[bo]) : T{};
        } else {
            return static_cast<T>(_bnd);
        }
    };
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k-1] * a._dims[k-1];
    const T* src = a.data();
    const int a_step = a.elem_step();
    const f2c_i4* sh = shift.data();
    const int sh_step = shift.elem_step();
    long long total = a.capacity();
    for (long long lin = 0; lin < total; ++lin) {
        long long rem = lin;
        int coords[N];
        for (int k = 0; k < N; ++k) { coords[k] = (int)(rem % a._dims[k]); rem /= a._dims[k]; }
        long long col = 0, cs = 1;
        for (int k = 0; k < N; ++k) {
            if (k == d) continue;
            col += (long long)coords[k] * cs;
            cs *= a._dims[k];
        }
        int src_d = coords[d] + (int)sh[col * sh_step];
        if (src_d < 0 || src_d >= n) {
            r._data.data()[lin] = _bnd_at(coords);
            continue;
        }
        long long src_off = 0;
        for (int k = 0; k < N; ++k) {
            int c = (k == d) ? src_d : coords[k];
            src_off += (long long)c * stride[k];
        }
        r._data.data()[lin] = src[src_off * a_step];
    }
    return r;
}
// The standard ORDER ``(ARRAY, SHIFT, BOUNDARY, DIM)`` with an ARRAY shift —
// the spelling a caller writes, since BOUNDARY comes before DIM (16.9.71).
// BOUNDARY is told apart from DIM by TYPE: DIM is INTEGER, a boundary is the
// element type or a CHARACTER value.
template<typename T, int N, int M, typename I, typename B,
         typename std::enable_if_t<!std::is_integral<B>::value, int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<I, M>& shift,
                         B boundary, int dim) {
    return eoshift(a, shift, dim, boundary);
}

// The same two forms with a TAGGED boundary — the spelling the lowering
// emits.  ``(shift, BOUNDARY)`` and ``(shift, BOUNDARY, DIM)`` are the two
// orders a source may write, and the DIM-less one defaults DIM to 1
// (F2018 16.9.71).  Both forward to the ``(shift, DIM, boundary)`` walk,
// which unwraps the tag itself — forwarding to an overload with the SAME
// signature (``(shift, dim, tag)``) re-entered this very arm and recursed
// until the stack ran out, which is how the boundary-array case died with
// SIGSEGV rather than a diagnostic.
template<typename T, int N, int M, typename B>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift,
                         const eoshift_boundary_t<B>& boundary) {
    return eoshift(a, shift, 1, boundary);
}

template<typename T, int N, int M, typename B>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift,
                         const eoshift_boundary_t<B>& boundary, int dim) {
    return eoshift(a, shift, dim, boundary);
}

template<typename T, int N, int M, typename I, typename B,
         typename std::enable_if_t<!std::is_same<I, f2c_i4>::value,
                                   int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<I, M>& shift,
                         const eoshift_boundary_t<B>& boundary, int dim) {
    return eoshift(a, shift, dim, boundary);
}

template<typename T, int N, int M>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift,
                         int dim) {
    return eoshift(a, shift, dim, eoshift_default_boundary_of(a));
}

// A per-slice SHIFT array of any other INTEGER width — same widening as the
// scalar forms above and as the CSHIFT array overload.  SHIFT is an INTEGER
// array (F2018 16.9.72), and `INTEGER*1` / an 8-byte INTEGER are the same
// values in a different C++ array type.
template<typename T, int N, int M, typename I,
         typename std::enable_if<!std::is_same<I, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<I, M>& shift, int dim) {
    // The widened copy is FLAT by construction — the only thing the walk
    // below reads is ``shift.data()`` in column-major order — so it is a
    // rank-ONE f2c_i4 array whatever rank SHIFT has (copying SHIFT's own
    // ``_dims``, as the rank-one-only spelling did, no longer even names
    // the same type).
    arr<f2c_i4, 1> s4;
    s4._dims = {static_cast<int>(shift.capacity())}; s4._lb = {1};
    s4._data.resize((int)shift.capacity()); s4._p = s4._data.data();
    for (long long i = 0; i < (long long)shift.capacity(); ++i)
        s4._data.data()[i] = static_cast<f2c_i4>(shift.data()[i]);
    return eoshift(a, s4, dim, eoshift_default_boundary_of(a));
}

template<typename T, int N, int M, typename I, typename B,
         typename std::enable_if<!std::is_same<I, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<I, M>& shift,
                         int dim, B boundary) {
    arr<f2c_i4, 1> s4;
    s4._dims = {static_cast<int>(shift.capacity())}; s4._lb = {1};
    s4._data.resize((int)shift.capacity()); s4._p = s4._data.data();
    for (long long i = 0; i < (long long)shift.capacity(); ++i)
        s4._data.data()[i] = static_cast<f2c_i4>(shift.data()[i]);
    return eoshift(a, s4, dim, boundary);
}

// EOSHIFT over an ABI DESCRIPTOR operand — the same materialization rule the
// CSHIFT overloads above state: write the body once over ``arr<T, N>`` and
// let a descriptor's ``to_arr()`` reach it, so every array representation
// has one answer instead of one per intrinsic.
//
// EOSHIFT's optional arguments are ``[BOUNDARY] [, DIM]`` (F2018 16.9.71) —
// the BOUNDARY comes FIRST, unlike CSHIFT's DIM.  The lowering emits them
// positionally in the order written, so the third argument may be either a
// DIM (INTEGER) or a BOUNDARY (the array's element type): the two are told
// apart by TYPE, the same rule the reductions use for DIM versus MASK.
template<typename A, typename S,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && std::is_integral<S>::value, int> = 0>
inline auto eoshift(const A& a, S shift) {
    return eoshift(a.to_arr(), static_cast<f2c_i4>(shift));
}

template<typename A, typename S,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && std::is_integral<S>::value, int> = 0>
inline auto eoshift(const A& a, S shift, int dim) {
    return eoshift(a.to_arr(), static_cast<f2c_i4>(shift), dim);
}

// SHIFT is an ARRAY (per-slice shifts) and the third argument is a SCALAR
// BOUNDARY.  An ARRAY boundary is the separate overload below (its own
// element-per-slice rule), and excluding it here is what keeps the two from
// being equally good candidates.
template<typename A, typename Sh, typename Bnd,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && is_f2c_array_v<Sh>
             && !is_f2c_array_v<Bnd>
             && !std::is_integral<Bnd>::value, int> = 0>
inline auto eoshift(const A& a, const Sh& shift, Bnd boundary) {
    return eoshift(a.to_arr(), shift, 1, boundary);
}

// The same descriptor forms, with the boundary TAGGED (see
// ``eoshift_boundary_t``): the tag is forwarded unchanged, so it reaches the
// ``arr<T, N>`` overloads that unwrap it.
template<typename A, typename Sh, typename B,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && is_f2c_array_v<Sh>, int> = 0>
inline auto eoshift(const A& a, const Sh& shift,
                    const eoshift_boundary_t<B>& boundary) {
    return eoshift(a.to_arr(), shift, 1, boundary);
}

template<typename A, typename S, typename B,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && std::is_integral<S>::value, int> = 0>
inline auto eoshift(const A& a, S shift,
                    const eoshift_boundary_t<B>& boundary) {
    return eoshift(a.to_arr(), static_cast<f2c_i4>(shift), 1, boundary);
}

template<typename A, typename S, typename B,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && std::is_integral<S>::value, int> = 0>
inline auto eoshift(const A& a, S shift, int dim,
                    const eoshift_boundary_t<B>& boundary) {
    return eoshift(a.to_arr(), static_cast<f2c_i4>(shift), dim, boundary);
}

template<typename A, typename S, typename B,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && std::is_integral<S>::value, int> = 0>
inline auto eoshift(const A& a, S shift,
                    const eoshift_boundary_t<B>& boundary, int dim) {
    return eoshift(a.to_arr(), static_cast<f2c_i4>(shift), dim, boundary);
}

// A tagged boundary with an ARRAY shift in the standard order.
template<typename A, typename Sh, typename B,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && is_f2c_array_v<Sh>, int> = 0>
inline auto eoshift(const A& a, const Sh& shift,
                    const eoshift_boundary_t<B>& boundary, int dim) {
    return eoshift(a.to_arr(), shift, dim, boundary);
}

template<typename A, typename S, typename Bnd,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && std::is_integral<S>::value, int> = 0>
inline auto eoshift(const A& a, S shift, int dim, Bnd boundary) {
    return eoshift(a.to_arr(), static_cast<f2c_i4>(shift), dim, boundary);
}

// The SHIFT-array pairing: only the ARRAY is a descriptor.
template<typename A, typename Sh,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && is_f2c_array_v<Sh>, int> = 0>
inline auto eoshift(const A& a, const Sh& shift) {
    return eoshift(a.to_arr(), shift, 1);
}

template<typename A, typename Sh,
         typename std::enable_if_t<
             _has_to_arr<std::decay_t<A>>::value
             && !_is_owning_arr<std::decay_t<A>>::value
             && is_f2c_array_v<Sh>, int> = 0>
inline auto eoshift(const A& a, const Sh& shift, int dim) {
    return eoshift(a.to_arr(), shift, dim);
}

// EOSHIFT with an ARRAY BOUNDARY (F2018 16.9.71): when DIM is absent the
// default is 1 and BOUNDARY has one value per SLICE — the same shape SHIFT
// has — so slice *j* shifts by ``shift[j]`` and pads with ``boundary[j]``.
// Only the scalar-boundary forms existed, so this standard-compliant call
// had no candidate at all (gap_dg_shift-alloc).
template<typename T, int N, int M, typename B, int K>
inline arr<T, N> _eoshift_arr_boundary_impl(const arr<T, N>& a,
                                            const arr<f2c_i4, M>& shift,
                                            const arr<B, K>& boundary,
                                            int dim) {
    arr<T, N> r;
    r._dims = a.dims(); r._lb.fill(1);
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    if (dim == 0) dim = 1;                 // DIM omitted → 1
    int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    int n = a._dims[d];
    if (n <= 0) return r;
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k-1] * a._dims[k-1];
    const T* src = a.data();
    const int a_step = a.elem_step();
    const auto* sh = shift.data();
    const int sh_step = shift.elem_step();
    const auto* bd = boundary.data();
    const int bd_step = boundary.elem_step();
    long long total = a.capacity();
    for (long long lin = 0; lin < total; ++lin) {
        long long rem = lin;
        int coords[N];
        for (int k = 0; k < N; ++k) { coords[k] = (int)(rem % a._dims[k]); rem /= a._dims[k]; }
        long long col = 0, cs = 1;
        for (int k = 0; k < N; ++k) {
            if (k == d) continue;
            col += (long long)coords[k] * cs;
            cs *= a._dims[k];
        }
        int s = (int)sh[col * sh_step];
        // F2018 16.9.71: result(i) = ARRAY(i + SHIFT), so the SOURCE index
        // moves the opposite way from the result's.  Subtracting here made
        // every array-boundary call shift in the wrong direction (measured:
        // gap_dg_eoshift_6, where the fixture's own subroutine — which adds —
        // disagreed with the intrinsic on every element).
        int src_d = coords[d] + s;
        if (src_d < 0 || src_d >= n) {
            r._data.data()[lin] = static_cast<T>(bd[col * bd_step]);
        } else {
            long long src_off = 0;
            for (int k = 0; k < N; ++k) {
                int c = (k == d) ? src_d : coords[k];
                src_off += (long long)c * stride[k];
            }
            r._data.data()[lin] = src[src_off * a_step];
        }
    }
    return r;
}

template<typename T, int N, int M, typename B, int K>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift,
                         const arr<B, K>& boundary) {
    return _eoshift_arr_boundary_impl(a, shift, boundary, 1);
}

// The same DIM-less pair with a SHIFT of any OTHER integer width: the walk
// reads the shift flat (``sh[col]``, cast to int), so the width is only a
// signature difference.  Without it such a call matched only the generic
// array-operand form, which forwards to exactly this shape and therefore
// recursed ("use of 'auto ...' before deduction of 'auto'" — measured:
// gfortran.dg/shift-kind.f90's ``eoshift(a, shift=sh1, boundary=bo)`` with
// ``integer(kind=1) :: sh1(3)``).
template<typename T, int N, int M, typename I, typename B, int K,
         typename std::enable_if_t<!std::is_same<I, f2c_i4>::value, int> = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<I, M>& shift,
                         const arr<B, K>& boundary) {
    arr<f2c_i4, 1> s4;
    s4._dims = {static_cast<int>(shift.capacity())}; s4._lb = {1};
    s4._data.resize((int)shift.capacity()); s4._p = s4._data.data();
    for (long long i = 0; i < (long long)shift.capacity(); ++i)
        s4._data.data()[i] = static_cast<f2c_i4>(shift.flat_elem(static_cast<int>(i)));
    return _eoshift_arr_boundary_impl(a, s4, boundary, 1);
}

template<typename T, int N, int M, typename B, int K>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, M>& shift,
                         int dim, const arr<B, K>& boundary) {
    return _eoshift_arr_boundary_impl(a, shift, boundary, dim);
}

// The DESCRIPTOR ARRAY with array SHIFT and array BOUNDARY — same
// materialization rule as the other descriptor forwards.
template<typename A, typename Sh, typename Bd,
         typename std::enable_if_t<
             is_abi_descriptor<std::decay_t<A>>::value
             && is_f2c_array_v<Sh> && is_f2c_array_v<Bd>, int> = 0>
inline auto eoshift(const A& a, const Sh& shift, const Bd& boundary) {
    return eoshift(a.to_arr(), shift, boundary);
}

// ── EOSHIFT / CSHIFT with ANY array representation in ANY position ──
//
// SHIFT and BOUNDARY are array VALUED when the source gives them arrays
// (F2018 16.9.71/16.9.53), and the representations the transpiler emits for
// an array are not interchangeable at the call site: a POINTER array is
// ``ptr_array<T>``, an assumed-shape dummy and a section are descriptors and
// views.  Every operand therefore goes through ONE materialization hook — the
// same ``to_arr()`` rule PACK's operands use — and the overloads below are
// its call sites, spelled for the two argument ORDERS a caller may write.
// Without them ``eoshift(a, shift_ptr, b, dim)`` and
// ``eoshift(descriptor, shift_arr, boundary, dim)`` had no candidate at all
// (measured: gap_dg_eoshift_5, gap_dg_eoshift_6, gap_dg_zero_sized_1).
template<typename X, typename = void>
struct _eoshift_operand {
    static const X& get(const X& x) { return x; }
};
template<typename X>
struct _eoshift_operand<X, std::enable_if_t<
        _has_to_arr<std::decay_t<X>>::value
        && !_is_owning_arr<std::decay_t<X>>::value>> {
    static auto get(const X& x) { return x.to_arr(); }
};
template<typename X>
inline auto _eoshift_arg(const X& x) { return _eoshift_operand<X>::get(x); }

// (ARRAY, SHIFT, DIM, BOUNDARY) with a SCALAR BOUNDARY.  BOUNDARY is
// recognised as "not an INTEGER", which is the test that tells this order
// from the standard one when BOTH trailing arguments could convert to each
// other's parameter: without it ``eoshift(a, shift, boundary, dim)`` with a
// REAL BOUNDARY bound THIS overload (float→int is a standard conversion),
// reading BOUNDARY as DIM — measured as gap_dg_eoshift_5 shifting along
// dimension 0 and padding with the dimension number.
template<typename A, typename Sh, typename Bnd,
         typename std::enable_if_t<
             is_f2c_array_v<A> && is_f2c_array_v<Sh>
             && !is_f2c_array_v<Bnd>
             && !std::is_integral<std::decay_t<Bnd>>::value, int> = 0>
inline auto eoshift(const A& a, const Sh& shift, int dim, Bnd boundary) {
    return eoshift(_eoshift_arg(a), _eoshift_arg(shift), dim, boundary);
}

// (ARRAY, SHIFT, BOUNDARY, DIM) — the standard's own order, with a SCALAR
// BOUNDARY.  Its mirror image: DIM must BE an integer here, so the two
// overloads above and below can never both be viable for one call.
template<typename A, typename Sh, typename Bnd, typename D,
         typename std::enable_if_t<
             is_f2c_array_v<A> && is_f2c_array_v<Sh>
             && !is_f2c_array_v<Bnd>
             && std::is_integral<std::decay_t<D>>::value, int> = 0>
inline auto eoshift(const A& a, const Sh& shift, Bnd boundary, D dim) {
    return eoshift(_eoshift_arg(a), _eoshift_arg(shift),
                   static_cast<int>(dim), boundary);
}

// (ARRAY, SHIFT, BOUNDARY, DIM) with an ARRAY BOUNDARY.
template<typename A, typename Sh, typename Bd, typename D,
         typename std::enable_if_t<
             is_f2c_array_v<A> && is_f2c_array_v<Sh>
             && is_f2c_array_v<Bd>
             && std::is_integral<std::decay_t<D>>::value, int> = 0>
inline auto eoshift(const A& a, const Sh& shift, const Bd& boundary, D dim) {
    return eoshift(_eoshift_arg(a), _eoshift_arg(shift), _eoshift_arg(boundary),
                   static_cast<int>(dim));
}

// (ARRAY, SHIFT, BOUNDARY) with an array BOUNDARY and DIM absent.
//
// The descriptor ARRAY is EXCLUDED here: the earlier descriptor-specialised
// overload states exactly this call (`is_abi_descriptor<A>`) and both
// matched, so a rank-2 ALLOCATABLE base made the call AMBIGUOUS — measured
// on gfortran.dg/shift-alloc.f90's ``integer, allocatable :: a(:,:)`` with
// ``eoshift(a, shift=sh, boundary=bo)``.  One overload per shape: the
// descriptor one wins for a descriptor, this one for every other array.
template<typename A, typename Sh, typename Bd,
         typename std::enable_if_t<
             !is_abi_descriptor<std::decay_t<A>>::value
             && is_f2c_array_v<A> && is_f2c_array_v<Sh>
             && is_f2c_array_v<Bd>, int> = 0>
inline auto eoshift(const A& a, const Sh& shift, const Bd& boundary) {
    return eoshift(_eoshift_arg(a), _eoshift_arg(shift),
                   _eoshift_arg(boundary));
}

// (ARRAY, SHIFT, BOUNDARY) with a scalar BOUNDARY and DIM absent.
template<typename A, typename Sh, typename Bnd,
         typename std::enable_if_t<
             is_f2c_array_v<A> && is_f2c_array_v<Sh>
             && !is_f2c_array_v<Bnd>, int> = 0>
inline auto eoshift(const A& a, const Sh& shift, Bnd boundary) {
    return eoshift(_eoshift_arg(a), _eoshift_arg(shift), 1, boundary);
}

// ── PACK (masked selection — unified over array_traits<A>) ──────
template<typename A, typename M,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && (is_f2c_array_v<M> || is_mask_array_v<M>),
                          int> = 0>
inline auto pack(const A& a, const M& mask) {
    if constexpr (_is_packed_char_desc_v<A>) {
        return pack(a.to_arr(), mask);
    } else {
        using TraitsA = array_traits<std::decay_t<A>>;
        using T = std::decay_t<f2c_elem_t<A>>;
        const std::size_t na = TraitsA::size(a);
        std::size_t cnt = 0;
        for (std::size_t i = 0; i < na; ++i)
            if (mask_at(mask, static_cast<int>(i))) ++cnt;
        arr<T, 1> r;
        r._dims = {static_cast<int>(cnt)};
        r._lb.fill(1);
        r._data.resize(cnt);
        r._p = r._data.data();
        std::size_t j = 0;
        if constexpr (TraitsA::has_data) {
            if (TraitsA::runtime_contiguous(a)) {
                const auto* ad = TraitsA::data(a);
                for (std::size_t i = 0; i < na; ++i)
                    if (mask_at(mask, static_cast<int>(i)))
                        r._data.data()[j++] = static_cast<T>(ad[i]);
                return r;
            }
        }
        for (std::size_t i = 0; i < na; ++i)
            if (mask_at(mask, static_cast<int>(i)))
                r._data.data()[j++] = static_cast<T>(TraitsA::flat_elem(a, i));
        return r;
    }
}

template<typename A, typename M,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && is_scalar_mask<M>::value, int> = 0>
inline auto pack(const A& a, M mask) {
    if constexpr (_is_packed_char_desc_v<A>) {
        return pack(a.to_arr(), mask);
    } else {
        using TraitsA = array_traits<std::decay_t<A>>;
        using T = std::decay_t<f2c_elem_t<A>>;
        const std::size_t na = static_cast<bool>(mask) ? TraitsA::size(a) : 0;
        arr<T, 1> r;
        r._dims = {static_cast<int>(na)};
        r._lb.fill(1);
        r._data.resize(na);
        r._p = r._data.data();
        if (na == 0) return r;
        if constexpr (TraitsA::has_data) {
            if (TraitsA::runtime_contiguous(a)) {
                const auto* ad = TraitsA::data(a);
                for (std::size_t i = 0; i < na; ++i)
                    r._data.data()[i] = static_cast<T>(ad[i]);
                return r;
            }
        }
        for (std::size_t i = 0; i < na; ++i)
            r._data.data()[i] = static_cast<T>(TraitsA::flat_elem(a, i));
        return r;
    }
}

template<typename A, typename M, typename V,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && (is_f2c_array_v<M> || is_mask_array_v<M>)
                          && is_f2c_array_v<V>
                          && _f2c_traits_has_flat_elem<V>::value, int> = 0>
inline auto pack(const A& a, const M& mask, const V& vector) {
    if constexpr (_is_packed_char_desc_v<A>) {
        return pack(a.to_arr(), mask, vector);
    } else {
        using TraitsA = array_traits<std::decay_t<A>>;
        using TraitsV = array_traits<std::decay_t<V>>;
        using T = std::decay_t<f2c_elem_t<A>>;
        const std::size_t cap = TraitsV::size(vector);
        arr<T, 1> r;
        r._dims = {static_cast<int>(cap)};
        r._lb.fill(1);
        r._data.resize(cap);
        r._p = r._data.data();
        if constexpr (TraitsV::has_data) {
            if (TraitsV::runtime_contiguous(vector)) {
                const auto* vd = TraitsV::data(vector);
                for (std::size_t i = 0; i < cap; ++i)
                    r._data.data()[i] = static_cast<T>(vd[i]);
            } else {
                for (std::size_t i = 0; i < cap; ++i)
                    r._data.data()[i] = static_cast<T>(TraitsV::flat_elem(vector, i));
            }
        } else {
            for (std::size_t i = 0; i < cap; ++i)
                r._data.data()[i] = static_cast<T>(TraitsV::flat_elem(vector, i));
        }
        const std::size_t na = TraitsA::size(a);
        std::size_t j = 0;
        if constexpr (TraitsA::has_data) {
            if (TraitsA::runtime_contiguous(a)) {
                const auto* ad = TraitsA::data(a);
                for (std::size_t i = 0; i < na && j < cap; ++i)
                    if (mask_at(mask, static_cast<int>(i)))
                        r._data.data()[j++] = static_cast<T>(ad[i]);
                return r;
            }
        }
        for (std::size_t i = 0; i < na && j < cap; ++i)
            if (mask_at(mask, static_cast<int>(i)))
                r._data.data()[j++] = static_cast<T>(TraitsA::flat_elem(a, i));
        return r;
    }
}

template<typename A, typename M, typename V,
         std::enable_if_t<is_f2c_array_v<A>
                          && _f2c_traits_has_flat_elem<A>::value
                          && is_scalar_mask<M>::value
                          && is_f2c_array_v<V>
                          && _f2c_traits_has_flat_elem<V>::value, int> = 0>
inline auto pack(const A& a, M mask, const V& vector) {
    if constexpr (_is_packed_char_desc_v<A>) {
        return pack(a.to_arr(), mask, vector);
    } else {
        using TraitsA = array_traits<std::decay_t<A>>;
        using TraitsV = array_traits<std::decay_t<V>>;
        using T = std::decay_t<f2c_elem_t<A>>;
        const std::size_t cap = TraitsV::size(vector);
        arr<T, 1> r;
        r._dims = {static_cast<int>(cap)};
        r._lb.fill(1);
        r._data.resize(cap);
        r._p = r._data.data();
        if constexpr (TraitsV::has_data) {
            if (TraitsV::runtime_contiguous(vector)) {
                const auto* vd = TraitsV::data(vector);
                for (std::size_t i = 0; i < cap; ++i)
                    r._data.data()[i] = static_cast<T>(vd[i]);
            } else {
                for (std::size_t i = 0; i < cap; ++i)
                    r._data.data()[i] = static_cast<T>(TraitsV::flat_elem(vector, i));
            }
        } else {
            for (std::size_t i = 0; i < cap; ++i)
                r._data.data()[i] = static_cast<T>(TraitsV::flat_elem(vector, i));
        }
        if (!static_cast<bool>(mask)) return r;
        const std::size_t na = TraitsA::size(a);
        const std::size_t m = na < cap ? na : cap;
        if constexpr (TraitsA::has_data) {
            if (TraitsA::runtime_contiguous(a)) {
                const auto* ad = TraitsA::data(a);
                for (std::size_t i = 0; i < m; ++i)
                    r._data.data()[i] = static_cast<T>(ad[i]);
                return r;
            }
        }
        for (std::size_t i = 0; i < m; ++i)
            r._data.data()[i] = static_cast<T>(TraitsA::flat_elem(a, i));
        return r;
    }
}

// ── UNPACK (scatter with fill — unified over array_traits) ──────
template<typename V, typename M, typename F,
         std::enable_if_t<is_f2c_array_v<V>
                          && _f2c_traits_has_flat_elem<V>::value
                          && is_f2c_array_v<M>
                          && _f2c_traits_has_flat_elem<M>::value
                          && (f2c_result_rank_v<M> >= 1)
                          && is_f2c_array_v<F>
                          && _f2c_traits_has_flat_elem<F>::value, int> = 0>
inline arr<std::decay_t<f2c_elem_t<F>>, f2c_result_rank_v<M>>
unpack(const V& vec, const M& mask, const F& field) {
    using TraitsV = array_traits<std::decay_t<V>>;
    using TraitsM = array_traits<std::decay_t<M>>;
    using TraitsF = array_traits<std::decay_t<F>>;
    using T = std::decay_t<f2c_elem_t<F>>;
    constexpr int N = f2c_result_rank_v<M>;
    std::array<int, N> dims{};
    for (int d = 0; d < N; ++d) dims[d] = static_cast<int>(TraitsM::extent(mask, d));
    arr<T, N> r(dims);
    const std::size_t nm = TraitsM::size(mask);
    if constexpr (TraitsF::has_data) {
        if (TraitsF::runtime_contiguous(field)) {
            const auto* fd = TraitsF::data(field);
            for (std::size_t i = 0; i < nm; ++i)
                r._data.data()[i] = static_cast<T>(fd[i]);
        } else {
            for (std::size_t i = 0; i < nm; ++i)
                r._data.data()[i] = static_cast<T>(TraitsF::flat_elem(field, i));
        }
    } else {
        for (std::size_t i = 0; i < nm; ++i)
            r._data.data()[i] = static_cast<T>(TraitsF::flat_elem(field, i));
    }
    const std::size_t nvec = TraitsV::size(vec);
    std::size_t j = 0;
    if constexpr (TraitsV::has_data) {
        if (TraitsV::runtime_contiguous(vec)) {
            const auto* vd = TraitsV::data(vec);
            for (std::size_t i = 0; i < nm && j < nvec; ++i)
                if (mask_at(mask, static_cast<int>(i)))
                    r._data.data()[i] = static_cast<T>(vd[j++]);
            return r;
        }
    }
    for (std::size_t i = 0; i < nm && j < nvec; ++i)
        if (mask_at(mask, static_cast<int>(i))) {
            if constexpr (std::is_same_v<T, fstring_dyn>)
                r._data.data()[i] = TraitsV::flat_elem(vec, j++);
            else
                r._data.data()[i] = static_cast<T>(TraitsV::flat_elem(vec, j++));
        }
    return r;
}

template<typename V, typename M, typename S,
         std::enable_if_t<is_f2c_array_v<V>
                          && _f2c_traits_has_flat_elem<V>::value
                          && is_f2c_array_v<M>
                          && _f2c_traits_has_flat_elem<M>::value
                          && (f2c_result_rank_v<M> >= 1)
                          && !is_f2c_array_v<S>
                          && !_has_to_arr<std::decay_t<S>>::value
                          && std::is_arithmetic_v<std::decay_t<S>>, int> = 0>
inline arr<std::decay_t<f2c_elem_t<V>>, f2c_result_rank_v<M>>
unpack(const V& vec, const M& mask, S fill_val) {
    using TraitsV = array_traits<std::decay_t<V>>;
    using TraitsM = array_traits<std::decay_t<M>>;
    using T = std::decay_t<f2c_elem_t<V>>;
    constexpr int N = f2c_result_rank_v<M>;
    std::array<int, N> dims{};
    for (int d = 0; d < N; ++d) dims[d] = static_cast<int>(TraitsM::extent(mask, d));
    arr<T, N> r(dims);
    const std::size_t nm = TraitsM::size(mask);
    const T fill = static_cast<T>(fill_val);
    std::fill(r._data.begin(), r._data.end(), fill);
    const std::size_t nvec = TraitsV::size(vec);
    std::size_t j = 0;
    if constexpr (TraitsV::has_data) {
        if (TraitsV::runtime_contiguous(vec)) {
            const auto* vd = TraitsV::data(vec);
            for (std::size_t i = 0; i < nm && j < nvec; ++i)
                if (mask_at(mask, static_cast<int>(i)))
                    r._data.data()[i] = static_cast<T>(vd[j++]);
            return r;
        }
    }
    for (std::size_t i = 0; i < nm && j < nvec; ++i)
        if (mask_at(mask, static_cast<int>(i)))
            r._data.data()[i] = static_cast<T>(TraitsV::flat_elem(vec, j++));
    return r;
}

template<typename V, typename M, typename S,
         std::enable_if_t<is_f2c_array_v<V>
                          && _f2c_traits_has_flat_elem<V>::value
                          && is_f2c_array_v<M>
                          && _f2c_traits_has_flat_elem<M>::value
                          && (f2c_result_rank_v<M> >= 1)
                          && !is_f2c_array_v<S>
                          && !_has_to_arr<std::decay_t<S>>::value
                          && !std::is_arithmetic_v<std::decay_t<S>>
                          && !std::is_arithmetic_v<std::decay_t<f2c_elem_t<V>>>
                          && std::is_assignable_v<std::decay_t<f2c_elem_t<V>>&, const S&>,
                          int> = 0>
inline arr<std::decay_t<f2c_elem_t<V>>, f2c_result_rank_v<M>>
unpack(const V& vec, const M& mask, const S& field) {
    using TraitsV = array_traits<std::decay_t<V>>;
    using TraitsM = array_traits<std::decay_t<M>>;
    using T = std::decay_t<f2c_elem_t<V>>;
    constexpr int N = f2c_result_rank_v<M>;
    std::array<int, N> dims{};
    for (int d = 0; d < N; ++d) dims[d] = static_cast<int>(TraitsM::extent(mask, d));
    arr<T, N> r(dims);
    const std::size_t nm = TraitsM::size(mask);
    T fill{};
    if constexpr (std::is_same_v<T, fstring_dyn>) fill.resize(ac_char_len(field));
    fill = field;
    std::fill(r._data.begin(), r._data.end(), fill);
    const std::size_t nvec = TraitsV::size(vec);
    std::size_t j = 0;
    if constexpr (TraitsV::has_data) {
        if (TraitsV::runtime_contiguous(vec)) {
            const auto* vd = TraitsV::data(vec);
            for (std::size_t i = 0; i < nm && j < nvec; ++i)
                if (mask_at(mask, static_cast<int>(i)))
                    r._data.data()[i] = static_cast<T>(vd[j++]);
            return r;
        }
    }
    for (std::size_t i = 0; i < nm && j < nvec; ++i)
        if (mask_at(mask, static_cast<int>(i))) {
            if constexpr (std::is_same_v<T, fstring_dyn>)
                r._data.data()[i] = TraitsV::flat_elem(vec, j++);
            else
                r._data.data()[i] = static_cast<T>(TraitsV::flat_elem(vec, j++));
        }
    return r;
}

// Rank-erased MASK guard for UNPACK.
template<typename V, typename M, typename F,
         std::enable_if_t<is_f2c_array_v<V>
                          && is_f2c_array_v<M>
                          && (f2c_result_rank_v<M> == dynamic_rank), int> = 0>
auto unpack(const V&, const M&, const F&) = delete;

// ── POW (element-wise power for arrays) ──────────────────────
//
// ``A ** B`` is element-wise (F2018 16.9.179), so each element is the SCALAR
// ``f2c::pow`` of the corresponding operands — the one authority for ``**``
// in this runtime.  That is not just delegation for its own sake: the RESULT
// element type is Fortran's rule for the scalar operation, not the base's
// type.  ``INTEGER ** REAL`` is REAL, ``REAL ** COMPLEX`` is COMPLEX, and
// ``INTEGER ** COMPLEX`` is COMPLEX — so the container's element type is
// deduced from the scalar call and can differ from ``T``.  Spelling the
// result as ``arr<T, N>`` truncated those results (and for a COMPLEX ``T``
// it did not even compile: ``static_cast<f2c_c8>(double)`` is ambiguous).
template<typename T, typename U>
using _pow_scalar_t = decltype(f2c::pow(std::declval<T>(), std::declval<U>()));

template<typename X>
inline constexpr bool _is_pow_array_v =
    _has_to_arr<std::decay_t<X>>::value || is_f2c_array_v<X>;

template<typename T, int R>
inline arr<T, R> _pow_materialize(const arrs_section<T, R>& a) {
    // arrs_section::to_arr() flattens to rank 1 for 1-D fused writes, so
    // reshape to the section's true rank R before elementwise pow so outer
    // reductions like sum(pow(sim(:, 1:n), 2), 1) preserve rank R.
    arr<T, R> shaped;
    for (int d = 0; d < R; ++d) shaped._dims[d] = a.extent(d);
    arr<T, 1> flat = a.to_arr();
    shaped._data = std::move(flat._data);
    shaped._p = shaped._data.data();
    return shaped;
}

template<typename T, int N>
inline const arr<T, N>& _pow_materialize(const arr<T, N>& a) {
    return a;
}

template<typename A,
         std::enable_if_t<_has_to_arr<std::decay_t<A>>::value
                          && !_is_arr_type<std::decay_t<A>>::value, int> = 0>
inline auto _pow_materialize(const A& a) {
    constexpr int R = _arr_rank_of<std::decay_t<A>>::value;
    return _cmp_operand<R>(a);
}

// Lazy element-wise power over any _ew-capable array/view/expression and scalar
// exponent: avoids materializing temporary arrays in hot loops such as
// ``sum(vec(:, 2)**2)`` (dftd4/damping/atm.cpp, prima/bobyqb.cpp).
template<typename S>
struct _ew_pow_scalar_fn {
    S y;
    template<typename T>
    __attribute__((always_inline)) auto operator()(const T& x) const {
        if constexpr (std::is_integral_v<S>) {
            if constexpr (sizeof(S) > 4 && (std::is_same_v<T, f2c_i8> || std::is_same_v<T, f2c_r4>
                          || std::is_same_v<T, f2c_r8> || std::is_same_v<T, f2c_r16>
                          || std::is_same_v<T, f2c_c8> || std::is_same_v<T, f2c_c16>)) {
                return f2c::pow(x, y);
            } else {
                return f2c::pow_int(x, static_cast<f2c_i4>(y));
            }
        } else {
            return f2c::pow(x, y);
        }
    }
};

struct _ew_pow_pair_fn {
    template<typename T, typename U>
    __attribute__((always_inline)) auto operator()(const T& x, const U& y) const {
        return f2c::pow(x, y);
    }
};

template<typename A, typename S,
         std::enable_if_t<_ew_operand_v<std::decay_t<A>>
                          && _is_ew_scalar_v<std::decay_t<S>>
                          && !_is_pow_array_v<S>, int> = 0>
__attribute__((always_inline)) inline auto pow(A&& a, S y) {
    return f2c::ew_map<0>(_ew_pow_scalar_fn<std::decay_t<S>>{y}, std::forward<A>(a));
}

template<typename A, typename B,
         std::enable_if_t<_ew_operand_v<std::decay_t<A>>
                          && _ew_operand_v<std::decay_t<B>>, int> = 0>
__attribute__((always_inline)) inline auto pow(A&& a, B&& b) {
    return f2c::ew_map<0>(_ew_pow_pair_fn{}, std::forward<A>(a), std::forward<B>(b));
}

// Integer exponent fallback for non-_ew arrays.
template<typename T, int N, typename I,
         std::enable_if_t<!_is_ew_elem_v<T> && std::is_integral_v<I>, int> = 0>
inline arr<T, N> pow(const arr<T, N>& a, I m) {
    return pow_int(a, static_cast<f2c_i4>(m));
}

template<typename T, int N, typename U,
         typename std::enable_if_t<!_is_ew_elem_v<T>
                                   && !std::is_integral_v<std::decay_t<U>>
                                   && !_is_pow_array_v<U>, int> = 0>
inline arr<_pow_scalar_t<T, U>, N> pow(const arr<T, N>& a, U y) {
    using R = _pow_scalar_t<T, U>;
    int n = a.capacity(); auto* d = a.data();
    arr<R, N> r; r._dims = a.dims(); r._data.resize(n); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data.data()[i] = f2c::pow(d[i], y);
    return r;
}

// Element-wise array ** array fallback for non-_ew arrays.
template<typename T, typename U, int N, int M,
         std::enable_if_t<(!_is_ew_elem_v<T> || !_is_ew_elem_v<U>)
                          && (N == M || N == 1 || M == 1), int> = 0>
inline auto pow(const arr<T, N>& a, const arr<U, M>& b)
    -> arr<_pow_scalar_t<T, U>, (N == 1 && M > 1) ? M : N> {
    using R = _pow_scalar_t<T, U>;
    constexpr int OutR = (N == 1 && M > 1) ? M : N;
    arr<R, OutR> r = [&]() {
        if constexpr (N == 1 && M > 1)
            return arr<R, OutR>(typename arr<R, OutR>::_uninit_tag{}, b.dims());
        else
            return arr<R, OutR>(typename arr<R, OutR>::_uninit_tag{}, a.dims());
    }();
    const int n = a.capacity();
    const T* ap = a.data();
    const U* bp = b.data();
    R* __restrict rp = r.data();
    for (int i = 0; i < n; ++i) rp[i] = f2c::pow(ap[i], bp[i]);
    return r;
}

template<typename A, typename B,
         std::enable_if_t<_has_to_arr<std::decay_t<A>>::value
                          && _has_to_arr<std::decay_t<B>>::value
                          && !(_ew_operand_v<std::decay_t<A>> && _ew_operand_v<std::decay_t<B>>)
                          && !(_is_arr_type<std::decay_t<A>>::value
                               && _is_arr_type<std::decay_t<B>>::value),
                          int> = 0>
inline auto pow(const A& a, const B& b) {
    return f2c::pow(_pow_materialize(a), _pow_materialize(b));
}

// ── POW_INT (element-wise integer power for arrays) ───────────
template<typename T, int N>
inline arr<T, N> pow_int(const arr<T, N>& a, f2c_i4 m) {
    int n = a.capacity(); auto* d = a.data();
    arr<T, N> r; r._dims = a.dims(); r._data.resize(n); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data.data()[i] = f2c::pow_int(d[i], m);
    return r;
}

template<typename T, int R, typename I,
         std::enable_if_t<!_is_ew_elem_v<T> && std::is_integral_v<I>, int> = 0>
inline arr<T, R> pow(const fortran_array<T, R>& a, I m) {
    std::array<int, R> dims;
    for (int k = 0; k < R; ++k) dims[k] = a.extent(k);
    arr<T, R> r(dims);
    const int n = static_cast<int>(a.size());
    for (int i = 0; i < n; i++) r.data()[i] = f2c::pow_int(a.flat_elem(i),
                                                            static_cast<f2c_i4>(m));
    return r;
}

template<typename T, int R,
         std::enable_if_t<!_is_ew_elem_v<T>, int> = 0>
inline arr<T, R> pow(const fortran_array<T, R>& a, f2c_r8 y) {
    std::array<int, R> dims;
    for (int k = 0; k < R; ++k) dims[k] = a.extent(k);
    arr<T, R> r(dims);
    const int n = static_cast<int>(a.size());
    for (int i = 0; i < n; i++) {
        if constexpr (std::is_same_v<T, f2c_c8>)
            r.data()[i] = f2c::pow(a.flat_elem(i), static_cast<f2c_r4>(y));
        else if constexpr (std::is_same_v<T, f2c_c16>)
            r.data()[i] = f2c::pow(a.flat_elem(i), y);
        else
            r.data()[i] = static_cast<T>(std::pow(
                static_cast<f2c_r8>(a.flat_elem(i)), y));
    }
    return r;
}

template<typename T, int R, typename S,
         std::enable_if_t<!_is_ew_elem_v<T> && !_is_pow_array_v<S>, int> = 0>
inline auto pow(const arrs_section<T, R>& a, S y) {
    return f2c::pow(_pow_materialize(a), y);
}

template<typename A, typename S,
         std::enable_if_t<!_ew_operand_v<std::decay_t<A>>
                          && _has_to_arr<A>::value
                          && !_is_arr_type<std::decay_t<A>>::value
                          && !is_abi_descriptor<std::decay_t<A>>::value
                          && !_is_pow_array_v<S>, int> = 0>
inline auto pow(const A& a, S y) {
    return f2c::pow(a.to_arr(), y);
}

// ── RESHAPE ────────────────────────────────────────────────────
// Rank-generic RESHAPE: the result rank R is an explicit template
// parameter (first, so calls spell ``f2c::reshape<R>(...)`` with T deduced
// from the source).  Lowering derives R from the compile-time SHAPE
// literal length; the 2-D overloads below keep the historical path.
// Supports the optional PAD (fill for short SOURCE) and ORDER (dimension
// permutation, Fortran's 4th argument) for any R.  The ORDER mapping is
// generic: source flat = Σ coords[k]·stride[k], where stride[k] is the
// product of the SHAPE dims whose ORDER position precedes k's (verified
// against gfortran for ORDER=[2,1] and identity).
// The PAD value as an element of the result type.  A RESHAPE whose SOURCE
// element type is not arithmetic still spells its third argument — and that
// argument is ORDER (the size dispatch in the 3-argument overloads reads
// that), so the PAD branch is unreachable at run time while remaining
// COMPILED.  Requiring ``T(int)`` there made the whole call ill-formed:
// measured, RESHAPE of a derived-type array with ORDER=[2,1] — no matching
// function for call to 'foo::foo(int)' (gap_dg_reshape).  Ordering a
// derived-type array is legal Fortran, so the conversion is what must give
// way.
template<typename X> struct _reshape_elem { using type = X; };
template<typename S> struct _reshape_elem<substr_proxy<S>> { using type = fstring_dyn; };
template<typename X> using _reshape_elem_t = typename _reshape_elem<std::decay_t<X>>::type;
template<typename X> struct _reshape_is_substr_proxy : std::false_type {};
template<typename S> struct _reshape_is_substr_proxy<substr_proxy<S>> : std::true_type {};

template<typename T, typename V>
inline T _reshape_copy_elem(V&& v) {
    if constexpr (std::is_same_v<T, fstring_dyn> && _reshape_is_substr_proxy<std::decay_t<V>>::value) {
        T d(v.size());
        d = v;
        return d;
    } else {
        return static_cast<T>(std::forward<V>(v));
    }
}

template<typename T, typename P>
inline T _reshape_pad_value(P v) {
    if constexpr (std::is_constructible_v<T, P>) return static_cast<T>(v);
    else return T{};
}

// PAD's ACTUAL argument may itself be an ARRAY — ``RESHAPE(SOURCE, SHAPE,
// PAD)`` with a declared pad array is what f2c's lowering hands over
// (``reshape<2>(..., {n,n}, b1)``, gap_dg_reshape_pad_1).  F2018 16.9.163
// gives PAD array semantics: its elements supply the result in array element
// order, CYCLING from the first when it runs out — which is exactly what
// gfortran prints for ``RESHAPE(x(1:0,1), (/3,3/), (/1,2,2,2/))``
// (``122212221``).  A scalar PAD is the one-element sequence.
template<typename T, typename P>
inline T _reshape_pad_at(const P& pad, long long k) {
    if constexpr (is_f2c_array_v<P> && _f2c_traits_has_flat_elem<P>::value) {
        const auto n = array_traits<std::decay_t<P>>::size(pad);
        if (n <= 0) return T{};
        return _reshape_pad_value<T>(array_operand_at(pad, static_cast<int>(k % n)));
    } else {
        return _reshape_pad_value<T>(pad);
    }
}

template<typename A>
using _reshape_arr_ok = std::enable_if_t<
    is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value>;

template<int R, typename A, typename P,
         typename = _reshape_arr_ok<A>>
inline auto _reshape_rv(const A& source,
                        const int* dims,
                        P pad,
                        const int* order) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    arr<T, R> r;
    long long total = 1;
    for (int k = 0; k < R; ++k) total *= dims[k];
    r._dims = {};
    for (int k = 0; k < R; ++k) r._dims[k] = dims[k];
    r._lb.fill(1);
    r._resize_data_uninit(static_cast<std::size_t>(total > 0 ? total : 0));
    r._p = r._data.data();
    // The SOURCE's elements are read through array_traits/array_operand_at so
    // every representation (including strided views and native descriptors)
    // is walked in flat column-major order.
    long long m = static_cast<long long>(array_traits<std::decay_t<A>>::size(source));
    if (order) {
        int pos[R + 1] = {0};
        for (int k = 0; k < R; ++k) pos[order[k] - 1] = k + 1;
        long long stride[R];
        for (int d = 0; d < R; ++d) {
            long long s = 1;
            for (int d2 = 0; d2 < R; ++d2)
                if (pos[d2] < pos[d]) s *= dims[d2];
            stride[d] = s;
        }
        // The PAD ordinal is the element's position in the SOURCE-then-PAD
        // sequence, which with ORDER is ``f`` — the PERMUTED ordinal the
        // element takes from SOURCE — and never ``lin``, its position in the
        // result's array element order.  Reading ``lin`` was wrong twice
        // over: ``lin - m`` goes NEGATIVE where the permutation puts a source
        // element later than ``m`` (``RESHAPE([1..6], [2,4], [0,0], [2,1])``
        // has source index 6 at result position 5, so ``5 - 6 == -1``, which
        // read the word before PAD's first element and printed 33 for an
        // 8-byte element — gap_dg_pr15957, i8 only, i4 agreeing by luck), and
        // counting PAD fill-ups in ``lin`` order hands out the PAD elements in
        // the wrong sequence whenever the permutation interleaves them
        // (measured: gfortran.dg/char_reshape_1.f90, 3-D ORDER=(3,1,2), whose
        // padded positions take PAD(2), PAD(3), ... while the counter kept
        // returning PAD(1)).  ``f`` is already the sequence position, so
        // ``f - m`` is the PAD ordinal by construction — and it cannot go
        // negative, because this arm is reached only when ``f >= m``.
        for (long long lin = 0; lin < total; ++lin) {
            long long rem = lin;
            int coords[R];
            for (int k = 0; k < R; ++k) { coords[k] = (int)(rem % dims[k]); rem /= dims[k]; }
            long long f = 0;
            for (int k = 0; k < R; ++k) f += (long long)coords[k] * stride[k];
            r._data.data()[lin] = (f < m) ? _reshape_copy_elem<T>(array_operand_at(source, (int)f))
                                          : _reshape_pad_at<T>(pad, f - m);
        }
    } else {
        if constexpr (array_traits<std::decay_t<A>>::has_data
                      && std::is_same_v<T, typename array_traits<std::decay_t<A>>::value_type>
                      && std::is_trivially_copyable_v<T>) {
            if (total <= m && array_traits<std::decay_t<A>>::runtime_contiguous(source)) {
                if (total > 0) {
                    std::memcpy(r._data.data(),
                                array_traits<std::decay_t<A>>::data(source),
                                static_cast<std::size_t>(total) * sizeof(T));
                }
                return r;
            }
        }
        for (long long lin = 0; lin < total; ++lin)
            r._data.data()[lin] = (lin < m) ? _reshape_copy_elem<T>(array_operand_at(source, (int)lin))
                                            : _reshape_pad_at<T>(pad, lin - m);
    }
    return r;
}

template<int R, typename A, typename P,
         typename = _reshape_arr_ok<A>>
inline auto _reshape_r(const A& source,
                       std::initializer_list<int> shape, P pad,
                       const int* order) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    arr<T, R> r;
    if ((int)shape.size() != R) return r;
    int dims[R] = {}; int i = 0;
    for (auto d : shape) dims[i++] = d;
    return _reshape_rv<R>(source, dims, pad, order);
}
template<int R, typename A, typename = _reshape_arr_ok<A>>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape) {
    using _T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    return _reshape_r<R>(source, shape, _T{}, nullptr);
}
template<int R, typename A, typename P,
         typename = _reshape_arr_ok<A>,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>,
                                          std::initializer_list<int>>, int> = 0>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape, P pad) {
    return _reshape_r<R>(source, shape, pad, nullptr);
}
template<int R, typename A, typename = _reshape_arr_ok<A>>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape,
                    std::initializer_list<int> arg3) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    if (arg3.size() <= 1) {
        T pad_val = arg3.size() > 0 ? _reshape_pad_value<T>(*arg3.begin()) : T{};
        return _reshape_r<R>(source, shape, pad_val, nullptr);
    }
    int o[R]; int k = 0;
    for (auto x : arg3) if (k < R) o[k++] = x;
    return _reshape_r<R>(source, shape, T{}, o);
}
template<int R, typename A, typename P,
         typename = _reshape_arr_ok<A>,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>,
                                          std::initializer_list<int>>, int> = 0>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape, P pad,
                    std::initializer_list<int> order) {
    int o[R]; int k = 0;
    for (auto x : order) if (k < R) o[k++] = x;
    return _reshape_r<R>(source, shape, pad, o);
}
template<int R, typename A, typename P, typename O,
         typename = _reshape_arr_ok<A>,
         std::enable_if_t<!std::is_same_v<std::decay_t<O>,
                                          std::initializer_list<int>>, int> = 0,
         typename = _reshape_arr_ok<O>>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape, P pad, const O& order) {
    int o[R]; int k = 0;
    for (int i = 0; i < static_cast<int>(array_traits<std::decay_t<O>>::size(order)) && k < R; ++i)
        o[k++] = static_cast<int>(array_operand_at(order, i));
    return _reshape_r<R>(source, shape, pad, o);
}
// SHAPE as a declared array, with PAD and ORDER also spelled as arrays.
template<int R, typename A, typename S, typename P, typename O,
         typename = _reshape_arr_ok<A>,
         std::enable_if_t<!std::is_same_v<std::decay_t<S>,
                                          std::initializer_list<int>>, int> = 0,
         typename = _reshape_arr_ok<S>,
         typename = _reshape_arr_ok<O>>
inline auto reshape(const A& source, const S& shape, P pad, const O& order) {
    int dims[R]; int k = 0;
    for (int i = 0; i < static_cast<int>(array_traits<std::decay_t<S>>::size(shape)) && k < R; ++i)
        dims[k++] = static_cast<int>(array_operand_at(shape, i));
    int o[R]; int j = 0;
    for (int i = 0; i < static_cast<int>(array_traits<std::decay_t<O>>::size(order)) && j < R; ++i)
        o[j++] = static_cast<int>(array_operand_at(order, i));
    return _reshape_rv<R>(source, dims, pad, o);
}
template<int R, typename A, typename = _reshape_arr_ok<A>>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape,
                    std::initializer_list<int> pad,
                    std::initializer_list<int> order) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    int o[R]; int k = 0;
    for (auto x : order) if (k < R) o[k++] = x;
    // PAD is an ARRAY operand (F2018 16.9.163): its elements fill the
    // positions past SOURCE, cycling from the first.  A brace list is one,
    // so it is handed on as such — taking only its first element dropped
    // every later PAD value (measured: gfortran.dg/pr68566.f90's
    // ``reshape([1,2,3,4,5,6],[2,4],[0,0],[2,1])``, whose two padded
    // positions take 0 and 0).
    arr<T, 1> pad_arr(static_cast<int>(pad.size()));
    for (int i = 0; i < static_cast<int>(pad.size()); ++i)
        pad_arr.data()[i] = _reshape_pad_value<T>(pad.begin()[i]);
    return _reshape_r<R>(source, shape, pad_arr, o);
}

// The same call with ORDER given as a RUNTIME integer array (a variable, an
// ARRAY constructor of a computed length, a descriptor) rather than a brace
// list — ``reshape([1,2,3,4,5,6], [2,4], [0,0], n)`` with ``integer ::
// n(2)``.  ORDER is an array of R integers; its ELEMENTS are read in array
// element order, exactly as the brace-list form reads its list.  Measured
// (gfortran.dg/pr68566.f90 stops 2 and 3).
template<int R, typename A, typename O, typename = _reshape_arr_ok<A>,
         std::enable_if_t<is_f2c_array_v<O> && _f2c_traits_has_flat_elem<O>::value, int> = 0>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape,
                    std::initializer_list<int> pad,
                    const O& order) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    int o[R];
    const int no = static_cast<int>(array_traits<std::decay_t<O>>::size(order));
    for (int k = 0; k < R; ++k)
        o[k] = k < no ? static_cast<int>(array_operand_at(order, k)) : k + 1;
    arr<T, 1> pad_arr(static_cast<int>(pad.size()));
    for (int i = 0; i < static_cast<int>(pad.size()); ++i)
        pad_arr.data()[i] = _reshape_pad_value<T>(pad.begin()[i]);
    return _reshape_r<R>(source, shape, pad_arr, o);
}

// PAD written as a list of CHARACTER literals (``RESHAPE(s, [3,3], "a")``
// lowers its PAD to a brace list exactly as the numeric path does).  The
// generic-P and ``initializer_list<int>`` forms above cannot bind one: a
// brace list does not deduce P, and a string literal does not convert to
// int.  PAD is positional, so its FIRST element is the fill value — the
// same rule the numeric overload states (measured: gap_dg_zero_sized_1).
template<int R, typename A, typename = _reshape_arr_ok<A>>
inline auto reshape(const A& source, std::initializer_list<int> shape,
                    std::initializer_list<const char*> pad) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    T pad_val{};
    if (pad.size() > 0) pad_val = _reshape_pad_value<T>(*pad.begin());
    return _reshape_r<R>(source, shape, pad_val, nullptr);
}

// Rank-generic RESHAPE with a braced-init-list SOURCE (mirror of the 2-D
// initializer_list overloads): {v1, v2, ...} materializes a 1-D arr first.
template<int R, typename T>
inline arr<T, R> reshape(std::initializer_list<T> source,
                         std::initializer_list<int> shape) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape<R>(static_cast<const arr<T, 1>&>(src), shape);
}
template<int R, typename T>
inline arr<T, R> reshape(std::initializer_list<T> source,
                         std::initializer_list<int> shape,
                         std::initializer_list<int> arg3) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape<R>(static_cast<const arr<T, 1>&>(src), shape, arg3);
}
template<int R, typename T, typename P,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>,
                                          std::initializer_list<int>>, int> = 0>
inline arr<T, R> reshape(std::initializer_list<T> source,
                         std::initializer_list<int> shape, P pad) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape<R>(static_cast<const arr<T, 1>&>(src), shape, pad);
}
template<int R, typename T, typename P,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>,
                                          std::initializer_list<int>>, int> = 0>
inline arr<T, R> reshape(std::initializer_list<T> source,
                         std::initializer_list<int> shape, P pad,
                         std::initializer_list<int> order) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape<R>(static_cast<const arr<T, 1>&>(src), shape, pad, order);
}

// Runtime shape vector overload (rank-1 integer array, e.g. the result
// of a SHAPE() inquiry call): RESHAPE(SOURCE, SHAPE) with a computed shape.
// SOURCE is any array operand — a generator, a section, a descriptor — not
// only an ``arr<T,1>``: the shape is a RUNTIME value, so nothing but the
// operand's element count is needed (see ``array_operand``).
// The rank of a COMPUTED shape is not in its C++ type: ``SHAPE(ARRAY)`` is
// always ``arr<int, 1>`` whatever rank ARRAY has, so a call
// ``RESHAPE(SOURCE, SHAPE(ARRAY))`` cannot be dispatched by deduction — it
// needs the RESULT RANK, which is a Fortran-level fact the lowering reads from
// the call's own type (``intrinsics.ARRAY_TRANSFORM_INTRINSICS``'s
// ``("len", 1)`` rule, resolved by ``ExprTypeResolutionPass``).  These
// overloads are that spelling: the rank arrives as the explicit first
// template argument, exactly as it already does for a literal shape.
// The SHAPE argument is a rank-one INTEGER array whose ELEMENT KIND is the
// build's default integer (``shape<f2c_i8>(a)`` in an ``-i8`` build is
// ``arr<long, 1>``), so the element type is a template parameter rather than
// the concrete ``int`` both overloads used to spell: a kinded inquiry result
// matched no candidate at all (measured: ``-i8``
// gap_dg_contiguous_8's ``reshape<2>(src, f2c::shape<f2c_i8>(res))``).
template<int R, typename T, int N, typename S,
         std::enable_if_t<std::is_integral_v<S>, int> = 0>
inline arr<T, R> reshape(arr<T, N>&& source, const arr<S, 1>& shape) {
    int dims[R];
    long long total = 1;
    for (int k = 0; k < R; ++k) {
        const int e = (k < shape.capacity()) ? static_cast<int>(shape.flat_elem(k)) : 1;
        dims[k] = e > 0 ? e : 0;
        total *= dims[k];
    }
    if (!source._is_view() && total > 0
        && total == static_cast<long long>(source.capacity())
        && static_cast<long long>(source._data.size()) == total) {
        arr<T, R> r;
        for (int k = 0; k < R; ++k) r._dims[k] = dims[k];
        r._lb.fill(1);
        r._data = std::move(source._data);
        r._p = r._data.data();
        return r;
    }
    return _reshape_rv<R>(static_cast<const arr<T, N>&>(source), dims, T{}, nullptr);
}
template<int R, typename A, typename S, typename = _reshape_arr_ok<A>,
         std::enable_if_t<std::is_integral_v<S>, int> = 0>
inline auto reshape(const A& source, const arr<S, 1>& shape) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    int dims[R];
    for (int k = 0; k < R; ++k)
        dims[k] = (k < shape.capacity())
                  ? static_cast<int>(shape.flat_elem(k)) : 1;
    return _reshape_rv<R>(source, dims, T{}, nullptr);
}
template<int R, typename A, typename S, typename = _reshape_arr_ok<A>,
         std::enable_if_t<std::is_integral_v<S>, int> = 0>
inline auto reshape(const A& source, const arr<S, 1>& shape,
                    std::initializer_list<int> arg3) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    int dims[R];
    for (int k = 0; k < R; ++k)
        dims[k] = (k < shape.capacity())
                  ? static_cast<int>(shape.flat_elem(k)) : 1;
    // arg3 is PAD (at most one element) or ORDER (R elements) — the same
    // size-based dispatch the literal-shape 3-argument form documents.
    if (arg3.size() <= 1) {
        T pad_val = arg3.size() > 0 ? _reshape_pad_value<T>(*arg3.begin()) : T{};
        return _reshape_rv<R>(source, dims, pad_val, nullptr);
    }
    int o[R]; int k = 0;
    for (auto x : arg3) if (k < R) o[k++] = x;
    return _reshape_rv<R>(source, dims, T{}, o);
}
// Runtime shape vector with array/scalar PAD (e.g. ``arr<int, 1>{0}``).
template<int R, typename A, typename S, typename P, typename = _reshape_arr_ok<A>,
         std::enable_if_t<std::is_integral_v<S>, int> = 0,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>,
                                          std::initializer_list<int>>, int> = 0>
inline auto reshape(const A& source, const arr<S, 1>& shape, const P& pad) {
    int dims[R];
    for (int k = 0; k < R; ++k)
        dims[k] = (k < shape.capacity())
                  ? static_cast<int>(shape.flat_elem(k)) : 1;
    return _reshape_rv<R>(source, dims, pad, nullptr);
}
// Runtime shape vector with empty/brace PAD and runtime ORDER array
// (emitted when ORDER is specified and PAD is omitted: ``pad={}``).
template<int R, typename A, typename S, typename O,
         typename = _reshape_arr_ok<A>,
         std::enable_if_t<!std::is_same_v<std::decay_t<S>,
                                          std::initializer_list<int>>, int> = 0,
         typename = _reshape_arr_ok<S>,
         typename = _reshape_arr_ok<O>>
inline auto reshape(const A& source, const S& shape,
                    std::initializer_list<int> pad, const O& order) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    int dims[R]; int k = 0;
    for (int i = 0; i < static_cast<int>(array_traits<std::decay_t<S>>::size(shape)) && k < R; ++i)
        dims[k++] = static_cast<int>(array_operand_at(shape, i));
    while (k < R) dims[k++] = 1;
    int o[R]; int j = 0;
    for (int i = 0; i < static_cast<int>(array_traits<std::decay_t<O>>::size(order)) && j < R; ++i)
        o[j++] = static_cast<int>(array_operand_at(order, i));
    if (pad.size() == 0)
        return _reshape_rv<R>(source, dims, T{}, o);
    arr<T, 1> pad_arr(static_cast<int>(pad.size()));
    for (int i = 0; i < static_cast<int>(pad.size()); ++i)
        pad_arr.data()[i] = _reshape_pad_value<T>(pad.begin()[i]);
    return _reshape_rv<R>(source, dims, pad_arr, o);
}

// The historical 2-D dispatch: a computed shape with no result rank spelled.
template<typename A, typename S, typename = _reshape_arr_ok<A>,
         std::enable_if_t<std::is_integral_v<S>, int> = 0>
inline auto reshape(const A& source, const arr<S, 1>& shape) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    if (shape.capacity() < 2) return arr<T, 2>(static_cast<int>(1), static_cast<int>(1));
    int nr = static_cast<int>(shape.flat_elem(0)),
        nc = static_cast<int>(shape.flat_elem(1));
    arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc); r._p = r._data.data();
    int m = static_cast<int>(array_traits<std::decay_t<A>>::size(source));
    for (int i = 0; i < nr * nc; i++)
        r._data.data()[i] = (i < m) ? _reshape_copy_elem<T>(array_operand_at(source, i)) : T{};
    return r;
}
// The same with a computed shape AND a PAD/ORDER third argument (the two are
// distinguished by size, exactly as the literal-shape 3-arg form above does).
template<typename A, typename S, typename = _reshape_arr_ok<A>,
         std::enable_if_t<std::is_integral_v<S>, int> = 0>
inline auto reshape(const A& source, const arr<S, 1>& shape,
                    std::initializer_list<int> arg3) {
    using T = _reshape_elem_t<decltype(array_operand_at(source, 0))>;
    if (shape.capacity() < 2) return arr<T, 2>(static_cast<int>(1), static_cast<int>(1));
    int nr = static_cast<int>(shape.flat_elem(0)),
        nc = static_cast<int>(shape.flat_elem(1));
    const int m = static_cast<int>(array_traits<std::decay_t<A>>::size(source));
    if (arg3.size() <= 1) return reshape(source, shape);
    int o[2] = {1, 2}; int k = 0;
    for (auto x : arg3) if (k < 2) o[k++] = x;
    arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc); r._p = r._data.data();
    for (int c = 0, idx = 0; c < nc; c++)
        for (int rw = 0; rw < nr; rw++, ++idx) {
            int fi = (o[0] == 1 ? rw : c) + (o[0] == 1 ? c : rw) * (o[0] == 1 ? nr : nc);
            r._data.data()[idx] = (fi < m) ? _reshape_copy_elem<T>(array_operand_at(source, fi)) : T{};
        }
    return r;
}
template<typename T>
inline arr<T, 2> reshape(const arr<T, 1>& source, std::initializer_list<int> shape) {
    return reshape(source, arr<int, 1>{shape});
}
// 3-arg overload: dispatches on arg3.size() to distinguish PAD (1 elem) vs ORDER (2 elem).
// This avoids C++ overload ambiguity when source element type is int (f2c_i4),
// where both PAD (init_list<T>) and ORDER (init_list<int>) have the same type.
template<typename T>
inline arr<T, 2> reshape(const arr<T, 1>& source, std::initializer_list<int> shape,
                          std::initializer_list<int> arg3) {
    if (arg3.size() <= 1) {
        T pad_val = arg3.size() > 0 ? static_cast<T>(*arg3.begin()) : T(0);
        if (shape.size() < 2) return arr<T, 2>(source.data(), {1, 1});
        auto it = shape.begin();
        int nr = *it++, nc = *it++;
        arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc); std::fill(r._data.begin(), r._data.end(), pad_val); r._p = r._data.data();
        int m = source.capacity();
        for (int i = 0; i < nr * nc; i++) r._data.data()[i] = (i < m) ? source.data()[i] : pad_val;
        return r;
    } else {
        if (shape.size() < 2) return arr<T, 2>(source.data(), {1, 1});
        auto sit = shape.begin();
        int nr = *sit++, nc = *sit++;
        arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc); r._p = r._data.data();
        auto oit = arg3.begin();
        int o1 = *oit;
        int m = source.capacity();
        int idx = 0;
        for (int c = 0; c < nc; c++)
            for (int rw = 0; rw < nr; rw++) {
                int fi = (o1 == 1 ? rw : c) + (o1 == 1 ? c : rw) * (o1 == 1 ? nr : nc);
                r._data.data()[idx++] = (fi < m) ? source.data()[fi] : T(0);
            }
        return r;
    }
}
// PAD overload for non-init_list<int> pad types (e.g., init_list<double> for
// real source, or scalar pad).  SFINAE-disabled for init_list<int> to avoid
// ambiguity with the combined dispatch overload above.
template<typename T, typename P,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>, std::initializer_list<int>>, int> = 0>
inline arr<T, 2> reshape(const arr<T, 1>& source, std::initializer_list<int> shape, P pad) {
    if (shape.size() < 2) return arr<T, 2>(source.data(), {1, 1});
    auto it = shape.begin();
    int nr = *it++, nc = *it++;
    arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc); std::fill(r._data.begin(), r._data.end(), static_cast<T>(pad)); r._p = r._data.data();
    int m = source.capacity();
    for (int i = 0; i < nr * nc; i++) r._data.data()[i] = (i < m) ? source.data()[i] : static_cast<T>(pad);
    return r;
}

// initializer_list overloads — accept array constructor syntax directly
template<typename T>
inline arr<T, 2> reshape(std::initializer_list<T> source, std::initializer_list<int> shape) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape(static_cast<const arr<T, 1>&>(src), shape);
}
template<typename T>
inline arr<T, 2> reshape(std::initializer_list<T> source, const arr<int, 1>& shape) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape(static_cast<const arr<T, 1>&>(src), shape);
}
template<typename T>
inline arr<T, 2> reshape(std::initializer_list<T> source, std::initializer_list<int> shape,
                          std::initializer_list<int> arg3) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape(static_cast<const arr<T, 1>&>(src), shape, arg3);
}
template<typename T, typename P,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>, std::initializer_list<int>>, int> = 0>
inline arr<T, 2> reshape(std::initializer_list<T> source, std::initializer_list<int> shape, P pad) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape(static_cast<const arr<T, 1>&>(src), shape, pad);
}

// ── SIZEOF / C_SIZEOF — storage size of an array ────────────────
//
// Both intrinsics answer "how many BYTES of storage does this occupy":
// SIZEOF is the GNU extension whose result is a default INTEGER,
// C_SIZEOF the F2018 16.9.49 procedure whose result is C_SIZE_T (which
// the standard requires to be `sizeof`'s type).  One rule serves both —
// the element COUNT times the ELEMENT size — and it is written once on
// the array-like shape (data() + capacity()) rather than per container,
// for the same reason the reductions above are: an array SECTION reaches
// here as ``arr<T,N>::slice_proxy``, whose count is its own (measured:
// gfortran answers C_SIZEOF(str2(1:3)) with 3 for a 4-element
// ``character(len=1)`` PARAMETER, i.e. the SECTION's byte count, not the
// whole array's).
//
// The element size is ``sizeof(T)`` of the STORED type, which is what
// makes the character case come out right: C_SIZEOF's argument must be an
// interoperable entity (F2018 16.9.49), so a character argument has
// length 1 and ``sizeof(f2c::fstring<1>)`` is its one byte.
template<typename A, std::enable_if_t<is_f2c_array_v<A> || is_f2c_char_scalar_v<A>, int> = 0>
inline size_t size_of(const A& a) {
    if constexpr (is_f2c_array_v<A>) {
        using Traits = array_traits<std::decay_t<A>>;
        using T = std::decay_t<f2c_elem_t<A>>;
        return Traits::size(a) * sizeof(T);
    } else {
        return static_cast<size_t>(a.capacity());
    }
}
// STORAGE_SIZE(A[,KIND]) — F2018 16.9.191: the bits of ONE element.
template<typename A, std::enable_if_t<is_f2c_array_v<A> || is_f2c_char_scalar_v<A>, int> = 0>
inline f2c_i8 storage_size(const A& a) {
    if constexpr (is_f2c_array_v<A>) {
        using T = std::decay_t<f2c_elem_t<A>>;
        (void)a;
        return static_cast<f2c_i8>(sizeof(T)) * 8;
    } else {
        (void)a;
        return static_cast<f2c_i8>(8);
    }
}

template<typename T, int N>
inline f2c_i8 storage_size(const fortran_array<T, N>& a) {
    return static_cast<f2c_i8>(a.elem_len_bytes()) * 8;
}

// C_SIZEOF(X) — F2018 16.9.49.
template<typename A, std::enable_if_t<is_f2c_array_v<A> || is_f2c_char_scalar_v<A>, int> = 0>
inline size_t c_sizeof(const A& a) {
    return size_of(a);
}

// ── IS_CONTIGUOUS(ARRAY) — F2018 16.9.96 ────────────────────────
template<typename A, typename = void>
struct _states_contiguity : std::false_type {};
template<typename A>
struct _states_contiguity<A, std::void_t<
    decltype(std::declval<const A&>().contiguous())>> : std::true_type {};

template<typename A,
         std::enable_if_t<is_f2c_array_v<A> && !_states_contiguity<A>::value, int> = 0>
inline bool is_contiguous(const A& a) {
    return array_traits<std::decay_t<A>>::runtime_contiguous(a);
}

template<typename A, typename = std::enable_if_t<
    _states_contiguity<A>::value>>
inline bool is_contiguous(const A& a) {
    return a.contiguous();
}

// ── LBOUND / UBOUND — F2018 16.9.109 / 16.9.196 ─────────────────
//
// The lower / upper bound of ARRAY in dimension DIM.  Both answers come
// from the object's OWN bound metadata — never from an assumption of 1 —
// because the standard lets a declaration set the lower bound
// (``INTEGER :: b(-10:10)``), and the whole point of the intrinsic is to
// report it.  UBOUND is the lower bound plus the extent minus one; that
// identity is the standard's, not a convenience (F2018 16.9.196: the
// upper bound is LBOUND + EXTENT − 1 for any dimension).
//
// TWO result shapes, and the standard keys them on whether DIM is present:
//
//   * DIM present (F2018 16.9.196 first form) — a SCALAR of ARRAY's kind.
//     Served by the overloads below, which require the dimension.  DIM is
//     required rather than defaulted precisely because the two forms
//     answer different SHAPES: with a default, a no-DIM call would resolve
//     here and receive dimension 1's bound — a scalar where Fortran
//     promises an array, i.e. a wrong answer that also compiles.
//   * DIM absent — a rank-one ARRAY holding the bound of EVERY dimension
//     (Fortran's result rank is 1 and its size is RANK(ARRAY)).  Served by
//     the arr overloads, which can state the size because the rank is a
//     template parameter.  Nothing else can: the runtime has no other way
//     to learn how many bounds to answer, and a scalar answer is not this
//     shape.
//
// A type with bounds but no known rank therefore fails to COMPILE in the
// no-DIM form instead of answering a shape it cannot satisfy — the same
// choice RANDOM_SEED records in src/intrinsics.py.
//
// The caller names the result WIDTH through the template parameter
// (``f2c::ubound<f2c_i4>(...)``), exactly as SIZE/MAXLOC already do.
//
// The scalar accept is the bound-bearing shape (extent + lbound), which is
// narrower than ``array_like_rank1``: a rank-1 view that knows only its
// element count — the element-wise expression temporaries — has no bounds
// to report, and answering 1 for it would be a guess rather than the
// object's own answer.
template<typename A>
using array_like_bounds = decltype(std::declval<const A&>().extent(0),
                                   std::declval<const A&>().lbound(0), void());

// Does the operand answer BOUNDS?  The scalar fallbacks below are stated as
// "not an array", but "array" for them means the concrete representations
// ``is_array_operand_v`` names — and a PART REFERENCE is none of those while
// still being an array of a stated shape (``a%c``, F2018 9.7.2).  The two
// constraints therefore overlapped and ``lbound(a%c, 1)`` was ambiguous
// (measured: gap_dg_associate_24).  This is the same predicate the array
// overloads accept, so the two arms are disjoint by construction.
template<typename A, typename = void>
struct _has_array_bounds : std::false_type {};
template<typename A>
struct _has_array_bounds<A, std::void_t<array_like_bounds<A>>>
    : std::true_type {};

// ── The rank to REPORT for an array-shaped operand ─────────────────
//
// Most representations fix their rank in the TYPE (``arr<T,N>``,
// ``fortran_array<T,N>``, a section of one), and ``_f2c_rank`` is that
// constant.  A POINTER ARRAY does not: it is ONE C++ type whose rank is
// whatever it was last associated with (``ptr_array<T>::ndim_``), because a
// Fortran pointer's rank is a property of the ASSOCIATION, not of the
// declaration's C++ spelling — ``real, pointer :: p(:,:,:,:)`` bound to a
// rank-4 section and the same type bound to a rank-1 one are the same object.
// Reading the compile-time constant there answered the rank of the LAST
// thing it could have been (1) for every inquiry: ``UBOUND(p)`` returned a
// one-element result for a rank-4 pointer, so the caller's four-element
// target kept its three remaining zeros and the program stopped
// (measured: gap_dg_bound_6's ``REAL DLA(:,:,:,:)``).
//
// So the rank is asked of the OBJECT when it states one, and of the type
// otherwise.  ``rank()`` is that statement; ``_f2c_rank`` is the fallback
// every other representation carries.
template<typename A>
inline int _f2c_array_rank(const A& a) {
    if constexpr (_f2c_has_rank_fn<A>::value) {
        // A rank of 0 means the object does NOT state one — ``ptr_array``
        // records its association's shape only when the target stated it
        // (``ndim_ == 0`` is "shape not recorded"), and the container's own
        // rule for that state is the flat rank-1 answer.  Returning the 0
        // built a ZERO-LENGTH result for every rank inquiry: ``LBOUND(p)`` of
        // an allocated pointer array was an empty array, so the WRITE printed
        // nothing at all (measured: gap_dg_associate_67's ``lbound(q)``).
        const int _n = a.rank();
        // Views with only a runtime rank have no static fallback.
        return _n > 0 ? _n : _rank_of<A>();
    } else {
        return static_cast<int>(std::decay_t<A>::_f2c_rank);
    }
}

template<typename R = f2c_i4, typename A, typename = array_like_bounds<A>>
inline R lbound(const A& a, int dim) {
    return static_cast<R>(a.lbound(dim - 1));
}

// LBOUND / UBOUND of a SCALAR — the mirror of the scalar ``size`` overload
// above, and for the same reason: gfortran accepts a non-array operand and
// treats it as RANK 0, so its one dimension has LBOUND 1 and UBOUND 0 (the
// extent-0 answer the same extension gives).  Without these, ``LBOUND(x, 1)``
// on a scalar actual had no candidate at all (measured: gap_dg_shape_12's
// `lbound<f2c_i4>(f2c_i4&)`, and the assumed-rank family's
// `size<f2c_i4>(scalar_ptr<float>&, int)` once the dummy was rank-erased).
// Constrained to exactly the types the array form cannot take, so every real
// array keeps its own answer.
template<typename R = f2c_i4, typename T,
         typename std::enable_if_t<!is_f2c_array_v<T>
                                  && !_has_array_bounds<T>::value, int> = 0>
inline R lbound(const T&, int dim) {
    return dim == 1 ? R(1) : R(0);
}

template<typename R = f2c_i4, typename A, typename = array_like_bounds<A>>
inline R ubound(const A& a, int dim) {
    return static_cast<R>(a.lbound(dim - 1) + a.extent(dim - 1) - 1);
}

template<typename R = f2c_i4, typename T,
         typename std::enable_if_t<!is_f2c_array_v<T>
                                  && !_has_array_bounds<T>::value, int> = 0>
inline R ubound(const T&, int dim) {
    return dim == 1 ? R(0) : R(0);
}

template<typename R = f2c_i4, typename T, int N>
inline arr<R, 1> lbound(const arr<T, N>& a) {
    arr<R, 1> r(N);
    for (int d = 0; d < N; ++d) r(d + 1) = static_cast<R>(a.lbound(d));
    return r;
}

template<typename R = f2c_i4, typename T, int N>
inline arr<R, 1> ubound(const arr<T, N>& a) {
    arr<R, 1> r(N);
    for (int d = 0; d < N; ++d) r(d + 1) = static_cast<R>(a.lbound(d) + a.extent(d) - 1);
    return r;
}

// The DIM-less form over ANY array-shaped operand that states its RANK
// (``_f2c_rank``, the constant every array representation carries).
//
// A part reference (``a%c``) and a native-descriptor section are arrays of a
// known rank with bounds of their own, yet they are none of the concrete
// types the overloads above name, so ``lbound(a%c)`` (the inquiry that
// describes the PART as an array, F2018 16.9.109) had no candidate at all
// (measured: gap_dg_associate_24, gap_dg_bound_5).  The container overloads
// above stay more specialized, so this cannot take their calls.
template<typename R = f2c_i4, typename A,
         typename = array_like_bounds<A>,
         typename = std::enable_if_t<(std::decay_t<A>::_f2c_rank > 0 || is_f2c_array_v<A>)>>
inline arr<R, 1> lbound(const A& a) {
    const int Rank = _f2c_array_rank(a);
    arr<R, 1> r(std::array<int, 1>{Rank});
    for (int d = 0; d < Rank; ++d) r.data()[d] = static_cast<R>(a.lbound(d));
    return r;
}

template<typename R = f2c_i4, typename A,
         typename = array_like_bounds<A>,
         typename = std::enable_if_t<(std::decay_t<A>::_f2c_rank > 0 || is_f2c_array_v<A>)>>
inline arr<R, 1> ubound(const A& a) {
    const int Rank = _f2c_array_rank(a);
    arr<R, 1> r(std::array<int, 1>{Rank});
    for (int d = 0; d < Rank; ++d)
        r.data()[d] = static_cast<R>(a.lbound(d) + a.extent(d) - 1);
    return r;
}

// ── MERGE (F2018 16.9.113) ─────────────────────────────────────
//
// The result is TSOURCE when MASK is true, FSOURCE otherwise, and its
// type/kind is that of TSOURCE and FSOURCE (which must agree).  Both source
// arguments share ONE template parameter, so a call whose two sources
// disagree fails to deduce rather than silently converting — which is what
// the standard says.  It covers every SCALAR element type the transpiler
// emits, including the string types.
//
// It lives HERE, not in intrinsics.h beside the other scalar wrappers,
// because MERGE is ELEMENTAL and its array form must not lose to it: an
// unconstrained ``merge(const T&, const T&, f2c_l4)`` is the more
// specialized of the two by partial ordering, so it also captured arrays and
// returned the operand itself — bounds included.  Measured on
// gap_dg_bound_7, where ``lbound(merge(i,i,.true.))`` on ``i(-1:1,-1:1)``
// answered -1 instead of 1.  The array-shaped operands are named by
// ``array_like_bounds`` (every array representation states extent and
// lbound), which excludes them from the scalar form.
///
/// The ARRAY forms below follow from the same rule: MERGE is elemental, so
/// its array result is an EXPRESSION array — the standard gives it a SHAPE
/// (that of TSOURCE/FSOURCE) and no bounds, and an array expression's lower
/// bound is 1 (9.5.3.2).  They build a fresh 1-based container of the
/// operands' extents and fill it elementwise.
// MERGE's MASK is a LOGICAL, and a LOGICAL's LENGTH follows the file's
// default kind — f2c_l4 at -i4 and f2c_l8 at -i8 (the same promotion INTEGER
// gets under -fdefault-integer-8) — while a relational expression yields a
// plain ``bool``.  ONE predicate for "this is a mask", so every MERGE
// overload accepts every one of those and no site has to know the file's
// default.  Pinning the parameter to ``f2c_l4`` made ``merge(a, b, l8mask)``
// match no overload at all under --int8 (measured:
// gap_dg_zero_sized_14/-15 at i8_gfortran).
template<typename M>
struct is_logical_mask
    : std::integral_constant<bool,
          std::is_same_v<std::decay_t<M>, bool>
          || is_logical_elem<std::decay_t<M>>::value> {};

// True for an operand that carries array bounds.  Both the extent and the
// lbound must be there, so a rank-1 expression temporary (element count but
// no bounds) stays a scalar-shaped operand, exactly as the LBOUND overloads
// above read the same distinction.
template<typename A, typename = void>
struct _is_bounded_array : std::false_type {};
template<typename A>
struct _is_bounded_array<A, std::void_t<array_like_bounds<A>>>
    : std::true_type {};

// TSOURCE and FSOURCE are deduced INDEPENDENTLY, and the result carries
// TSOURCE's type (the standard requires the two to agree, which at this level
// means "the same Fortran type" — not "the same C++ type": a LOGICAL literal
// arrives as ``bool`` beside a ``f2c_l4`` variable, and a kind-less literal
// beside a kinded one).  Requiring one shared T rejected those calls outright
// (measured: gap_dg_merge_1, ``merge(tstuff(), .false., .true.)``).
template<typename T, typename U, typename L,
         typename std::enable_if_t<
             !_is_bounded_array<std::decay_t<T>>::value
             && !_is_bounded_array<std::decay_t<U>>::value
             && is_logical_mask<L>::value, int> = 0>
inline T merge(const T& tsource, const U& fsource, const L& mask) {
    return static_cast<bool>(mask) ? tsource : static_cast<T>(fsource);
}
template<typename T, int N, typename L,
         typename std::enable_if_t<is_logical_mask<L>::value, int> = 0>
inline arr<T, N> merge(const arr<T, N>& tsource, const arr<T, N>& fsource,
                       const L& mask) {
    const arr<T, N> t = tsource.to_arr();
    const arr<T, N> f = fsource.to_arr();
    arr<T, N> r(tsource.dims());
    const long long n = r.capacity();
    const T* tp = t._is_view() ? t._view_ptr : t._data.data();
    const T* fp = f._is_view() ? f._view_ptr : f._data.data();
    const bool m = static_cast<bool>(mask);
    for (long long k = 0; k < n; ++k) r._data.data()[k] = m ? tp[k] : fp[k];
    return r;
}

// MERGE over ARRAY operands of ANY representation.  Keyed on the
// ``to_arr()`` materialization hook, the same rule the element-wise
// operators use, so a native descriptor / section / part reference is an
// array operand like an ``arr`` — which it is to Fortran.  The ``arr``-only
// overloads below are more specialized and keep their calls.
//
// The result takes MASK's shape (F2018 16.9.113) and its lower bounds are
// 1's: it is an array EXPRESSION, and an expression's lower bound is 1
// (9.5.3.2).
template<typename A, typename B, typename M,
         std::enable_if_t<_has_to_arr<std::decay_t<A>>::value
                          && _has_to_arr<std::decay_t<B>>::value
                          && _has_to_arr<std::decay_t<M>>::value
                          && !(_is_owning_arr<std::decay_t<A>>::value
                               && _is_owning_arr<std::decay_t<B>>::value
                               && _is_owning_arr<std::decay_t<M>>::value),
                          int> = 0>
inline auto merge(const A& tsource, const B& fsource, const M& mask) {
    using T = typename std::decay_t<decltype(tsource.to_arr())>::value_type;
    auto t = tsource.to_arr();
    auto f = fsource.to_arr();
    auto m = mask.to_arr();
    const long long n = static_cast<long long>(m.capacity());
    arr<T, 1> r(static_cast<int>(n));
    const T* tp = t.data();
    const T* fp = f.data();
    const auto* mp = m.data();
    T* rp = r.data();
    for (long long k = 0; k < n; ++k) rp[k] = mp[k].val != 0 ? tp[k] : fp[k];
    return r;
}

template<typename T, int N, typename L,
         typename std::enable_if_t<is_logical_elem<L>::value, int> = 0>
inline arr<T, N> merge(const arr<T, N>& tsource, const arr<T, N>& fsource,
                       const arr<L, N>& mask) {
    const arr<T, N> t = tsource.to_arr();
    const arr<T, N> f = fsource.to_arr();
    const arr<L, N> m = mask.to_arr();
    arr<T, N> r(tsource.dims());
    const long long n = r.capacity();
    const T* tp = t._is_view() ? t._view_ptr : t._data.data();
    const T* fp = f._is_view() ? f._view_ptr : f._data.data();
    const L* mp = m._is_view() ? m._view_ptr : m._data.data();
    for (long long k = 0; k < n; ++k)
        r._data.data()[k] = mp[k].val != 0 ? tp[k] : fp[k];
    return r;
}

// The MASK forms and the scalar-source forms.  MERGE is elemental, so each
// operand is either conformable or a scalar broadcast, and the RESULT takes
// its shape from whichever operand is an ARRAY (F2018 16.9.113: "If MASK is
// a scalar ... the result has the shape of TSOURCE and FSOURCE ... otherwise
// the result has the shape of MASK").  The scalar-source pair had no
// candidate at all (measured: gap_dg_merge_init_expr, ``merge(array, 0,
// .TRUE.)`` and ``merge(0, array, .TRUE.)``).
// One SCALAR-broadcast operand as an element of the array it is merged into.
//
// A CHARACTER scalar of any length is one CHARACTER value; its length is a
// type parameter, not part of the type (F2018 15.5.2.4 p2), so an element
// takes the value TRUNCATED to its own length — the rule an intrinsic
// assignment to a CHARACTER element follows.  ``static_cast`` alone cannot
// state that: a substring window (``substr_proxy``) has no conversion to a
// single ``char``, so the call did not compile at all (measured:
// gap_dg_transfer_intrinsic_2's ``merge(transfer(...), string(1:2), .true.)``).
template<typename T, typename U>
inline T _merge_element(const U& v) {
    if constexpr (std::is_convertible_v<const U&, T>) {
        return static_cast<T>(v);
    } else if constexpr (std::is_same_v<T, char>) {
        return v.size() ? *v.data() : ' ';
    } else {
        return T(v);
    }
}

template<typename T, int N, typename U, typename L,
         std::enable_if_t<!_is_bounded_array<std::decay_t<U>>::value
                          && is_logical_mask<L>::value, int> = 0>
inline arr<T, N> merge(const arr<T, N>& tsource, const U& fsource,
                       const L& mask) {
    arr<T, N> r(tsource.dims());
    const arr<T, N> t = tsource.to_arr();
    const T f = _merge_element<T>(fsource);
    const bool m = static_cast<bool>(mask);
    const long long n = r.capacity();
    const T* tp = t._is_view() ? t._view_ptr : t._data.data();
    T* rp = r._data.data();
    for (long long k = 0; k < n; ++k) rp[k] = m ? tp[k] : f;
    return r;
}

template<typename T, int N, typename U, typename L,
         std::enable_if_t<!_is_bounded_array<std::decay_t<U>>::value
                          && is_logical_mask<L>::value, int> = 0>
inline arr<T, N> merge(const U& tsource, const arr<T, N>& fsource,
                       const L& mask) {
    arr<T, N> r(fsource.dims());
    const arr<T, N> f = fsource.to_arr();
    const T t = _merge_element<T>(tsource);
    const bool m = static_cast<bool>(mask);
    const long long n = r.capacity();
    const T* fp = f._is_view() ? f._view_ptr : f._data.data();
    T* rp = r._data.data();
    for (long long k = 0; k < n; ++k) rp[k] = m ? t : fp[k];
    return r;
}

// MASK an ARRAY: the result's shape is MASK's, whatever the sources are
// (F2018 16.9.113), so a pair of SCALAR sources still yields an array.
template<typename T, int N, typename U, typename L,
         std::enable_if_t<!_is_bounded_array<std::decay_t<U>>::value
                          && is_logical_elem<L>::value, int> = 0>
inline arr<T, N> merge(const arr<T, N>& tsource, const U& fsource,
                       const arr<L, N>& mask) {
    const arr<T, N> t = tsource.to_arr();
    const arr<L, N> m = mask.to_arr();
    const T f = _merge_element<T>(fsource);
    arr<T, N> r(mask.dims());
    const long long n = r.capacity();
    const T* tp = t._is_view() ? t._view_ptr : t._data.data();
    const L* mp = m._is_view() ? m._view_ptr : m._data.data();
    T* rp = r._data.data();
    for (long long k = 0; k < n; ++k) rp[k] = mp[k].val != 0 ? tp[k] : f;
    return r;
}

template<typename T, int N, typename U, typename L,
         std::enable_if_t<!_is_bounded_array<std::decay_t<U>>::value
                          && is_logical_elem<L>::value, int> = 0>
inline arr<T, N> merge(const U& tsource, const arr<T, N>& fsource,
                       const arr<L, N>& mask) {
    const arr<T, N> f = fsource.to_arr();
    const arr<L, N> m = mask.to_arr();
    const T t = _merge_element<T>(tsource);
    arr<T, N> r(mask.dims());
    const long long n = r.capacity();
    const T* fp = f._is_view() ? f._view_ptr : f._data.data();
    const L* mp = m._is_view() ? m._view_ptr : m._data.data();
    T* rp = r._data.data();
    for (long long k = 0; k < n; ++k) rp[k] = mp[k].val != 0 ? t : fp[k];
    return r;
}

template<typename T, typename U, int N, typename L,
         std::enable_if_t<!_is_bounded_array<std::decay_t<T>>::value
                          && !_is_bounded_array<std::decay_t<U>>::value
                          && is_logical_elem<L>::value,
                          int> = 0>
inline arr<T, N> merge(const T& tsource, const U& fsource,
                       const arr<L, N>& mask) {
    const arr<L, N> m = mask.to_arr();
    const T t = tsource;
    const T f = _merge_element<T>(fsource);
    arr<T, N> r(mask.dims());
    const long long n = r.capacity();
    const L* mp = m._is_view() ? m._view_ptr : m._data.data();
    T* rp = r._data.data();
    for (long long k = 0; k < n; ++k) rp[k] = mp[k].val != 0 ? t : f;
    return r;
}

// ... and the same for any other array representation (a native descriptor,
// a view, a part reference), through the ``to_arr()`` every one of them
// provides.  Excluded for ``arr`` itself so the two overloads above stay the
// ones selected there.
template<typename A, typename B, typename L,
         typename std::enable_if_t<_has_to_arr<std::decay_t<A>>::value
                                   && _has_to_arr<std::decay_t<B>>::value
                                   && !_is_arr_type<std::decay_t<A>>::value
                                   && !_is_arr_type<std::decay_t<B>>::value
                                   && is_logical_mask<L>::value,
                                   int> = 0>
inline auto merge(const A& tsource, const B& fsource, const L& mask) {
    return merge(tsource.to_arr(), fsource.to_arr(), mask);
}

// SCALAR BROADCAST with ANY array representation as the array operand.
// MERGE is elemental (F2018 16.9.129, 10.1.10), so one source may be a
// scalar broadcast over the array's shape, and the result takes its shape
// from MASK when MASK is an array (16.9.129 p4 says "same type and type
// parameters as TSOURCE"; its elemental shape comes from whichever operand
// is an array).  The overloads above name ``arr`` for the array side, so an
// assumed-shape dummy / view / native descriptor (``fortran_array``, a
// section, a part reference) had no candidate when the OTHER source was a
// scalar — measured: gap_merge_array_scalar_mask's
// ``merge(en, 1.30, num < 90)`` with ``en(:)`` an assumed-shape dummy.
// Each array-representation operand materializes through the one
// ``to_arr()`` hook and the call delegates to the ``arr`` overloads above.
template<typename L>
struct _merge_logical_mask
    : std::integral_constant<bool,
          is_logical_mask<L>::value
          || (_has_to_arr<std::decay_t<L>>::value
              && is_logical_elem<_to_arr_elem_t<std::decay_t<L>>>::value)> {};

template<typename A, typename U, typename L,
         std::enable_if_t<_has_to_arr<std::decay_t<A>>::value
                          && (!_is_arr_type<std::decay_t<A>>::value
                              || (_has_to_arr<std::decay_t<L>>::value
                                  && !_is_arr_type<std::decay_t<L>>::value))
                          && !_is_bounded_array<std::decay_t<U>>::value
                          && !_has_to_arr<std::decay_t<U>>::value
                          && _merge_logical_mask<std::decay_t<L>>::value,
                          int> = 0>
inline auto merge(const A& tsource, const U& fsource, const L& mask) {
    if constexpr (_has_to_arr<std::decay_t<L>>::value)
        return merge(tsource.to_arr(), fsource, mask.to_arr());
    else
        return merge(tsource.to_arr(), fsource, mask);
}

template<typename U, typename A, typename L,
         std::enable_if_t<_has_to_arr<std::decay_t<A>>::value
                          && (!_is_arr_type<std::decay_t<A>>::value
                              || (_has_to_arr<std::decay_t<L>>::value
                                  && !_is_arr_type<std::decay_t<L>>::value))
                          && !_is_bounded_array<std::decay_t<U>>::value
                          && !_has_to_arr<std::decay_t<U>>::value
                          && _merge_logical_mask<std::decay_t<L>>::value,
                          int> = 0>
inline auto merge(const U& tsource, const A& fsource, const L& mask) {
    if constexpr (_has_to_arr<std::decay_t<L>>::value)
        return merge(tsource, fsource.to_arr(), mask.to_arr());
    else
        return merge(tsource, fsource.to_arr(), mask);
}

// ... and the same mirror for a pair of SCALAR sources with an array MASK
// of any representation: MASK decides the result's shape (F2018 16.9.129),
// so the two scalar values are broadcast over it.
template<typename T, typename U, typename M,
         std::enable_if_t<!_has_to_arr<std::decay_t<T>>::value
                          && !_has_to_arr<std::decay_t<U>>::value
                          && _has_to_arr<std::decay_t<M>>::value
                          && !_is_arr_type<std::decay_t<M>>::value
                          && is_logical_elem<_to_arr_elem_t<std::decay_t<M>>>::value,
                          int> = 0>
inline auto merge(const T& tsource, const U& fsource, const M& mask) {
    return merge(tsource, fsource, mask.to_arr());
}

// ── MERGE's arguments, evaluated in SOURCE ORDER ─────────────────────
// F2018 16.9.129 makes every argument of MERGE evaluated — the mask does
// not choose WHICH source is evaluated, it only chooses which value is
// returned — so a source with an observable side effect runs whether or
// not it is selected.  C++ leaves the evaluation order of a call's
// arguments unspecified, and gcc evaluates them right-to-left, so
// ``f2c::merge(tstuff(), fstuff(), mask)`` ran the FSOURCE first and the
// printed order was the reverse of the reference's (its TSOURCE-then-
// FSOURCE).  Argument order within a Fortran call is processor-dependent,
// so the order implemented here is the reference compiler's: TSOURCE,
// FSOURCE, MASK.
//
// Aggregate initialization IS sequenced in declaration order, so the
// operands cross through this one step; the call then sees only values.
// The deduction guide is what lets C++17 deduce the three types from the
// braced list (an aggregate gets no implicit guides before C++20), and
// the members are REFERENCES so an array operand is not copied twice.
template<typename A, typename B, typename M>
struct merge_operands {
    const A& tsource;
    const B& fsource;
    const M& mask;
};
template<typename A, typename B, typename M>
merge_operands(const A&, const B&, const M&) -> merge_operands<A, B, M>;

// The operands are handed on exactly as a direct call would hand them: an
// ARRAY-typed argument decays to a pointer (a CHARACTER literal is the
// common case, and ``merge(const char*, const char*, L)`` in fortran_string.h
// is the overload it selects), a scalar ALLOCATABLE/POINTER descriptor
// (``scalar_ptr<T>``) unwraps to its pointee's value (F2018 10.1.4.1 /
// 16.9.129 — template argument deduction does not apply
// ``operator const T&()``), and everything else is passed by reference so an
// array VALUE is not copied.
template<typename A>
inline const A& _merge_operand(const A& v) { return v; }
template<size_t N>
inline const char* _merge_operand(const char (&v)[N]) { return v; }
template<typename T>
inline const T& _merge_operand(const scalar_ptr<T>& v) {
    return static_cast<const T&>(v);
}

template<typename A, typename B, typename M>
inline decltype(auto) merge_ordered(const merge_operands<A, B, M>& o) {
    return merge(_merge_operand(o.tsource), _merge_operand(o.fsource),
                 _merge_operand(o.mask));
}

} // namespace f2c
