// alforce runtime — Array Intrinsic Functions (v2)
#pragma once
#include "array_v2.h"
#include <cmath>
#include <algorithm>
#include <limits>
#include <cstring>

namespace f2c {

// ── ABS ─────────────────────────────────────────────────────────
template<typename T, int N>
inline arr<T, N> abs(const arr<T, N>& a) {
    arr<T, N> r; int n = a.capacity();
    r._data.resize(n); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data[i] = std::abs(a.data()[i]);
    return r;
}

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
    r._data.resize(n); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data[i] = maskl(a.data()[i]);
    return r;
}
template<typename T, int N>
inline arr<T, N> maskr(const arr<T, N>& a) {
    arr<T, N> r; int n = a.capacity();
    r._data.resize(n); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data[i] = maskr(a.data()[i]);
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
    r._data.resize(n); r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data[i] = conjg(a.data()[i]);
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

// ── Array-kind accepts ───────────────────────────────────────────
// Every rank-1 array runtime class exposes data()/capacity(), so the
// element-wise intrinsics below are written once over that shape instead
// of once per container.  f2c::ptr_array gained the same accessors
// (round-26 audit O2): a POINTER array had NO overloads at all, so
// `sum(p)` failed to compile even though the converter emitted it
// correctly.  `array_v2` classes (arr<T,N>, fixed_arr) have capacity();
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
template<typename T> inline T reduce_ident_maxval() {
    if constexpr (std::is_integral<T>::value)
        return static_cast<T>(std::numeric_limits<T>::lowest());
    else
        return static_cast<T>(-std::numeric_limits<T>::max());
}
template<typename T> inline T reduce_ident_minval()  { return static_cast<T>(std::numeric_limits<T>::max()); }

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
template<typename M> struct is_scalar_mask
    : std::integral_constant<bool, std::is_same<M, bool>::value ||
                                   is_f2c_logical<M>::value> {};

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
template<typename T> inline reduce_best<T> reduce_step_max(reduce_best<T> b, T v, int) {
    if (b.pos == 0 || reduce_gt(v, b.value)) { b.value = v; b.pos = 1; }
    return b;
}
template<typename T> inline reduce_best<T> reduce_step_min(reduce_best<T> b, T v, int) {
    if (b.pos == 0 || reduce_lt(v, b.value)) { b.value = v; b.pos = 1; }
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
template<typename R, typename T, int N, typename Acc, typename Step,
         typename Finish, typename Sel>
inline typename reduce_shape<R, N>::type
reduce_dim(const arr<T, N>& a, int dim, Acc init, Step step, Finish finish,
           Sel selected) {
    if constexpr (N == 1) {
        (void)dim;   // the only dimension IS the one DIM selects
        Acc acc = init;
        const int n = a.dims()[0];
        for (int i = 0; i < n; ++i)
            if (selected(i)) acc = step(acc, a.data()[i], i);
        return finish(acc);
    } else {
        std::array<int, N - 1> rdims{};
        int k = 0;
        for (int d = 0; d < N; ++d) if (d != dim - 1) rdims[k++] = a.dims()[d];
        arr<R, N - 1> r(rdims);
        int stride[N];
        { int s = 1; for (int d = 0; d < N; ++d) { stride[d] = s; s *= a.dims()[d]; } }
        const int span = a.dims()[dim - 1];
        const int stepx = stride[dim - 1];
        std::array<int, N - 1> ridx{};
        const int rn = static_cast<int>(r.capacity());
        for (int q = 0; q < rn; ++q) {
            int base = 0, kk = 0;
            for (int d = 0; d < N; ++d) {
                if (d == dim - 1) continue;
                base += ridx[kk++] * stride[d];
            }
            Acc acc = init;
            for (int j = 0; j < span; ++j) {
                const int p = base + j * stepx;
                if (selected(p)) acc = step(acc, a.data()[p], j);
            }
            r.data()[q] = finish(acc);
            for (int d = 0; d < N - 1; ++d) { if (++ridx[d] < rdims[d]) break; ridx[d] = 0; }
        }
        return r;
    }
}

// The five argument forms a VALUE reduction carries on top of its whole-array
// form.  One macro because SUM, PRODUCT, MAXVAL and MINVAL differ only in
// their identity and their fold, and a second spelling of the same five forms
// is exactly how one of them drifts.
#define F2C_VALUE_REDUCTION(NAME, IDENT, FOLD)                                 \
    /* MASK alone, as an ARRAY conformable with ARRAY */                       \
    template<typename A, typename Am, typename = array_like_rank1<A>,          \
             typename = array_like_rank1<Am>>                                  \
    inline auto NAME(const A& a, const Am& m) {                                \
        using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>; \
        T acc = IDENT<T>();                                                    \
        auto* d = a.data(); auto* p = m.data();                                \
        for (int i = 0; i < (int)a.capacity(); i++)                            \
            if (static_cast<bool>(p[i])) acc = FOLD(acc, d[i]);                \
        return acc;                                                            \
    }                                                                          \
    /* MASK alone, as a SCALAR */                                              \
    template<typename A, typename M, typename = array_like_rank1<A>,           \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>     \
    inline auto NAME(const A& a, M m) {                                        \
        using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>; \
        T acc = IDENT<T>();                                                    \
        if (!static_cast<bool>(m)) return acc;                                 \
        auto* d = a.data();                                                    \
        for (int i = 0; i < (int)a.capacity(); i++) acc = FOLD(acc, d[i]);     \
        return acc;                                                            \
    }                                                                          \
    /* DIM */                                                                  \
    template<typename T, int N>                                                \
    inline typename reduce_shape<T, N>::type NAME(const arr<T, N>& a, int dim) \
        { return reduce_dim<T>(a, dim, IDENT<T>(),                             \
                               [](T x, T v, int) { return FOLD(x, v); },       \
                               [](T x) { return x; },                          \
                               [](int) { return true; }); }                    \
    /* DIM + MASK as an ARRAY */                                               \
    template<typename T, int N, typename M, typename = array_like_rank1<M>>    \
    inline typename reduce_shape<T, N>::type NAME(const arr<T, N>& a, int dim, \
                                                  const M& m) {                \
        const auto* p = m.data();                                              \
        return reduce_dim<T>(a, dim, IDENT<T>(),                               \
                             [](T x, T v, int) { return FOLD(x, v); },         \
                             [](T x) { return x; },                            \
                             [p](int i) { return static_cast<bool>(p[i]); });  \
    }                                                                          \
    /* DIM + MASK as a SCALAR */                                               \
    template<typename T, int N, typename M,                                    \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>     \
    inline typename reduce_shape<T, N>::type NAME(const arr<T, N>& a, int dim, \
                                                  M m) {                       \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_dim<T>(a, dim, IDENT<T>(),                               \
                             [](T x, T v, int) { return FOLD(x, v); },         \
                             [](T x) { return x; }, [s](int) { return s; });   \
    }

F2C_VALUE_REDUCTION(sum,     reduce_ident_sum,     reduce_fold_sum)
F2C_VALUE_REDUCTION(product, reduce_ident_product, reduce_fold_product)
#undef F2C_VALUE_REDUCTION

// MAXVAL and MINVAL carry the same five forms but a different accumulator
// (see reduce_step_max/reduce_finish_max above): the fold cannot start from
// the ±HUGE identity, because that is also the answer for an EMPTY ARRAY and
// the two cases are not distinguishable from a plain value.
#define F2C_BEST_REDUCTION(NAME, STEP, FINISH)                                 \
    /* MASK alone, as an ARRAY conformable with ARRAY */                       \
    template<typename A, typename Am, typename = array_like_rank1<A>,          \
             typename = array_like_rank1<Am>>                                  \
    inline auto NAME(const A& a, const Am& m) {                                \
        using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>; \
        reduce_best<T> acc{T(), 0};                                            \
        auto* d = a.data(); auto* p = m.data();                                \
        for (int i = 0; i < (int)a.capacity(); i++)                            \
            if (static_cast<bool>(p[i])) acc = STEP(acc, d[i], i);             \
        return FINISH(acc);                                                    \
    }                                                                          \
    /* MASK alone, as a SCALAR */                                              \
    template<typename A, typename M, typename = array_like_rank1<A>,           \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>     \
    inline auto NAME(const A& a, M m) {                                        \
        using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>; \
        reduce_best<T> acc{T(), 0};                                            \
        if (!static_cast<bool>(m)) return FINISH(acc);                         \
        auto* d = a.data();                                                    \
        for (int i = 0; i < (int)a.capacity(); i++) acc = STEP(acc, d[i], i);  \
        return FINISH(acc);                                                    \
    }                                                                          \
    /* DIM */                                                                  \
    template<typename T, int N>                                                \
    inline typename reduce_shape<T, N>::type NAME(const arr<T, N>& a, int dim) \
        { return reduce_dim<T>(a, dim, reduce_best<T>{T(), 0},                 \
                               [](reduce_best<T> b, T v, int j)                \
                                   { return STEP(b, v, j); },                  \
                               [](reduce_best<T> b) { return FINISH(b); },     \
                               [](int) { return true; }); }                    \
    /* DIM + MASK as an ARRAY */                                               \
    template<typename T, int N, typename M, typename = array_like_rank1<M>>    \
    inline typename reduce_shape<T, N>::type NAME(const arr<T, N>& a, int dim, \
                                                  const M& m) {                \
        const auto* p = m.data();                                              \
        return reduce_dim<T>(a, dim, reduce_best<T>{T(), 0},                   \
                             [](reduce_best<T> b, T v, int j)                  \
                                 { return STEP(b, v, j); },                    \
                             [](reduce_best<T> b) { return FINISH(b); },       \
                             [p](int i) { return static_cast<bool>(p[i]); });  \
    }                                                                          \
    /* DIM + MASK as a SCALAR */                                               \
    template<typename T, int N, typename M,                                    \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>     \
    inline typename reduce_shape<T, N>::type NAME(const arr<T, N>& a, int dim, \
                                                  M m) {                       \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_dim<T>(a, dim, reduce_best<T>{T(), 0},                   \
                             [](reduce_best<T> b, T v, int j)                  \
                                 { return STEP(b, v, j); },                    \
                             [](reduce_best<T> b) { return FINISH(b); },       \
                             [s](int) { return s; }); }

F2C_BEST_REDUCTION(maxval, reduce_step_max, reduce_finish_max)
F2C_BEST_REDUCTION(minval, reduce_step_min, reduce_finish_min)
#undef F2C_BEST_REDUCTION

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
template<typename R, typename T, int Rank, typename Acc, typename Step,
         typename Finish, typename Sel>
inline typename reduce_shape<R, Rank>::type
reduce_dim(const fortran_array<T, Rank>& a, int dim, Acc init, Step step,
           Finish finish, Sel selected) {
    if constexpr (Rank == 1) {
        (void)dim;   // the only dimension IS the one DIM selects
        Acc acc = init;
        const ptrdiff_t n = a.extent(0);
        for (ptrdiff_t i = 0; i < n; ++i)
            if (selected(static_cast<int>(i)))
                acc = step(acc, a.flat_elem(static_cast<int>(i)),
                           static_cast<int>(i));
        return finish(acc);
    } else {
        std::array<int, Rank - 1> rdims{};
        int k = 0;
        for (int d = 0; d < Rank; ++d)
            if (d != dim - 1) rdims[k++] = a.extent(d);
        arr<R, Rank - 1> r(rdims);
        int stride[Rank];
        { int s = 1; for (int d = 0; d < Rank; ++d) { stride[d] = s; s *= a.extent(d); } }
        const int span = a.extent(dim - 1);
        const int stepx = stride[dim - 1];
        std::array<int, Rank - 1> ridx{};
        const int rn = static_cast<int>(r.capacity());
        for (int q = 0; q < rn; ++q) {
            int base = 0, kk = 0;
            for (int d = 0; d < Rank; ++d) {
                if (d == dim - 1) continue;
                base += ridx[kk++] * stride[d];
            }
            Acc acc = init;
            for (int j = 0; j < span; ++j) {
                const int p = base + j * stepx;
                if (selected(p)) acc = step(acc, a.flat_elem(p), j);
            }
            r.data()[q] = finish(acc);
            for (int d = 0; d < Rank - 1; ++d) { if (++ridx[d] < rdims[d]) break; ridx[d] = 0; }
        }
        return r;
    }
}

// The five argument forms, per descriptor.  Same shapes as the macro above and
// for the same reasons; only the container and its accessors differ.
#define F2C_VALUE_REDUCTION_DESC(NAME, IDENT, FOLD)                             \
    template<typename T, int Rank, typename M, typename = array_like_rank1<M>>  \
    inline T NAME(const fortran_array<T, Rank>& a, const M& m) {                \
        auto* p = m.data(); T acc = IDENT<T>();                                 \
        for (ptrdiff_t i = 0; i < a.size(); ++i)                                \
            if (static_cast<bool>(p[i]))                                        \
                acc = FOLD(acc, a.flat_elem(static_cast<int>(i)));              \
        return acc;                                                             \
    }                                                                           \
    template<typename T, int Rank, typename M,                                  \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>      \
    inline T NAME(const fortran_array<T, Rank>& a, M m) {                       \
        T acc = IDENT<T>();                                                     \
        if (!static_cast<bool>(m)) return acc;                                  \
        for (ptrdiff_t i = 0; i < a.size(); ++i)                                \
            acc = FOLD(acc, a.flat_elem(static_cast<int>(i)));                  \
        return acc;                                                             \
    }                                                                           \
    template<typename T, int Rank>                                              \
    inline typename reduce_shape<T, Rank>::type NAME(                           \
        const fortran_array<T, Rank>& a, int dim) {                             \
        return reduce_dim<T>(a, dim, IDENT<T>(),                                \
                             [](T x, T v, int) { return FOLD(x, v); },          \
                             [](T x) { return x; }, [](int) { return true; });  \
    }                                                                           \
    template<typename T, int Rank, typename M, typename = array_like_rank1<M>>  \
    inline typename reduce_shape<T, Rank>::type NAME(                           \
        const fortran_array<T, Rank>& a, int dim, const M& m) {                 \
        const auto* p = m.data();                                               \
        return reduce_dim<T>(a, dim, IDENT<T>(),                                \
                             [](T x, T v, int) { return FOLD(x, v); },          \
                             [](T x) { return x; },                             \
                             [p](int i) { return static_cast<bool>(p[i]); });   \
    }                                                                           \
    template<typename T, int Rank, typename M,                                  \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>      \
    inline typename reduce_shape<T, Rank>::type NAME(                           \
        const fortran_array<T, Rank>& a, int dim, M m) {                        \
        const bool s = static_cast<bool>(m);                                    \
        return reduce_dim<T>(a, dim, IDENT<T>(),                                \
                             [](T x, T v, int) { return FOLD(x, v); },          \
                             [](T x) { return x; }, [s](int) { return s; });    \
    }

F2C_VALUE_REDUCTION_DESC(sum,     reduce_ident_sum,     reduce_fold_sum)
F2C_VALUE_REDUCTION_DESC(product, reduce_ident_product, reduce_fold_product)
#undef F2C_VALUE_REDUCTION_DESC

// MAXVAL / MINVAL over a descriptor, the same five forms and the same
// accumulator change the arr macro above carries (reduce_step_max /
// reduce_finish_max).
#define F2C_BEST_REDUCTION_DESC(NAME, STEP, FINISH)                             \
    template<typename T, int Rank, typename M, typename = array_like_rank1<M>>  \
    inline T NAME(const fortran_array<T, Rank>& a, const M& m) {                \
        auto* p = m.data(); reduce_best<T> acc{T(), 0};                         \
        for (ptrdiff_t i = 0; i < a.size(); ++i)                                \
            if (static_cast<bool>(p[i]))                                        \
                acc = STEP(acc, a.flat_elem(static_cast<int>(i)), (int)i);      \
        return FINISH(acc);                                                     \
    }                                                                           \
    template<typename T, int Rank, typename M,                                  \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>      \
    inline T NAME(const fortran_array<T, Rank>& a, M m) {                       \
        reduce_best<T> acc{T(), 0};                                             \
        if (!static_cast<bool>(m)) return FINISH(acc);                          \
        for (ptrdiff_t i = 0; i < a.size(); ++i)                                \
            acc = STEP(acc, a.flat_elem(static_cast<int>(i)), (int)i);          \
        return FINISH(acc);                                                     \
    }                                                                           \
    template<typename T, int Rank>                                              \
    inline typename reduce_shape<T, Rank>::type NAME(                           \
        const fortran_array<T, Rank>& a, int dim) {                             \
        return reduce_dim<T>(a, dim, reduce_best<T>{T(), 0},                    \
                             [](reduce_best<T> b, T v, int j)                   \
                                 { return STEP(b, v, j); },                     \
                             [](reduce_best<T> b) { return FINISH(b); },        \
                             [](int) { return true; });                         \
    }                                                                           \
    template<typename T, int Rank, typename M, typename = array_like_rank1<M>>  \
    inline typename reduce_shape<T, Rank>::type NAME(                           \
        const fortran_array<T, Rank>& a, int dim, const M& m) {                 \
        const auto* p = m.data();                                               \
        return reduce_dim<T>(a, dim, reduce_best<T>{T(), 0},                    \
                             [](reduce_best<T> b, T v, int j)                   \
                                 { return STEP(b, v, j); },                     \
                             [](reduce_best<T> b) { return FINISH(b); },        \
                             [p](int i) { return static_cast<bool>(p[i]); });   \
    }                                                                           \
    template<typename T, int Rank, typename M,                                  \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>      \
    inline typename reduce_shape<T, Rank>::type NAME(                           \
        const fortran_array<T, Rank>& a, int dim, M m) {                        \
        const bool s = static_cast<bool>(m);                                    \
        return reduce_dim<T>(a, dim, reduce_best<T>{T(), 0},                    \
                             [](reduce_best<T> b, T v, int j)                   \
                                 { return STEP(b, v, j); },                     \
                             [](reduce_best<T> b) { return FINISH(b); },        \
                             [s](int) { return s; }); }

F2C_BEST_REDUCTION_DESC(maxval, reduce_step_max, reduce_finish_max)
F2C_BEST_REDUCTION_DESC(minval, reduce_step_min, reduce_finish_min)
#undef F2C_BEST_REDUCTION_DESC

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
#define F2C_INDEX_REDUCTION_DESC(NAME, GT)                                      \
    template<typename R = f2c_i4, typename T, int Rank, typename M,             \
             typename = array_like_rank1<M>,                                    \
             typename std::enable_if_t<Rank == 1, int> = 0>                     \
    inline R NAME(const fortran_array<T, Rank>& a, const M& m) {                \
        auto* p = m.data();                                                     \
        int idx = 0;                                                            \
        for (ptrdiff_t i = 0; i < a.size(); ++i) {                              \
            const T v = a.flat_elem(static_cast<int>(i));                       \
            if (static_cast<bool>(p[i]) &&                                      \
                (idx == 0 || GT(v, a.flat_elem(idx - 1))))                      \
                idx = static_cast<int>(i) + 1;                                   \
        }                                                                       \
        return static_cast<R>(idx);                                             \
    }                                                                           \
    template<typename R = f2c_i4, typename T, int Rank, typename M,             \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0,      \
             typename std::enable_if_t<Rank == 1, int> = 0>                     \
    inline R NAME(const fortran_array<T, Rank>& a, M m) {                       \
        if (!static_cast<bool>(m)) return R(0);                                 \
        int idx = 0;                                                            \
        for (ptrdiff_t i = 1; i < a.size(); ++i)                                \
            if (GT(a.flat_elem(static_cast<int>(i)), a.flat_elem(idx)))         \
                idx = static_cast<int>(i);                                      \
        return static_cast<R>(idx + 1);                                         \
    }                                                                           \
    template<typename R = f2c_i4, typename T, int Rank>                         \
    inline typename reduce_shape<R, Rank>::type NAME(                           \
        const fortran_array<T, Rank>& a, int dim) {                             \
        return reduce_dim<R>(                                                   \
            a, dim, reduce_best<T>{T(), 0},                                     \
            [](reduce_best<T> b, T v, int j) {                                  \
                if (b.pos == 0 || GT(v, b.value)) { b.value = v; b.pos = j + 1; } \
                return b; },                                                    \
            [](reduce_best<T> b) { return static_cast<R>(b.pos); },             \
            [](int) { return true; });                                          \
    }                                                                           \
    template<typename R = f2c_i4, typename T, int Rank, typename M,             \
             typename = array_like_rank1<M>>                                    \
    inline typename reduce_shape<R, Rank>::type NAME(                           \
        const fortran_array<T, Rank>& a, int dim, const M& m) {                 \
        const auto* p = m.data();                                               \
        return reduce_dim<R>(                                                   \
            a, dim, reduce_best<T>{T(), 0},                                     \
            [](reduce_best<T> b, T v, int j) {                                  \
                if (b.pos == 0 || GT(v, b.value)) { b.value = v; b.pos = j + 1; } \
                return b; },                                                    \
            [](reduce_best<T> b) { return static_cast<R>(b.pos); },             \
            [p](int i) { return static_cast<bool>(p[i]); });                    \
    }                                                                           \
    template<typename R = f2c_i4, typename T, int Rank, typename M,             \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>      \
    inline typename reduce_shape<R, Rank>::type NAME(                           \
        const fortran_array<T, Rank>& a, int dim, M m) {                        \
        const bool s = static_cast<bool>(m);                                    \
        return reduce_dim<R>(                                                   \
            a, dim, reduce_best<T>{T(), 0},                                     \
            [](reduce_best<T> b, T v, int j) {                                  \
                if (b.pos == 0 || GT(v, b.value)) { b.value = v; b.pos = j + 1; } \
                return b; },                                                    \
            [](reduce_best<T> b) { return static_cast<R>(b.pos); },             \
            [s](int) { return s; });                                            \
    }

F2C_INDEX_REDUCTION_DESC(maxloc, reduce_gt)
F2C_INDEX_REDUCTION_DESC(minloc, reduce_lt)
#undef F2C_INDEX_REDUCTION_DESC

// ═══ MAXLOC / MINLOC with DIM ABSENT: the SUBSCRIPT VECTOR ═══════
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
struct reduce_rank<fortran_array<T, N>> { static constexpr int value = N; };
template<typename T, int... Spec>
struct reduce_rank<farrs<T, Spec...>> {
    static constexpr int value = (int)sizeof...(Spec) / 2;
};
template<typename T, int... Spec>
struct reduce_rank<farrs_view<T, Spec...>> {
    static constexpr int value = (int)sizeof...(Spec) / 2;
};

// The subscript vector of the first element ``wins`` accepts, over any of the
// array representations: ``size()`` / ``extent(d)`` / ``flat_elem(i)`` are the
// accessors all four share (a descriptor spells its count ``size()`` where an
// ``arr`` spells it ``capacity()``, and those two are the only divergence).
// Nothing selected — an all-false MASK, or a zero-size ARRAY — answers zeros,
// the same "nothing selected" answer the position forms give.
template<typename R, typename A, typename GT, typename Sel>
inline arr<R, 1> reduce_extreme_subscripts(const A& a, GT wins, Sel selected) {
    constexpr int Rank = reduce_rank<A>::value;
    const std::array<int, 1> dims{{Rank}};
    arr<R, 1> pos(dims);
    int idx = -1;
    const int n = static_cast<int>(a.size());
    for (int i = 0; i < n; ++i) {
        if (!selected(i)) continue;
        if (idx < 0 || wins(a.flat_elem(i), a.flat_elem(idx))) idx = i;
    }
    if (idx < 0) {
        for (int d = 0; d < Rank; ++d) pos.data()[d] = 0;
        return pos;
    }
    int rem = idx;
    for (int d = 0; d < Rank; ++d) {
        const int e = a.extent(d);
        pos.data()[d] = (e > 0) ? rem % e + 1 : 0;
        rem = (e > 0) ? rem / e : 0;
    }
    return pos;
}

// The three argument forms — no MASK, an ARRAY MASK conformable with ARRAY,
// a SCALAR MASK — written for each array REPRESENTATION.  R stays the FIRST
// template parameter because the lowering spells the result kind explicitly
// (``f2c::maxloc<f2c_i4>(a)``), and the type is spelled concretely rather than
// as a deduced ``A`` because the rank-one overloads above are deduced: two
// deduced candidates with the same parameter list are ambiguous, while one
// concrete template is more specialized than ``const A&`` and wins outright.
// The rank condition keeps each form off rank one, where the subscript IS the
// position and the overloads above are already right.
#define F2C_INDEX_SUBSCRIPTS_ARR(NAME, GT)                                     \
    template<typename R = f2c_i4, typename T, int N,                           \
             reduce_enable<(N >= 2)> = 0>                                      \
    inline arr<R, 1> NAME(const arr<T, N>& a) {                                \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [](int) { return true; });                                         \
    }                                                                          \
    template<typename R = f2c_i4, typename T, int N, typename M,               \
             typename = array_like_rank1<M>, reduce_enable<(N >= 2)> = 0>      \
    inline arr<R, 1> NAME(const arr<T, N>& a, const M& m) {                    \
        const auto* p = m.data();                                              \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [p](int i) { return static_cast<bool>(p[i]); });                   \
    }                                                                          \
    template<typename R = f2c_i4, typename T, int N, typename M,               \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0,     \
             reduce_enable<(N >= 2)> = 0>                                      \
    inline arr<R, 1> NAME(const arr<T, N>& a, M m) {                           \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [s](int) { return s; });                                           \
    }

#define F2C_INDEX_SUBSCRIPTS_FARRS(NAME, GT)                                   \
    template<typename R = f2c_i4, typename T, int... Spec,                     \
             reduce_enable<((int)sizeof...(Spec) / 2) >= 2> = 0>               \
    inline arr<R, 1> NAME(const farrs<T, Spec...>& a) {                        \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [](int) { return true; });                                         \
    }                                                                          \
    template<typename R = f2c_i4, typename T, int... Spec, typename M,         \
             typename = array_like_rank1<M>,                                   \
             reduce_enable<((int)sizeof...(Spec) / 2) >= 2> = 0>               \
    inline arr<R, 1> NAME(const farrs<T, Spec...>& a, const M& m) {            \
        const auto* p = m.data();                                              \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [p](int i) { return static_cast<bool>(p[i]); });                   \
    }                                                                          \
    template<typename R = f2c_i4, typename T, int... Spec, typename M,         \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0,     \
             reduce_enable<((int)sizeof...(Spec) / 2) >= 2> = 0>               \
    inline arr<R, 1> NAME(const farrs<T, Spec...>& a, M m) {                   \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [s](int) { return s; });                                           \
    }

#define F2C_INDEX_SUBSCRIPTS_FARRS_VIEW(NAME, GT)                              \
    template<typename R = f2c_i4, typename T, int... Spec,                     \
             reduce_enable<((int)sizeof...(Spec) / 2) >= 2> = 0>               \
    inline arr<R, 1> NAME(const farrs_view<T, Spec...>& a) {                   \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [](int) { return true; });                                         \
    }                                                                          \
    template<typename R = f2c_i4, typename T, int... Spec, typename M,         \
             typename = array_like_rank1<M>,                                   \
             reduce_enable<((int)sizeof...(Spec) / 2) >= 2> = 0>               \
    inline arr<R, 1> NAME(const farrs_view<T, Spec...>& a, const M& m) {       \
        const auto* p = m.data();                                              \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [p](int i) { return static_cast<bool>(p[i]); });                   \
    }                                                                          \
    template<typename R = f2c_i4, typename T, int... Spec, typename M,         \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0,     \
             reduce_enable<((int)sizeof...(Spec) / 2) >= 2> = 0>               \
    inline arr<R, 1> NAME(const farrs_view<T, Spec...>& a, M m) {              \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [s](int) { return s; });                                           \
    }

// The descriptor's whole-array form WITHOUT a mask lives in
// fortran_descriptor.h, beside the other whole-array mirrors (its own
// ``dim``-free overloads are stated there); what belongs HERE is the masked
// half from rank two up, whose rank-one half is the two forms constrained
// above.  Both halves read the mask by flat index, because a MASK is
// conformable with ARRAY and so shares its element order.
#define F2C_INDEX_SUBSCRIPTS_DESC_MASK(NAME, GT)                               \
    template<typename R = f2c_i4, typename T, int Rank, typename M,            \
             typename = array_like_rank1<M>,                                   \
             typename std::enable_if_t<Rank >= 2, int> = 0>                    \
    inline arr<R, 1> NAME(const fortran_array<T, Rank>& a, const M& m) {       \
        const auto* p = m.data();                                              \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [p](int i) { return static_cast<bool>(p[i]); });                   \
    }                                                                          \
    template<typename R = f2c_i4, typename T, int Rank, typename M,            \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0,     \
             typename std::enable_if_t<Rank >= 2, int> = 0>                    \
    inline arr<R, 1> NAME(const fortran_array<T, Rank>& a, M m) {              \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_extreme_subscripts<R>(                                   \
            a, [](T x, T y) { return GT(x, y); },                              \
            [s](int) { return s; });                                           \
    }

#define F2C_INDEX_SUBSCRIPTS_ALL(NAME, GT)                                     \
    F2C_INDEX_SUBSCRIPTS_ARR(NAME, GT)                                         \
    F2C_INDEX_SUBSCRIPTS_FARRS(NAME, GT)                                       \
    F2C_INDEX_SUBSCRIPTS_FARRS_VIEW(NAME, GT)                                  \
    F2C_INDEX_SUBSCRIPTS_DESC_MASK(NAME, GT)

F2C_INDEX_SUBSCRIPTS_ALL(maxloc, reduce_gt)
F2C_INDEX_SUBSCRIPTS_ALL(minloc, reduce_lt)
#undef F2C_INDEX_SUBSCRIPTS_ALL
#undef F2C_INDEX_SUBSCRIPTS_DESC_MASK
#undef F2C_INDEX_SUBSCRIPTS_FARRS_VIEW
#undef F2C_INDEX_SUBSCRIPTS_FARRS
#undef F2C_INDEX_SUBSCRIPTS_ARR

// ── The inquiry functions over a descriptor ─────────────────────
// SHAPE / LBOUND / UBOUND without DIM, the three the lowering emits for an
// ALLOCATABLE or assumed-shape array (`SHAPE(b)`, gap_dg_bounds_check_20).
// The single-argument DIM forms of LBOUND/UBOUND already reach a descriptor
// through ``array_like_bounds`` (it has extent()+lbound(), which is that
// concept's whole content); only the WHOLE-ARRAY form needs a rank to size
// its result, and rank is the descriptor's own template parameter.
template<typename T, int Rank>
inline arr<int, 1> shape(const fortran_array<T, Rank>& a) {
    arr<int, 1> r(std::array<int, 1>{Rank});
    for (int d = 0; d < Rank; ++d) r.data()[d] = a.extent(d);
    return r;
}

template<typename R = f2c_i4, typename T, int Rank>
inline arr<R, 1> lbound(const fortran_array<T, Rank>& a) {
    arr<R, 1> r(std::array<int, 1>{Rank});
    for (int d = 0; d < Rank; ++d) r.data()[d] = static_cast<R>(a.lbound(d));
    return r;
}

template<typename R = f2c_i4, typename T, int Rank>
inline arr<R, 1> ubound(const fortran_array<T, Rank>& a) {
    arr<R, 1> r(std::array<int, 1>{Rank});
    for (int d = 0; d < Rank; ++d)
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
inline R lbound(const arrs_section<T, N>& a, int dim) {
    return static_cast<R>(1);
}

template<typename R = f2c_i4, typename T, int N>
inline R ubound(const arrs_section<T, N>& a, int dim) {
    return static_cast<R>(a.section_extent(dim));
}

// COUNT over a descriptor — the one logical reduction the corpus reached in
// this shape (`count(a)` on an ALLOCATABLE LOGICAL array).  ANY/ALL are given
// their scalar form here too so the family is complete rather than
// surprising by omission.
template<typename T, int Rank,
         typename std::enable_if_t<is_logical_elem<T>::value, int> = 0>
inline bool any(const fortran_array<T, Rank>& a) {
    for (ptrdiff_t i = 0; i < a.size(); ++i)
        if (static_cast<bool>(a.flat_elem(static_cast<int>(i)))) return true;
    return false;
}
template<typename T, int Rank,
         typename std::enable_if_t<is_logical_elem<T>::value, int> = 0>
inline bool all(const fortran_array<T, Rank>& a) {
    for (ptrdiff_t i = 0; i < a.size(); ++i)
        if (!static_cast<bool>(a.flat_elem(static_cast<int>(i)))) return false;
    return true;
}
template<typename R = f2c_i4, typename T, int Rank,
         typename std::enable_if_t<is_logical_elem<T>::value, int> = 0>
inline R count(const fortran_array<T, Rank>& a) {
    R c = 0;
    for (ptrdiff_t i = 0; i < a.size(); ++i)
        if (static_cast<bool>(a.flat_elem(static_cast<int>(i)))) c++;
    return c;
}

// ── SUM ─────────────────────────────────────────────────────────
template<typename A, typename = array_like_rank1<A>>
inline auto sum(const A& a) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    T s = T(0); auto* d = a.data(); for (int i = 0; i < (int)a.capacity(); i++) s += d[i]; return s;
}

// ── SHAPE(a) — shape of an array (Fortran inquiry function) ──
// Fortran standard: SHAPE returns a rank-1 integer array whose elements
// are the extents of each dimension of a (length == RANK(a)), e.g.
// SHAPE(ROWS(3,3)) == [3, 3].
template<typename T, int N>
inline arr<int, 1> shape(const arr<T, N>& a) {
    arr<int, 1> r(std::array<int, 1>{N});
    const auto& dims = a.shape();
    for (int i = 0; i < N; i++) r.data()[i] = dims[i];
    return r;
}

// ── PRODUCT ─────────────────────────────────────────────────────
template<typename A, typename = array_like_rank1<A>>
inline auto product(const A& a) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    T p = T(1); auto* d = a.data(); for (int i = 0; i < (int)a.capacity(); i++) p *= d[i]; return p;
}

// ── MAXVAL / MINVAL ─────────────────────────────────────────────
// A zero-length ARRAY is legal and has a DEFINED result: MAXVAL gives
// -HUGE(ARRAY) and MINVAL gives +HUGE(ARRAY) (F2018 16.9.122 / 16.9.124;
// gfortran confirms -3.40282347E+38 / +3.40282347E+38 for default REAL).
// Reading `data()[0]` first dereferenced a null pointer for such an array.
//
// LAPACK reaches this: `sbdsvdx.f:606` computes
// `EMIN = ABS( MAXVAL( S( ISBEG:ISBEG+NSL-1 ) ) )` and SSTEVX is allowed to
// return NSL = 0, making `S(2:1)` an empty section — that SIGSEGV is what
// crashed the `se2` EIG driver.
//
// The running comparison is the shared NaN-aware one, not a bare `>`: an
// all-NaN ARRAY answers NaN and a NaN incumbent loses to any real element
// (see the note on reduce_gt).  The zero-length ARRAY keeps the identity
// because no element is ever selected, which is the one case the flag cannot
// express — hence the test before the loop.
template<typename A, typename = array_like_rank1<A>>
inline auto maxval(const A& a) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    if (a.capacity() <= 0) return static_cast<T>(-std::numeric_limits<T>::max());
    T m = a.data()[0]; for (int i = 1; i < (int)a.capacity(); i++) if (reduce_gt(a.data()[i], m)) m = a.data()[i]; return m;
}
template<typename A, typename = array_like_rank1<A>>
inline auto minval(const A& a) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    if (a.capacity() <= 0) return static_cast<T>(std::numeric_limits<T>::max());
    T m = a.data()[0]; for (int i = 1; i < (int)a.capacity(); i++) if (reduce_lt(a.data()[i], m)) m = a.data()[i]; return m;
}

// ── MAXLOC / MINLOC (Fortran: 1-based) ──────────────────────────
// The optional DIM argument is a compile-time selector (F2018 16.9.123):
// MAXLOC(A, DIM) reduces that dimension, so for a rank-1 array it is the same
// answer as the whole-array form.  The lowering emits it positionally —
// `MAXLOC(WORK(l:u), 1)` (spstf2.f:257) — so the overload must exist or the
// call does not compile.  `dim` defaults to 0 = "no DIM", mirroring `size`
// just below, which is the same Fortran shape.  The comparison is the shared
// NaN-aware one, so MAXLOC and MAXVAL name the same extreme.
template<typename R = f2c_i4, typename A, typename = array_like_rank1<A>>
inline R maxloc(const A& a, int dim = 0) {
    (void)dim;   // rank-1: the only dimension IS the one DIM selects
    // A zero-size ARRAY has no element with a maximal value, and the standard
    // answers 0 for that — not 1, which is what an index initialized to the
    // first element falls out as (16.9.123; gfortran.dg maxloc_2's
    // `allocate(c(-2:-3)); ia = maxloc(c)`).  Same answer an all-false MASK
    // gets, for the same reason.
    if (a.capacity() <= 0) return R(0);
    int idx = 0; for (int i = 1; i < (int)a.capacity(); i++) if (reduce_gt(a.data()[i], a.data()[idx])) idx = i;
    return static_cast<R>(idx + 1);
}
template<typename R = f2c_i4, typename A, typename = array_like_rank1<A>>
inline R minloc(const A& a, int dim = 0) {
    (void)dim;
    if (a.capacity() <= 0) return R(0);
    int idx = 0; for (int i = 1; i < (int)a.capacity(); i++) if (reduce_lt(a.data()[i], a.data()[idx])) idx = i;
    return static_cast<R>(idx + 1);
}

// The MASK and DIM forms of the two, the same five shapes the value
// reductions carry (see the note on DIM/MASK above).  The difference is the
// accumulator: the result is an INDEX, so what is folded is reduce_best —
// value plus the position it was first seen at.  Two consequences the tests
// pin down: an all-false MASK answers 0 (position 0 is "nothing selected";
// gfortran agrees — scalar_mask_1's STOP 8), and a TIE keeps the FIRST
// occurrence, which the fold's strict comparison gives for free (16.9.123).
//
// GT is the PREDICATE ``GT(candidate, incumbent)`` = "the candidate wins",
// not the value fold of the same name; see the note on the descriptor
// spelling above for what using the fold as a condition answered instead.
#define F2C_INDEX_REDUCTION(NAME, GT)                                          \
    /* MASK alone, as an ARRAY conformable with ARRAY */                       \
    template<typename R = f2c_i4, typename A, typename Am,                     \
             typename = array_like_rank1<A>, typename = array_like_rank1<Am>> \
    inline R NAME(const A& a, const Am& m) {                                   \
        using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>; \
        auto* d = a.data(); auto* p = m.data(); int idx = 0;                   \
        for (int i = 0; i < (int)a.capacity(); i++)                            \
            if (static_cast<bool>(p[i]) && (idx == 0 || GT(d[i], d[idx - 1])))  \
                idx = i + 1;                                                   \
        return static_cast<R>(idx);                                            \
    }                                                                          \
    /* MASK alone, as a SCALAR */                                              \
    template<typename R = f2c_i4, typename A, typename M,                      \
             typename = array_like_rank1<A>,                                   \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>     \
    inline R NAME(const A& a, M m) {                                           \
        using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;\
        if (!static_cast<bool>(m)) return R(0);   /* nothing selected */       \
        auto* d = a.data(); int idx = 0;                                       \
        for (int i = 1; i < (int)a.capacity(); i++)                            \
            if (GT(d[i], d[idx])) idx = i;                                     \
        return static_cast<R>(idx + 1);                                        \
    }                                                                          \
    /* DIM */                                                                  \
    template<typename R = f2c_i4, typename T, int N>                           \
    inline typename reduce_shape<R, N>::type NAME(const arr<T, N>& a, int dim) \
        { return reduce_dim<R>(                                                 \
              a, dim, reduce_best<T>{T(), 0},                                  \
              [](reduce_best<T> b, T v, int j) {                               \
                  if (b.pos == 0 || GT(v, b.value)) { b.value = v; b.pos = j + 1; } \
                  return b; },                                                 \
              [](reduce_best<T> b) { return static_cast<R>(b.pos); },          \
              [](int) { return true; }); }                                     \
    /* DIM + MASK as an ARRAY */                                               \
    template<typename R = f2c_i4, typename T, int N, typename M,               \
             typename = array_like_rank1<M>>                                   \
    inline typename reduce_shape<R, N>::type NAME(const arr<T, N>& a, int dim, \
                                                  const M& m) {                \
        const auto* p = m.data();                                              \
        return reduce_dim<R>(                                                  \
              a, dim, reduce_best<T>{T(), 0},                                  \
              [](reduce_best<T> b, T v, int j) {                               \
                  if (b.pos == 0 || GT(v, b.value)) { b.value = v; b.pos = j + 1; } \
                  return b; },                                                 \
              [](reduce_best<T> b) { return static_cast<R>(b.pos); },          \
              [p](int i) { return static_cast<bool>(p[i]); }); }               \
    /* DIM + MASK as a SCALAR */                                               \
    template<typename R = f2c_i4, typename T, int N, typename M,               \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>     \
    inline typename reduce_shape<R, N>::type NAME(const arr<T, N>& a, int dim, \
                                                  M m) {                       \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_dim<R>(                                                  \
              a, dim, reduce_best<T>{T(), 0},                                  \
              [](reduce_best<T> b, T v, int j) {                               \
                  if (b.pos == 0 || GT(v, b.value)) { b.value = v; b.pos = j + 1; } \
                  return b; },                                                 \
              [](reduce_best<T> b) { return static_cast<R>(b.pos); },          \
              [s](int) { return s; }); }

F2C_INDEX_REDUCTION(maxloc, reduce_gt)
F2C_INDEX_REDUCTION(minloc, reduce_lt)
#undef F2C_INDEX_REDUCTION

// ── SIZE ────────────────────────────────────────────────────────
template<typename R = f2c_i4, typename A, typename = array_like_rank1<A>>
inline R size(const A& a, int dim = 0) {
    return dim > 0 ? (R)a.extent(dim - 1) : (R)a.capacity();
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

// Every element, in array-element order (the whole-array form of any rank).
template<bit_fold F, typename A, typename = array_like_rank1<A>>
inline auto bit_fold_all(const A& a) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    T acc = bit_fold_ident<F, T>();
    auto* d = a.data();
    const int n = static_cast<int>(a.capacity());
    for (int i = 0; i < n; ++i) acc = bit_fold_apply<F>(acc, d[i]);
    return acc;
}

// Every MASK-selected element.  MASK must be conformable with ARRAY (F2018
// 16.9.116) — same rank and shape — so the two share one element order and
// the mask needs no index of its own.
template<bit_fold F, typename A, typename Am,
         typename = array_like_rank1<A>, typename = array_like_rank1<Am>>
inline auto bit_fold_masked(const A& a, const Am& mask) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    T acc = bit_fold_ident<F, T>();
    auto* d = a.data();
    const int n = static_cast<int>(a.capacity());
    for (int i = 0; i < n; ++i) if (mask.data()[i]) acc = bit_fold_apply<F>(acc, d[i]);
    return acc;
}

// DIM on a RANK-1 array: the standard makes the result a SCALAR (16.9.116's
// "if DIM is present and ARRAY has rank one, the result is scalar"), which is
// why this is not the rank-N walk below.
template<bit_fold F, typename T>
inline T bit_fold_dim1(const arr<T, 1>& a, int) {
    return bit_fold_all<F>(a);
}
template<bit_fold F, typename T, typename M>
inline T bit_fold_dim1(const arr<T, 1>& a, int, const arr<M, 1>& mask) {
    return bit_fold_masked<F>(a, mask);
}

// DIM on a rank-N array (N >= 2): fold along dimension `dim`, the result
// carrying ARRAY's shape with that dimension removed.  Storage is
// column-major with stride[d] the product of the extents below d — the same
// flat index ``arr::operator()`` computes — so the walk is a plain odometer
// over the RESULT's indices with the reduced dimension enumerated inside.
//
// The mask reaches the walk as a SELECTOR over the flat source index rather
// than as an optional pointer.  A nullable ``const arr<M,N>*`` checked with
// ``mask == nullptr || (*mask).data()[p]`` is NOT equivalent: dereferencing a
// null pointer is undefined even in a guarded branch, so the compiler is
// entitled to conclude the pointer is never null, fold the test away and
// evaluate the dereference unconditionally — which is exactly what g++ did
// (measured: the unmasked form SIGSEGV'd inside ``arr<f2c_l4,2>::data`` with
// this=0x0).  Two callers that never form a null mask cannot be read that way.
template<bit_fold F, typename T, int N, typename Sel>
inline arr<T, N - 1> bit_fold_dim_walk(const arr<T, N>& a, int dim, Sel selected) {
    std::array<int, N - 1> rdims{};
    int k = 0;
    for (int d = 0; d < N; ++d) if (d != dim - 1) rdims[k++] = a.dims()[d];
    arr<T, N - 1> r(rdims);
    int stride[N];
    { int s = 1; for (int d = 0; d < N; ++d) { stride[d] = s; s *= a.dims()[d]; } }
    const int span = a.dims()[dim - 1];
    const int step = stride[dim - 1];
    std::array<int, N - 1> ridx{};
    const int rn = static_cast<int>(r.capacity());
    for (int q = 0; q < rn; ++q) {
        int base = 0, kk = 0;
        for (int d = 0; d < N; ++d) {
            if (d == dim - 1) continue;
            base += ridx[kk++] * stride[d];
        }
        T acc = bit_fold_ident<F, T>();
        for (int j = 0; j < span; ++j) {
            const int p = base + j * step;
            if (selected(p)) acc = bit_fold_apply<F>(acc, a.data()[p]);
        }
        r.data()[q] = acc;
        for (int d = 0; d < N - 1; ++d) { if (++ridx[d] < rdims[d]) break; ridx[d] = 0; }
    }
    return r;
}

template<bit_fold F, typename T, int N>
inline arr<T, N - 1> bit_fold_dimN(const arr<T, N>& a, int dim) {
    return bit_fold_dim_walk<F>(a, dim, [](int) { return true; });
}

template<bit_fold F, typename T, int N, typename M>
inline arr<T, N - 1> bit_fold_dimN(const arr<T, N>& a, int dim,
                                   const arr<M, N>& mask) {
    const M* const md = mask.data();
    return bit_fold_dim_walk<F>(a, dim,
                                [md](int p) { return static_cast<bool>(md[p]); });
}

// The three public names, five forms each.  IALL/IANY/IPARITY differ only in
// the fold, so every form delegates to the one implementation above.
#define F2C_BIT_REDUCTION(NAME, FOLD)                                         \
    template<typename A, typename = array_like_rank1<A>>                      \
    inline auto NAME(const A& a) { return bit_fold_all<FOLD>(a); }            \
    template<typename A, typename Am,                                         \
             typename = array_like_rank1<A>, typename = array_like_rank1<Am>> \
    inline auto NAME(const A& a, const Am& mask)                              \
        { return bit_fold_masked<FOLD>(a, mask); }                            \
    template<typename T>                                                      \
    inline T NAME(const arr<T, 1>& a, int dim)                                \
        { return bit_fold_dim1<FOLD>(a, dim); }                               \
    template<typename T, typename M>                                          \
    inline T NAME(const arr<T, 1>& a, int dim, const arr<M, 1>& mask)         \
        { return bit_fold_dim1<FOLD>(a, dim, mask); }                         \
    template<typename T, int N,                                               \
             typename std::enable_if<(N >= 2), int>::type = 0>                \
    inline arr<T, N - 1> NAME(const arr<T, N>& a, int dim)                    \
        { return bit_fold_dimN<FOLD>(a, dim); }                               \
    template<typename T, int N, typename M,                                   \
             typename std::enable_if<(N >= 2), int>::type = 0>                \
    inline arr<T, N - 1> NAME(const arr<T, N>& a, int dim, const arr<M, N>& m)\
        { return bit_fold_dimN<FOLD>(a, dim, m); }

F2C_BIT_REDUCTION(iall,    bit_fold::all)
F2C_BIT_REDUCTION(iany,    bit_fold::any)
F2C_BIT_REDUCTION(iparity, bit_fold::parity)
#undef F2C_BIT_REDUCTION

// The ARRAY CONSTRUCTOR form.  ``[35, -74]`` is a rank-1 array VALUE in
// Fortran (F2018 7.8), and the lowering passes it through as the braced list
// it is, so ``IALL([35,-74])`` reaches the runtime as ``f2c::iall({35,-74})``
// — which no template above can deduce an argument from.  RESHAPE's
// initializer_list overloads are the precedent: materialise the 1-D array the
// constructor denotes, then take the ordinary path.
#define F2C_BIT_REDUCTION_LIST(NAME, FOLD)                                    \
    template<typename T>                                                      \
    inline T NAME(std::initializer_list<T> a)                                 \
        { arr<T, 1> v(a); return bit_fold_all<FOLD>(v); }                     \
    template<typename T>                                                      \
    inline T NAME(std::initializer_list<T> a, int dim)                        \
        { arr<T, 1> v(a); return bit_fold_dim1<FOLD>(v, dim); }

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
template<typename A, typename = array_like_rank1<A>>
inline auto norm2(const A& a) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    auto* d = a.data();
    const int n = static_cast<int>(a.capacity());
    T scale = T(0);
    for (int i = 0; i < n; ++i) { const T v = std::abs(d[i]); if (v > scale) scale = v; }
    if (scale == T(0)) return T(0);
    T s = T(0);
    for (int i = 0; i < n; ++i) { const T q = d[i] / scale; s += q * q; }
    return static_cast<T>(scale * std::sqrt(s));
}

// NORM2's ARRAY CONSTRUCTOR form, for the same reason as the three above:
// ``NORM2([1.0, 2.0, 3.0])`` reaches the runtime as ``f2c::norm2({1.0f,
// 2.0f, 3.0f})``.
template<typename T>
inline T norm2(std::initializer_list<T> a) {
    arr<T, 1> v(a);
    return norm2(v);
}

// ── DOT_PRODUCT ─────────────────────────────────────────────────
template<typename A, typename B, typename = array_like_rank1<A>,
         typename = array_like_rank1<B>>
inline auto dot_product(const A& a, const B& b) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    T s = T(0); for (int i = 0; i < (int)a.capacity(); i++) s += a.data()[i] * b.data()[i]; return s;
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

// ── The portable kernel: C(m,n) = A(m,k) * B(k,n), all column-major ──
// This is the fallback for the element types BLAS does not cover (INTEGER,
// LOGICAL, REAL*16, COMPLEX*32), and the only kernel when F2C_NO_BLAS is
// defined.  A plain ikj triple loop: it walks both operands and the
// destination by their contiguous index, so it needs no blocking to be
// memory-friendly, and it is trivially correct for element types that have
// only * and +.
template<typename T>
inline void _mm_portable(T* __restrict c, const T* __restrict a,
                         const T* __restrict b, int m, int k, int n) {
    for (int i = 0; i < m * n; ++i) c[i] = T(0);
    for (int l = 0; l < k; ++l) {
        const T* __restrict ap = a + (size_t)l * m;
        for (int j = 0; j < n; ++j) {
            const T bv = b[(size_t)l + (size_t)j * k];
            T* __restrict cp = c + (size_t)j * m;
            for (int i = 0; i < m; ++i) cp[i] += ap[i] * bv;
        }
    }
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
inline arr<T, 2> _matmul_2d(const arr<T, 2>& a, const arr<T, 2>& b) {
    const int m = a.extent(0), k = a.extent(1), n = b.extent(1);
    arr<T, 2> r(std::array<int, 2>{m, n});
    _mm_kernel(r._data.data(), a.data(), b.data(), m, k, n);
    return r;
}

// Fortran MATMUL(matrix, vector) -> vector: A(m,n) * x(n) = y(m).
template<typename T>
inline arr<T, 1> _matmul_mv(const arr<T, 2>& a, const arr<T, 1>& b) {
    const int m = a.extent(0), n = a.extent(1);
    arr<T, 1> r(std::array<int, 1>{m});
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
inline arr<T, 1> _matmul_vm(const arr<T, 1>& a, const arr<T, 2>& b) {
    const int n = a.extent(0), m = b.extent(1);
    arr<T, 1> r(std::array<int, 1>{m});
    T* __restrict rp = r._data.data();
    for (int j = 0; j < m; ++j) {
        const T* __restrict bp = b.data() + (size_t)j * n;
        T s = T(0);
        for (int i = 0; i < n; ++i) s += a.data()[i] * bp[i];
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

// ── MATMUL over any materializable array operand (descriptor slices) ──
// A section of a deferred-shape module array (XEL(:ELGP,1:3)) is a
// fortran_array::slice_view<R>, not an f2c::arr, so the arr overloads above
// do not match (gap_matmul_slice_view / MYSTRAN JAC3D).  Materialize every
// operand through to_arr() — arr returns itself, slice views materialize
// shape-preserving in column-major element order, the same layout the arr
// overloads read — then dispatch to the arr overloads.  SFINAE-bound to
// operands exposing to_arr(), so the arr overloads stay unambiguous.
template <typename A, typename B>
inline auto matmul(const A& a, const B& b)
    -> decltype(f2c::matmul(a.to_arr(), b.to_arr())) {
    return f2c::matmul(a.to_arr(), b.to_arr());
}

// ── TRANSPOSE ───────────────────────────────────────────────────
// A pure memory rearrangement, and one BLAS has no routine for (it takes a
// Trans flag, it does not expose a transpose).  Written as the index walk it
// is: the result is column-major (n,m), and its row i is the source's column
// i read contiguously.
template<typename T>
inline arr<T, 2> transpose(const arr<T, 2>& a) {
    const int m = a.extent(0), n = a.extent(1);
    arr<T, 2> r(std::array<int, 2>{n, m});
    const T* __restrict ap = a.data();
    T* __restrict rp = r._data.data();
    for (int j = 0; j < m; ++j)
        for (int i = 0; i < n; ++i)
            rp[(size_t)i + (size_t)j * n] = ap[(size_t)j + (size_t)i * m];
    return r;
}

// The generic forward, mirroring matmul's above: a dummy bound as a view
// must reach the same intrinsic the arr form does.  SFINAE-bound to
// operands exposing to_arr(), so the arr overload stays unambiguous.
template<typename A>
inline auto transpose(const A& a)
    -> decltype(f2c::transpose(a.to_arr())) {
    return f2c::transpose(a.to_arr());
}

// ── SPREAD ──────────────────────────────────────────────────────
// SPREAD(SOURCE, DIM, NCOPIES) — F2018 16.9.180: the result is SOURCE with
// one new dimension of extent NCOPIES inserted at position DIM, and every
// element of SOURCE is repeated NCOPIES times along that dimension.  DIM is
// 1-based over the RESULT's rank (1 .. RANK(SOURCE)+1), and the result's
// element type and kind are SOURCE's.
//
// Generic over the source's rank, like cshift/eoshift above: the walk
// decodes the RESULT's column-major linear index, drops the inserted
// coordinate, and reads the source at the remainder.  No per-rank overloads,
// so every rank the standard allows is covered by one rule.
template<typename T, int N, typename D, typename C,
         typename std::enable_if<std::is_integral<D>::value &&
                                 std::is_integral<C>::value, int>::type = 0>
inline arr<T, N + 1> spread(const arr<T, N>& source, D dim, C ncopies) {
    arr<T, N + 1> r;
    const int n = static_cast<int>(ncopies);
    // A result dimension is zero ⇒ the result has no elements, and the walk
    // below must not run (its decode divides by the extents).
    if (n <= 0) return r;
    const int d = static_cast<int>(dim) - 1;
    if (d < 0 || d > N) return r;
    std::array<int, N + 1> rdims{};
    for (int k = 0; k < d; ++k) rdims[k] = source._dims[k];
    rdims[d] = n;
    for (int k = d; k < N; ++k) rdims[k + 1] = source._dims[k];
    long long total = 1;
    for (int k = 0; k <= N; ++k) total *= rdims[k];
    r._dims = rdims;
    r._lb.fill(1);
    r._data.resize((std::size_t)total);
    r._p = r._data.data();
    if (total == 0) return r;
    long long sstr[N];
    sstr[0] = 1;
    for (int k = 1; k < N; ++k) sstr[k] = sstr[k - 1] * source._dims[k - 1];
    const T* src = source.data();
    T* __restrict rp = r._data.data();
    for (long long lin = 0; lin < total; ++lin) {
        long long rem = lin, off = 0;
        for (int k = 0; k <= N; ++k) {
            const int coord = static_cast<int>(rem % rdims[k]);
            rem /= rdims[k];
            if (k < d) off += (long long)coord * sstr[k];
            else if (k > d) off += (long long)coord * sstr[k - 1];
        }
        rp[lin] = src[off];
    }
    return r;
}

// A SCALAR source: RANK(SOURCE) is zero, so DIM can only be 1 and the result
// is a vector of NCOPIES copies of the value.  Constrained to the element
// types an arr may hold, so the array overload above stays the only
// candidate for an array argument (and an argument that is neither — a
// section view, say — fails loudly rather than being read as a scalar).
template<typename T, typename D, typename C,
         typename std::enable_if<_is_array_elem_v<T> &&
                                 std::is_integral<D>::value &&
                                 std::is_integral<C>::value, int>::type = 0>
inline arr<T, 1> spread(const T& source, D dim, C ncopies) {
    (void)dim;  // RANK(SOURCE) == 0 ⇒ the standard fixes DIM to 1
    const int n = static_cast<int>(ncopies);
    arr<T, 1> r;
    if (n <= 0) return r;
    r._dims[0] = n;
    r._lb.fill(1);
    r._data.resize((std::size_t)n);
    r._p = r._data.data();
    for (int i = 0; i < n; ++i) r._data.data()[i] = source;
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

// ── ANY / ALL / COUNT ───────────────────────────────────────────
// The whole-array forms are declared over the array-like SHAPE and constrained
// on the ELEMENT being a LOGICAL, rather than for one container type.  The two
// concrete ``arr<f2c_l4, N>``/``arr<f2c_l8, N>`` overloads these replace
// covered two of LOGICAL's four widths and exactly one storage kind, so a
// LOGICAL*1 array (``signed char``) and a POINTER array of any width all fell
// through to "no matching function" — the same gap the element-wise accept
// above records for the arithmetic intrinsics.
template<typename A, typename = array_like_rank1<A>,
         typename = std::enable_if_t<is_logical_elem<array_elem_t<A>>::value, int>>
inline bool any(const A& a) {
    for (int i = 0; i < (int)a.capacity(); i++)
        if (static_cast<bool>(a.data()[i])) return true;
    return false;
}
template<typename A, typename = array_like_rank1<A>,
         typename = std::enable_if_t<is_logical_elem<array_elem_t<A>>::value, int>>
inline bool all(const A& a) {
    for (int i = 0; i < (int)a.capacity(); i++)
        if (!static_cast<bool>(a.data()[i])) return false;
    return true;
}
template<typename R = f2c_i4, typename A, typename = array_like_rank1<A>,
         typename = std::enable_if_t<is_logical_elem<array_elem_t<A>>::value, int>>
inline R count(const A& a) {
    R c = 0;
    for (int i = 0; i < (int)a.capacity(); i++)
        if (static_cast<bool>(a.data()[i])) c++;
    return c;
}

// ANY/ALL/COUNT also carry DIM and MASK (16.9.35 / 16.9.13 / 16.9.53), in the
// same five shapes the value reductions have.  They differ from those in what
// the fold PRODUCES: ANY and ALL give a LOGICAL — f2c_l4, the width the
// lowering assigns their result to (``b = f2c::any(a > 0.5f, 1)`` with
// ``b :: logical(kind=4)``, gap_dg_any_all_1) — and COUNT an integer of the
// caller's R.  The array's own element width does not decide that, so the
// accumulator's type is stated separately from the array's in each form.
//
// ANY and ALL fold a LOGICAL into a LOGICAL: the identity is .FALSE. / .TRUE.
// and the step is the truth-valued OR / AND.  Both are written through
// f2c_l4's own operators so the canonical .TRUE. pattern of the target
// compiler is what lands in the result array, not a C++ 1.
template<typename A, typename Am, typename = array_like_rank1<A>,
         typename = array_like_rank1<Am>>
inline bool any(const A& a, const Am& m) {
    auto* d = a.data(); auto* p = m.data();
    for (int i = 0; i < (int)a.capacity(); i++)
        if (static_cast<bool>(p[i]) && static_cast<bool>(d[i])) return true;
    return false;
}
template<typename A, typename M, typename = array_like_rank1<A>,
         typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>
inline bool any(const A& a, M m) {
    return static_cast<bool>(m) ? any(a) : false;
}
template<typename A, typename Am, typename = array_like_rank1<A>,
         typename = array_like_rank1<Am>>
inline bool all(const A& a, const Am& m) {
    auto* d = a.data(); auto* p = m.data();
    for (int i = 0; i < (int)a.capacity(); i++)
        if (static_cast<bool>(p[i]) && !static_cast<bool>(d[i])) return false;
    return true;
}
template<typename A, typename M, typename = array_like_rank1<A>,
         typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>
inline bool all(const A& a, M m) {
    return static_cast<bool>(m) ? all(a) : true;
}
template<typename R = f2c_i4, typename A, typename Am,
         typename = array_like_rank1<A>, typename = array_like_rank1<Am>>
inline R count(const A& a, const Am& m) {
    auto* d = a.data(); auto* p = m.data(); R c = 0;
    for (int i = 0; i < (int)a.capacity(); i++)
        if (static_cast<bool>(p[i]) && static_cast<bool>(d[i])) c++;
    return c;
}
template<typename R = f2c_i4, typename A, typename M,
         typename = array_like_rank1<A>,
         typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>
inline R count(const A& a, M m) {
    return static_cast<bool>(m) ? count<R>(a) : R(0);
}

// The DIM forms.  Each is written once per reduction rather than through a
// macro because the accumulator and the result element type differ per name
// (ANY: f2c_l4 either side; COUNT: R either side) and a shared body would have
// to be parameterised on both, which is more machinery than three bodies.
template<typename R = f2c_i4, typename T, int N,
         typename std::enable_if_t<is_logical_elem<T>::value, int> = 0>
inline typename reduce_shape<f2c_l4, N>::type any(const arr<T, N>& a, int dim) {
    return reduce_dim<f2c_l4>(
        a, dim, f2c_l4(0),
        [](f2c_l4 c, T v, int) { return c || f2c_l4(static_cast<bool>(v)); },
        [](f2c_l4 c) { return c; }, [](int) { return true; });
}
template<typename R = f2c_i4, typename T, int N,
         typename std::enable_if_t<is_logical_elem<T>::value, int> = 0>
inline typename reduce_shape<f2c_l4, N>::type all(const arr<T, N>& a, int dim) {
    return reduce_dim<f2c_l4>(
        a, dim, f2c_l4(F2C_LOGICAL_TRUE_4),
        [](f2c_l4 c, T v, int) { return c && f2c_l4(static_cast<bool>(v)); },
        [](f2c_l4 c) { return c; }, [](int) { return true; });
}
template<typename R = f2c_i4, typename T, int N,
         typename std::enable_if_t<is_logical_elem<T>::value, int> = 0>
inline typename reduce_shape<R, N>::type count(const arr<T, N>& a, int dim) {
    return reduce_dim<R>(
        a, dim, R(0),
        [](R c, T v, int) { return c + R(static_cast<bool>(v) ? 1 : 0); },
        [](R c) { return c; }, [](int) { return true; });
}

// The DIM + MASK forms, array mask and scalar mask.  These are the shapes the
// masking tests are written at — `SUM(A, 1, M)` (16.9.121's full argument
// list) and `MAXLOC(A, 1, .FALSE.)` (gap_dg_scalar_mask_1) — and the mask is
// the SELECTOR the shared walk already takes, so the body is the same walk
// with a different admission test and no second index.
template<typename R = f2c_i4, typename T, int N, typename M,
         typename = array_like_rank1<M>,
         typename std::enable_if_t<is_logical_elem<T>::value, int> = 0>
inline typename reduce_shape<f2c_l4, N>::type any(const arr<T, N>& a, int dim,
                                                  const M& m) {
    const auto* p = m.data();
    return reduce_dim<f2c_l4>(
        a, dim, f2c_l4(0),
        [](f2c_l4 c, T v, int) { return c || f2c_l4(static_cast<bool>(v)); },
        [](f2c_l4 c) { return c; },
        [p](int i) { return static_cast<bool>(p[i]); });
}
template<typename R = f2c_i4, typename T, int N, typename M,
         typename = array_like_rank1<M>,
         typename std::enable_if_t<is_logical_elem<T>::value, int> = 0>
inline typename reduce_shape<f2c_l4, N>::type all(const arr<T, N>& a, int dim,
                                                  const M& m) {
    const auto* p = m.data();
    return reduce_dim<f2c_l4>(
        a, dim, f2c_l4(F2C_LOGICAL_TRUE_4),
        [](f2c_l4 c, T v, int) { return c && f2c_l4(static_cast<bool>(v)); },
        [](f2c_l4 c) { return c; },
        [p](int i) { return static_cast<bool>(p[i]); });
}
template<typename R = f2c_i4, typename T, int N, typename M,
         typename = array_like_rank1<M>,
         typename std::enable_if_t<is_logical_elem<T>::value, int> = 0>
inline typename reduce_shape<R, N>::type count(const arr<T, N>& a, int dim,
                                               const M& m) {
    const auto* p = m.data();
    return reduce_dim<R>(
        a, dim, R(0),
        [](R c, T v, int) { return c + R(static_cast<bool>(v) ? 1 : 0); },
        [](R c) { return c; },
        [p](int i) { return static_cast<bool>(p[i]); });
}

#define F2C_LOGICAL_DIM_SCALAR(NAME, RESULT, IDENT, STEP)                      \
    template<typename R = f2c_i4, typename T, int N, typename M,               \
             typename std::enable_if_t<is_logical_elem<T>::value, int> = 0,    \
             typename std::enable_if_t<is_scalar_mask<M>::value, int> = 0>     \
    inline typename reduce_shape<RESULT, N>::type NAME(const arr<T, N>& a,     \
                                                       int dim, M m) {         \
        const bool s = static_cast<bool>(m);                                   \
        return reduce_dim<RESULT>(a, dim, IDENT, STEP,                         \
                                  [](RESULT c) { return c; },                  \
                                  [s](int) { return s; });                     \
    }

F2C_LOGICAL_DIM_SCALAR(any, f2c_l4, f2c_l4(0),
                       [](f2c_l4 c, T v, int) {
                           return c || f2c_l4(static_cast<bool>(v)); })
F2C_LOGICAL_DIM_SCALAR(all, f2c_l4, f2c_l4(F2C_LOGICAL_TRUE_4),
                       [](f2c_l4 c, T v, int) {
                           return c && f2c_l4(static_cast<bool>(v)); })
F2C_LOGICAL_DIM_SCALAR(count, R, R(0),
                       [](R c, T v, int) {
                           return c + R(static_cast<bool>(v) ? 1 : 0); })
#undef F2C_LOGICAL_DIM_SCALAR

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
template<typename T, int N>
inline arr<T, N> cshift(const arr<T, N>& a, f2c_i4 shift, int dim) {
    arr<T, N> r;
    r._dims = a.dims(); r._lb = a._lb;
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    int n = a._dims[d];
    if (n <= 0) return r;
    shift = ((shift % n) + n) % n;
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k-1] * a._dims[k-1];
    const T* src = a._is_view() ? a._view_ptr : a._data.data();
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
        r._data.data()[lin] = src[src_off];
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
    r._dims = a.dims(); r._lb = a._lb;
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    int n = a._dims[d];
    if (n <= 0) return r;
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k-1] * a._dims[k-1];
    const T* src = a._is_view() ? a._view_ptr : a._data.data();
    const f2c_i4* sh = shift.data();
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
        f2c_i4 s = sh[col];
        int src_d = (int)(((coords[d] + s) % n + n) % n);
        long long src_off = 0;
        for (int k = 0; k < N; ++k) {
            int c = (k == d) ? src_d : coords[k];
            src_off += (long long)c * stride[k];
        }
        r._data.data()[lin] = src[src_off];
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
        s4._data.data()[i] = static_cast<f2c_i4>(shift.data()[i]);
    return cshift(a, s4, dim);
}

// ── EOSHIFT (end-off shift) ─────────────────────────────────────
// No-DIM form (Fortran default DIM=1): legal for any rank.
template<typename T, int N>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift) {
    return eoshift(a, shift, 1, T(0));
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
    return eoshift(a, static_cast<f2c_i4>(shift), 1, T(0));
}

// Multi-dimensional EOSHIFT along ``dim``: out(i) = in(i + shift) with the
// vacated tail filled by ``boundary`` (default 0).  Generic over N via
// column-major linear decode.
template<typename T, int N, typename B>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift, int dim,
                         B boundary) {
    arr<T, N> r;
    r._dims = a.dims(); r._lb = a._lb;
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    int n = a._dims[d];
    if (n <= 0) return r;
    if constexpr (std::is_arithmetic_v<T>)
        std::fill(r._data.begin(), r._data.end(), static_cast<T>(boundary));
    else
        std::fill(r._data.begin(), r._data.end(), static_cast<T>(boundary));
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k-1] * a._dims[k-1];
    const T* src = a._is_view() ? a._view_ptr : a._data.data();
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
        r._data.data()[lin] = src[src_off];
    }
    return r;
}
template<typename T, int N>
inline arr<T, N> eoshift(const arr<T, N>& a, f2c_i4 shift, int dim) {
    return eoshift(a, shift, dim, T(0));
}

// Same widening for the DIM form and the DIM + BOUNDARY form (the shapes
// `EOSHIFT(A, SHIFT, DIM, BOUNDARY)` — F2018 16.9.72's full argument list —
// reaches, where the BOUNDARY is the element type or a CHARACTER string).
template<typename T, int N, typename S,
         typename std::enable_if<std::is_integral<S>::value &&
                                 !std::is_same<S, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, S shift, int dim) {
    return eoshift(a, static_cast<f2c_i4>(shift), dim, T(0));
}

template<typename T, int N, typename S, typename B,
         typename std::enable_if<std::is_integral<S>::value &&
                                 !std::is_same<S, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, S shift, int dim, B boundary) {
    return eoshift(a, static_cast<f2c_i4>(shift), dim, boundary);
}

// EOSHIFT with a per-slice shift array (same column-index convention as
// the CSHIFT array overload).
template<typename T, int N, typename B>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, 1>& shift,
                         int dim, B boundary) {
    arr<T, N> r;
    r._dims = a.dims(); r._lb = a._lb;
    r._data.resize(a.capacity()); r._p = r._data.data();
    if (a.capacity() == 0) return r;
    int d = dim - 1;
    if (d < 0 || d >= N) { r = a; return r; }
    int n = a._dims[d];
    if (n <= 0) return r;
    if constexpr (std::is_arithmetic_v<T>)
        std::fill(r._data.begin(), r._data.end(), static_cast<T>(boundary));
    else
        std::fill(r._data.begin(), r._data.end(), static_cast<T>(boundary));
    long long stride[N]; stride[0] = 1;
    for (int k = 1; k < N; ++k) stride[k] = stride[k-1] * a._dims[k-1];
    const T* src = a._is_view() ? a._view_ptr : a._data.data();
    const f2c_i4* sh = shift.data();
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
        int src_d = coords[d] + (int)sh[col];
        if (src_d < 0 || src_d >= n) continue;
        long long src_off = 0;
        for (int k = 0; k < N; ++k) {
            int c = (k == d) ? src_d : coords[k];
            src_off += (long long)c * stride[k];
        }
        r._data.data()[lin] = src[src_off];
    }
    return r;
}
template<typename T, int N>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<f2c_i4, 1>& shift,
                         int dim) {
    return eoshift(a, shift, dim, T(0));
}

// A per-slice SHIFT array of any other INTEGER width — same widening as the
// scalar forms above and as the CSHIFT array overload.  SHIFT is an INTEGER
// array (F2018 16.9.72), and `INTEGER*1` / an 8-byte INTEGER are the same
// values in a different C++ array type.
template<typename T, int N, typename I,
         typename std::enable_if<!std::is_same<I, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<I, 1>& shift, int dim) {
    arr<f2c_i4, 1> s4;
    s4._dims = shift.dims(); s4._lb = shift._lb;
    s4._data.resize((int)shift.capacity()); s4._p = s4._data.data();
    for (long long i = 0; i < (long long)shift.capacity(); ++i)
        s4._data.data()[i] = static_cast<f2c_i4>(shift.data()[i]);
    return eoshift(a, s4, dim, T(0));
}

template<typename T, int N, typename I, typename B,
         typename std::enable_if<!std::is_same<I, f2c_i4>::value, int>::type = 0>
inline arr<T, N> eoshift(const arr<T, N>& a, const arr<I, 1>& shift,
                         int dim, B boundary) {
    arr<f2c_i4, 1> s4;
    s4._dims = shift.dims(); s4._lb = shift._lb;
    s4._data.resize((int)shift.capacity()); s4._p = s4._data.data();
    for (long long i = 0; i < (long long)shift.capacity(); ++i)
        s4._data.data()[i] = static_cast<f2c_i4>(shift.data()[i]);
    return eoshift(a, s4, dim, boundary);
}

// ── PACK (masked selection) ─────────────────────────────────────
// Multi-dimensional PACK: the mask has the same shape as the array; the
// elements where the mask is true are collected in column-major order into
// a 1-D result.  Generic over N via linear scan.
template<typename T, int N>
inline arr<T, 1> pack(const arr<T, N>& a, const arr<f2c_l4, N>& mask) {
    long long na = a.capacity();
    f2c_i4 cnt = 0;
    const auto* md = mask.data();
    for (long long i = 0; i < na; i++) if (md[i]) cnt++;
    arr<T, 1> r; r._dims = {static_cast<int>(cnt)}; r._data.resize(static_cast<int>(cnt)); r._p = r._data.data();
    const T* ad = a._is_view() ? a._view_ptr : a._data.data();
    f2c_i4 j = 0;
    for (long long i = 0; i < na; i++) if (md[i]) r._data[j++] = ad[i];
    return r;
}

// The mask carries the file's default LOGICAL kind — f2c_l4, or f2c_l8 under
// -i8 — so a f2c_l8 mask must reach the same implementation.
template<typename T, int N, typename L,
         typename std::enable_if<!std::is_same<L, f2c_l4>::value, int>::type = 0>
inline arr<T, 1> pack(const arr<T, N>& a, const arr<L, N>& mask) {
    arr<f2c_l4, N> m;
    m._dims = mask.dims(); m._lb = mask._lb;
    m._data.resize((int)mask.capacity()); m._p = m._data.data();
    for (long long i = 0; i < (long long)mask.capacity(); ++i)
        m._data.data()[i] = f2c_l4(mask.data()[i] ? F2C_LOGICAL_TRUE_4 : 0);
    return pack(a, m);
}

// PACK(ARRAY, MASK, VECTOR) — F2018 16.9.144.  VECTOR has the shape of ARRAY
// with DIM removed (rank N-1 for this DIM-less form, where DIM is 1) and the
// RESULT has VECTOR's shape, not the rank-1 shape the two-argument form
// gives.  The result's leading COUNT(MASK) elements are ARRAY's selected
// elements in array element order and the remaining ones are VECTOR's own
// corresponding elements; a selection LONGER than VECTOR therefore keeps only
// its first SIZE(VECTOR) elements.  Both rules measured against gfortran 15
// (``pack(a, m, [-1,-2,-3])`` answers (1,4,-3) for two selected elements and
// (1,2,4) for five), which is what makes this "start from VECTOR and
// overwrite the first COUNT(MASK) positions" rather than a fresh result.
template<typename T, int N, typename L, int M,
         typename std::enable_if_t<(M == N - 1) && (M >= 1), int> = 0>
inline arr<T, M> pack(const arr<T, N>& a, const arr<L, N>& mask,
                      const arr<T, M>& vector) {
    const long long na = a.capacity();
    const auto* md = mask.data();
    arr<T, M> r; r._dims = vector.dims(); r._lb = vector._lb;
    r._data.resize((int)vector.capacity()); r._p = r._data.data();
    const long long cap = (long long)vector.capacity();
    const T* vd = vector._is_view() ? vector._view_ptr : vector._data.data();
    for (long long i = 0; i < cap; ++i) r._data.data()[i] = vd[i];
    const T* ad = a._is_view() ? a._view_ptr : a._data.data();
    f2c_i4 j = 0;
    for (long long i = 0; i < na && j < cap; i++)
        if (md[i]) r._data.data()[j++] = ad[i];
    return r;
}

// PACK with a SCALAR MASK — gfortran's extension, exercised by its own
// gfortran.dg/char_pack_2.f90 ("Test scalar pack for character arrays"), and
// the form whose result rank the 2-D array overload cannot serve: a scalar
// mask has no shape to conform to, so the selection is the whole ARRAY when
// the mask is true and nothing when it is false.  Measured against gfortran
// 15 on a (2,3) ARRAY: ``pack(a, .true.)`` is all six elements in array
// element order (SIZE 6) and ``pack(a, .false.)`` is an empty rank-1 result;
// with a VECTOR the first min(COUNT, SIZE(VECTOR)) selected elements replace
// VECTOR's leading positions, so ``pack(a, .false., v)`` is ``v`` unchanged.
template<typename T, int N, typename L,
         typename std::enable_if_t<is_scalar_mask<L>::value, int> = 0>
inline arr<T, 1> pack(const arr<T, N>& a, L mask) {
    const long long na = static_cast<bool>(mask) ? a.capacity() : 0;
    arr<T, 1> r; r._dims = {static_cast<int>(na)};
    r._data.resize(static_cast<int>(na)); r._p = r._data.data();
    const T* ad = a._is_view() ? a._view_ptr : a._data.data();
    for (long long i = 0; i < na; ++i) r._data.data()[i] = ad[i];
    return r;
}

template<typename T, int N, typename L, int M,
         typename std::enable_if_t<is_scalar_mask<L>::value &&
                                   (M == N - 1) && (M >= 1), int> = 0>
inline arr<T, M> pack(const arr<T, N>& a, L mask, const arr<T, M>& vector) {
    arr<T, M> r; r._dims = vector.dims(); r._lb = vector._lb;
    r._data.resize((int)vector.capacity()); r._p = r._data.data();
    const long long cap = (long long)vector.capacity();
    const T* vd = vector._is_view() ? vector._view_ptr : vector._data.data();
    for (long long i = 0; i < cap; ++i) r._data.data()[i] = vd[i];
    if (!static_cast<bool>(mask)) return r;
    const T* ad = a._is_view() ? a._view_ptr : a._data.data();
    const long long na = a.capacity();
    for (long long i = 0; i < na && i < cap; ++i) r._data.data()[i] = ad[i];
    return r;
}

// ── UNPACK (scatter with fill) ─────────────────────────────────
// Multi-dimensional UNPACK: result has the mask's shape; the 1-D ``vec``
// elements land in the mask-true positions (column-major order), all other
// positions are filled with ``fill_val``.  Generic over N.
template<typename T, typename S, int N, typename L,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T, N> unpack(const arr<T, 1>& vec, const arr<L, N>& mask,
                        S fill_val) {
    T fill = static_cast<T>(fill_val);
    long long nm = mask.capacity();
    arr<T, N> r; r._dims = mask.dims(); r._lb = mask._lb;
    r._data.resize((int)nm); r._p = r._data.data();
    std::fill(r._data.begin(), r._data.end(), fill);
    const auto* md = mask.data();
    const T* vd = vec._is_view() ? vec._view_ptr : vec._data.data();
    f2c_i4 j = 0;
    for (long long i = 0; i < nm; i++) if (md[i]) r._data.data()[i] = vd[j++];
    return r;
}

// The scalar-fill form above serves an arithmetic FILL; when the third actual
// is the FIELD array instead, the old overload demanded rank ONE — which is
// only the N == 1 case.  F2018 16.9.196 gives FIELD the shape of MASK: the
// result's unselected positions come from FIELD's corresponding elements, so
// a rank-N MASK takes a rank-N FIELD (``unpack(vector, mask, field)`` with
// both MASK and FIELD rank two, gfortran.dg/char_unpack_1.f90).  The mask's
// element type is left generic: this is the same walk the fill form does
// (``md[i]`` truthiness), and gating it on ``L != f2c_l4`` is what left the
// canonical default-logical mask with NO field overload at all.
template<typename T, int N, typename L>
inline arr<T, N> unpack(const arr<T, 1>& vec, const arr<L, N>& mask,
                        const arr<T, N>& field) {
    long long nm = mask.capacity();
    arr<T, N> r; r._dims = mask.dims(); r._lb = mask._lb;
    r._data.resize((int)nm); r._p = r._data.data();
    const T* fd = field._is_view() ? field._view_ptr : field._data.data();
    for (long long i = 0; i < nm; ++i) r._data.data()[i] = fd[i];
    const auto* md = mask.data();
    const T* vd = vec._is_view() ? vec._view_ptr : vec._data.data();
    f2c_i4 j = 0;
    for (long long i = 0; i < nm; i++) if (md[i]) r._data.data()[i] = vd[j++];
    return r;
}

// UNPACK with a SCALAR FIELD: the same call, and the one gfortran accepts
// when FIELD is a scalar and MASK is not (gfortran.dg/char_unpack_2.f90
// declares ``character(len=slen) :: field`` against a rank-two MASK, and its
// own checker expects the scalar in every unselected position).  A scalar
// FIELD is the type of the ELEMENT — "of the same type and type parameters as
// VECTOR" (F2018 16.9.196) — which is exactly what the arithmetic-FILL
// overload above cannot serve for a CHARACTER element.  The two are disjoint
// by construction: arithmetic element types go to the overload above, and
// this one requires the third actual to BE the element type, never a rank-N
// FIELD array (that is the overload below).
template<typename T, int N, typename L, typename S,
         std::enable_if_t<!std::is_arithmetic_v<T> &&
                          std::is_same_v<std::decay_t<S>, T>, int> = 0>
inline arr<T, N> unpack(const arr<T, 1>& vec, const arr<L, N>& mask, S field) {
    long long nm = mask.capacity();
    arr<T, N> r; r._dims = mask.dims(); r._lb = mask._lb;
    r._data.resize((int)nm); r._p = r._data.data();
    std::fill(r._data.begin(), r._data.end(), static_cast<T>(field));
    const auto* md = mask.data();
    const T* vd = vec._is_view() ? vec._view_ptr : vec._data.data();
    f2c_i4 j = 0;
    for (long long i = 0; i < nm; i++) if (md[i]) r._data.data()[i] = vd[j++];
    return r;
}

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

// Integer exponent: Fortran keeps the base's type here, and the scalar call
// agrees.  ``pow_int`` stays the shared body (repeated multiplication, which
// is what the standard's INTEGER**INTEGER means).
template<typename T, int N, typename I,
         std::enable_if_t<std::is_integral_v<I>, int> = 0>
inline arr<T, N> pow(const arr<T, N>& a, I m) {
    return pow_int(a, static_cast<f2c_i4>(m));
}

template<typename T, int N, typename U,
         typename std::enable_if_t<!std::is_integral_v<U>, int> = 0>
inline arr<_pow_scalar_t<T, U>, N> pow(const arr<T, N>& a, U y) {
    using R = _pow_scalar_t<T, U>;
    int n = a.capacity(); auto* d = a.data();
    arr<R, N> r; r._dims = a.dims(); r._data.resize(n); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data[i] = f2c::pow(d[i], y);
    return r;
}

// ── POW_INT (element-wise integer power for arrays) ───────────
template<typename T, int N>
inline arr<T, N> pow_int(const arr<T, N>& a, f2c_i4 m) {
    int n = a.capacity(); auto* d = a.data();
    arr<T, N> r; r._dims = a.dims(); r._data.resize(n); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data[i] = f2c::pow_int(d[i], m);
    return r;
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
template<int R, typename A, typename P,
         typename = array_like_rank1<A>>
inline auto _reshape_r(const A& source,
                       std::initializer_list<int> shape, P pad,
                       const int* order) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(source.data())>>;
    arr<T, R> r;
    if ((int)shape.size() != R) return r;
    int dims[R]; long long total = 1; int i = 0;
    for (auto d : shape) { dims[i] = d; total *= d; ++i; }
    r._dims = {};
    for (int k = 0; k < R; ++k) r._dims[k] = dims[k];
    r._lb.fill(1);
    r._data.resize((int)total); r._p = r._data.data();
    std::fill(r._data.begin(), r._data.end(), static_cast<T>(pad));
    const T* sd = source.data();
    long long m = source.capacity();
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
        for (long long lin = 0; lin < total; ++lin) {
            long long rem = lin;
            int coords[R];
            for (int k = 0; k < R; ++k) { coords[k] = (int)(rem % dims[k]); rem /= dims[k]; }
            long long f = 0;
            for (int k = 0; k < R; ++k) f += (long long)coords[k] * stride[k];
            r._data.data()[lin] = (f < m) ? sd[f] : static_cast<T>(pad);
        }
    } else {
        for (long long lin = 0; lin < total; ++lin)
            r._data.data()[lin] = (lin < m) ? sd[lin] : static_cast<T>(pad);
    }
    return r;
}
// SOURCE may be an array of ANY rank: Fortran's SOURCE is ``any`` rank and
// the result's elements are taken from it in ARRAY ELEMENT ORDER, which for
// a column-major container is exactly its flat storage — so the kernel only
// needs the elements and their count, not the source's shape.  Constraining
// the parameter on the accessor SHAPE (``array_like_rank1``: data() +
// capacity()) rather than on ``arr<T, 1>`` also admits the views and
// sections the other array intrinsics already take (gap_array_rank_generic:
// ``RESHAPE(B, ...)`` with a rank-2 B failed to compile, "template argument
// '2' does not match '1'").
template<int R, typename A, typename = array_like_rank1<A>>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape) {
    return _reshape_r<R>(source, shape,
                         std::remove_cv_t<std::remove_pointer_t<
                             decltype(source.data())>>(0), nullptr);
}
template<int R, typename A, typename P,
         typename = array_like_rank1<A>,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>,
                                          std::initializer_list<int>>, int> = 0>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape, P pad) {
    return _reshape_r<R>(source, shape, pad, nullptr);
}
// 3-arg overload — same dispatch as the historical 2-D path: with an
// f2c_i4 source both PAD (init_list<T>) and ORDER (init_list<int>)
// have the same type, so C++ overload resolution cannot tell them apart.
// arg3.size() distinguishes them: <= 1 element → PAD (fill after SOURCE is
// consumed), otherwise ORDER (dimension permutation, size == R).
template<int R, typename A, typename = array_like_rank1<A>>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape,
                    std::initializer_list<int> arg3) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(source.data())>>;
    if (arg3.size() <= 1) {
        T pad_val = arg3.size() > 0 ? static_cast<T>(*arg3.begin()) : T(0);
        return _reshape_r<R>(source, shape, pad_val, nullptr);
    }
    int o[R]; int k = 0;
    for (auto x : arg3) if (k < R) o[k++] = x;
    return _reshape_r<R>(source, shape, T(0), o);
}
template<int R, typename A, typename P,
         typename = array_like_rank1<A>,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>,
                                          std::initializer_list<int>>, int> = 0>
inline auto reshape(const A& source,
                    std::initializer_list<int> shape, P pad,
                    std::initializer_list<int> order) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(source.data())>>;
    int o[R]; int k = 0;
    for (auto x : order) if (k < R) o[k++] = x;
    return _reshape_r<R>(source, shape, pad, o);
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
template<typename T>
inline arr<T, 2> reshape(const arr<T, 1>& source, const arr<int, 1>& shape) {
    if (shape.capacity() < 2) return arr<T, 2>(source.data(), {1, 1});
    int nr = shape.data()[0], nc = shape.data()[1];
    arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc); r._p = r._data.data();
    int m = source.capacity();
    for (int i = 0; i < nr * nc; i++) r._data[i] = (i < m) ? source.data()[i] : T(0);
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
        for (int i = 0; i < nr * nc; i++) r._data[i] = (i < m) ? source.data()[i] : pad_val;
        return r;
    } else {
        if (shape.size() < 2) return arr<T, 2>(source.data(), {1, 1});
        auto sit = shape.begin();
        int nr = *sit++, nc = *sit++;
        arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc); r._p = r._data.data();
        auto oit = arg3.begin();
        int o1 = *oit++;
        int o2 = *oit;
        int m = source.capacity();
        int idx = 0;
        for (int c = 0; c < nc; c++)
            for (int rw = 0; rw < nr; rw++) {
                int fi = (o1 == 1 ? rw : c) + (o1 == 1 ? c : rw) * (o1 == 1 ? nr : nc);
                int cm = (o2 == 1 ? rw : c) + (o2 == 1 ? c : rw) * (o2 == 1 ? nr : nc);
                r._data[idx++] = (fi < m) ? source.data()[fi] : T(0);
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
    for (int i = 0; i < nr * nc; i++) r._data[i] = (i < m) ? source.data()[i] : static_cast<T>(pad);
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
template<typename A, typename = array_like_rank1<A>>
inline size_t size_of(const A& a) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    return static_cast<size_t>(a.capacity()) * sizeof(T);
}
// C_SIZEOF(X) — F2018 16.9.49.  Same byte count as SIZEOF above; the
// separate entry records the separate RESULT KIND the standard gives it
// (C_SIZE_T, i.e. size_t), and the count rule stays stated once.
template<typename A, typename = array_like_rank1<A>>
inline size_t c_sizeof(const A& a) {
    return size_of(a);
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

template<typename R = f2c_i4, typename A, typename = array_like_bounds<A>>
inline R lbound(const A& a, int dim) {
    return static_cast<R>(a.lbound(dim - 1));
}

template<typename R = f2c_i4, typename A, typename = array_like_bounds<A>>
inline R ubound(const A& a, int dim) {
    return static_cast<R>(a.lbound(dim - 1) + a.extent(dim - 1) - 1);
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

} // namespace f2c
