// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Intrinsic Function Library
//
// Fortran intrinsic functions that do NOT map 1:1 to C standard
// library functions. These wrappers handle type-specific behavior,
// Fortran argument conventions, and edge cases.
//
// Included by common.h — generated code only needs #include "common.h"
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cmath>
#include <cstdlib>
#include <ctime>
#include <random>
#include <algorithm>
#include <complex>
#include <sys/times.h>
#include <unistd.h>

namespace f2c {

// ── SIGN(a, b) — magnitude of a with sign of b ─────────────────
// Fortran: SIGN(-3.0, 2.0) = 3.0

inline f2c_double sign_double(f2c_double a, f2c_double b) { return b >= 0 ? std::fabs(a) : -std::fabs(a); }
inline f2c_integer sign_int  (f2c_integer a, f2c_integer b) { return b >= 0 ? std::abs(a) : -std::abs(a); }

// ── SIGN(a, b) — generic overload for Fortran's generic SIGN ───
// Fortran SIGN is a GENERIC intrinsic: its result type follows the
// operand type (REAL*4 → f2c_real, REAL*8 → f2c_double, INTEGER →
// f2c_integer).  The table maps SIGN to this name; this template is
// the only overload-set member named "sign", so a qualified call
// ``f2c::sign(...)`` instantiates it with the operands' exact type
// and keeps their precision (also under F2C_REAL_IS_DOUBLE, where
// f2c_real == f2c_double).  The concrete f2c::sign_double /
// sign_int functions back the DSIGN/ISIGN-specific table entries;
// they are NOT candidates for f2c::sign() because a name-qualified
// call only considers the function named "sign".  The former
// float-only f2c::sign_real was the table target for the generic
// name, so a bare qualified call like ``f2c::sign_real(dble_a,
// dble_b)`` matched ONLY the float overload, silently rounding
// REAL*8 operands to single precision (gap_arpack_lanczos_mij).
template<typename A, typename B>
inline typename std::decay<A>::type sign(A a, B b) {
    // A/B independently deduced so a COMMON scalar (common_ref<T>) or a
    // mixed-kind literal (SIGN(1.0, x) with x COMMON) binds: common_ref's
    // operator T& converts in the body.  The result type follows the FIRST
    // operand's scalar kind, matching Fortran's generic SIGN result rule.
    // Same-kind calls (SIGN(a,a), both f2c_real) still deduce A==B and
    // behave exactly as the old single-T template.
    using T = typename std::decay<A>::type;
    T av = static_cast<T>(a);
    T bv = static_cast<T>(b);
    return bv >= 0 ? static_cast<T>(std::abs(av)) : -static_cast<T>(std::abs(av));
}

// ── DIM(a, b) — positive difference max(a-b, 0) ───────────────

inline f2c_real    dim_real  (f2c_real a, f2c_real b)     { return a > b ? a - b : 0.0f; }
inline f2c_double  dim_double(f2c_double a, f2c_double b) { return a > b ? a - b : 0.0; }
inline f2c_integer dim_int   (f2c_integer a, f2c_integer b) { return a > b ? a - b : 0; }

// ── MOD(a, b) — remainder (a - int(a/b)*b) ────────────────────

inline f2c_integer mod_int(f2c_integer a, f2c_integer b) {
    if (b == 0) return a;  // Fortran: MOD(a,0) = a (implementation-defined)
    return a % b;
}
inline f2c_real mod_real(f2c_real a, f2c_real b) {
    if (b == 0.0f) return a;
    return std::fmod(a, b);
}
inline f2c_double mod_double(f2c_double a, f2c_double b) {
    if (b == 0.0) return a;
    return std::fmod(a, b);
}

// ── MODULO(a, b) — mathematical modulo (always positive) ──────

inline f2c_integer modulo_int(f2c_integer a, f2c_integer b) {
    if (b == 0) return a;
    f2c_integer r = a % b;
    if (r != 0 && ((a < 0) != (b < 0))) r += b;
    return r;
}

// ── NINT(x [, KIND]) — nearest integer (ties away from zero) ──

inline f2c_integer nint(f2c_real a)    { return (f2c_integer)(a >= 0 ? a + 0.5f : a - 0.5f); }
inline f2c_integer nint_double(f2c_double a) { return (f2c_integer)(a >= 0 ? a + 0.5 : a - 0.5); }
// NINT(x, KIND) — the KIND selector only chooses INTEGER(KIND); the runtime
// integer type already matches the file's default INTEGER kind, so accept
// (and ignore) the selector the way REAL(A, KIND) does.  This keeps the
// generated call shape identical to the Fortran source.
inline f2c_integer nint(f2c_real a, int)        { return nint(a); }
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_integer nint(f2c_double a, int)      { return nint_double(a); }
#endif

// ── AINT(x [, kind]) — truncation toward zero (returns real) ──

inline f2c_real   aint_real  (f2c_real a)   { return std::trunc(a); }
inline f2c_double aint_double(f2c_double a) { return std::trunc(a); }

// ── ANINT(x [, kind]) — nearest integer (returns real) ────────

inline f2c_real   anint_real  (f2c_real a)   { return std::round(a); }
inline f2c_double anint_double(f2c_double a) { return std::round(a); }

// Generic anint overloads (called by generated code via "f2c::anint")
inline f2c_real   anint(f2c_real a)         { return anint_real(a); }
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_double anint(f2c_double a)       { return anint_double(a); }
#endif

// ── ABS(x) — absolute value ────────────────────────────────────

inline f2c_real    abs_real   (f2c_real a)    { return std::fabs(a); }
inline f2c_double  abs_double (f2c_double a)  { return std::fabs(a); }
inline f2c_integer abs_int    (f2c_integer a)  { return std::abs(a); }
inline f2c_real    abs_complex(const f2c_complex& z) {
    return std::sqrt(z.r * z.r + z.i * z.i);
}
inline f2c_double  abs_dcomplex(const f2c_dcomplex& z) {
    return std::sqrt(z.r * z.r + z.i * z.i);
}

// Generic abs overloads (called by generated code via "f2c::abs")
inline f2c_integer abs(f2c_integer a)    { return abs_int(a); }
inline f2c_real    abs(f2c_real a)       { return abs_real(a); }
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_double  abs(f2c_double a)     { return abs_double(a); }
#endif
inline f2c_real    abs(const f2c_complex& z)  { return abs_complex(z); }
inline f2c_double  abs(const f2c_dcomplex& z) { return abs_dcomplex(z); }

// ── MAX / MIN (varargs-like via overloads) ─────────────────────
// 2-arg base functions + variadic 3+ arg templates.
// Variadic overloads use an array initializer with an extra sentinel
// so the array is never zero-sized even when Args... is empty.

template<typename T, typename... Args>
inline T _max_variadic(T r, T v, Args... rest) {
    T arr[] = {static_cast<T>(rest)..., T{}};
    T result = r > v ? r : v;
    for (std::size_t i = 0; i < sizeof...(rest); i++) if (arr[i] > result) result = arr[i];
    return result;
}
template<typename T, typename... Args>
inline T _min_variadic(T r, T v, Args... rest) {
    T arr[] = {static_cast<T>(rest)..., T{}};
    T result = r < v ? r : v;
    for (std::size_t i = 0; i < sizeof...(rest); i++) if (arr[i] < result) result = arr[i];
    return result;
}

inline f2c_integer max_int(f2c_integer a, f2c_integer b)     { return a > b ? a : b; }
inline f2c_real    max_real(f2c_real a, f2c_real b)          { return a > b ? a : b; }
inline f2c_double  max_double(f2c_double a, f2c_double b)    { return a > b ? a : b; }
inline f2c_integer min_int(f2c_integer a, f2c_integer b)     { return a < b ? a : b; }
inline f2c_real    min_real(f2c_real a, f2c_real b)          { return a < b ? a : b; }
inline f2c_double  min_double(f2c_double a, f2c_double b)    { return a < b ? a : b; }

// Variadic 3+ arg overloads
template<typename... Args> inline f2c_integer max_int(f2c_integer a, f2c_integer b, Args... rest) { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_real    max_real(f2c_real a, f2c_real b, Args... rest)      { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_double  max_double(f2c_double a, f2c_double b, Args... rest){ return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_integer min_int(f2c_integer a, f2c_integer b, Args... rest) { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_real    min_real(f2c_real a, f2c_real b, Args... rest)      { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_double  min_double(f2c_double a, f2c_double b, Args... rest){ return _min_variadic(a, b, rest...); }

// ── MAX0, MIN0, MAX1, MIN1 etc. (F77 type-specific variants) ──
// MAX0(i,j,...) = MAX of integers, returns integer
// AMAX0(a,b,...) = MAX of reals, returns real
// MAX1(a,b,...) = MAX of reals, returns integer (truncated)
// AMAX1(a,b,...) = MAX of reals, returns real (same as AMAX0)

inline f2c_integer max0(f2c_integer a, f2c_integer b)  { return a > b ? a : b; }
inline f2c_integer min0(f2c_integer a, f2c_integer b)  { return a < b ? a : b; }
inline f2c_real    amax0(f2c_real a, f2c_real b)       { return a > b ? a : b; }
inline f2c_real    amin0(f2c_real a, f2c_real b)       { return a < b ? a : b; }
inline f2c_real    amax1(f2c_real a, f2c_real b)       { return a > b ? a : b; }
inline f2c_real    amin1(f2c_real a, f2c_real b)       { return a < b ? a : b; }
inline f2c_integer max1(f2c_real a, f2c_real b)        { return (f2c_integer)(a > b ? a : b); }
inline f2c_integer min1(f2c_real a, f2c_real b)        { return (f2c_integer)(a < b ? a : b); }
inline f2c_double  dmax1(f2c_double a, f2c_double b)   { return a > b ? a : b; }
inline f2c_double  dmin1(f2c_double a, f2c_double b)   { return a < b ? a : b; }

// Variadic 3+ arg overloads for F77 variants
template<typename... Args> inline f2c_integer max0(f2c_integer a, f2c_integer b, Args... rest) { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_integer min0(f2c_integer a, f2c_integer b, Args... rest) { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_real    amax0(f2c_real a, f2c_real b, Args... rest)      { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_real    amin0(f2c_real a, f2c_real b, Args... rest)      { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_real    amax1(f2c_real a, f2c_real b, Args... rest)      { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_real    amin1(f2c_real a, f2c_real b, Args... rest)      { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_integer max1(f2c_real a, f2c_real b, Args... rest)       { return (f2c_integer)_max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_integer min1(f2c_real a, f2c_real b, Args... rest)       { return (f2c_integer)_min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_double  dmax1(f2c_double a, f2c_double b, Args... rest)  { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_double  dmin1(f2c_double a, f2c_double b, Args... rest)  { return _min_variadic(a, b, rest...); }

// ── DBLE(x) — convert to double precision ──────────────────────

// Overloaded dispatcher covering all Fortran argument types
inline f2c_double dble(f2c_real a)                { return static_cast<f2c_double>(a); }
inline f2c_double dble(f2c_integer a)             { return static_cast<f2c_double>(a); }
inline f2c_double dble(const f2c_complex& z)      { return z.r; }
inline f2c_double dble(const f2c_dcomplex& z)     { return z.r; }
// DBLE on an already-double value is a no-op (valid Fortran).
// Only provided when f2c_real is NOT double (default mode), otherwise
// double → f2c_real (=double) and double → f2c_integer are equally
// viable conversions causing ambiguous overload.
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_double dble(f2c_double a)              { return a; }
#endif

// Separate non-overloaded variants (used by generated code when function name is known)
inline f2c_double dble_real(f2c_real a)       { return static_cast<f2c_double>(a); }
inline f2c_double dble_int(f2c_integer a)      { return static_cast<f2c_double>(a); }
inline f2c_double dble_complex(const f2c_complex& z) { return static_cast<f2c_double>(z.r); }

// ── CMPLX / DCMPLX — construct complex ─────────────────────────

inline f2c_complex  cmplx_real(f2c_real r, f2c_real i = 0)  { return {static_cast<f2c_r4>(r), static_cast<f2c_r4>(i)}; }
inline f2c_complex  cmplx_float(f2c_real r, f2c_real i = 0) { return {static_cast<f2c_r4>(r), static_cast<f2c_r4>(i)}; }
inline f2c_dcomplex dcmplx(f2c_double r, f2c_double i = 0)  { return {r, i}; }
inline f2c_dcomplex cmplx_double(f2c_double r, f2c_double i = 0) { return {r, i}; }

// ── CONJG — complex conjugate ──────────────────────────────────

inline f2c_complex  conjg(const f2c_complex& z)   { return {z.r, -z.i}; }
inline f2c_dcomplex conjg(const f2c_dcomplex& z)  { return {z.r, -z.i}; }
inline f2c_dcomplex dconjg(const f2c_dcomplex& z) { return {z.r, -z.i}; }

// ── AIMAG — imaginary part ─────────────────────────────────────

inline f2c_real   aimag(const f2c_complex& z)  { return z.i; }
inline f2c_double aimag(const f2c_dcomplex& z) { return z.i; }
inline f2c_double dimag(const f2c_dcomplex& z) { return z.i; }

// ── REAL — extract real part (generic, for complex→real) ──────
// Covers all Fortran REAL() use cases: scalar conversion and complex real-part extraction.

inline f2c_real   real(f2c_real a)              { return a; }
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_double real(f2c_double a)            { return a; }
#endif
inline f2c_real    real(f2c_integer a)          { return static_cast<f2c_real>(a); }
inline f2c_real   real(const f2c_complex& z)    { return z.r; }
inline f2c_double real(const f2c_dcomplex& z)   { return z.r; }

inline f2c_real   real_complex(const f2c_complex& z)  { return z.r; }
inline f2c_double dreal(const f2c_complex& z)         { return z.r; }
inline f2c_double dreal(const f2c_dcomplex& z)        { return z.r; }

// ── CEILING / FLOOR — integer-returning ───────────────────────

inline f2c_integer ceiling(f2c_real x)   { return static_cast<f2c_integer>(std::ceil(x)); }

// gfortran's FLOOR emits truncation (cvttsd2si) followed by a decrement
// when the comparison "x < (double)t" is taken; comisd reports unordered
// operands (NaN, -inf) with CF set, so INT_MIN - 1 wraps to INT_MAX.
// Replicating that instruction sequence matches gfortran's non-finite
// results exactly (FLOOR(NaN) = FLOOR(-inf) = INT_MAX, FLOOR(+inf) =
// INT_MIN) instead of the hardware integer-indefinite (INT_MIN) that the
// plain cast yields.  `!(x >= t)` is the C++ spelling of that unordered
// comparison (`x < t` alone is false for NaN).  ifort leaves every
// non-finite input at INT_MIN — exactly what the #else branch produces.
inline f2c_integer floor(f2c_real x) {
#ifdef F2C_COMPILER_GFORTRAN
    f2c_integer t = static_cast<f2c_integer>(x);
    if (!(x >= static_cast<f2c_real>(t)))
        t = static_cast<f2c_integer>(static_cast<std::uint64_t>(t) - 1);
    return t;
#else
    return static_cast<f2c_integer>(std::floor(x));
#endif
}

// ── EXP / LOG / LOG10 / SQRT — type-overloaded ─────────────────
// (Thin wrappers — C standard library already provides these,
//  but explicit wrappers help with type deduction in generated code)

inline f2c_real   exp_real  (f2c_real a)   { return std::exp(a); }
inline f2c_double exp_double(f2c_double a) { return std::exp(a); }

inline f2c_real   log_real  (f2c_real a)   { return std::log(a); }
inline f2c_double log_double(f2c_double a) { return std::log(a); }

inline f2c_real   log10_real  (f2c_real a)   { return std::log10(a); }
inline f2c_double log10_double(f2c_double a) { return std::log10(a); }

inline f2c_real   sqrt_real  (f2c_real a)   { return std::sqrt(a); }
inline f2c_double sqrt_double(f2c_double a) { return std::sqrt(a); }

// ── Trigonometry ───────────────────────────────────────────────

inline f2c_real   sin_real  (f2c_real a)   { return std::sin(a); }
inline f2c_double sin_double(f2c_double a) { return std::sin(a); }
inline f2c_real   cos_real  (f2c_real a)   { return std::cos(a); }
inline f2c_double cos_double(f2c_double a) { return std::cos(a); }
inline f2c_real   tan_real  (f2c_real a)   { return std::tan(a); }
inline f2c_double tan_double(f2c_double a) { return std::tan(a); }

inline f2c_real   asin_real  (f2c_real a)   { return std::asin(a); }
inline f2c_double asin_double(f2c_double a) { return std::asin(a); }
inline f2c_real   acos_real  (f2c_real a)   { return std::acos(a); }
inline f2c_double acos_double(f2c_double a) { return std::acos(a); }

inline f2c_real   atan_real  (f2c_real a)   { return std::atan(a); }
inline f2c_double atan_double(f2c_double a) { return std::atan(a); }
inline f2c_real   atan2_real (f2c_real y, f2c_real x)   { return std::atan2(y, x); }
inline f2c_double atan2_double(f2c_double y, f2c_double x) { return std::atan2(y, x); }

// Generic atan2 overloads (called by generated code via "f2c::atan2").
// Fortran generic ATAN2(REAL(k) Y, REAL(k) X) -> REAL(k): the result kind
// follows the argument kind, so the overload set dispatches to the specific
// version instead of truncating double arguments to float (gap_atan2_real8
// _precision).  Same pattern as the f2c::abs / f2c::anint overload sets.
inline f2c_real   atan2(f2c_real y, f2c_real x)   { return atan2_real(y, x); }
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_double atan2(f2c_double y, f2c_double x) { return atan2_double(y, x); }
#endif

inline f2c_real   sinh_real  (f2c_real a)   { return std::sinh(a); }
inline f2c_double sinh_double(f2c_double a) { return std::sinh(a); }
inline f2c_real   cosh_real  (f2c_real a)   { return std::cosh(a); }
inline f2c_double cosh_double(f2c_double a) { return std::cosh(a); }
inline f2c_real   tanh_real  (f2c_real a)   { return std::tanh(a); }
inline f2c_double tanh_double(f2c_double a) { return std::tanh(a); }

// ── Complex hyperbolic (COSH, SINH, TANH) ───────────────────────
// Generic f2c::cosh, f2c::sinh, f2c::tanh dispatch for real/double/complex.

inline f2c_complex ccosh(f2c_complex z) {
    std::complex<f2c_real> cz(z.r, z.i);
    auto r = std::cosh(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_dcomplex ccosh(f2c_dcomplex z) {
    std::complex<f2c_double> cz(z.r, z.i);
    auto r = std::cosh(cz);
    return {r.real(), r.imag()};
}
inline f2c_complex csinh(f2c_complex z) {
    std::complex<f2c_real> cz(z.r, z.i);
    auto r = std::sinh(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_dcomplex csinh(f2c_dcomplex z) {
    std::complex<f2c_double> cz(z.r, z.i);
    auto r = std::sinh(cz);
    return {r.real(), r.imag()};
}
inline f2c_complex ctanh(f2c_complex z) {
    std::complex<f2c_real> cz(z.r, z.i);
    auto r = std::tanh(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_dcomplex ctanh(f2c_dcomplex z) {
    std::complex<f2c_double> cz(z.r, z.i);
    auto r = std::tanh(cz);
    return {r.real(), r.imag()};
}

inline f2c_real    cosh(f2c_real a)             { return std::cosh(a); }
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_double  cosh(f2c_double a)           { return std::cosh(a); }
#endif
inline f2c_complex cosh(const f2c_complex& z)   { return ccosh(z); }
inline f2c_dcomplex cosh(const f2c_dcomplex& z) { return ccosh(z); }

inline f2c_real    sinh(f2c_real a)             { return std::sinh(a); }
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_double  sinh(f2c_double a)           { return std::sinh(a); }
#endif
inline f2c_complex sinh(const f2c_complex& z)   { return csinh(z); }
inline f2c_dcomplex sinh(const f2c_dcomplex& z) { return csinh(z); }

inline f2c_real    tanh(f2c_real a)             { return std::tanh(a); }
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_double  tanh(f2c_double a)           { return std::tanh(a); }
#endif
inline f2c_complex tanh(const f2c_complex& z)   { return ctanh(z); }
inline f2c_dcomplex tanh(const f2c_dcomplex& z) { return ctanh(z); }

// ── FLOAT / IFIX / IDINT / SNGL / REAL / INT etc. (F77) ───────
// These are type conversion intrinsics with specific names.

inline f2c_real    float_int(f2c_integer i)   { return static_cast<f2c_real>(i); }
inline f2c_integer ifix(f2c_real a)            { return static_cast<f2c_integer>(a); }
inline f2c_integer idint(f2c_double a)         { return static_cast<f2c_integer>(a); }
inline f2c_real    sngl(f2c_double a)          { return static_cast<f2c_real>(a); }
inline f2c_integer int_real(f2c_real a)        { return static_cast<f2c_integer>(a); }
inline f2c_integer int_double(f2c_double a)    { return static_cast<f2c_integer>(a); }

// ── Complex math (CEXP, CCOS, CSIN, CLOG, CSQRT) ────────────
// These use std::complex<double> for the actual math, then convert back.
// With -r8, f2c_complex and f2c_dcomplex both use double components.

inline f2c_complex cexp(f2c_complex z) {
    std::complex<f2c_real> cz(z.r, z.i);
    auto r = std::exp(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}

// cexp(f2c_r4): Handle when complex*float chain degenerates to float
// via implicit f2c_complex→f2c_r4 conversion. Without this overload,
// cexp(f2c_r4) is ambiguous between f2c_complex and f2c_dcomplex.
inline f2c_complex cexp(f2c_r4 z) {
    return cexp(f2c_complex{z, 0.0f});
}

inline f2c_dcomplex cexp(f2c_dcomplex z) {
    std::complex<f2c_double> cz(z.r, z.i);
    auto r = std::exp(cz);
    return {r.real(), r.imag()};
}
inline f2c_complex ccos(f2c_complex z) {
    std::complex<f2c_real> cz(z.r, z.i);
    auto r = std::cos(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_dcomplex ccos(f2c_dcomplex z) {
    std::complex<f2c_double> cz(z.r, z.i);
    auto r = std::cos(cz);
    return {r.real(), r.imag()};
}
inline f2c_complex csin(f2c_complex z) {
    std::complex<f2c_real> cz(z.r, z.i);
    auto r = std::sin(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_dcomplex csin(f2c_dcomplex z) {
    std::complex<f2c_double> cz(z.r, z.i);
    auto r = std::sin(cz);
    return {r.real(), r.imag()};
}
inline f2c_complex clog(f2c_complex z) {
    std::complex<f2c_real> cz(z.r, z.i);
    auto r = std::log(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_dcomplex clog(f2c_dcomplex z) {
    std::complex<f2c_double> cz(z.r, z.i);
    auto r = std::log(cz);
    return {r.real(), r.imag()};
}
inline f2c_complex csqrt(f2c_complex z) {
    std::complex<f2c_real> cz(z.r, z.i);
    auto r = std::sqrt(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_dcomplex csqrt(f2c_dcomplex z) {
    std::complex<f2c_double> cz(z.r, z.i);
    auto r = std::sqrt(cz);
    return {r.real(), r.imag()};
}

// ── ASSOCIATED — Fortran pointer/allocatable association check ──
// Returns .TRUE. if the vector (representing an allocated pointer) is non-empty.
template<typename T>
inline f2c_logical associated(const std::vector<T>& v) {
    return f2c_logical(!v.empty() ? -1 : 0);
}

// Associated for ptr_array (F90 POINTER array)
template<typename T>
inline f2c_logical associated(const f2c::ptr_array<T>& p) {
    return f2c_logical(p.data() != nullptr ? -1 : 0);
}

// Associated for scalar pointers (f2c_real*, f2c_integer*, etc.)
template<typename T>
inline f2c_logical associated(T* ptr) {
    return f2c_logical(ptr != nullptr ? -1 : 0);
}
// Associated with target comparison for scalar pointers
template<typename T>
inline f2c_logical associated(T* ptr, T& target) {
    return f2c_logical(ptr == &target ? -1 : 0);
}

// Associated for F90 scalar_ptr (scalar POINTER)
template<typename T>
inline f2c_logical associated(const f2c::scalar_ptr<T>& p) {
    return f2c_logical(p.data() != nullptr ? -1 : 0);
}
// Associated with target comparison for scalar_ptr
template<typename T>
inline f2c_logical associated(const f2c::scalar_ptr<T>& p, T& target) {
    return f2c_logical(p.data() == &target ? -1 : 0);
}

// ── Degree-based trig functions ──────────────────────────────
// Fortran has ATAND (atan in degrees), COSD (cos in degrees), etc.

inline f2c_real atand(f2c_real x) {
    return std::atan(x) * 180.0 / M_PI;
}

inline f2c_real cosd(f2c_real x) {
    return std::cos(x * M_PI / 180.0);
}

inline f2c_real sind(f2c_real x) {
    return std::sin(x * M_PI / 180.0);
}

inline f2c_real tand(f2c_real x) {
    return std::tan(x * M_PI / 180.0);
}

// ── Fortran-style exponentiation: x**n with integer n ─────────
// Uses binary exponentiation (exponentiation by squaring) to
// match gfortran's __powidf2 / __powisf2 behavior.
// Fortran starts with y = x if n odd, else y = 0 (not 1),
// which affects rounding at intermediate steps.
template<typename T>
inline constexpr T pow_int(T x, f2c_integer m) {
    if (m == 0) return static_cast<T>(1.0);
    bool neg = m < 0;
    // |INT_MIN| is not representable in f2c_integer: negating it would
    // overflow (UB) and the resulting negative n never reaches 0 via
    // arithmetic shift, so the binary-exponentiation loop would spin
    // forever.  Widen to uint64_t so x**INT_MIN terminates with the same
    // underflow/overflow result as gfortran/ifort (no hang).
    std::uint64_t n = neg ? 0ull - static_cast<std::uint64_t>(m)
                          : static_cast<std::uint64_t>(m);
    T y = (n & 1) ? x : static_cast<T>(0);
    n >>= 1;
    while (n) {
        x = x * x;
        if (n & 1) y = y ? y * x : x;
        n >>= 1;
    }
    return neg ? static_cast<T>(1.0) / y : y;
}

// pow_int specializations for f2c_complex (avoids T{1}, T{0} construction issues)
template<>
inline f2c_complex pow_int(f2c_complex x, f2c_integer m) {
    if (m == 0) return f2c_complex{1.0f, 0.0f};
    bool neg = m < 0;
    // See pow_int<T> above: |INT_MIN| must not be negated in f2c_integer.
    std::uint64_t n = neg ? 0ull - static_cast<std::uint64_t>(m)
                          : static_cast<std::uint64_t>(m);
    f2c_complex y = (n & 1) ? x : f2c_complex{0.0f, 0.0f};
    n >>= 1;
    while (n) {
        x = x * x;
        if (n & 1) {
            f2c_complex zero{0.0f, 0.0f};
            y = (y.r != 0.0f || y.i != 0.0f) ? y * x : x;
        }
        n >>= 1;
    }
    return neg ? f2c_complex{1.0f, 0.0f} / y : y;
}

template<>
inline f2c_dcomplex pow_int(f2c_dcomplex x, f2c_integer m) {
    if (m == 0) return f2c_dcomplex{1.0, 0.0};
    bool neg = m < 0;
    // See pow_int<T> above: |INT_MIN| must not be negated in f2c_integer.
    std::uint64_t n = neg ? 0ull - static_cast<std::uint64_t>(m)
                          : static_cast<std::uint64_t>(m);
    f2c_dcomplex y = (n & 1) ? x : f2c_dcomplex{0.0, 0.0};
    n >>= 1;
    while (n) {
        x = x * x;
        if (n & 1) {
            f2c_dcomplex zero{0.0, 0.0};
            y = (y.r != 0.0 || y.i != 0.0) ? y * x : x;
        }
        n >>= 1;
    }
    return neg ? f2c_dcomplex{1.0, 0.0} / y : y;
}

// ── Fortran-style exponentiation: integer x**integer y ──
// Integer power: delegates to pow_int for binary-exponentiation semantics.
// These overloads handle cases where both operands are integer (literal or variable),
// e.g. 2**IPROC where IPROC is f2c_integer. Without these, f2c::pow() would only
// match complex-type overloads and fail to compile.
inline f2c_integer pow(f2c_integer x, f2c_integer m) {
    return pow_int(x, m);
}
// The int overload is a duplicate when f2c_integer == int (default 32-bit).
// Only define it when f2c_integer is wider than int (F2C_INTEGER_IS_I8).
#ifdef F2C_INTEGER_IS_I8
inline f2c_integer pow(int x, f2c_integer m) {
    return pow_int(static_cast<f2c_integer>(x), m);
}
// Disambiguates f2c::pow(num, 2) where num is f2c_integer and 2 is int.
// Without this, pow(f2c_integer,f2c_integer), pow(int,f2c_integer), and
// pow(int,int) all require at least one implicit conversion, making the
// call ambiguous.
inline f2c_integer pow(f2c_integer x, int m) {
    return pow_int(x, static_cast<f2c_integer>(m));
}
// Disambiguates f2c::pow(2, 16) where both literal args are int.
// Without this, overload resolution between pow(f2c_integer,f2c_integer)
// and pow(int,f2c_integer) — plus pow(f2c_real,...) candidates — is ambiguous
// because all require at least one implicit conversion.
inline f2c_integer pow(int x, int m) {
    return pow_int(static_cast<f2c_integer>(x), static_cast<f2c_integer>(m));
}
#endif

// KIND-suffixed integer literals (``2_8**40``) carry an explicit 8-byte
// kind, so the exponentiation must be performed at 64-bit even when the
// default integer is 4 bytes (f2c_i8 ≠ f2c_integer under -i4; under -i8
// they are the same type, so the overload is only defined when distinct).
#ifndef F2C_INTEGER_IS_I8
inline f2c_i8 pow(f2c_i8 x, f2c_i8 m) {
    return pow_int(x, m);
}
inline f2c_i8 pow(f2c_i8 x, int m) {
    return pow_int(x, static_cast<f2c_i8>(m));
}
#endif

// ── Fortran-style exponentiation: x**y with real base ──
// For real (non-complex) operands, use std::pow for real exponents
// and pow_int for integer exponents.

inline f2c_real pow(f2c_real x, f2c_real y) {
    return static_cast<f2c_real>(std::pow(x, y));
}

inline f2c_real pow(f2c_real x, f2c_integer m) {
    return pow_int(x, m);
}

// Disambiguates f2c::pow(f2c_real, int) when the second arg is a plain
// int literal.  Without this, overload resolution between
// pow(f2c_real, f2c_real) and pow(f2c_real, f2c_integer) is ambiguous
// because int → f2c_real (floating-integral) and int → f2c_integer
// (integral) conversions have equal rank.
// Only needed when f2c_integer != int (i.e. F2C_INTEGER_IS_I8), otherwise
// pow(f2c_real, f2c_integer) already matches pow(f2c_real, int).
#ifdef F2C_INTEGER_IS_I8
inline f2c_real pow(f2c_real x, int m) {
    return pow_int(x, static_cast<f2c_integer>(m));
}

// Disambiguates f2c::pow(cn, 3) where cn is f2c_complex and 3 is int.
// Without this, overload resolution between pow(f2c_complex, f2c_real),
// pow(f2c_complex, f2c_double), and pow(f2c_complex, f2c_integer) is
// ambiguous because int→float/double/long_long are equally-ranked conversions.
inline f2c_complex pow(f2c_complex x, int m) {
    return pow_int(x, static_cast<f2c_integer>(m));
}

// Disambiguates f2c::pow(cn, 3) where cn is f2c_dcomplex and 3 is int.
inline f2c_dcomplex pow(f2c_dcomplex x, int m) {
    return pow_int(x, static_cast<f2c_integer>(m));
}
#endif

// f2c_double == f2c_real when F2C_REAL_IS_DOUBLE (-r8), so the f2c_real
// overloads above cover f2c_double operands; these overloads exist only in
// default mode where f2c_double (double) is a distinct type from f2c_real
// (float).
#if !defined(F2C_REAL_IS_DOUBLE)
inline f2c_double pow(f2c_double x, f2c_double y) {
    return std::pow(x, y);
}

inline f2c_double pow(f2c_double x, f2c_integer m) {
    return pow_int(x, m);
}

// Mixed precision: double ** float — disambiguates overload resolution
// when arg1 is f2c_double (REAL*8) and arg2 is f2c_real (default REAL).
inline f2c_double pow(f2c_double x, f2c_real y) {
    return std::pow(x, static_cast<f2c_double>(y));
}
#endif

inline f2c_real pow(int x, f2c_real y) {
    return static_cast<f2c_real>(std::pow(static_cast<f2c_real>(x), y));
}

// ── Fortran-style exponentiation: x**y with real/complex exponent ──
// For non-integer exponents, use std::pow or polar-form computation.

inline f2c_complex pow(f2c_complex x, f2c_real y) {
    // x^y = exp(y * log(x)) using polar form
    f2c_real r = std::sqrt(x.r * x.r + x.i * x.i);
    f2c_real theta = std::atan2(x.i, x.r);
    f2c_real r_y = std::pow(r, y);
    f2c_real theta_y = theta * y;
    return {static_cast<f2c_r4>(r_y * std::cos(theta_y)), static_cast<f2c_r4>(r_y * std::sin(theta_y))};
}

// Complex base with f2c_double exponent (needed when C++ double literal 1.E0/3.E0
// doesn't match f2c_real=float; in i8 mode f2c_real=double already handles it).
#ifndef F2C_REAL_IS_DOUBLE
inline f2c_complex pow(f2c_complex x, f2c_double y) {
    f2c_double r = std::sqrt(static_cast<f2c_double>(x.r) * static_cast<f2c_double>(x.r) +
                             static_cast<f2c_double>(x.i) * static_cast<f2c_double>(x.i));
    f2c_double theta = std::atan2(static_cast<f2c_double>(x.i), static_cast<f2c_double>(x.r));
    f2c_double r_y = std::pow(r, y);
    f2c_double theta_y = theta * y;
    return {static_cast<f2c_r4>(r_y * std::cos(theta_y)), static_cast<f2c_r4>(r_y * std::sin(theta_y))};
}
#endif

// Complex base with integer exponent — use binary exponentiation
// (pow_int) to match Fortran COMPLEX**INTEGER semantics, which does
// repeated multiplication, not polar-form exp(m * log(x)).
// The polar form can give numerically different results.
inline f2c_complex pow(f2c_complex x, f2c_integer m) {
    return pow_int(x, m);
}

inline f2c_dcomplex pow(f2c_dcomplex x, f2c_double y) {
    f2c_double r = std::sqrt(x.r * x.r + x.i * x.i);
    f2c_double theta = std::atan2(x.i, x.r);
    f2c_double r_y = std::pow(r, y);
    f2c_double theta_y = theta * y;
    return {r_y * std::cos(theta_y), r_y * std::sin(theta_y)};
}

// Double-complex base with integer exponent — use binary exponentiation
// to match Fortran COMPLEX**INTEGER semantics.
inline f2c_dcomplex pow(f2c_dcomplex x, f2c_integer m) {
    return pow_int(x, m);
}

// ── LOC(x) — address of variable (Cray pointer / LOC() intrinsic) ──
// Returns f2c_ptr_int (intptr_t) — guaranteed pointer-sized on all platforms.
template<typename T>
inline f2c_ptr_int loc(T& x) {
    return reinterpret_cast<f2c_ptr_int>(&x);
}

// Pointer overload: return the pointer value itself (the address it holds),
// not the address of the pointer variable.  This matches Fortran LOC semantics
// where array parameters (decayed to pointers in C++) should return the data
// address rather than the pointer variable's address.
template<typename T>
inline f2c_ptr_int loc(T* x) {
    return reinterpret_cast<f2c_ptr_int>(x);
}

// ── MALLOC / FREE — Cray pointer allocation ────────────────────
// Size and pointer arguments are f2c_ptr_int for address compatibility.
inline f2c_ptr_int malloc(f2c_ptr_int size) {
    return reinterpret_cast<f2c_ptr_int>(
        std::malloc(static_cast<size_t>(size)));
}

inline void free(int64_t ptr) {
    std::free(reinterpret_cast<void*>(static_cast<uintptr_t>(ptr)));
}

// ── HUGE(x) — largest representable number for the type of x ────
// Fortran inquiry function: returns the maximum value of the argument's type.
// The argument value itself is NOT used — only its type matters for dispatch.
template<typename T>
inline T huge(T) {
    return std::numeric_limits<T>::max();
}

// ── TINY(x) — smallest positive normalized number for the type of x ──
// Fortran inquiry function; the argument value is not used (type only).
template<typename T>
inline T tiny(T) {
    return std::numeric_limits<T>::min();
}

// ── EPSILON(x) — machine epsilon for the type of x ─────────────
// Fortran inquiry function; the argument value is not used (type only).
template<typename T>
inline T epsilon(T) {
    return std::numeric_limits<T>::epsilon();
}

// ── SIZEOF(x) — storage size of a value ──────────────────────────
// Returns the Fortran SIZEOF semantics: total byte storage of the
// argument.  Generic overload handles scalars via sizeof(T); the
// array overload in array_intrinsics_v2.h handles f2c::arr<T,N>
// by multiplying element count by element size.
template<typename T>
inline size_t size_of(const T&) {
    return sizeof(T);
}

// ── Command-line argument intrinsic: IARGC ─────────────────────
// Global storage for command-line arguments (set by init_command_args from main())
inline int _f2c_argc = 0;
inline char** _f2c_argv = nullptr;

inline void init_command_args(int argc, char** argv) {
    _f2c_argc = argc;
    _f2c_argv = argv;
}

// Lazy fallback: in a mixed build the executable's `main` is provided by
// the Fortran runtime (the PROGRAM unit stays Fortran), so the converted
// C++ `main` — which stages args via init_command_args — never runs and
// the globals above stay empty.  Read the real OS command line instead so
// IARGC/GETARG/GET_COMMAND_ARGUMENT observe the same arguments a Fortran
// main sees.  No-op once the globals are already populated.
inline void ensure_command_args() {
    if (_f2c_argv != nullptr) return;
#if defined(__linux__)
    // /proc/self/cmdline is the running process's argv, NUL-separated and
    // argv[0] first.  Storage is static so the staged pointers outlive the
    // whole program (nothing is ever freed, matching main()'s argv).
    static std::vector<char> raw;
    static std::vector<char*> argv;
    raw.clear();
    argv.clear();
    FILE* f = std::fopen("/proc/self/cmdline", "rb");
    if (f == nullptr) return;
    char buf[4096];
    size_t n;
    while ((n = std::fread(buf, 1, sizeof buf, f)) > 0) {
        raw.insert(raw.end(), buf, buf + n);
    }
    std::fclose(f);
    if (raw.empty()) return;
    raw.push_back('\0');  // guarantee the last token is NUL-terminated
    argv.push_back(raw.data());
    for (size_t i = 0; i + 1 < raw.size(); ++i) {
        if (raw[i] == '\0' && raw[i + 1] != '\0') {
            argv.push_back(raw.data() + i + 1);
        }
    }
    _f2c_argc = static_cast<int>(argv.size());
    _f2c_argv = argv.data();
#endif
}

// IARGC() — returns number of command-line arguments (excluding program name)
inline f2c_integer iargc() {
    ensure_command_args();
    return static_cast<f2c_integer>(_f2c_argc > 0 ? _f2c_argc - 1 : 0);
}

// CPU_TIME — returns CPU time in seconds (Fortran 95 intrinsic subroutine).
// The standard does not fix the KIND of the argument, so accept any real type.
template <typename T>
inline void cpu_time(T& t) {
    t = static_cast<T>(std::clock()) / CLOCKS_PER_SEC;
}

// DATE — gfortran/ifort extension, returns date string (CCYYMMDD or YYMMDD)
inline void date(char* d, std::size_t len) {
    std::time_t now = std::time(nullptr);
    std::tm* tm = std::localtime(&now);
    std::strftime(d, len, "%Y%m%d", tm);
}

// TIME — gfortran/ifort extension, returns time string (HH:MM:SS)
inline void time(char* t, std::size_t len) {
    std::time_t now = std::time(nullptr);
    std::tm* tm = std::localtime(&now);
    std::strftime(t, len, "%H:%M:%S", tm);
}

// RANDOM_NUMBER — Fortran 95 intrinsic, returns uniform random in [0, 1)
inline void random_number(f2c_real& r) {
    static thread_local std::mt19937_64 _rng_64{std::random_device{}()};
    static thread_local std::uniform_real_distribution<f2c_real> _dist{0.0, 1.0};
    r = _dist(_rng_64);
}

// ETIME — gfortran extension, returns user+system CPU time
// CALL ETIME(ARRAY, TOTIM) — ARRAY(1) = user, ARRAY(2) = system, TOTIM = total
inline void etime(f2c_real* array, f2c_real* totim) {
    struct tms cpu;
    times(&cpu);
    array[0] = static_cast<f2c_real>(cpu.tms_utime) / static_cast<f2c_real>(sysconf(_SC_CLK_TCK));
    array[1] = static_cast<f2c_real>(cpu.tms_stime) / static_cast<f2c_real>(sysconf(_SC_CLK_TCK));
    *totim = array[0] + array[1];
}

// KIND=4 overload (needed for -i8/-r8 where f2c_real=double but etime still uses float)
// Guarded: in non -r8 mode f2c_real==f2c_r4==float so this would be a redefinition.
#if defined(F2C_REAL_IS_DOUBLE)
inline void etime(f2c_r4* array, f2c_r4* totim) {
    struct tms cpu;
    times(&cpu);
    array[0] = static_cast<f2c_r4>(cpu.tms_utime) / static_cast<f2c_r4>(sysconf(_SC_CLK_TCK));
    array[1] = static_cast<f2c_r4>(cpu.tms_stime) / static_cast<f2c_r4>(sysconf(_SC_CLK_TCK));
    *totim = array[0] + array[1];
}
#endif

// RAND — Sun/HP Fortran extension, returns uniform random in [0, 1)
// Takes an integer seed argument; returns REAL.
inline f2c_real rand(f2c_integer seed) {
    return static_cast<f2c_real>((seed = seed * 1103515245 + 12345) & 0x7fffffff) / 2147483648.0f;
}

// KIND=4 overload (needed for -i8 where f2c_integer=int64_t but rand still uses int32_t)
// Guarded: in i4 mode f2c_integer==int32_t so this would be a redefinition.
#if defined(F2C_INTEGER_IS_I8)
inline f2c_real rand(int32_t seed) {
    static thread_local std::mt19937_64 _rng_rand{static_cast<unsigned long long>(seed)};
    static thread_local std::uniform_real_distribution<f2c_real> _dist_rand{0.0, 1.0};
    return _dist_rand(_rng_rand);
}
#endif

inline f2c_integer kind(float) { return 4; }
inline f2c_integer kind(double) { return 8; }
inline f2c_integer kind(int) { return 4; }
inline f2c_integer kind(long) { return 8; }
inline f2c_integer kind(long long) { return 8; }
inline f2c_integer kind(const char *) { return 1; }

inline f2c_integer selected_int_kind(f2c_integer n) {
    return (n <= 4) ? 4 : (n <= 9) ? 4 : 8;
}

// ── IEEE_ARITHMETIC (USE, INTRINSIC :: IEEE_ARITHMETIC) ─────────
// IEEE_VALUE(X, CLASS) returns a value of X's type with the given IEEE
// class; IEEE_IS_NAN(X) is .TRUE. iff X is a NaN.  The IEEE class named
// constants (IEEE_QUIET_NAN, ...) are mirrored as f2c:: constants so the
// generated code keeps the Fortran shape: `x = IEEE_VALUE(x, IEEE_QUIET_NAN)`
// → `x = f2c::ieee_value(x, f2c::ieee_quiet_nan)`.
enum class f2c_ieee_class : int {
    quiet_nan = 0,
    signaling_nan = 1,
    positive_inf = 2,
    negative_inf = 3,
    other_value = 4,
};
constexpr f2c_ieee_class ieee_quiet_nan     = f2c_ieee_class::quiet_nan;
constexpr f2c_ieee_class ieee_signaling_nan = f2c_ieee_class::signaling_nan;
constexpr f2c_ieee_class ieee_positive_inf  = f2c_ieee_class::positive_inf;
constexpr f2c_ieee_class ieee_negative_inf  = f2c_ieee_class::negative_inf;

template<typename T>
inline T ieee_value(T, f2c_ieee_class cls) {
    switch (cls) {
        case f2c_ieee_class::quiet_nan:     return std::numeric_limits<T>::quiet_NaN();
        case f2c_ieee_class::signaling_nan: return std::numeric_limits<T>::signaling_NaN();
        case f2c_ieee_class::positive_inf:  return std::numeric_limits<T>::infinity();
        case f2c_ieee_class::negative_inf:  return -std::numeric_limits<T>::infinity();
        default:                            return std::numeric_limits<T>::quiet_NaN();
    }
}

template<typename T>
inline f2c_logical ieee_is_nan(T x) {
    return f2c_logical(std::isnan(x) ? -1 : 0);
}

} // namespace f2c
