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
#include <algorithm>

// ── SIGN(a, b) — magnitude of a with sign of b ─────────────────
// Fortran: SIGN(-3.0, 2.0) = 3.0

inline f2c_real   f2c_sign_real  (f2c_real a, f2c_real b)   { return b >= 0 ? std::fabs(a) : -std::fabs(a); }
inline f2c_double f2c_sign_double(f2c_double a, f2c_double b) { return b >= 0 ? std::fabs(a) : -std::fabs(a); }
inline f2c_integer f2c_sign_int  (f2c_integer a, f2c_integer b) { return b >= 0 ? std::abs(a) : -std::abs(a); }

// ── DIM(a, b) — positive difference max(a-b, 0) ───────────────

inline f2c_real    f2c_dim_real  (f2c_real a, f2c_real b)     { return a > b ? a - b : 0.0f; }
inline f2c_double  f2c_dim_double(f2c_double a, f2c_double b) { return a > b ? a - b : 0.0; }
inline f2c_integer f2c_dim_int   (f2c_integer a, f2c_integer b) { return a > b ? a - b : 0; }

// ── MOD(a, b) — remainder (a - int(a/b)*b) ────────────────────

inline f2c_integer f2c_mod_int(f2c_integer a, f2c_integer b) {
    if (b == 0) return a;  // Fortran: MOD(a,0) = a (implementation-defined)
    return a % b;
}
inline f2c_real f2c_mod_real(f2c_real a, f2c_real b) {
    if (b == 0.0f) return a;
    return std::fmod(a, b);
}
inline f2c_double f2c_mod_double(f2c_double a, f2c_double b) {
    if (b == 0.0) return a;
    return std::fmod(a, b);
}

// ── MODULO(a, b) — mathematical modulo (always positive) ──────

inline f2c_integer f2c_modulo_int(f2c_integer a, f2c_integer b) {
    if (b == 0) return a;
    f2c_integer r = a % b;
    if (r != 0 && ((a < 0) != (b < 0))) r += b;
    return r;
}

// ── NINT(x) — nearest integer ──────────────────────────────────

inline f2c_integer f2c_nint(f2c_real a)    { return (f2c_integer)(a >= 0 ? a + 0.5f : a - 0.5f); }
inline f2c_integer f2c_nint_double(f2c_double a) { return (f2c_integer)(a >= 0 ? a + 0.5 : a - 0.5); }

// ── AINT(x [, kind]) — truncation toward zero (returns real) ──

inline f2c_real   f2c_aint_real  (f2c_real a)   { return std::trunc(a); }
inline f2c_double f2c_aint_double(f2c_double a) { return std::trunc(a); }

// ── ANINT(x [, kind]) — nearest integer (returns real) ────────

inline f2c_real   f2c_anint_real  (f2c_real a)   { return std::round(a); }
inline f2c_double f2c_anint_double(f2c_double a) { return std::round(a); }

// ── ABS(x) — absolute value ────────────────────────────────────

inline f2c_real    f2c_abs_real   (f2c_real a)    { return std::fabs(a); }
inline f2c_double  f2c_abs_double (f2c_double a)  { return std::fabs(a); }
inline f2c_integer f2c_abs_int    (f2c_integer a)  { return std::abs(a); }
inline f2c_real    f2c_abs_complex(const f2c_complex& z) {
    return std::sqrt(z.r * z.r + z.i * z.i);
}
inline f2c_double  f2c_abs_dcomplex(const f2c_dcomplex& z) {
    return std::sqrt(z.r * z.r + z.i * z.i);
}

// ── MAX / MIN (varargs-like via overloads) ─────────────────────
// For >2 args, callers chain or use initializer_list variants.

inline f2c_integer f2c_max_int(f2c_integer a, f2c_integer b)     { return a > b ? a : b; }
inline f2c_real    f2c_max_real(f2c_real a, f2c_real b)          { return a > b ? a : b; }
inline f2c_double  f2c_max_double(f2c_double a, f2c_double b)    { return a > b ? a : b; }
inline f2c_integer f2c_min_int(f2c_integer a, f2c_integer b)     { return a < b ? a : b; }
inline f2c_real    f2c_min_real(f2c_real a, f2c_real b)          { return a < b ? a : b; }
inline f2c_double  f2c_min_double(f2c_double a, f2c_double b)    { return a < b ? a : b; }

// ── MAX0, MIN0, MAX1, MIN1 etc. (F77 type-specific variants) ──
// MAX0(i,j,...) = MAX of integers, returns integer
// AMAX0(a,b,...) = MAX of reals, returns real
// MAX1(a,b,...) = MAX of reals, returns integer (truncated)
// AMAX1(a,b,...) = MAX of reals, returns real (same as AMAX0)

inline f2c_integer f2c_max0(f2c_integer a, f2c_integer b)  { return a > b ? a : b; }
inline f2c_integer f2c_min0(f2c_integer a, f2c_integer b)  { return a < b ? a : b; }
inline f2c_real    f2c_amax0(f2c_real a, f2c_real b)       { return a > b ? a : b; }
inline f2c_real    f2c_amin0(f2c_real a, f2c_real b)       { return a < b ? a : b; }
inline f2c_real    f2c_amax1(f2c_real a, f2c_real b)       { return a > b ? a : b; }
inline f2c_real    f2c_amin1(f2c_real a, f2c_real b)       { return a < b ? a : b; }
inline f2c_integer f2c_max1(f2c_real a, f2c_real b)        { return (f2c_integer)(a > b ? a : b); }
inline f2c_integer f2c_min1(f2c_real a, f2c_real b)        { return (f2c_integer)(a < b ? a : b); }
inline f2c_double  f2c_dmax1(f2c_double a, f2c_double b)   { return a > b ? a : b; }
inline f2c_double  f2c_dmin1(f2c_double a, f2c_double b)   { return a < b ? a : b; }

// ── DBLE(x) — convert to double precision ──────────────────────

inline f2c_double f2c_dble_real(f2c_real a)       { return static_cast<f2c_double>(a); }
inline f2c_double f2c_dble_int(f2c_integer a)      { return static_cast<f2c_double>(a); }
inline f2c_double f2c_dble_complex(const f2c_complex& z) { return static_cast<f2c_double>(z.r); }

// ── CMPLX / DCMPLX — construct complex ─────────────────────────

inline f2c_complex  f2c_cmplx_real(f2c_real r, f2c_real i = 0)  { return {r, i}; }
inline f2c_complex  f2c_cmplx_float(f2c_real r, f2c_real i = 0) { return {r, i}; }
inline f2c_dcomplex f2c_dcmplx(f2c_double r, f2c_double i = 0)  { return {r, i}; }
inline f2c_dcomplex f2c_cmplx_double(f2c_double r, f2c_double i = 0) { return {r, i}; }

// ── CONJG — complex conjugate ──────────────────────────────────

inline f2c_complex  f2c_conjg(const f2c_complex& z)  { return {z.r, -z.i}; }
inline f2c_dcomplex f2c_dconjg(const f2c_dcomplex& z) { return {z.r, -z.i}; }

// ── AIMAG — imaginary part ─────────────────────────────────────

inline f2c_real   f2c_aimag(const f2c_complex& z)  { return z.i; }
inline f2c_double f2c_dimag(const f2c_dcomplex& z) { return z.i; }

// ── REAL — extract real part (generic, for complex→real) ──────

inline f2c_real   f2c_real_complex(const f2c_complex& z)  { return z.r; }
inline f2c_double f2c_dreal(const f2c_dcomplex& z)        { return z.r; }

// ── EXP / LOG / LOG10 / SQRT — type-overloaded ─────────────────
// (Thin wrappers — C standard library already provides these,
//  but explicit wrappers help with type deduction in generated code)

inline f2c_real   f2c_exp_real  (f2c_real a)   { return std::exp(a); }
inline f2c_double f2c_exp_double(f2c_double a) { return std::exp(a); }
inline f2c_complex f2c_cexp(const f2c_complex& z) {
    f2c_real e = std::exp(z.r);
    return {e * std::cos(z.i), e * std::sin(z.i)};
}

inline f2c_real   f2c_log_real  (f2c_real a)   { return std::log(a); }
inline f2c_double f2c_log_double(f2c_double a) { return std::log(a); }

inline f2c_real   f2c_log10_real  (f2c_real a)   { return std::log10(a); }
inline f2c_double f2c_log10_double(f2c_double a) { return std::log10(a); }

inline f2c_real   f2c_sqrt_real  (f2c_real a)   { return std::sqrt(a); }
inline f2c_double f2c_sqrt_double(f2c_double a) { return std::sqrt(a); }

// ── Trigonometry ───────────────────────────────────────────────

inline f2c_real   f2c_sin_real  (f2c_real a)   { return std::sin(a); }
inline f2c_double f2c_sin_double(f2c_double a) { return std::sin(a); }
inline f2c_real   f2c_cos_real  (f2c_real a)   { return std::cos(a); }
inline f2c_double f2c_cos_double(f2c_double a) { return std::cos(a); }
inline f2c_real   f2c_tan_real  (f2c_real a)   { return std::tan(a); }
inline f2c_double f2c_tan_double(f2c_double a) { return std::tan(a); }

inline f2c_real   f2c_asin_real  (f2c_real a)   { return std::asin(a); }
inline f2c_double f2c_asin_double(f2c_double a) { return std::asin(a); }
inline f2c_real   f2c_acos_real  (f2c_real a)   { return std::acos(a); }
inline f2c_double f2c_acos_double(f2c_double a) { return std::acos(a); }

inline f2c_real   f2c_atan_real  (f2c_real a)   { return std::atan(a); }
inline f2c_double f2c_atan_double(f2c_double a) { return std::atan(a); }
inline f2c_real   f2c_atan2_real (f2c_real y, f2c_real x)   { return std::atan2(y, x); }
inline f2c_double f2c_atan2_double(f2c_double y, f2c_double x) { return std::atan2(y, x); }

inline f2c_real   f2c_sinh_real  (f2c_real a)   { return std::sinh(a); }
inline f2c_double f2c_sinh_double(f2c_double a) { return std::sinh(a); }
inline f2c_real   f2c_cosh_real  (f2c_real a)   { return std::cosh(a); }
inline f2c_double f2c_cosh_double(f2c_double a) { return std::cosh(a); }
inline f2c_real   f2c_tanh_real  (f2c_real a)   { return std::tanh(a); }
inline f2c_double f2c_tanh_double(f2c_double a) { return std::tanh(a); }

// ── FLOAT / IFIX / IDINT / SNGL / REAL / INT etc. (F77) ───────
// These are type conversion intrinsics with specific names.

inline f2c_real    f2c_float_int(f2c_integer i)   { return static_cast<f2c_real>(i); }
inline f2c_integer f2c_ifix(f2c_real a)            { return static_cast<f2c_integer>(a); }
inline f2c_integer f2c_idint(f2c_double a)         { return static_cast<f2c_integer>(a); }
inline f2c_real    f2c_sngl(f2c_double a)          { return static_cast<f2c_real>(a); }
inline f2c_integer f2c_int_real(f2c_real a)        { return static_cast<f2c_integer>(a); }
inline f2c_integer f2c_int_double(f2c_double a)    { return static_cast<f2c_integer>(a); }
