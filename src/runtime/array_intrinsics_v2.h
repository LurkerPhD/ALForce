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
template<typename A, typename = array_like_rank1<A>>
inline auto maxval(const A& a) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    if (a.capacity() <= 0) return static_cast<T>(-std::numeric_limits<T>::max());
    T m = a.data()[0]; for (int i = 1; i < (int)a.capacity(); i++) if (a.data()[i] > m) m = a.data()[i]; return m;
}
template<typename A, typename = array_like_rank1<A>>
inline auto minval(const A& a) {
    using T = std::remove_cv_t<std::remove_pointer_t<decltype(a.data())>>;
    if (a.capacity() <= 0) return static_cast<T>(std::numeric_limits<T>::max());
    T m = a.data()[0]; for (int i = 1; i < (int)a.capacity(); i++) if (a.data()[i] < m) m = a.data()[i]; return m;
}

// ── MAXLOC / MINLOC (Fortran: 1-based) ──────────────────────────
// The optional DIM argument is a compile-time selector (F2018 16.9.123):
// MAXLOC(A, DIM) reduces that dimension, so for a rank-1 array it is the same
// answer as the whole-array form.  The lowering emits it positionally —
// `MAXLOC(WORK(l:u), 1)` (spstf2.f:257) — so the overload must exist or the
// call does not compile.  `dim` defaults to 0 = "no DIM", mirroring `size`
// just below, which is the same Fortran shape.
template<typename R = f2c_i4, typename A, typename = array_like_rank1<A>>
inline R maxloc(const A& a, int dim = 0) {
    (void)dim;   // rank-1: the only dimension IS the one DIM selects
    int idx = 0; for (int i = 1; i < (int)a.capacity(); i++) if (a.data()[i] > a.data()[idx]) idx = i;
    return static_cast<R>(idx + 1);
}
template<typename R = f2c_i4, typename A, typename = array_like_rank1<A>>
inline R minloc(const A& a, int dim = 0) {
    (void)dim;
    int idx = 0; for (int i = 1; i < (int)a.capacity(); i++) if (a.data()[i] < a.data()[idx]) idx = i;
    return static_cast<R>(idx + 1);
}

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

// ── ANY / ALL / COUNT ───────────────────────────────────────────
template<int N> inline bool any(const arr<f2c_l4, N>& a) {
    for (int i = 0; i < a.capacity(); i++) if (a.data()[i]) return true; return false;
}
template<int N> inline bool all(const arr<f2c_l4, N>& a) {
    for (int i = 0; i < a.capacity(); i++) if (!a.data()[i]) return false; return true;
}
template<typename R = f2c_i4, int N> inline R count(const arr<f2c_l4, N>& a) {
    f2c_i4 c = 0; for (int i = 0; i < a.capacity(); i++) if (a.data()[i]) c++; return c;
}
// 8-byte LOGICAL: the file's default LOGICAL under -i8, or an explicit
// LOGICAL*8.  A separate overload because f2c_l8 is a distinct type from
// f2c_l4 (and from f2c_l1/f2c_l2, which alias the integers).
template<int N> inline bool any(const arr<f2c_l8, N>& a) {
    for (int i = 0; i < a.capacity(); i++) if (a.data()[i]) return true; return false;
}
template<int N> inline bool all(const arr<f2c_l8, N>& a) {
    for (int i = 0; i < a.capacity(); i++) if (!a.data()[i]) return false; return true;
}
template<typename R = f2c_i4, int N> inline R count(const arr<f2c_l8, N>& a) {
    f2c_i8 c = 0; for (int i = 0; i < a.capacity(); i++) if (a.data()[i]) c++; return c;
}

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

// CSHIFT with a per-slice shift array: SHIFT is a 1-D array whose length
// equals the number of columns (product of the extents of all dims except
// ``dim``); SHIFT(col) applies to the column at column-major column index
// ``col`` (Fortran: SHIFT has the shape of ARRAY with dim removed).
template<typename T, int N>
inline arr<T, N> cshift(const arr<T, N>& a, const arr<f2c_i4, 1>& shift,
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

template<typename T, int N, typename I,
         typename std::enable_if<!std::is_same<I, f2c_i4>::value, int>::type = 0>
inline arr<T, N> cshift(const arr<T, N>& a, const arr<I, 1>& shift, int dim) {
    arr<f2c_i4, 1> s4;
    s4._dims = shift.dims(); s4._lb = shift._lb;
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

// The mask carries the file's default LOGICAL kind — f2c_l4, or f2c_l8 under
// -i8 — so a f2c_l8 mask must reach the same implementation.
template<typename T, int N, typename L,
         typename std::enable_if<!std::is_same<L, f2c_l4>::value, int>::type = 0>
inline arr<T, N> unpack(const arr<T, 1>& vec, const arr<L, N>& mask,
                        const arr<T, 1>& field) {
    arr<f2c_l4, N> m;
    m._dims = mask.dims(); m._lb = mask._lb;
    m._data.resize((int)mask.capacity()); m._p = m._data.data();
    for (long long i = 0; i < (long long)mask.capacity(); ++i)
        m._data.data()[i] = f2c_l4(mask.data()[i] ? F2C_LOGICAL_TRUE_4 : 0);
    return unpack(vec, m, field);
}

// ── POW (element-wise power for arrays) ──────────────────────
template<typename T, int N, typename I,
         std::enable_if_t<std::is_integral_v<I>, int> = 0>
inline arr<T, N> pow(const arr<T, N>& a, I m) {
    return pow_int(a, static_cast<f2c_i4>(m));
}

template<typename T, int N>
inline arr<T, N> pow(const arr<T, N>& a, f2c_r8 y) {
    int n = a.capacity(); auto* d = a.data();
    arr<T, N> r; r._dims = a.dims(); r._data.resize(n); r._p = r._data.data();
    for (int i = 0; i < n; i++) r._data[i] = static_cast<T>(std::pow(static_cast<f2c_r8>(d[i]), y));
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
