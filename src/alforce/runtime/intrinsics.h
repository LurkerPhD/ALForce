// ═══════════════════════════════════════════════════════════════
// alforce runtime — Intrinsic Function Library
//
// Fortran intrinsic functions that do NOT map 1:1 to C standard
// library functions. These wrappers handle type-specific behavior,
// Fortran argument conventions, and edge cases.
//
// Included by common.h — generated code only needs #include "common.h"
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <ctime>
#include <chrono>
#include <limits>
#include <random>
#include <algorithm>
#include <complex>
#include <type_traits>
#include <utility>
#include <initializer_list>
#include <sys/times.h>
#include <unistd.h>

namespace f2c {

// ── The SCALAR type an intrinsic's operand really carries ───────
//
// An operand may arrive as a REFERENCE WRAPPER rather than a plain value: a
// COMMON-block member is a ``common_ref<T>``, which is how the generated C++
// names storage the block shares.  Templates that ask a TYPE question about
// an operand ("what unsigned counterpart does this integer have?") must look
// through the wrapper, exactly as the arithmetic operations do implicitly
// through its ``operator T&``.
//
// This is not ``std::decay_t``: decay strips references and cv-qualifiers,
// which this already receives by value, but it keeps the wrapper.  A trait
// keyed on ``value_type`` is what states "the value this wrapper denotes".
// A plain scalar has no ``value_type`` and passes through unchanged.
template<typename T, typename = void>
struct intrinsic_scalar { using type = T; };

template<typename T>
struct intrinsic_scalar<T, std::void_t<typename T::value_type>> {
    using type = typename T::value_type;
};

template<typename T>
using intrinsic_scalar_t = typename intrinsic_scalar<T>::type;

// ── SIGN(a, b) — magnitude of a with sign of b ─────────────────
// Fortran: SIGN(-3.0, 2.0) = 3.0
//
// DSIGN/ISIGN are the same operation as the generic SIGN's REAL/INTEGER
// forms, so they state the same sign rule — a REAL zero's sign is its IEEE
// sign BIT (see the generic template below, which carries the per-compiler
// measurement).  Kept as one expression per width here because the table
// names these functions directly.
inline f2c_r8 sign_double(f2c_r8 a, f2c_r8 b) {
#if defined(F2C_FC_GFORTRAN)
    return std::signbit(b) ? -std::fabs(a) : std::fabs(a);
#else
    return b < 0 ? -std::fabs(a) : std::fabs(a);
#endif
}
inline f2c_i4 sign_int  (f2c_i4 a, f2c_i4 b) { return b < 0 ? -std::abs(a) : std::abs(a); }

// ── SIGN(a, b) — generic overload for Fortran's generic SIGN ───
// Fortran SIGN is a GENERIC intrinsic: its result type follows the
// operand type (REAL*4 → f2c_r4, REAL*8 → f2c_r8, INTEGER →
// f2c_i4).  The table maps SIGN to this name; this template is
// the only overload-set member named "sign", so a qualified call
// ``f2c::sign(...)`` instantiates it with the operands' exact type
// and keeps their precision (f2c_r4 and f2c_r8 are always distinct
// types).  The concrete f2c::sign_double /
// sign_int functions back the DSIGN/ISIGN-specific table entries;
// they are NOT candidates for f2c::sign() because a name-qualified
// call only considers the function named "sign".  The former
// float-only f2c::sign_real was the table target for the generic
// name, so a bare qualified call like ``f2c::sign_real(dble_a,
// dble_b)`` matched ONLY the float overload, silently rounding
// REAL*8 operands to single precision (gap_arpack_lanczos_mij).
template<typename A, typename B>
inline intrinsic_scalar_t<std::decay_t<A>> sign(A a, B b) {
    // A/B independently deduced so a COMMON scalar (common_ref<T>) or a
    // mixed-kind literal (SIGN(1.0, x) with x COMMON) binds: common_ref's
    // value conversion unwraps in the body.  The result type follows the FIRST
    // operand's scalar kind, matching Fortran's generic SIGN result rule.
    using T = intrinsic_scalar_t<std::decay_t<A>>;
    T av = static_cast<T>(a);
    T bv = static_cast<T>(b);
    // F2018 16.9.180: SIGN(A,B) is |A| when B >= 0, else -|A|, and a REAL
    // ZERO's sign is its IEEE sign BIT: -0.0 compares EQUAL to 0 but is
    // NEGATIVE for this purpose (gfortran: SIGN(1.0,-0.0) = -1.0).  Testing
    // ``bv >= 0`` reads -0.0 as positive, so SIGN(1.0, FRACTION(-0.0)) — the
    // zero whose mantissa really is negative (measured: gap_dg_fraction) —
    // answered +1.0.  INTEGER has no signed zero, and signbit of a negative
    // integer is the ordinary comparison.
    bool b_neg;
    if constexpr (std::is_floating_point_v<T>) {
        // ...and WHICH compiler is the reference decides what a negative zero
        // is for it.  gfortran preserves the sign bit here; ifort's SIGN
        // answers +|A| for B = -0.0 (measured: both compilers, SIGN(1.0,
        // -0.0) and SIGN(1.0, FRACTION(-0.0))).  The runtime already states
        // this per-compiler rule once for its zero SIGNS in editing
        // (write.h ``target_zero_sign``); reading the same macro here keeps
        // SIGN and the numeric editing of the same value from disagreeing —
        // a signal the conformance suite checks by construction
        // (gap_dg_fmt_fw_d's ``verify_fmt_w_d`` asks SIGN and then demands
        // the '-' that F editing would have written).
#if defined(F2C_FC_GFORTRAN)
        b_neg = std::signbit(bv);
#else
        b_neg = bv < 0;
#endif
    } else {
        b_neg = bv < 0;
    }
    return b_neg ? -static_cast<T>(std::abs(av)) : static_cast<T>(std::abs(av));
}


// ── DIM(a, b) — positive difference max(a-b, 0) ───────────────

inline f2c_r4    dim_real  (f2c_r4 a, f2c_r4 b)     { return a > b ? a - b : 0.0f; }
inline f2c_r8  dim_double(f2c_r8 a, f2c_r8 b) { return a > b ? a - b : 0.0; }
inline f2c_i4 dim_int   (f2c_i4 a, f2c_i4 b) { return a > b ? a - b : 0; }

// ── MOD(a, b) — remainder (a - int(a/b)*b) ────────────────────

inline f2c_i4 mod_int(f2c_i4 a, f2c_i4 b) {
    if (b == 0) return a;  // Fortran: MOD(a,0) = a (implementation-defined)
    return a % b;
}
inline f2c_i8 mod_int(f2c_i8 a, f2c_i8 b) {
    if (b == 0) return a;
    return a % b;
}
// Mixed-width MOD: a default-kind divisor literal (int) with an 8-byte
// dividend — the pair a -i8 file writes for `MOD(x, 2)`.
inline f2c_i8 mod_int(f2c_i8 a, int b) {
    if (b == 0) return a;
    return a % static_cast<f2c_i8>(b);
}
inline f2c_i8 mod_int(int a, f2c_i8 b) {
    if (b == 0) return a;
    return static_cast<f2c_i8>(a) % b;
}
inline f2c_r4 mod_real(f2c_r4 a, f2c_r4 b) {
    if (b == 0.0f) return a;
    return std::fmod(a, b);
}
inline f2c_r8 mod_double(f2c_r8 a, f2c_r8 b) {
    if (b == 0.0) return a;
    return std::fmod(a, b);
}

// ── MODULO(a, b) — mathematical modulo (always positive) ──────

inline f2c_i4 modulo_int(f2c_i4 a, f2c_i4 b) {
    if (b == 0) return a;
    f2c_i4 r = a % b;
    if (r != 0 && ((a < 0) != (b < 0))) r += b;
    return r;
}
inline f2c_i8 modulo_int(f2c_i8 a, f2c_i8 b) {
    if (b == 0) return a;
    f2c_i8 r = a % b;
    if (r != 0 && ((a < 0) != (b < 0))) r += b;
    return r;
}
// Mixed-width MODULO: the same pair ``mod_int`` above already serves — a
// default-kind divisor literal (int) with an 8-byte dividend, which is what
// a -i8 file writes for ``MODULO(len(r) - 1, 3)``.  Without these the call
// is AMBIGUOUS between the two exact-width overloads (measured:
// gap_dg_interface_12 at i8).
inline f2c_i8 modulo_int(f2c_i8 a, int b) {
    return modulo_int(a, static_cast<f2c_i8>(b));
}
inline f2c_i8 modulo_int(int a, f2c_i8 b) {
    return modulo_int(static_cast<f2c_i8>(a), b);
}
// REAL MODULO — the same definition as the integer one above, over
// ``fmod``: the remainder is adjusted toward the DIVISOR's sign, which is
// what distinguishes MODULO from MOD (F2018 16.9.117 vs 16.9.130).  A REAL
// MOD/MODULO had no helper at all, so the call was emitted against the
// integer ones and was AMBIGUOUS (measured: ``mod_int(4.f, 2.f)`` on
// gap_dg_mod_sign0_1).
inline f2c_r4 modulo_real(f2c_r4 a, f2c_r4 b) {
    if (b == 0.0f) return a;
    f2c_r4 r = std::fmod(a, b);
    if (r == 0.0f) {
        // An EXACT result is zero WITH THE DIVISOR'S SIGN (F2018 16.9.130:
        // the result has P's sign).  ``fmod`` answers the DIVIDEND's, so
        // ``modulo(-4., 2.)`` came out ``-0.0`` and the reference's own
        // ``SIGN(1., result)`` read it as negative (measured:
        // gap_dg_mod_sign0_1 STOP 4).  ``r == 0`` is true for both zeros, so
        // this is the branch that must state the sign.
        return std::copysign(f2c_r4(0.0f), b);
    }
    if ((r < 0.0f) != (b < 0.0f)) r += b;
    return r;
}
inline f2c_r8 modulo_double(f2c_r8 a, f2c_r8 b) {
    if (b == 0.0) return a;
    f2c_r8 r = std::fmod(a, b);
    if (r == 0.0) return std::copysign(f2c_r8(0.0), b);
    if ((r < 0.0) != (b < 0.0)) r += b;
    return r;
}

// ── NINT(x [, KIND]) — nearest integer (ties away from zero) ──

// NINT returns the DEFAULT integer kind — 8 bytes under -i8 — so the result
// type is a template parameter the generator names (`f2c::nint<f2c_i8>(x)`),
// exactly as for FLOOR/CEILING/LEN.  A fixed f2c_i4 left the caller's high
// half undefined wherever the value crosses an ABI `void*` boundary.
template<typename R = f2c_i4, typename X>
inline R nint(X a) { return static_cast<R>(a >= 0 ? a + 0.5 : a - 0.5); }
// NINT(x, KIND) — the KIND selector only chooses INTEGER(KIND); the runtime
// integer type already matches the file's default INTEGER kind, so accept
// (and ignore) the selector the way REAL(A, KIND) does.
template<typename R = f2c_i4, typename X>
inline R nint(X a, int) { return nint<R>(a); }

// ── AINT(x [, kind]) — truncation toward zero (returns real) ──

inline f2c_r4   aint_real  (f2c_r4 a)   { return std::trunc(a); }
inline f2c_r8 aint_double(f2c_r8 a) { return std::trunc(a); }

// ── ANINT(x [, kind]) — nearest integer (returns real) ────────

inline f2c_r4   anint_real  (f2c_r4 a)   { return std::round(a); }
inline f2c_r8 anint_double(f2c_r8 a) { return std::round(a); }

// ── EXPONENT(x) — the exponent part of x, as an INTEGER ───────
//
// Fortran: ``EXPONENT(X)`` returns the exponent e such that X = f * 2**e
// with 0.5 <= |f| < 1 (F2018 16.9.75).  That is exactly C's ``frexp``
// exponent, verified against gfortran for both signs and for denormal-ish
// magnitudes: EXPONENT(1.0)=1, (0.5)=0, (2.0)=2, (0.75)=0, (8.0)=4,
// (0.125)=-2, (-3.0)=2, (0.0)=0.
//
// The result kind is the DEFAULT integer (it is an INTEGER-returning
// inquiry, like LEN/NINT), so the generator names the width —
// ``f2c::exponent<f2c_i4>(x)`` — rather than the runtime fixing it.
template <typename R, typename X>
inline R exponent(X a) {
    int e = 0;
    std::frexp(static_cast<double>(a), &e);
    return static_cast<R>(e);
}

// Generic anint overloads (called by generated code via "f2c::anint")
inline f2c_r4   anint(f2c_r4 a)         { return anint_real(a); }
inline f2c_r8 anint(f2c_r8 a)       { return anint_double(a); }

// ── DPROD(x, y) — F2018 16.9.57 ──────────────────────────────────
// The DOUBLE PRECISION product of two DEFAULT REAL values.  Its whole point
// is that the multiplication happens in the WIDER type: each operand is
// converted to double PRECISION and the product is taken there, so the
// result carries the exact product of the two single-precision values
// rather than that product rounded back to single.  C++ has no helper for
// it, and the operands' own type is what the conversion reads.
inline f2c_r8 dprod(f2c_r4 x, f2c_r4 y) {
    return static_cast<f2c_r8>(x) * static_cast<f2c_r8>(y);
}

// ── NEAREST(x, s) — the representable number adjacent to x, toward s ──
//
// Fortran: NEAREST(X, S) returns the processor-dependent number closest to X
// in the direction of S (F2018 16.9.101); S must be nonzero.  That is C's
// nextafter pointed at the infinity OF S'S SIGN — NOT nextafter(x, s), which
// is wrong whenever s does not already lie beyond x (nextafter(1.0, 1.0)
// does not move, while NEAREST(1.0, 1.0) steps toward +inf).
//
// gfortran INLINES this intrinsic, so a Fortran build carries no `nearest`
// symbol; this exists because the transpiler emits a CALL to one.  Verified
// against gfortran for both precisions and both directions, at X positive,
// zero (which steps to the smallest subnormal, in S's sign) and negative
// (where "toward +inf" is "toward zero").
inline f2c_r4 nearest_real(f2c_r4 x, f2c_r4 s) {
    return std::nextafter(x, s > 0.0f
                             ? std::numeric_limits<f2c_r4>::infinity()
                             : -std::numeric_limits<f2c_r4>::infinity());
}
inline f2c_r8 nearest_double(f2c_r8 x, f2c_r8 s) {
    return std::nextafter(x, s > 0.0
                             ? std::numeric_limits<f2c_r8>::infinity()
                             : -std::numeric_limits<f2c_r8>::infinity());
}

// Generic nearest overloads (called by generated code via "f2c::nearest")
inline f2c_r4 nearest(f2c_r4 x, f2c_r4 s) { return nearest_real(x, s); }
inline f2c_r8 nearest(f2c_r8 x, f2c_r8 s) { return nearest_double(x, s); }

// ── RRSPACING(x) — the reciprocal of the relative spacing ──────
//
// Fortran: RRSPACING(X) is
// |X * RADIX(X)**(DIGITS(X) - EXPONENT(X))| (F2018 16.9.168), i.e.
// |X| * 2**(digits - e) where e is EXPONENT(X) — the ``frexp`` exponent, the
// one f2c::exponent above already reads.  The scaling by a power of two is a
// single exponent-field adjustment, so the result is exact.
//
// Verified against gfortran for both precisions and for X negative, zero,
// normal and subnormal: RRSPACING(-3.0) = 12582912 = 3 * 2**22 (digits 24,
// e 2), RRSPACING(0.0) = 0, RRSPACING(1.0) = 2**23, RRSPACING(-3.0d0) =
// 3 * 2**51.  The result kind is the ARGUMENT's, so the overload set is a
// pair on the two real widths rather than a template the caller templates.
inline f2c_r4 rrspacing(f2c_r4 x) {
    int e = 0;
    std::frexp(x, &e);
    return std::ldexp(std::fabs(x), std::numeric_limits<f2c_r4>::digits - e);
}
inline f2c_r8 rrspacing(f2c_r8 x) {
    int e = 0;
    std::frexp(x, &e);
    return std::ldexp(std::fabs(x), std::numeric_limits<f2c_r8>::digits - e);
}

// ── SPACING(x) — absolute spacing of model numbers near x ───────
//
// Fortran: SPACING(X) (F2018 16.9.180) returns b**(e - p) for normal model
// numbers when representable, clamped below to TINY(X) (exp < min_exponent - 1,
// including subnormals and X == 0).  IEEE +/-Inf returns NaN; NaN returns that
// NaN.  Non-template overloads on f2c_r4 / f2c_r8 / f2c_r16 allow common_ref<T>
// implicit conversion while preserving X's kind.
namespace detail {
template<typename T>
inline T spacing_real(T x) {
    if (std::isnan(x)) {
        return x;
    }
    if (std::isinf(x)) {
        return std::numeric_limits<T>::quiet_NaN();
    }
    if (x == T(0)) {
        return std::numeric_limits<T>::min();
    }
    int e = 0;
    std::frexp(x, &e);
    const int exp = e - std::numeric_limits<T>::digits;
    if (exp < std::numeric_limits<T>::min_exponent - 1) {
        return std::numeric_limits<T>::min();
    }
    return std::ldexp(T(1), exp);
}
} // namespace detail

inline f2c_r4 spacing(f2c_r4 x) { return detail::spacing_real(x); }
inline f2c_r8 spacing(f2c_r8 x) { return detail::spacing_real(x); }
inline f2c_r16 spacing(f2c_r16 x) { return detail::spacing_real(x); }

// ── ERFC_SCALED / SCALE / FRACTION / SET_EXPONENT ──────────────
//
// The remaining "result type and kind are the value operand's" real
// intrinsics (F2018 16.9).  Each is a thin wrapper over the C standard
// library operation that IS the Fortran definition, overloaded on the two
// real widths — the same shape as RRSPACING above, and for the same reason:
// the result kind is X's, so no ``{w}`` may appear in the table entry.
//
// ERFC_SCALED(X) = EXP(X*X)*ERFC(X) (16.9.74).  C has no helper for it, and
// the product must be evaluated at X's OWN width: gfortran answers
// 2.6650938E-01 for real(4) 1.9 and 2.6650937366167265E-01 for real(8), so
// the two widths are genuinely different computations and one shared double
// body would be a wrong answer for the narrow one.
//
// SCALE(X, I) = X*RADIX(X)**I (16.9.172) is std::scalbn exactly: RADIX is 2,
// and scalbn's power-of-two scaling is exact, with the same behaviour at
// the exponent-field ends (measured: SCALE(0.5, 1) = 1.0, and
// SCALE(FRACTION(a), EXPONENT(a)) == a for every non-zero a).
//
// FRACTION(X) is the f of X = f*2**e with 0.5 <= |f| < 1 (16.9.79), which is
// std::frexp's return value — INCLUDING its sign, which is why
// FRACTION(-2.0) = -0.5 and FRACTION(-0.0) = -0.0 (so
// SIGN(1.0, FRACTION(-0.0)) is -1, a gfortran-measured case a magnitude-only
// implementation fails).
//
// SET_EXPONENT(X, I) = X*RADIX(X)**(I-EXPONENT(X)) (16.9.176) is that same
// mantissa re-scaled to exponent I: ldexp(frexp(X), I) (measured:
// SET_EXPONENT(0.1875, 2) = 3.0, EXPONENT(0.1875) = -2).
inline f2c_r4 erfc_scaled(f2c_r4 x) {
    return static_cast<f2c_r4>(std::exp(x * x) * std::erfc(x));
}
inline f2c_r8 erfc_scaled(f2c_r8 x) {
    return std::exp(x * x) * std::erfc(x);
}
inline f2c_r4 fraction(f2c_r4 x) {
    int e = 0;
    return std::frexp(x, &e);
}
inline f2c_r8 fraction(f2c_r8 x) {
    int e = 0;
    return std::frexp(x, &e);
}
template<typename X, typename I>
inline X scale(X x, I i) {
    return std::scalbn(x, static_cast<int>(i));
}
template<typename X, typename I>
inline X set_exponent(X x, I i) {
    int e = 0;
    const X f = std::frexp(x, &e);
    return std::ldexp(f, static_cast<int>(i));
}

// ── ABS(x) — absolute value ────────────────────────────────────

inline f2c_r4    abs_real   (f2c_r4 a)    { return std::fabs(a); }
inline f2c_r8  abs_double (f2c_r8 a)  { return std::fabs(a); }
inline f2c_i4 abs_int    (f2c_i4 a)  { return std::abs(a); }
inline f2c_r4    abs_complex(const f2c_c8& z) {
    // Fortran's ABS(complex) is the modulus computed the way hypot does it:
    // the result is the true magnitude, NOT sqrt(re*re + im*im) evaluated
    // naively.  The naive form overflows the intermediate for a component
    // beyond sqrt(HUGE), turning a perfectly representable magnitude into
    // INF — measured on LAPACK's CDRVES, whose type-7 matrices have entries
    // OVFL*ULP = 1.01412048E31 and whose CGEES calls CLANGE('M',...):
    // ANRM came back INF, CLASCL then scaled by cto/INF = 0 (wiping the
    // matrix) and the unscale left 0*INF = NaN, so every test comparing W
    // against the diagonal of H failed.  gfortran prints 1.01412048E+31
    // for the same input.  std::hypot does the scaling internally.
    const double dr = static_cast<double>(z.r);
    const double di = static_cast<double>(z.i);
    const double s = dr * dr + di * di;
    if (__builtin_expect(std::isfinite(s), 1))
        return static_cast<f2c_r4>(std::sqrt(s));
    return static_cast<f2c_r4>(std::hypot(dr, di));
}
inline f2c_r8  abs_dcomplex(const f2c_c16& z) {
    const double s = z.r * z.r + z.i * z.i;
    if (__builtin_expect((s >= 1e-290 && s <= 1e290) || (z.r == 0.0 && z.i == 0.0), 1))
        return std::sqrt(s);
    return std::hypot(z.r, z.i);
}

// Generic abs overloads (called by generated code via "f2c::abs")
inline f2c_i4 abs(f2c_i4 a)    { return abs_int(a); }
inline f2c_i8 abs(f2c_i8 a)    { return a < 0 ? -a : a; }
inline f2c_r4    abs(f2c_r4 a)       { return abs_real(a); }
inline f2c_r8  abs(f2c_r8 a)     { return abs_double(a); }
inline f2c_r16 abs(f2c_r16 a)    { return std::fabs(a); }
inline f2c_r4    abs(const f2c_c8& z)  { return abs_complex(z); }
inline f2c_r8  abs(const f2c_c16& z) { return abs_dcomplex(z); }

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

inline constexpr f2c_i4 max_int(f2c_i4 a, f2c_i4 b)     { return a > b ? a : b; }
inline constexpr f2c_i8 max_int(f2c_i8 a, f2c_i8 b)     { return a > b ? a : b; }
// Mixed INT widths: an INTEGER expression combined with an integer LITERAL
// (``MAX(2*2+6, 25)``) is f2c_i8 vs int under -i8, and with only the two
// same-width overloads above that call is AMBIGUOUS — the literal converts
// equally well to f2c_i4.  This was masked while generic MAX always routed to
// max_double (a mixed pair silently promoted to double); making MAX
// type-directed exposed it (round-25 audit context, and the
// gap_char_array_decl_max_dim fixture caught it in the i8 configs).
// Widening to i8 matches Fortran's mixed-kind rule for a MAX result.
inline f2c_i8 max_int(f2c_i8 a, int b)        { return a > b ? a : b; }
inline f2c_i8 max_int(int a, f2c_i8 b)        { return a > b ? a : b; }
inline f2c_r4    max_real(f2c_r4 a, f2c_r4 b)          { return a > b ? a : b; }
inline f2c_r8  max_double(f2c_r8 a, f2c_r8 b)    { return a > b ? a : b; }
inline constexpr f2c_i4 min_int(f2c_i4 a, f2c_i4 b)     { return a < b ? a : b; }
inline constexpr f2c_i8 min_int(f2c_i8 a, f2c_i8 b)     { return a < b ? a : b; }
inline constexpr f2c_i8 min_int(f2c_i8 a, int b)        { return a < b ? a : b; }
inline constexpr f2c_i8 min_int(int a, f2c_i8 b)        { return a < b ? a : b; }
inline f2c_r4    min_real(f2c_r4 a, f2c_r4 b)          { return a < b ? a : b; }
inline f2c_r8  min_double(f2c_r8 a, f2c_r8 b)    { return a < b ? a : b; }

// Variadic 3+ arg overloads
template<typename... Args> inline f2c_i4 max_int(f2c_i4 a, f2c_i4 b, Args... rest) { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r4    max_real(f2c_r4 a, f2c_r4 b, Args... rest)      { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r8  max_double(f2c_r8 a, f2c_r8 b, Args... rest){ return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_i4 min_int(f2c_i4 a, f2c_i4 b, Args... rest) { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r4    min_real(f2c_r4 a, f2c_r4 b, Args... rest)      { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r8  min_double(f2c_r8 a, f2c_r8 b, Args... rest){ return _min_variadic(a, b, rest...); }

// ── MAX / MIN over a list that may contain ABSENT OPTIONAL arguments ──
// F2018 16.9.135 / 16.9.168: an optional dummy argument that is not present
// is IGNORED by the reduction — "the function result is as if that argument
// were not present".  There is no neutral element to substitute (MAX(-5,
// absent) is -5, not max(-5, 0)), so each operand crosses as a (present,
// value) pair and the absent ones are skipped, exactly as gfortran lowers it
// (``-fdump-tree-original``: ``if (a3 != 0B) M.0 = MAX_EXPR <*a3, M.0>``).
// The first PRESENT operand initializes the result, so a trailing absent
// argument cannot leak a default value in.
template<typename T>
inline T max_optional(std::initializer_list<std::pair<bool, T>> terms) {
    bool first = true;
    T result{};
    for (const auto& t : terms) {
        if (!t.first) continue;
        if (first) { result = t.second; first = false; }
        else if (t.second > result) { result = t.second; }
    }
    return result;
}
template<typename T>
inline T min_optional(std::initializer_list<std::pair<bool, T>> terms) {
    bool first = true;
    T result{};
    for (const auto& t : terms) {
        if (!t.first) continue;
        if (first) { result = t.second; first = false; }
        else if (t.second < result) { result = t.second; }
    }
    return result;
}

// ── MAX0, MIN0, MAX1, MIN1 etc. (F77 type-specific variants) ──
// MAX0(i,j,...) = MAX of integers, returns integer
// AMAX0(a,b,...) = MAX of reals, returns real
// MAX1(a,b,...) = MAX of reals, returns integer (truncated)
// AMAX1(a,b,...) = MAX of reals, returns real (same as AMAX0)

inline f2c_i4 max0(f2c_i4 a, f2c_i4 b)  { return a > b ? a : b; }
inline f2c_i8 max0(f2c_i8 a, f2c_i8 b)  { return a > b ? a : b; }
inline f2c_i4 min0(f2c_i4 a, f2c_i4 b)  { return a < b ? a : b; }
inline f2c_i8 min0(f2c_i8 a, f2c_i8 b)  { return a < b ? a : b; }
inline f2c_r4    amax0(f2c_r4 a, f2c_r4 b)       { return a > b ? a : b; }
inline f2c_r4    amin0(f2c_r4 a, f2c_r4 b)       { return a < b ? a : b; }
inline f2c_r4    amax1(f2c_r4 a, f2c_r4 b)       { return a > b ? a : b; }
inline f2c_r4    amin1(f2c_r4 a, f2c_r4 b)       { return a < b ? a : b; }
inline f2c_i4 max1(f2c_r4 a, f2c_r4 b)        { return (f2c_i4)(a > b ? a : b); }
inline f2c_i4 min1(f2c_r4 a, f2c_r4 b)        { return (f2c_i4)(a < b ? a : b); }
inline f2c_r8  dmax1(f2c_r8 a, f2c_r8 b)   { return a > b ? a : b; }
inline f2c_r8  dmin1(f2c_r8 a, f2c_r8 b)   { return a < b ? a : b; }

// Variadic 3+ arg overloads for F77 variants
template<typename... Args> inline f2c_i4 max0(f2c_i4 a, f2c_i4 b, Args... rest) { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_i4 min0(f2c_i4 a, f2c_i4 b, Args... rest) { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r4    amax0(f2c_r4 a, f2c_r4 b, Args... rest)      { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r4    amin0(f2c_r4 a, f2c_r4 b, Args... rest)      { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r4    amax1(f2c_r4 a, f2c_r4 b, Args... rest)      { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r4    amin1(f2c_r4 a, f2c_r4 b, Args... rest)      { return _min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_i4 max1(f2c_r4 a, f2c_r4 b, Args... rest)       { return (f2c_i4)_max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_i4 min1(f2c_r4 a, f2c_r4 b, Args... rest)       { return (f2c_i4)_min_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r8  dmax1(f2c_r8 a, f2c_r8 b, Args... rest)  { return _max_variadic(a, b, rest...); }
template<typename... Args> inline f2c_r8  dmin1(f2c_r8 a, f2c_r8 b, Args... rest)  { return _min_variadic(a, b, rest...); }

// ── DBLE(x) — convert to double precision ──────────────────────

// Overloaded dispatcher covering all Fortran argument types
inline f2c_r8 dble(f2c_r4 a)                { return static_cast<f2c_r8>(a); }
inline f2c_r8 dble(f2c_i4 a)             { return static_cast<f2c_r8>(a); }
inline f2c_r8 dble(f2c_i8 a)             { return static_cast<f2c_r8>(a); }
inline f2c_r8 dble(const f2c_c8& z)      { return z.r; }
inline f2c_r8 dble(const f2c_c16& z)     { return z.r; }
// DBLE on an already-double value is a no-op (valid Fortran).
// Only provided when f2c_r4 is NOT double (default mode), otherwise
// double → f2c_r4 (=double) and double → f2c_i4 are equally
// viable conversions causing ambiguous overload.
inline f2c_r8 dble(f2c_r8 a)              { return a; }

// Separate non-overloaded variants (used by generated code when function name is known)
inline f2c_r8 dble_real(f2c_r4 a)       { return static_cast<f2c_r8>(a); }
inline f2c_r8 dble_int(f2c_i4 a)      { return static_cast<f2c_r8>(a); }
inline f2c_r8 dble_complex(const f2c_c8& z) { return static_cast<f2c_r8>(z.r); }

// ── CMPLX / DCMPLX — construct complex ─────────────────────────

inline f2c_c8  cmplx_real(f2c_r4 r, f2c_r4 i = 0)  { return {static_cast<f2c_r4>(r), static_cast<f2c_r4>(i)}; }
inline f2c_c8  cmplx_float(f2c_r4 r, f2c_r4 i = 0) { return {static_cast<f2c_r4>(r), static_cast<f2c_r4>(i)}; }
inline f2c_c16 dcmplx(f2c_r8 r, f2c_r8 i = 0)  { return {r, i}; }
inline f2c_c16 cmplx_double(f2c_r8 r, f2c_r8 i = 0) { return {r, i}; }

// ``CMPLX`` is mapped unconditionally to this family (src/intrinsics.py
// FORTRAN_INTRINSIC_TO_C), so it must cover EVERY argument shape the
// generated code can hand it — the single-argument forms are overloads of
// one name, not separate entries.  Each form here is an EXACT match, so none
// of them is ambiguous with another (a fix that relied on an implicit
// c8 -> c16 conversion would have made ``cmplx_float(c8)`` ambiguous).
//
// WITHOUT the c16 case the downcast silently dropped the imaginary part:
// ``ZLAG2C``'s ``SA(I,J) = CMPLX(A(I,J))`` called the two-float constructor
// with one argument, taking its ``i = 0`` default.  ``SA`` then held a real
// matrix, ``CPOTRF``/``CPOTRS`` solved the wrong system, and ``ZCPOSV``'s
// single-precision refinement never met its stopping test — ``ITER`` came
// back -31 ("30 iterations, no convergence") where the reference returns 1,
// so ``ZDRVAB`` walked the "no solution computed" branch and every residual
// check read garbage (`test(1) = 0.90072E+16` = 2/EPS).  Only COMPLEX16 was
// affected: the real-precision twin ``DLAG2S`` has no imaginary part to lose,
// which is why ``dstest`` passes while ``zctest`` failed.
inline f2c_c8  cmplx_float(const f2c_c8& z)  { return z; }
inline f2c_c8  cmplx_float(const f2c_c16& z) {
    return {static_cast<f2c_r4>(z.r), static_cast<f2c_r4>(z.i)};
}
inline f2c_c16 cmplx_double(const f2c_c8& z) {
    return {static_cast<f2c_r8>(z.r), static_cast<f2c_r8>(z.i)};
}
inline f2c_c16 cmplx_double(const f2c_c16& z) { return z; }
inline f2c_c16 dcmplx(const f2c_c8& z) {
    return {static_cast<f2c_r8>(z.r), static_cast<f2c_r8>(z.i)};
}
inline f2c_c16 dcmplx(const f2c_c16& z) { return z; }

// ── CONJG — complex conjugate ──────────────────────────────────

inline f2c_c8  conjg(const f2c_c8& z)   { return {z.r, -z.i}; }
inline f2c_c16 conjg(const f2c_c16& z)  { return {z.r, -z.i}; }
inline f2c_c16 dconjg(const f2c_c16& z) { return {z.r, -z.i}; }

// ── AIMAG — imaginary part ─────────────────────────────────────

inline f2c_r4   aimag(const f2c_c8& z)  { return z.i; }
inline f2c_r8 aimag(const f2c_c16& z) { return z.i; }
inline f2c_r8 dimag(const f2c_c16& z) { return z.i; }

// ── REAL — extract real part (generic, for complex→real) ──────
// Covers all Fortran REAL() use cases: scalar conversion and complex real-part extraction.

inline f2c_r4   real(f2c_r4 a)              { return a; }
inline f2c_r8 real(f2c_r8 a)            { return a; }
inline f2c_r4    real(f2c_i4 a)          { return static_cast<f2c_r4>(a); }
// The default REAL conversion of the 8-byte INTEGER.  Without it, an
// f2c_i8 argument is ambiguous: f2c_i4 and f2c_r4 are equally-ranked
// conversions from a 64-bit integer.
inline f2c_r8 real(f2c_i8 a)            { return static_cast<f2c_r8>(a); }
inline f2c_r4   real(const f2c_c8& z)    { return z.r; }
inline f2c_r8 real(const f2c_c16& z)   { return z.r; }
template<typename T, std::enable_if_t<is_scalar_ptr<T>::value, int> = 0>
inline auto real(const T& p) -> decltype(real(*p.ptr_)) { return real(*p.ptr_); }

// REAL(A, KIND) — the two-argument form selects the result KIND
// (F2018 16.9.163).  The KIND value is a compile-time selector, not a
// runtime operand, so it is ignored: the generated file has exactly one
// default real width, and a caller needing the other names the type.
// LAPACK's `real(radix(0._wp),wp)` is this form, and without the overload
// the whole PARAMETER that contains it failed to compile.
//
// The KIND parameter is a template so it binds the argument exactly: a
// plain `int` left `real(x, f2c_i8_kind)` ambiguous between this overload
// and the one-argument forms under ISO rules (the KIND value is usually an
// INTEGER(KIND=4/8) expression, not a literal 4).
template<typename A, typename K>
inline f2c_r4 real(A a, K) { return real(a); }

inline f2c_r4   real_complex(const f2c_c8& z)  { return z.r; }
inline f2c_r8 dreal(const f2c_c8& z)         { return z.r; }
inline f2c_r8 dreal(const f2c_c16& z)        { return z.r; }

// ── CEILING / FLOOR — integer-returning ───────────────────────

// CEILING returns the DEFAULT integer kind, like FLOOR — see its note.
template<typename R, typename X>
inline R ceiling(X x) { return static_cast<R>(std::ceil(static_cast<double>(x))); }

// gfortran's FLOOR emits truncation (cvttsd2si) followed by a decrement
// when the comparison "x < (double)t" is taken; comisd reports unordered
// operands (NaN, -inf) with CF set, so INT_MIN - 1 wraps to INT_MAX.
// Replicating that instruction sequence matches gfortran's non-finite
// results exactly (FLOOR(NaN) = FLOOR(-inf) = INT_MAX, FLOOR(+inf) =
// INT_MIN) instead of the hardware integer-indefinite (INT_MIN) that the
// plain cast yields.  `!(x >= t)` is the C++ spelling of that unordered
// comparison (`x < t` alone is false for NaN).  ifort leaves every
// non-finite input at INT_MIN — exactly what the #else branch produces.
// FLOOR returns the DEFAULT integer kind — 8 bytes under -i8 — so the
// result width must follow the caller's INTEGER, not a fixed f2c_i4.  The
// gfortran branch stays as written (a NaN's cast lands on the largest
// integer, and `!(x >= t)` detects the overshoot); the template only moves
// it to the right width, and `R` is that width.
template<typename R, typename X>
inline R floor(X x) {
#ifdef F2C_COMPILER_GFORTRAN
    R t = static_cast<R>(x);
    if (!(x >= static_cast<X>(t)))
        t = static_cast<R>(static_cast<typename std::make_unsigned<R>::type>(t) - 1);
    return t;
#else
    return static_cast<R>(std::floor(static_cast<double>(x)));
#endif
}

// ── EXP / LOG / LOG10 / SQRT — type-overloaded ─────────────────
// (Thin wrappers — C standard library already provides these,
//  but explicit wrappers help with type deduction in generated code)

inline f2c_r4   exp_real  (f2c_r4 a)   { return std::exp(a); }
inline f2c_r8 exp_double(f2c_r8 a) { return std::exp(a); }

inline f2c_r4   log_real  (f2c_r4 a)   { return std::log(a); }
inline f2c_r8 log_double(f2c_r8 a) { return std::log(a); }

inline f2c_r4   log10_real  (f2c_r4 a)   { return std::log10(a); }
inline f2c_r8 log10_double(f2c_r8 a) { return std::log10(a); }

inline f2c_r4   sqrt_real  (f2c_r4 a)   { return std::sqrt(a); }
inline f2c_r8 sqrt_double(f2c_r8 a) { return std::sqrt(a); }

// ── Trigonometry ───────────────────────────────────────────────

inline f2c_r4   sin_real  (f2c_r4 a)   { return std::sin(a); }
inline f2c_r8 sin_double(f2c_r8 a) { return std::sin(a); }
inline f2c_r4   cos_real  (f2c_r4 a)   { return std::cos(a); }
inline f2c_r8 cos_double(f2c_r8 a) { return std::cos(a); }
inline f2c_r4   tan_real  (f2c_r4 a)   { return std::tan(a); }
inline f2c_r8 tan_double(f2c_r8 a) { return std::tan(a); }

inline f2c_r4   asin_real  (f2c_r4 a)   { return std::asin(a); }
inline f2c_r8 asin_double(f2c_r8 a) { return std::asin(a); }
inline f2c_r4   acos_real  (f2c_r4 a)   { return std::acos(a); }
inline f2c_r8 acos_double(f2c_r8 a) { return std::acos(a); }

inline f2c_r4   atan_real  (f2c_r4 a)   { return std::atan(a); }
inline f2c_r8 atan_double(f2c_r8 a) { return std::atan(a); }
inline f2c_r4   atan2_real (f2c_r4 y, f2c_r4 x)   { return std::atan2(y, x); }
inline f2c_r8 atan2_double(f2c_r8 y, f2c_r8 x) { return std::atan2(y, x); }

// Generic atan2 overloads (called by generated code via "f2c::atan2").
// Fortran generic ATAN2(REAL(k) Y, REAL(k) X) -> REAL(k): the result kind
// follows the argument kind, so the overload set dispatches to the specific
// version instead of truncating double arguments to float (gap_atan2_real8
// _precision).  Same pattern as the f2c::abs / f2c::anint overload sets.
inline f2c_r4   atan2(f2c_r4 y, f2c_r4 x)   { return atan2_real(y, x); }
inline f2c_r8 atan2(f2c_r8 y, f2c_r8 x) { return atan2_double(y, x); }

inline f2c_r4   sinh_real  (f2c_r4 a)   { return std::sinh(a); }
inline f2c_r8 sinh_double(f2c_r8 a) { return std::sinh(a); }
inline f2c_r4   cosh_real  (f2c_r4 a)   { return std::cosh(a); }
inline f2c_r8 cosh_double(f2c_r8 a) { return std::cosh(a); }
inline f2c_r4   tanh_real  (f2c_r4 a)   { return std::tanh(a); }
inline f2c_r8 tanh_double(f2c_r8 a) { return std::tanh(a); }

// ── Complex hyperbolic (COSH, SINH, TANH) ───────────────────────
// Generic f2c::cosh, f2c::sinh, f2c::tanh dispatch for real/double/complex.

inline f2c_c8 ccosh(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::cosh(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 ccosh(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::cosh(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 csinh(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::sinh(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 csinh(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::sinh(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 ctanh(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::tanh(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 ctanh(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::tanh(cz);
    return {r.real(), r.imag()};
}

inline f2c_r4    cosh(f2c_r4 a)             { return std::cosh(a); }
inline f2c_r8  cosh(f2c_r8 a)           { return std::cosh(a); }
inline f2c_c8 cosh(const f2c_c8& z)   { return ccosh(z); }
inline f2c_c16 cosh(const f2c_c16& z) { return ccosh(z); }

inline f2c_r4    sinh(f2c_r4 a)             { return std::sinh(a); }
inline f2c_r8  sinh(f2c_r8 a)           { return std::sinh(a); }
inline f2c_c8 sinh(const f2c_c8& z)   { return csinh(z); }
inline f2c_c16 sinh(const f2c_c16& z) { return csinh(z); }

inline f2c_r4    tanh(f2c_r4 a)             { return std::tanh(a); }
inline f2c_r8  tanh(f2c_r8 a)           { return std::tanh(a); }
inline f2c_c8 tanh(const f2c_c8& z)   { return ctanh(z); }
inline f2c_c16 tanh(const f2c_c16& z) { return ctanh(z); }

// ── FLOAT / IFIX / IDINT / SNGL / REAL / INT etc. (F77) ───────
// These are type conversion intrinsics with specific names.

inline f2c_r4    float_int(f2c_i4 i)   { return static_cast<f2c_r4>(i); }
inline f2c_r8    float_int(f2c_i8 i)   { return static_cast<f2c_r8>(i); }
template<typename R = f2c_i4>
inline R ifix(f2c_r4 a) { return static_cast<R>(a); }
template<typename R = f2c_i4>
inline R idint(f2c_r8 a) { return static_cast<R>(a); }
inline f2c_r4    sngl(f2c_r8 a)          { return static_cast<f2c_r4>(a); }
template<typename R = f2c_i4>
inline R int_real(f2c_r4 a) { return static_cast<R>(a); }
template<typename R = f2c_i4>
inline R int_double(f2c_r8 a) { return static_cast<R>(a); }

// ── Complex math (CEXP, CCOS, CSIN, CLOG, CSQRT) ────────────
// These use std::complex<double> for the actual math, then convert back.
// With -r8, f2c_c8 and f2c_c16 both use double components.

inline f2c_c8 cexp(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::exp(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}

// cexp(f2c_r4): Handle when complex*float chain degenerates to float
// via implicit f2c_c8→f2c_r4 conversion. Without this overload,
// cexp(f2c_r4) is ambiguous between f2c_c8 and f2c_c16.
inline f2c_c8 cexp(f2c_r4 z) {
    return cexp(f2c_c8{z, 0.0f});
}

inline f2c_c16 cexp(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::exp(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 ccos(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::cos(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 ccos(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::cos(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 csin(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::sin(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 csin(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::sin(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 ctan(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::tan(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 ctan(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::tan(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 clog10(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::log10(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 clog10(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::log10(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 clog(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::log(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 clog(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::log(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 csqrt(f2c_c8 z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::sqrt(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 csqrt(f2c_c16 z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::sqrt(cz);
    return {r.real(), r.imag()};
}

// ── Complex inverse (hyperbolic) trigonometrics ────────────────
//
// ASIN/ACOS/ATAN/ASINH/ACOSH/ATANH are generic over their argument, so a
// COMPLEX argument takes the complex branch of the standard's definition.
// These wrap std::complex exactly as ccos/cexp/csqrt above do, and the
// type-directed table routes a complex operand here.
//
// They are not decoration: ``f2c_c8`` is ``struct { f2c_r4 r, i; }`` and
// converts IMPLICITLY to ``f2c_r4`` (common.h ``operator f2c_r4()``), so the
// flat ``std::asin``/``std::acosh`` entry on a complex argument does NOT
// fail to compile — it silently answers the REAL-part result through that
// conversion.  ASIN((1,2)) is (0.427079,1.119770); the flat spelling gives
// ASIN(1) = 1.570796.
inline f2c_c8 casin(const f2c_c8& z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::asin(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 casin(const f2c_c16& z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::asin(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 cacos(const f2c_c8& z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::acos(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 cacos(const f2c_c16& z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::acos(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 catan(const f2c_c8& z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::atan(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 catan(const f2c_c16& z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::atan(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 casinh(const f2c_c8& z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::asinh(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 casinh(const f2c_c16& z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::asinh(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 cacosh(const f2c_c8& z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::acosh(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 cacosh(const f2c_c16& z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::acosh(cz);
    return {r.real(), r.imag()};
}
inline f2c_c8 catanh(const f2c_c8& z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::atanh(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}
inline f2c_c16 catanh(const f2c_c16& z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::atanh(cz);
    return {r.real(), r.imag()};
}

// ── ASSOCIATED — Fortran pointer/allocatable association check ──
// Returns .TRUE. if the vector (representing an allocated pointer) is non-empty.
template<typename T>
inline f2c_l4 associated(const std::vector<T>& v) {
    return f2c_l4(!v.empty() ? F2C_LOGICAL_TRUE_4 : 0);
}

// Associated for ptr_array (F90 POINTER array).
//
// The pointer's own ASSOCIATION STATUS answers it, not its element pointer:
// a pointer bound to a zero-SIZED target is associated (F2018 16.9.160 p1)
// and has no element address at all (gap_dg_associated_5's
// ``ptr => ILA1`` with ILA1(2,4:3), gap_dg_associated_2's ``a(2,0,2)``).
template<typename T, int Rank>
inline f2c_l4 associated(const f2c::ptr_array<T, Rank>& p) {
    return f2c_l4(p.assoc_ ? F2C_LOGICAL_TRUE_4 : 0);
}

// Does a pointer's association denote a ZERO-SIZED object?
//
// F2018 16.9.160 case (ii): with TARGET present the answer is FALSE when the
// pointer's target is zero-sized, and the size of a CHARACTER object counts
// its element LENGTH — ``character(len=0), pointer :: a(:)`` designates two
// elements of no bytes each and is zero-sized just as ``integer a(0)`` is.
// Measured on gfortran 15.2: ``associated(b)`` is .TRUE. and
// ``associated(b,a)`` is .FALSE. for both shapes (gap_dg_associated_2).
//
// An element type with no runtime length answers 1, so only the containers
// whose length is a run-time property (the CHARACTER ones) can report zero.
//: The ELEMENT WIDTH a pointer array's target has, for the zero-size test
//: above.  A run-time-length CHARACTER array spells its elements
//: ``fstring<0>`` — the zero-width marker — so asking an ELEMENT for its
//: ``len()`` answered 0 for a perfectly ordinary ``character(len=1)`` array
//: and made ``ASSOCIATED(b, a)`` false whenever the target was present
//: (measured: gap_dg_associated_2's ``test3``, STOP 7 at n=1).
//:
//: The container records the width itself (``elem_len()`` — set once from the
//: declaration's length expression, F2018 7.4.4.2), and that is what this
//: reads; a container without one answers 1, so only a CHARACTER array whose
//: recorded width really is zero reports zero-sized.
template<typename T, typename = void>
struct _ptr_elem_len {
    static std::size_t get(const T&) { return 1; }
};
template<typename T>
struct _ptr_elem_len<T, std::void_t<decltype(std::declval<const T&>().len())>> {
    static std::size_t get(const T& e) {
        return static_cast<std::size_t>(e.len());
    }
};

//: Does the pointer array *P* itself state a runtime element width?  Read
//: through ``void_t`` so a non-CHARACTER ``ptr_array`` (no ``elem_len``)
//: keeps the generic answer instead of failing to compile.
template<typename P, typename = void>
struct _ptr_states_elem_len : std::false_type {};
template<typename P>
struct _ptr_states_elem_len<P, std::void_t<decltype(
    std::declval<const P&>().elem_len())>> : std::true_type {};

template<typename T, int Rank>
inline bool _ptr_zero_sized(const f2c::ptr_array<T, Rank>& p) {
    if (p.size() == 0) return true;
    if constexpr (_ptr_states_elem_len<f2c::ptr_array<T, Rank>>::value) {
        // The CONTAINER's recorded width is the authority where it states one.
        return p.elem_len() == 0;
    }
    return _ptr_elem_len<T>::get(p.flat_elem(0)) == 0;
}

// Structural shape & stride probes for F2018 16.9.16 ASSOCIATED(POINTER, TARGET).
// Kept local to intrinsics.h because array_v2.h (and array_traits specializations)
// are included after this header.
template<typename A, typename = void> struct _assoc_has_section_rank : std::false_type {};
template<typename A> struct _assoc_has_section_rank<A, std::void_t<decltype(std::declval<const A&>().section_rank())>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_assoc_rank : std::false_type {};
template<typename A> struct _assoc_has_assoc_rank<A, std::void_t<decltype(std::declval<const A&>().assoc_rank())>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_rank_fn : std::false_type {};
template<typename A> struct _assoc_has_rank_fn<A, std::void_t<decltype(std::declval<const A&>().rank())>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_static_rank : std::false_type {};
template<typename A> struct _assoc_has_static_rank<A, std::void_t<decltype(A::_f2c_rank)>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_size_fn : std::false_type {};
template<typename A> struct _assoc_has_size_fn<A, std::void_t<decltype(std::declval<const A&>().size())>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_section_extent : std::false_type {};
template<typename A> struct _assoc_has_section_extent<A, std::void_t<decltype(std::declval<const A&>().section_extent(1))>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_assoc_extent : std::false_type {};
template<typename A> struct _assoc_has_assoc_extent<A, std::void_t<decltype(std::declval<const A&>().assoc_extent(0))>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_extent_fn : std::false_type {};
template<typename A> struct _assoc_has_extent_fn<A, std::void_t<decltype(std::declval<const A&>().extent(0))>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_elem_stride_dim : std::false_type {};
template<typename A> struct _assoc_has_elem_stride_dim<A, std::void_t<decltype(std::declval<const A&>().elem_stride(0))>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_section_step : std::false_type {};
template<typename A> struct _assoc_has_section_step<A, std::void_t<decltype(std::declval<const A&>().section_step(1))>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_assoc_step : std::false_type {};
template<typename A> struct _assoc_has_assoc_step<A, std::void_t<decltype(std::declval<const A&>().assoc_step(0))>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_stride_elems : std::false_type {};
template<typename A> struct _assoc_has_stride_elems<A, std::void_t<decltype(std::declval<const A&>()._stride_elems(0))>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_elem_step : std::false_type {};
template<typename A> struct _assoc_has_elem_step<A, std::void_t<decltype(std::declval<const A&>().elem_step())>> : std::true_type {};
template<typename A, typename = void> struct _assoc_has_stride_field : std::false_type {};
template<typename A> struct _assoc_has_stride_field<A, std::void_t<decltype(std::declval<const A&>()._stride)>> : std::true_type {};

template<typename A>
inline int _assoc_target_rank(const A& t) {
    using D = std::decay_t<A>;
    if constexpr (_assoc_has_section_rank<D>::value) {
        const int r = static_cast<int>(t.section_rank());
        return r > 0 ? r : 0;
    } else if constexpr (_assoc_has_assoc_rank<D>::value) {
        return static_cast<int>(t.assoc_rank());
    } else if constexpr (_assoc_has_rank_fn<D>::value) {
        return static_cast<int>(t.rank());
    } else if constexpr (_assoc_has_static_rank<D>::value) {
        if constexpr (D::_f2c_rank > 0) return static_cast<int>(D::_f2c_rank);
        else return 0;
    } else if constexpr (_assoc_has_size_fn<D>::value) {
        return 1;
    } else {
        (void)t;
        return 0;
    }
}

template<typename A>
inline ptrdiff_t _assoc_target_extent(const A& t, int k) {
    using D = std::decay_t<A>;
    if constexpr (_assoc_has_section_extent<D>::value) {
        return static_cast<ptrdiff_t>(t.section_extent(k + 1));
    } else if constexpr (_assoc_has_assoc_extent<D>::value) {
        return static_cast<ptrdiff_t>(t.assoc_extent(k));
    } else if constexpr (_assoc_has_extent_fn<D>::value) {
        return static_cast<ptrdiff_t>(t.extent(k));
    } else if constexpr (_assoc_has_size_fn<D>::value) {
        return k == 0 ? static_cast<ptrdiff_t>(t.size()) : 0;
    } else {
        (void)t; (void)k;
        return -1;
    }
}

template<typename A>
inline ptrdiff_t _assoc_target_stride(const A& t, int k) {
    using D = std::decay_t<A>;
    if constexpr (_assoc_has_elem_stride_dim<D>::value) {
        return static_cast<ptrdiff_t>(t.elem_stride(k));
    } else if constexpr (_assoc_has_section_step<D>::value) {
        return static_cast<ptrdiff_t>(t.section_step(k + 1));
    } else if constexpr (_assoc_has_assoc_step<D>::value) {
        return static_cast<ptrdiff_t>(t.assoc_step(k));
    } else if constexpr (_assoc_has_stride_elems<D>::value) {
        return static_cast<ptrdiff_t>(t._stride_elems(k));
    } else if constexpr (_assoc_has_stride_field<D>::value) {
        return k == 0 ? static_cast<ptrdiff_t>(t._stride) : 0;
    } else {
        ptrdiff_t run = 1;
        for (int d = 0; d < k; ++d) {
            const ptrdiff_t e = _assoc_target_extent(t, d);
            if (e <= 0) return 0;
            run *= e;
        }
        if constexpr (_assoc_has_elem_step<D>::value) {
            return run * static_cast<ptrdiff_t>(t.elem_step());
        } else {
            return run;
        }
    }
}

template<typename A, typename = void> struct _assoc_has_is_associated : std::false_type {};
template<typename A> struct _assoc_has_is_associated<A, std::void_t<decltype(std::declval<const A&>().is_associated())>> : std::true_type {};

template<typename A>
inline bool _assoc_target_associated(const A& t) {
    if constexpr (_assoc_has_is_associated<std::decay_t<A>>::value) {
        return t.is_associated();
    } else {
        (void)t;
        return true;
    }
}

template<typename Ptr, typename A>
inline bool _ptr_assoc_matches_shape_and_stride(const Ptr& p, const A& target) {
    const int pr = p.rank();
    const int tr = _assoc_target_rank(target);
    if (tr <= 0) return true;
    if (pr != tr) return false;
    if constexpr (_assoc_has_size_fn<std::decay_t<A>>::value) {
        if (static_cast<std::size_t>(p.size()) != static_cast<std::size_t>(target.size())) return false;
    }
    for (int k = 0; k < pr; ++k) {
        const ptrdiff_t pe = static_cast<ptrdiff_t>(p.extent(k));
        const ptrdiff_t te = _assoc_target_extent(target, k);
        if (te < 0) return false;
        if (pe != te) return false;
#if !defined(F2C_ABI_IFORT)
        if (pe > 1) {
            if (p.elem_stride(k) != _assoc_target_stride(target, k))
                return false;
        }
#endif
    }
    return true;
}

// ASSOCIATED(P, TARGET) with both operands a POINTER ARRAY — the same rule the
// scalar descriptor's two-argument form states (16.9.160 allows a pointer
// object as TARGET).  A pointer array's target is the buffer it designates, so
// the answer compares those, not the wrappers' own addresses.  Measured:
// ``associated(a, a)`` on a ``ptr_array`` had no candidate at all
// (gap_dg_associated_2) — the one-argument overload cannot take two operands
// and the scalar-descriptor pair does not accept a ptr_array.
template<typename T, int R1, int R2>
inline f2c_l4 associated(const f2c::ptr_array<T, R1>& p,
                         const f2c::ptr_array<T, R2>& target) {
    // TARGET present: a zero-sized target answers FALSE (16.9.160 case ii)
    // even when both pointers designate the same — empty — object.
    if (_ptr_zero_sized(p) || _ptr_zero_sized(target)) return f2c_l4(0);
    if (!(p.assoc_ && target.assoc_ && p.data() == target.data()))
        return f2c_l4(0);
    return f2c_l4(_ptr_assoc_matches_shape_and_stride(p, target)
                      ? F2C_LOGICAL_TRUE_4 : 0);
}

// The element pointer of an array-shaped object: ``first_elem()`` where the
// type offers one (a SECTION — its first element in array element order,
// which a strided section has even though it has no contiguous buffer),
// ``data()`` for the containers and views, ``base()`` for the native
// descriptor (whose ``data`` member is the compiler's FIELD, not an
// accessor — the one place this runtime spells the element pointer
// differently).
//
// ``first_elem()`` comes FIRST because the question below is IDENTITY: which
// storage does this designator start at?  ``data()`` answers a different
// question — "is this a buffer the element-reading intrinsics may walk?" — and
// asserts for a strided section rather than answering it.
template<typename A, typename = void>
struct _array_elems {
    template<typename B, typename = void>
    struct pick { static const void* get(const B& b) { return b.data(); } };
    template<typename B>
    struct pick<B, std::void_t<decltype(std::declval<const B&>().first_elem())>> {
        static const void* get(const B& b) { return b.first_elem(); }
    };
    static const void* get(const A& a) { return pick<A>::get(a); }
};
template<typename A>
struct _array_elems<A, std::void_t<decltype(std::declval<const A&>().base())>> {
    static const void* get(const A& a) { return a.base(); }
};

// ASSOCIATED(P, TARGET) where the TARGET is an ordinary ARRAY rather than a
// pointer object — ``associated(p, arr)`` / ``associated(p, arr(1:n))``.
// F2018 16.9.160 admits any object a pointer assignment could designate, and
// the answer compares the DESIGNEES: the pointer's target buffer against the
// array's first element.  Constrained on the array-shape contract (one of the
// two element-pointer spellings), so a container, a native descriptor view
// and a section all answer through one rule; the pointer-array,pointer-array
// overload above keeps its own (more specialized) candidate.
template<typename T, int Rank, typename A,
         typename = decltype(_array_elems<A>::get(std::declval<const A&>()))>
inline f2c_l4 associated(const f2c::ptr_array<T, Rank>& p, const A& target) {
    // Compared as const void*: the TARGET may be a temporary (a section's
    // materialization), whose pointer spelling is the const one — and the
    // question here is identity of the designated object, not writability.
    // TARGET present: a ZERO-SIZED pointer target answers FALSE even when
    // the addresses agree — 16.9.160 case (ii), the same rule the
    // pointer-array pair above applies (measured:
    // gap_dg_associated_5's ``ptr => ILA1`` with ILA1(2, 4:3)).
    if (_ptr_zero_sized(p)) return f2c_l4(0);
    if (!_assoc_target_associated(target)) return f2c_l4(0);
    const void* pt = p.data();
    const void* tt = _array_elems<A>::get(target);
    if (!(p.assoc_ && pt == tt)) return f2c_l4(0);
    return f2c_l4(_ptr_assoc_matches_shape_and_stride(p, target)
                      ? F2C_LOGICAL_TRUE_4 : 0);
}

// Associated for scalar pointers (f2c_r4*, f2c_i4*, etc.)
template<typename T>
inline f2c_l4 associated(T* ptr) {
    return f2c_l4(ptr != nullptr ? F2C_LOGICAL_TRUE_4 : 0);
}
// Associated with target comparison for scalar pointers
template<typename T>
inline f2c_l4 associated(T* ptr, T& target) {
    return f2c_l4(ptr == &target ? F2C_LOGICAL_TRUE_4 : 0);
}

// ASSOCIATED(P, T) where BOTH operands are CODE ADDRESSES — a procedure
// pointer and a procedure as the TARGET (F2018 16.9.160: the target may be
// "a procedure ... allowable as the target in a pointer assignment
// statement").  The ABI models a code address as the opaque ``void*``
// (``procedure_designator_cpp_type``), and two such values have no object to
// compare addresses OF, so the question is whether they name the same
// procedure.  Without this overload the pair matched the scalar-pointer
// template above — which wants an lvalue target to take the address of —
// and the reference's rvalue code address had no candidate at all
// (measured: gap_dg_proc_ptr_36's ``associated(pp, sub2)``).
inline f2c_l4 associated(void* p, void* target) {
    return f2c_l4(p != nullptr && p == target ? F2C_LOGICAL_TRUE_4 : 0);
}

// Associated for F90 scalar_ptr (scalar POINTER)
template<typename T>
inline f2c_l4 associated(const f2c::scalar_ptr<T>& p) {
    return f2c_l4(p.data() != nullptr ? F2C_LOGICAL_TRUE_4 : 0);
}
// Associated with target comparison for scalar_ptr
template<typename T>
inline f2c_l4 associated(const f2c::scalar_ptr<T>& p, T& target) {
    return f2c_l4(p.data() == &target ? F2C_LOGICAL_TRUE_4 : 0);
}
// Associated with target comparison for scalar_ptr, where the TARGET is
// itself a scalar pointer object: ``associated(p, q)`` with both operands
// POINTER.  F2018 16.9.160 allows it — the TARGET must be "allowable as the
// data-target ... in a pointer assignment statement", and a pointer object
// is (10.2.2) — so the intrinsic's second argument ranges over pointers and
// non-pointers alike, and BOTH need an overload because the two have
// different C++ representations.  The comparison is on the descriptors'
// TARGETS, never on their own addresses: a pointer is associated with
// another's target when both designate the same object.  A disassociated
// operand is associated with nothing, so ``p`` holding a target is part of
// the answer rather than a redundant guard — it is what makes
// ``associated(null_p, null_q)`` FALSE, which is what gfortran reports.
template<typename T>
inline f2c_l4 associated(const f2c::scalar_ptr<T>& p,
                         const f2c::scalar_ptr<T>& target) {
    return f2c_l4(p.data() != nullptr && p.data() == target.data()
                      ? F2C_LOGICAL_TRUE_4 : 0);
}

// Allocated for scalar_ptr — the scalar descriptor's ALLOCATED.  The
// state is the descriptor's own (``allocated(e)`` is TRUE exactly while
// the descriptor holds storage, whether the attribute that produced it
// was ALLOCATABLE or POINTER), which is the same test ``associated``
// makes: both ask whether the pointee exists.  They are two names for
// one state because the two Fortran intrinsics ask one question.
template<typename T>
inline f2c_l4 allocated(const f2c::scalar_ptr<T>& p) {
    return f2c_l4(p.data() != nullptr ? F2C_LOGICAL_TRUE_4 : 0);
}

// ── SAME_TYPE_AS / EXTENDS_TYPE_OF (F2018 16.9.166 / 16.9.72) ──
// Two objects have the same dynamic type when both are allocated/associated
// AND their dynamic types coincide; the declared type decides it when neither
// is polymorphic.  This conversion erases the dynamic-type tag at the
// declaration (a ``class(t), allocatable`` is the ``scalar_ptr<t>``
// descriptor of its DECLARED type), so what remains knowable at run time is
// exactly what the standard asks for in the non-polymorphic case — the
// declared types — plus the association state the descriptor records.  The
// two overloads below are that rule, one per spelling the arguments can have:
//
//   * two objects of the SAME static type: the same type, unless a descriptor
//     says it holds nothing (an unallocated/unassociated operand is never the
//     same type as anything, F2018 16.9.166 p1);
//   * any other pair: different declared types, so different dynamic types.
//
// Kept here beside ``allocated`` because they read the same descriptor state,
// and spelled as templates over the ARGUMENT so no call site names a runtime
// type.
// ``class_desc<T>`` is defined much later (f2c_class_desc.h, included after
// this file), and it owns its OWN SAME_TYPE_AS — one that compares the two
// dynamic-type TAGS, which is what F2018 16.9.165 asks for when an operand is
// polymorphic.  The two catch-alls below must therefore not be candidates for
// a descriptor pair: with three viable overloads and no most-specialized one
// the call is AMBIGUOUS and does not compile (measured: a four-line probe, and
// gap_dg_class_array_14 / gap_dg_finalize_59).  Only the TEMPLATE needs to be
// seen here; the definition can come later.
template<typename T> struct class_desc;

//: Is the decayed type a ``class_desc``?  Used only to keep the two
//: declared-type catch-alls out of a descriptor call's overload set.
template<typename T> struct is_class_desc : std::false_type {};
template<typename T> struct is_class_desc<class_desc<T>> : std::true_type {};
template<typename T>
inline constexpr bool is_class_desc_v = is_class_desc<std::remove_cv_t<
    std::remove_reference_t<T>>>::value;

template<typename T>
inline f2c_l4 same_type_as(const f2c::scalar_ptr<T>& /*a*/,
                           const f2c::scalar_ptr<T>& /*b*/) {
    // The answer is about DYNAMIC types, and a declared type the program
    // never re-declared is that dynamic type whether or not the object is
    // currently allocated: measured on gfortran 15.2, two UNALLOCATED
    // ``class(t), allocatable`` dummies of one declared type answer .TRUE.
    // (gap_dg_class_array_14's ``same_type_as(x, y)`` right after an
    // INTENT(OUT) deallocation).  The association state is therefore not
    // part of this answer — ``ALLOCATED``/``ASSOCIATED`` is the inquiry
    // that states it.
    return f2c_l4(F2C_LOGICAL_TRUE_4);
}
template<typename A, typename B,
         typename = std::enable_if_t<!std::is_same_v<
             std::decay_t<A>, std::decay_t<B>> && !is_class_desc_v<A>
             && !is_class_desc_v<B>>>
inline f2c_l4 same_type_as(const A&, const B&) {
    return f2c_l4(0);
}
template<typename T, typename = std::enable_if_t<!is_class_desc_v<T>>>
inline f2c_l4 same_type_as(const T&, const T&) {
    return f2c_l4(F2C_LOGICAL_TRUE_4);
}
// EXTENDS_TYPE_OF(A, B) is true when B's dynamic type is A's or an extension
// of it.  With the tag erased at the declaration, an EXTENDS chain is not
// reachable from the value alone, so only the reflexive case — identical
// declared types — is answerable, and it is answered TRUE; every other pair
// is FALSE.  That is the standard's answer for non-polymorphic operands and
// the only one this representation can state.
template<typename T>
inline f2c_l4 extends_type_of(const T&, const T&) {
    return f2c_l4(F2C_LOGICAL_TRUE_4);
}
template<typename A, typename B,
         typename = std::enable_if_t<!std::is_same_v<
             std::decay_t<A>, std::decay_t<B>>>>
inline f2c_l4 extends_type_of(const A&, const B&) {
    return f2c_l4(0);
}

// ── Degree-based trig functions ──────────────────────────────
// Fortran has ATAND (atan in degrees), COSD (cos in degrees), etc.

inline f2c_r4 atand(f2c_r4 x) {
    return std::atan(x) * 180.0 / M_PI;
}

inline f2c_r4 cosd(f2c_r4 x) {
    return std::cos(x * M_PI / 180.0);
}

inline f2c_r4 sind(f2c_r4 x) {
    return std::sin(x * M_PI / 180.0);
}

inline f2c_r4 tand(f2c_r4 x) {
    return std::tan(x * M_PI / 180.0);
}

// ── Cotangent (COTAN, DCOTAN, CCOTAN, ZCOTAN) ────────────────
// GNU/Intel extension: elemental cotangent in radians.
// Real overloads compute 1 / tan(x) at X's own kind; complex overloads
// compute cos(z) / sin(z), matching gfortran's gfc_conv_intrinsic_cotan.

inline f2c_r4 cotan(f2c_r4 x) {
    return 1.0f / std::tan(x);
}

inline f2c_r8 cotan(f2c_r8 x) {
    return 1.0 / std::tan(x);
}

inline f2c_r16 cotan(f2c_r16 x) {
    return 1.0L / std::tan(x);
}

inline f2c_c8 cotan(const f2c_c8& z) {
    std::complex<f2c_r4> cz(z.r, z.i);
    auto r = std::cos(cz) / std::sin(cz);
    return {static_cast<f2c_r4>(r.real()), static_cast<f2c_r4>(r.imag())};
}

inline f2c_c16 cotan(const f2c_c16& z) {
    std::complex<f2c_r8> cz(z.r, z.i);
    auto r = std::cos(cz) / std::sin(cz);
    return {r.real(), r.imag()};
}

inline f2c_c32 cotan(const f2c_c32& z) {
    std::complex<f2c_r16> cz(z.r, z.i);
    auto r = std::cos(cz) / std::sin(cz);
    f2c_c32 out;
    out.r = r.real();
    out.i = r.imag();
    return out;
}

// ── Fortran-style exponentiation: x**n with integer n ─────────
// Uses binary exponentiation (exponentiation by squaring) to
// match gfortran's __powidf2 / __powisf2 behavior.
// Fortran starts with y = x if n odd, else y = 0 (not 1),
// which affects rounding at intermediate steps.
template<typename T>
__attribute__((always_inline)) inline constexpr T pow_int(T x, f2c_i4 m) {
    if (m == 2) return x * x;
    if (m == 1) return x;
    if (m == 3) return x * x * x;
    if (m == 0) return static_cast<T>(1.0);
    if (m == -1) return static_cast<T>(1.0) / x;
    if (m == -2) return static_cast<T>(1.0) / (x * x);
    bool neg = m < 0;
    // |INT_MIN| is not representable in f2c_i4: negating it would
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

// pow_int specializations for f2c_c8 (avoids T{1}, T{0} construction issues)
template<>
__attribute__((always_inline)) inline f2c_c8 pow_int(f2c_c8 x, f2c_i4 m) {
    if (m == 2) return x * x;
    if (m == 1) return x;
    if (m == 3) return x * x * x;
    if (m == 0) return f2c_c8{1.0f, 0.0f};
    if (m == -1) return f2c_c8{1.0f, 0.0f} / x;
    if (m == -2) return f2c_c8{1.0f, 0.0f} / (x * x);
    bool neg = m < 0;
    // See pow_int<T> above: |INT_MIN| must not be negated in f2c_i4.
    std::uint64_t n = neg ? 0ull - static_cast<std::uint64_t>(m)
                          : static_cast<std::uint64_t>(m);
    f2c_c8 y = (n & 1) ? x : f2c_c8{0.0f, 0.0f};
    n >>= 1;
    while (n) {
        x = x * x;
        if (n & 1) {
            f2c_c8 zero{0.0f, 0.0f};
            y = (y.r != 0.0f || y.i != 0.0f) ? y * x : x;
        }
        n >>= 1;
    }
    return neg ? f2c_c8{1.0f, 0.0f} / y : y;
}

template<>
__attribute__((always_inline)) inline f2c_c16 pow_int(f2c_c16 x, f2c_i4 m) {
    if (m == 2) return x * x;
    if (m == 1) return x;
    if (m == 3) return x * x * x;
    if (m == 0) return f2c_c16{1.0, 0.0};
    if (m == -1) return f2c_c16{1.0, 0.0} / x;
    if (m == -2) return f2c_c16{1.0, 0.0} / (x * x);
    bool neg = m < 0;
    // See pow_int<T> above: |INT_MIN| must not be negated in f2c_i4.
    std::uint64_t n = neg ? 0ull - static_cast<std::uint64_t>(m)
                          : static_cast<std::uint64_t>(m);
    f2c_c16 y = (n & 1) ? x : f2c_c16{0.0, 0.0};
    n >>= 1;
    while (n) {
        x = x * x;
        if (n & 1) {
            f2c_c16 zero{0.0, 0.0};
            y = (y.r != 0.0 || y.i != 0.0) ? y * x : x;
        }
        n >>= 1;
    }
    return neg ? f2c_c16{1.0, 0.0} / y : y;
}

// ── Fortran-style exponentiation: integer x**integer y ──
// Integer power: delegates to pow_int for binary-exponentiation semantics.
// These overloads handle cases where both operands are integer (literal or variable),
// e.g. 2**IPROC where IPROC is f2c_i4. Without these, f2c::pow() would only
// match complex-type overloads and fail to compile.
inline constexpr f2c_i4 pow(f2c_i4 x, f2c_i4 m) {
    return pow_int(x, m);
}
// KIND-suffixed integer literals (``2_8**40``) carry an explicit 8-byte
// kind, so the exponentiation is performed at 64-bit.  f2c_i8 is always a
// distinct type from f2c_i4 (int64_t vs int32_t), so these always apply.
inline constexpr f2c_i8 pow(f2c_i8 x, f2c_i8 m) {
    return pow_int(x, m);
}
inline constexpr f2c_i8 pow(f2c_i8 x, int m) {
    return pow_int(x, static_cast<f2c_i8>(m));
}

// ── Fortran-style exponentiation: x**y with real base ──
// For real (non-complex) operands, use a pure (no-errno) libm pow binding so
// compilers can CSE repeated Fortran x**y calls (matching gfortran's default
// -fno-math-errno), fast-path compile-time integer/half-integer real exponents,
// and use pow_int for integer exponents.

namespace detail {
#if defined(__GNUC__) || defined(__clang__)
extern "C" double f2c_libm_pow(double, double) noexcept __asm__("pow") __attribute__((const));
extern "C" float  f2c_libm_powf(float, float) noexcept __asm__("powf") __attribute__((const));
#endif
} // namespace detail

inline f2c_r4 pow(f2c_r4 x, f2c_r4 y) {
#if defined(__GNUC__) || defined(__clang__)
    if (__builtin_constant_p(y)) {
        if (y == 0.0f) return 1.0f;
        if (y == 1.0f) return x;
        if (y == 2.0f) return x * x;
        if (y == 3.0f) return x * x * x;
        if (y == -1.0f) return 1.0f / x;
        if (y == -2.0f) return 1.0f / (x * x);
        if (x > 0.0f) {
            if (y == 0.5f)  return std::sqrt(x);
            if (y == -0.5f) return 1.0f / std::sqrt(x);
            if (y == 1.5f)  return x * std::sqrt(x);
            if (y == -1.5f) return 1.0f / (x * std::sqrt(x));
            if (y == 2.5f)  return (x * x) * std::sqrt(x);
            if (y == -2.5f) return 1.0f / ((x * x) * std::sqrt(x));
            if (y == -3.5f) return 1.0f / ((x * x * x) * std::sqrt(x));
            if (y == -4.5f) { f2c_r4 x2 = x * x; return 1.0f / ((x2 * x2) * std::sqrt(x)); }
        }
    }
    return detail::f2c_libm_powf(x, y);
#else
    return static_cast<f2c_r4>(std::pow(x, y));
#endif
}

inline f2c_r4 pow(f2c_r4 x, f2c_i4 m) {
    return pow_int(x, m);
}

// f2c_r8 (double) is always a distinct type from f2c_r4 (float), so the
// f2c_r4 overloads above never cover an f2c_r8 operand — these are always
// needed.
inline f2c_r8 pow(f2c_r8 x, f2c_r8 y) {
#if defined(__GNUC__) || defined(__clang__)
    if (__builtin_constant_p(y)) {
        if (y == 0.0) return 1.0;
        if (y == 1.0) return x;
        if (y == 2.0) return x * x;
        if (y == 3.0) return x * x * x;
        if (y == 4.0) { f2c_r8 x2 = x * x; return x2 * x2; }
        if (y == -1.0) return 1.0 / x;
        if (y == -2.0) return 1.0 / (x * x);
        if (x > 0.0) {
            if (y == 0.5)  return std::sqrt(x);
            if (y == -0.5) return 1.0 / std::sqrt(x);
            if (y == 1.5)  return x * std::sqrt(x);
            if (y == -1.5) return 1.0 / (x * std::sqrt(x));
            if (y == 2.5)  return (x * x) * std::sqrt(x);
            if (y == -2.5) return 1.0 / ((x * x) * std::sqrt(x));
            if (y == -3.5) return 1.0 / ((x * x * x) * std::sqrt(x));
            if (y == -4.5) { f2c_r8 x2 = x * x; return 1.0 / ((x2 * x2) * std::sqrt(x)); }
        }
    }
    return detail::f2c_libm_pow(x, y);
#else
    return std::pow(x, y);
#endif
}

inline f2c_r8 pow(f2c_r8 x, f2c_i4 m) {
    return pow_int(x, m);
}

// Mixed precision: double ** float — disambiguates overload resolution
// when arg1 is f2c_r8 (REAL*8) and arg2 is f2c_r4 (default REAL).
inline f2c_r8 pow(f2c_r8 x, f2c_r4 y) {
    return pow(x, static_cast<f2c_r8>(y));
}

// An INTEGER base with a REAL exponent: under -i8 a real literal is f2c_r8,
// and int -> f2c_r4 / int -> f2c_r8 are equally ranked, so `pow(2, v)` was
// ambiguous (power_2).
inline f2c_r8 pow(int x, f2c_r8 y) {
    return std::pow(static_cast<f2c_r8>(x), y);
}
inline f2c_r4 pow(int x, f2c_r4 y) {
    return static_cast<f2c_r4>(std::pow(static_cast<f2c_r4>(x), y));
}

inline f2c_r16 pow(f2c_r16 x, f2c_r16 y) {
    return std::pow(x, y);
}

inline f2c_r16 pow(f2c_r16 x, f2c_i4 m) {
    return pow_int(x, m);
}

inline f2c_r16 pow(f2c_r16 x, f2c_i8 m) {
    return pow_int(x, static_cast<f2c_i4>(m));
}

inline f2c_r16 pow(f2c_r16 x, f2c_r8 y) {
    return std::pow(x, static_cast<f2c_r16>(y));
}

inline f2c_r16 pow(f2c_r16 x, f2c_r4 y) {
    return std::pow(x, static_cast<f2c_r16>(y));
}

inline f2c_r16 pow(int x, f2c_r16 y) {
    return std::pow(static_cast<f2c_r16>(x), y);
}

// ── Fortran-style exponentiation: x**y with real/complex exponent ──
// For non-integer exponents, use std::pow or polar-form computation.

inline f2c_c8 pow(f2c_c8 x, f2c_r4 y) {
    // x^y = exp(y * log(x)) using polar form.
    // The modulus uses hypot, not sqrt(r*r+i*i): the naive form overflows
    // the intermediate for a component beyond sqrt(HUGE) — see abs_complex.
    f2c_r4 r = static_cast<f2c_r4>(std::hypot(static_cast<double>(x.r),
                                              static_cast<double>(x.i)));
    f2c_r4 theta = std::atan2(x.i, x.r);
    f2c_r4 r_y = std::pow(r, y);
    f2c_r4 theta_y = theta * y;
    return {static_cast<f2c_r4>(r_y * std::cos(theta_y)), static_cast<f2c_r4>(r_y * std::sin(theta_y))};
}

// Complex base with an f2c_r8 exponent: a C++ double literal (1.E0/3.E0)
// never matches f2c_r4, so this overload is always needed.
inline f2c_c8 pow(f2c_c8 x, f2c_r8 y) {    f2c_r8 r = std::sqrt(static_cast<f2c_r8>(x.r) * static_cast<f2c_r8>(x.r) +
                             static_cast<f2c_r8>(x.i) * static_cast<f2c_r8>(x.i));
    f2c_r8 theta = std::atan2(static_cast<f2c_r8>(x.i), static_cast<f2c_r8>(x.r));
    f2c_r8 r_y = std::pow(r, y);
    f2c_r8 theta_y = theta * y;
    return {static_cast<f2c_r4>(r_y * std::cos(theta_y)), static_cast<f2c_r4>(r_y * std::sin(theta_y))};
}

// Complex base with integer exponent — use binary exponentiation
// (pow_int) to match Fortran COMPLEX**INTEGER semantics, which does
// repeated multiplication, not polar-form exp(m * log(x)).
// The polar form can give numerically different results.
inline f2c_c8 pow(f2c_c8 x, f2c_i4 m) {
    return pow_int(x, m);
}

inline f2c_c16 pow(f2c_c16 x, f2c_r8 y) {
    f2c_r8 r = std::hypot(x.r, x.i);   // see abs_complex: not sqrt(r*r+i*i)
    f2c_r8 theta = std::atan2(x.i, x.r);
    f2c_r8 r_y = std::pow(r, y);
    f2c_r8 theta_y = theta * y;
    return {r_y * std::cos(theta_y), r_y * std::sin(theta_y)};
}

// ── COMPLEX ** COMPLEX (F2018 10.1.4: both operands complex) ──
// Neither same-kind overload above covers this pair: ``f2c_c8`` converts to
// its real part (``operator f2c_r4``), so ``pow(z, w)`` had TWO viable
// candidates — ``pow(f2c_c8, f2c_r4)`` and ``pow(f2c_c8, f2c_r8)`` — and was
// AMBIGUOUS.  Measured as the array case it was hiding in:
// ``pow(const arr<f2c_c8,N>&, f2c_r8)`` instantiated ``f2c_c8(double)``
// (gap_dg_pr107680).  Written as the polar form the real-exponent overloads
// already use, generalised to a complex exponent:
//   x**y = exp(y·log x),  log x = ln r + i·theta
//   → modulus exp(yr·ln r − yi·theta), argument yr·theta + yi·ln r.
inline f2c_c8 pow(f2c_c8 x, f2c_c8 y) {
    f2c_r8 r = std::hypot(static_cast<f2c_r8>(x.r),
                          static_cast<f2c_r8>(x.i));
    f2c_r8 theta = std::atan2(static_cast<f2c_r8>(x.i),
                              static_cast<f2c_r8>(x.r));
    f2c_r8 lr = std::log(r);
    f2c_r8 m = std::exp(static_cast<f2c_r8>(y.r) * lr
                        - static_cast<f2c_r8>(y.i) * theta);
    f2c_r8 t = static_cast<f2c_r8>(y.r) * theta
             + static_cast<f2c_r8>(y.i) * lr;
    return {static_cast<f2c_r4>(m * std::cos(t)),
            static_cast<f2c_r4>(m * std::sin(t))};
}

inline f2c_c16 pow(f2c_c16 x, f2c_c16 y) {
    f2c_r8 r = std::hypot(x.r, x.i);
    f2c_r8 theta = std::atan2(x.i, x.r);
    f2c_r8 lr = std::log(r);
    f2c_r8 m = std::exp(y.r * lr - y.i * theta);
    f2c_r8 t = y.r * theta + y.i * lr;
    return {m * std::cos(t), m * std::sin(t)};
}

// Double-complex base with integer exponent — use binary exponentiation
// to match Fortran COMPLEX**INTEGER semantics.
inline f2c_c16 pow(f2c_c16 x, f2c_i4 m) {
    return pow_int(x, m);
}

// A REAL or INTEGER base with a COMPLEX exponent is a COMPLEX power: the
// base is the complex value (x, 0), whose log has zero angle.
inline f2c_c8 pow(f2c_r4 x, f2c_c8 y) { return pow(f2c_c8(x), y); }
inline f2c_c8 pow(f2c_i4 x, f2c_c8 y) { return pow(f2c_c8(x), y); }
// The base is spelled as an f2c_r8 FIRST: ``f2c_c16`` has converting
// constructors from both ``int`` and ``f2c_r8``, and an ``f2c_i8`` argument
// reaches both through a standard conversion — an ambiguity, not a choice.
inline f2c_c16 pow(f2c_r8 x, f2c_c16 y) {
    return pow(f2c_c16(x), y);
}
inline f2c_c16 pow(f2c_i8 x, f2c_c16 y) {
    return pow(f2c_c16(static_cast<f2c_r8>(x)), y);
}

// ── Mixed-width exponent overloads ──────────────────────────────
// A Fortran expression mixes kinds freely: the exponent may be an
// explicitly-kinded integer (f2c_i8) while the base is the file's default
// kind (f2c_i4, or f2c_r4 for a real base).  The pairs below were implicit
// when -i8 made the default INTEGER and INTEGER*8 the same type; now the
// widths are distinct, so each combination needs its own overload — all of
// them reduce to the base's own integer-exponent form.
inline f2c_r4 pow(f2c_r4 x, f2c_i8 m) {
    return pow_int(x, static_cast<f2c_i4>(m));
}
inline f2c_r8 pow(f2c_r8 x, f2c_i8 m) {
    return pow_int(x, m);
}
inline f2c_c8 pow(f2c_c8 x, f2c_i8 m) {
    return pow_int(x, static_cast<f2c_i4>(m));
}
inline f2c_c16 pow(f2c_c16 x, f2c_i8 m) {
    return pow_int(x, m);
}
inline f2c_i4 pow(f2c_i4 x, f2c_i8 m) {
    return pow_int(x, static_cast<f2c_i4>(m));
}

// ── MIXED scalar pairs, by F2018 10.1.4's promotion of `**` ─────
// The result of `x ** y` is NOT always the base's type, and WHICH type it is
// follows from the two operands' types alone.  Measured with gfortran 15
// (`KIND(x**y)`, every pair in the grid):
//
//   INTEGER ** INTEGER   base's type and kind
//   INTEGER ** REAL(k)   REAL(k)          — the EXPONENT's kind (i8**r4 = 4)
//   INTEGER ** COMPLEX(k) COMPLEX(k)      — the EXPONENT's kind (i8**c4 = 4)
//   REAL ** REAL(k)      REAL(max)
//   REAL ** COMPLEX(k)   COMPLEX(max)
//   COMPLEX ** REAL/COMPLEX  COMPLEX(max)
//
// So an INTEGER base takes the exponent's type outright, and every other
// base takes the wider of the two.  That is the whole rule; the overloads
// below are its cells, not special cases.
//
// They are EXACT-MATCH overloads, and that is why they exist as separate
// functions rather than as conversions to an existing one: `f2c_c16` has a
// converting constructor from `f2c_c8`, so `pow(f2c_r8, f2c_c8)` reached
// `pow(f2c_r8, f2c_c16)` (convert the exponent) AND `pow(f2c_c8, f2c_c8)`
// (convert the base) with neither candidate better — an AMBIGUITY, not a
// missing overload.  Measured in the -i8 build, where `f2c_i8` (long) and
// `f2c_r8` (double) are distinct from `int`/`f2c_r4`, so the same call has
// more equally-ranked conversions to choose between: four `pow(double,
// f2c_c8)` / `pow(f2c_c16, f2c_c8)` / `pow(long, double)` ambiguities and
// the four `_pow_scalar_t` deductions that died with them
// (gap_dg_pr107680).  An exact match beats every conversion-based
// candidate, so these also remove the ambiguity rather than merely adding a
// candidate to it.
inline f2c_c16 pow(f2c_r8 x, f2c_c8 y) {
    // REAL(8) ** COMPLEX(4) → COMPLEX(8): the wider of the two.
    return pow(f2c_c16(x), f2c_c16(y));
}
inline f2c_c16 pow(f2c_c16 x, f2c_c8 y) {
    // COMPLEX(8) ** COMPLEX(4) → COMPLEX(8).
    return pow(x, f2c_c16(y));
}
inline f2c_c8 pow(f2c_i8 x, f2c_c8 y) {
    // INTEGER(8) ** COMPLEX(4) → COMPLEX(4): the exponent's kind.
    return pow(f2c_c8(static_cast<f2c_r4>(x)), y);
}
inline f2c_r8 pow(f2c_i8 x, f2c_r8 y) {
    // INTEGER(8) ** REAL(8) → REAL(8): the exponent's kind.
    return std::pow(static_cast<f2c_r8>(x), y);
}
inline f2c_r4 pow(f2c_i8 x, f2c_r4 y) {
    // INTEGER(8) ** REAL(4) → REAL(4): the exponent's kind.
    return static_cast<f2c_r4>(std::pow(static_cast<f2c_r4>(x), y));
}
inline f2c_c16 pow(f2c_r4 x, f2c_c16 y) {
    // REAL(4) ** COMPLEX(8) → COMPLEX(8).
    return pow(f2c_c16(x), y);
}


// ── LOC(x) — the ADDRESS the object designates (Cray pointer / LOC) ──
// Returns f2c_ptr_int (intptr_t) — guaranteed pointer-sized on all platforms.
//
// LOC answers "where is this object", and for everything but a plain scalar
// that is NOT the address of the C++ object the runtime models it with:
//
//   an ARRAY value (``arr``, the native descriptor mirror, ``ptr_array``,
//   ``farrs``) is a HANDLE — its storage lives elsewhere, and ``&handle``
//   names the handle (measured: gap_dg_pr113956's ``loc(chr) .ne. loc(p)``
//   after ``p => chr``, where both sides designate the same characters);
//   a POINTER/ALLOCATABLE descriptor states the target it designates;
//   a CHARACTER object's address is its characters.
//
// So the answer is the object's own ``data()``/``base()`` when it states one,
// and ``&x`` otherwise — the same two members ``c_loc`` accepts for exactly
// the same question, asked in one place so LOC and C_LOC cannot disagree.
// The traits are local because this header is included before the shared
// ones; each requires the member to be a CALL returning a pointer (a
// descriptor whose ``data`` is a FIELD, e.g. ``class_desc``, is excluded and
// correctly answers ``&x``).
namespace _loc_detail {
template<typename T, typename = void>
struct has_data : std::false_type {};
template<typename T>
struct has_data<T, std::void_t<decltype(std::declval<T&>().data())>>
    : std::is_pointer<decltype(std::declval<T&>().data())> {};
template<typename T, typename = void>
struct has_base : std::false_type {};
template<typename T>
struct has_base<T, std::void_t<decltype(std::declval<T&>().base())>>
    : std::is_pointer<decltype(std::declval<T&>().base())> {};
} // namespace _loc_detail

template<typename T>
inline f2c_ptr_int loc(const common_ref<T>& x) {
    return reinterpret_cast<f2c_ptr_int>(&x);
}

template<typename T>
inline f2c_ptr_int loc(T& x) {
    using D = std::remove_cv_t<T>;
    if constexpr (_loc_detail::has_data<D>::value) {
        return reinterpret_cast<f2c_ptr_int>(const_cast<void*>(
            static_cast<const void*>(x.data())));
    } else if constexpr (_loc_detail::has_base<D>::value) {
        return reinterpret_cast<f2c_ptr_int>(const_cast<void*>(
            static_cast<const void*>(x.base())));
    } else {
        return reinterpret_cast<f2c_ptr_int>(&x);
    }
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
template<typename T,
         std::enable_if_t<!is_f2c_array_v<T>, int> = 0>
constexpr T huge(T) {
    return std::numeric_limits<T>::max();
}

// The same inquiry over an ARRAY argument.  F2018 16.9.97 requires a scalar
// REAL/COMPLEX argument, but gfortran accepts an array and answers the
// ELEMENT TYPE's huge value (measured: ``[-huge(a)-1, -3, -7]`` over an
// ``integer :: a(3)`` prints three values, the first being -HUGE-1).  That is
// exactly what the scalar overload above computes from a single element, so
// this overload asks it — the element type is the array's own.
template<typename A, std::enable_if_t<is_f2c_array_v<A>, int> = 0>
inline auto huge(const A&) {
    using T = std::decay_t<f2c_elem_t<A>>;
    return huge(T{});
}

// ── TINY(x) — smallest positive normalized number for the type of x ──
// Fortran inquiry function; the argument value is not used (type only).
template<typename T>
constexpr T tiny(T) {
    return std::numeric_limits<T>::min();
}

// ── EPSILON(x) — machine epsilon for the type of x ─────────────
// Fortran inquiry function; the argument value is not used (type only).
template<typename T>
constexpr T epsilon(T) {
    return std::numeric_limits<T>::epsilon();
}

// ── MODEL(x) — the numeric model of x's type (F2018 16.9.132) ───
//
// These are the inquiry intrinsics a PARAMETER is normally written from.
// LAPACK's `safmin`/`safmax` are exactly
//
//     real(wp), parameter :: safmin = real(radix(0._wp),wp)**max( &
//        minexponent(0._wp)-1, 1-maxexponent(0._wp))
//
// and with no resolution for RADIX/MINEXPONENT/MAXEXPONENT the initializer
// rendered empty, which dropped the whole PARAMETER (param_collect_pass
// skips an entry whose initializer resolves to nothing) — leaving bare
// `safmin` references that do not compile.  Half of LAPACK's BLAS failed
// on this one shape.
//
// The argument's VALUE is never used, only its type, which is what the
// ignored parameter encodes.  All four return the default integer kind;
// the emitter names the width it wants, so they are templated on the
// result type like LEN_TRIM.
// Named ``model_*`` rather than ``radix``/``digits``/... because ``range``
// is already a struct in this namespace (array_v2.h) — an unqualified
// ``f2c::range`` function made every ``range`` type reference in the
// runtime fail to compile ("'range' is not a type").  The prefix keeps the
// Fortran spelling in the table and the C++ name collision-free.
template<typename R = f2c_i4, typename T>
constexpr R model_radix(T) {
    return static_cast<R>(std::numeric_limits<T>::radix);
}

// DIGITS(x): significant digits of the model (F2018 16.9.72).
template<typename R = f2c_i4, typename T>
constexpr R model_digits(T) {
    return static_cast<R>(std::numeric_limits<T>::digits);
}

// PRECISION(x): decimal precision (F2018 16.9.159).
template<typename R = f2c_i4, typename T>
constexpr R model_precision(T) {
    return static_cast<R>(std::numeric_limits<T>::digits10);
}

// RANGE(x): decimal exponent range (F2018 16.9.166).
// The standard defines it as the largest r with 10**r representable —
// NOT floor(log10(huge)), which rounds up (log10(3.4028e38) = 38.5 -> 38
// where gfortran answers 37).  ``max_exponent10`` is the exponent of the
// largest power of ten, one more than r, so r = max_exponent10 - 1:
// 37 for REAL*4, 307 for REAL*8, matching gfortran.
//
// RANGE takes an INTEGER argument as well (16.9.166), and an integer has no
// ``max_exponent10`` — it is 0, so the real derivation answered -1 where the
// model says 9.  For an integer the largest r with 10**r representable is
// exactly the count of decimal digits it holds unchanged, which is what
// ``digits10`` already is: 2/4/9/18/38 at INTEGER(1/2/4/8/16), matching
// gfortran at every width.
// ``is_integer`` rather than ``std::is_integral_v``: under ``-std=c++17``
// strict mode libstdc++ reports ``__int128`` (f2c_i16) as NOT integral, while
// ``numeric_limits<__int128>`` IS specialised — so the trait would send the
// widest integer down the real branch and answer -1.
template<typename R = f2c_i4, typename T>
constexpr R model_range(T) {
    if constexpr (std::numeric_limits<T>::is_integer) {
        return static_cast<R>(std::numeric_limits<T>::digits10);
    } else {
        return static_cast<R>(std::numeric_limits<T>::max_exponent10 - 1);
    }
}

// MINEXPONENT(x) / MAXEXPONENT(x): the model's exponent limits
// (F2018 16.9.116 / 16.9.110).
template<typename R = f2c_i4, typename T>
inline R model_minexponent(T) {
    return static_cast<R>(std::numeric_limits<T>::min_exponent);
}
template<typename R = f2c_i4, typename T>
inline R model_maxexponent(T) {
    return static_cast<R>(std::numeric_limits<T>::max_exponent);
}

// ── BESSEL_J0/J1/JN/Y0/Y1/YN — F2008 16.9.24-16.9.29 ─────────────
//
// The Bessel functions of the first (J) and second (Y) kind, in Fortran's
// argument order (BESSEL_JN(N, X) leads with the INTEGER order).
//
// The bodies call the C library functions (::j0/::jn/::y0/::yn and their f
// variants) rather than C++17's std::cyl_bessel_j / std::cyl_neumann,
// because <cmath>'s specification REQUIRES a DOMAIN ERROR for
// cyl_neumann(x) with x < 0 and libstdc++ reports it by throwing
// std::domain_error — while a Fortran intrinsic never throws.  Measured on
// gap_dg_besxy, whose BESY0/Y1/YN evaluations wander onto a negative
// argument: the std:: spelling aborted with "Bad argument in
// __cyl_neumann_n" where the reference exited 0, and ::y0 returns NaN
// there, which is what the reference produces.
//
// The two overloads per function exist for ELEMENT PRECISION: REAL(4) calls
// the `f` variant rather than widening to double and narrowing back, which is
// what the reference does.  Note the values are NOT bit-identical to
// gfortran's — measured, 1-2 ulp apart on j0/jn/yn of 1.9, because gfortran
// carries its own implementations in libgfortran.  Both are within the
// accuracy the intrinsic promises; the difference is recorded here so a
// future full-precision-output DIFF is not mistaken for a new defect.
//
// A width with no overload here fails to compile rather than silently
// narrowing.
inline f2c_r4 bessel_j0(f2c_r4 x) { return ::j0f(x); }
inline f2c_r8 bessel_j0(f2c_r8 x) { return ::j0(x); }
inline f2c_r4 bessel_j1(f2c_r4 x) { return ::j1f(x); }
inline f2c_r8 bessel_j1(f2c_r8 x) { return ::j1(x); }
inline f2c_r4 bessel_y0(f2c_r4 x) { return ::y0f(x); }
inline f2c_r8 bessel_y0(f2c_r8 x) { return ::y0(x); }
inline f2c_r4 bessel_y1(f2c_r4 x) { return ::y1f(x); }
inline f2c_r8 bessel_y1(f2c_r8 x) { return ::y1(x); }
inline f2c_r4 bessel_jn(int n, f2c_r4 x) { return ::jnf(n, x); }
inline f2c_r8 bessel_jn(int n, f2c_r8 x) { return ::jn(n, x); }
inline f2c_r4 bessel_yn(int n, f2c_r4 x) { return ::ynf(n, x); }
inline f2c_r8 bessel_yn(int n, f2c_r8 x) { return ::yn(n, x); }

// ── IBITS(I, POS, LEN) — F2018 16.9.90 ───────────────────────────
//
// The sequence of LEN bits of I beginning at position POS, as a value of
// I's own type and kind.  The standard defines it over the BIT SEQUENCE,
// so the extraction is done on the UNSIGNED form of I (a signed shift
// would sign-extend and the mask would then be read from the wrong bits),
// and the result is converted back to I's type — which is what makes
// ``k = ibits(j, 0, 32)`` compare equal to ``iand(j, z'00000000FFFFFFFF')``
// for a negative j (gap_dg_ibits).
//
// Positions outside the value are defined to give zero (the field is
// entirely outside I), and LEN = 0 gives zero.  The LEN == width case must
// not shift by the full width (undefined behaviour), hence the explicit
// all-ones mask.
template<typename T>
inline T ibits(T i, int pos, int len) {
    static_assert(std::is_integral_v<T>, "IBITS is defined for INTEGER arguments");
    using U = std::make_unsigned_t<T>;
    const int w = static_cast<int>(sizeof(T) * 8);
    if (len <= 0 || pos < 0 || pos + len > w) return T(0);
    const U mask = (len == w) ? ~U(0) : static_cast<U>((U(1) << len) - 1);
    return static_cast<T>((static_cast<U>(i) >> pos) & mask);
}

// ── SIZEOF(x) — storage size of a value ──────────────────────────
// Returns the Fortran SIZEOF semantics: total byte storage of the
// argument.  The two overloads are the two halves of ONE partition, taken
// on f2c::is_array_like (common.h): an array-like value's bytes are its
// element count times the element STORED size — the overload beside
// ``size_of`` in array_intrinsics_v2.h, which is also what serves the
// array SECTION (arr<T,N>::slice_proxy) and f2c::fstring<N> — while
// everything else is a single object of its own type.
template<typename T, typename std::enable_if_t<!f2c::is_f2c_array_v<T> && !f2c::is_f2c_char_scalar_v<T>, int> = 0>
inline size_t size_of(const T&) {
    return sizeof(T);
}

// ── STORAGE_SIZE(x) — bits of storage of ONE element ────────────
// F2018 16.9.191: "the size in bits of the storage used by one element of
// A".  The array-like overload beside ``size_of`` in array_intrinsics_v2.h
// serves a container (one ELEMENT, not the whole array); this half serves
// every single object, whose storage is its own type's.
template<typename T, typename std::enable_if_t<!f2c::is_f2c_array_v<T> && !f2c::is_f2c_char_scalar_v<T>, int> = 0>
inline f2c_i8 storage_size(const T&) {
    return static_cast<f2c_i8>(sizeof(T)) * 8;
}

// C_SIZEOF(X) — F2018 16.9.49, the standard's own spelling of the same
// byte count (it is a PROCEDURE entity of ISO_C_BINDING rather than a
// language builtin).  The answer is identical and comes from the same
// pair of overloads; the separate entry records the separate RESULT KIND
// the standard gives it (C_SIZE_T, i.e. what C's sizeof yields, which is
// size_t).
template<typename T, typename std::enable_if_t<!f2c::is_f2c_array_v<T> && !f2c::is_f2c_char_scalar_v<T>, int> = 0>
inline size_t c_sizeof(const T&) {
    return sizeof(T);
}

// ── Command-line argument intrinsic: IARGC ─────────────────────
// Global storage for command-line arguments (set by init_command_args from main())
inline int _f2c_argc = 0;
inline char** _f2c_argv = nullptr;

// libgfortran initialization entry (gfortran.texi §6.3.1): a non-Fortran
// `main` must hand it argc/argv or the gfortran command-line intrinsics
// (GET_COMMAND_ARGUMENT/GETARG/IARGC) report no arguments were set.
// Weak: a pure-C++ executable links no libgfortran (NULL), and ifort
// resolves it to NULL — both are no-ops.
extern "C" void _gfortran_set_args(int argc, char** argv) __attribute__((weak));

inline void init_command_args(int argc, char** argv) {
    _f2c_argc = argc;
    _f2c_argv = argv;
    // A converted PROGRAM's weak `main` replaces the main gfortran's runtime
    // would provide. Native Fortran units in the same link call libgfortran's
    // own GET_COMMAND_ARGUMENT, which reads only the state staged here; our
    // _f2c_argv globals are invisible to them.
    if (_gfortran_set_args != nullptr) {
        _gfortran_set_args(argc, argv);
    }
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
template<typename R = f2c_i4>
inline R iargc() {
    ensure_command_args();
    return static_cast<R>(_f2c_argc > 0 ? _f2c_argc - 1 : 0);
}

// COMMAND_ARGUMENT_COUNT() — F2018 16.9.50.  The standard intrinsic whose
// answer is exactly IARGC's (the widely supported extension that predates
// it): the number of command-line arguments, excluding the program name.
// Delegating keeps the two spellings from ever disagreeing about the staged
// argv — one computation, two names.
template<typename R = f2c_i4>
inline R command_argument_count() {
    return iargc<R>();
}

// CPU_TIME — returns CPU time in seconds (Fortran 95 intrinsic subroutine).
// The standard does not fix the KIND of the argument, so accept any real type.
template <typename T>
inline void cpu_time(T& t) {
    using S = intrinsic_scalar_t<std::decay_t<T>>;
    t = static_cast<S>(std::clock()) / CLOCKS_PER_SEC;
}
template <typename T>
inline void cpu_time(common_ref<T> t) {
    t = static_cast<T>(std::clock()) / CLOCKS_PER_SEC;
}

// SECOND — gfortran/g77 extension: CPU time in seconds, SUBROUTINE form.
//
// gfortran accepts `CALL SECOND(t)` as a builtin but `S = SECOND()` as an
// ordinary EXTERNAL function, and this runtime entry serves only the first
// (see intrinsics.BUILTIN_RUNTIME_NAME — the name is deliberately absent
// from the expression table).  Same value as CPU_TIME, which is what the
// gfortran builtin returns (`_gfortran_second_sub`).
template <typename T>
inline void second(T& t) {
    using S = intrinsic_scalar_t<std::decay_t<T>>;
    t = static_cast<S>(std::clock()) / CLOCKS_PER_SEC;
}
template <typename T>
inline void second(common_ref<T> t) {
    t = static_cast<T>(std::clock()) / CLOCKS_PER_SEC;
}

// MCLOCK / MCLOCK8 — gfortran/g77 extension FUNCTIONS: the number of clock
// ticks elapsed since the process started, at CLOCKS_PER_SEC ticks per
// second, in INTEGER(4) / INTEGER(8).  Both read the same source as
// CPU_TIME/SECOND directly above, because that is what the gfortran builtins
// return (`_gfortran_mclock` / `_gfortran_mclock8` both call `clock()`), and
// it is what makes the one property a caller can rely on hold — the returns
// are non-decreasing, which is all mclock.f90 asserts.
//
// The two are ordinary intrinsic FUNCTIONS, so the expression table is where
// they are registered; without an entry the calls fell through to the
// external path and emitted `mclock_` / `mclock8_`, symbols defined nowhere.
inline f2c_i4 mclock()  { return static_cast<f2c_i4>(std::clock()); }
inline f2c_i8 mclock8() { return static_cast<f2c_i8>(std::clock()); }

// DATE — gfortran/ifort extension, returns 9-char date string (dd-Mmm-yy)
inline void date(char* d, std::size_t len) {
    if (d == nullptr || len == 0) return;
    std::time_t now = std::time(nullptr);
    std::tm* tm = std::localtime(&now);
    if (tm == nullptr) {
        f2c_strcpy(d, len, "", 0);
        return;
    }
    static constexpr const char* kMonths[12] = {
        "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
    };
    const int mon = (tm->tm_mon >= 0 && tm->tm_mon < 12) ? tm->tm_mon : 0;
    const int yr = ((tm->tm_year % 100) + 100) % 100;
    const int mday = (tm->tm_mday >= 0 && tm->tm_mday < 100) ? tm->tm_mday : 0;
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%02d-%s-%02d", mday, kMonths[mon], yr);
    f2c_strcpy(d, len, buf, 9);
}

// TIME — gfortran/ifort extension, returns 8-char time string (HH:MM:SS)
inline void time(char* t, std::size_t len) {
    if (t == nullptr || len == 0) return;
    std::time_t now = std::time(nullptr);
    std::tm* tm = std::localtime(&now);
    if (tm == nullptr) {
        f2c_strcpy(t, len, "", 0);
        return;
    }
    const int hh = (tm->tm_hour >= 0 && tm->tm_hour < 100) ? tm->tm_hour : 0;
    const int mm = (tm->tm_min >= 0 && tm->tm_min < 100) ? tm->tm_min : 0;
    const int ss = (tm->tm_sec >= 0 && tm->tm_sec < 100) ? tm->tm_sec : 0;
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%02d:%02d:%02d", hh, mm, ss);
    f2c_strcpy(t, len, buf, 8);
}

// RANDOM_NUMBER — Fortran 95 intrinsic, returns uniform random in [0, 1)
//
// The generator IS the processor's random-number state, so it belongs to the
// generator and not to either intrinsic that touches it: RANDOM_NUMBER draws
// from it and RANDOM_SEED / RANDOM_INIT below reset or inspect it (F2018
// 16.9.157 defines RANDOM_SEED as acting on exactly the sequence RANDOM_NUMBER
// produces).  One object per thread, held behind an accessor so all entry
// points name the SAME one.
//
// 256-bit xoshiro256** state (4 x uint64_t = 32 bytes -> 8 f2c_i4 / 4 f2c_i8
// seed words) with a bijective encode/decode layer between the external
// PUT/GET seed array and the internal PRNG state:
//   - Any user PUT seed (including all zeros, e.g. seed = 0 or seed = 97)
//     maps to a high-entropy non-zero internal state.
//   - GET followed by PUT restores the exact internal state.
//   - PUT(s1) -> GET(s2) -> draw(x1) -> PUT(s2) -> draw(x2) guarantees x2 == x1
//     (F2018 16.9.157 para 5).
struct _rng_engine {
    static constexpr std::size_t STATE_WORDS = 4;
    static constexpr std::size_t STATE_BYTES = STATE_WORDS * sizeof(std::uint64_t);
    std::uint64_t s[STATE_WORDS];

    _rng_engine() : s{0ULL, 0ULL, 0ULL, 0ULL} { seed_entropy(); }

    static constexpr std::uint64_t _rotl(std::uint64_t x, int k) {
        return (x << k) | (x >> (64 - k));
    }

    static constexpr std::uint64_t _mix_k(std::size_t i) {
        return i == 0 ? 0x9e3779b97f4a7c15ULL
             : i == 1 ? 0xbf58476d1ce4e5b9ULL
             : i == 2 ? 0x94d049bb133111ebULL
                      : 0x3c6ef372fe94f82bULL;
    }

    static inline void _encode_state(const std::uint64_t in[STATE_WORDS],
                                     std::uint64_t out[STATE_WORDS]) {
        for (std::size_t i = 0; i < STATE_WORDS; ++i) out[i] = in[i] ^ _mix_k(i);
        for (int r = 0; r < 2; ++r) {
            out[0] ^= _rotl(out[3] + _mix_k(0), 17);
            out[1] ^= _rotl(out[0] + _mix_k(1), 23);
            out[2] ^= _rotl(out[1] + _mix_k(2), 31);
            out[3] ^= _rotl(out[2] + _mix_k(3), 43);
        }
        if ((out[0] | out[1] | out[2] | out[3]) == 0ULL) out[0] = 1ULL;
    }

    static inline void _decode_state(const std::uint64_t in[STATE_WORDS],
                                     std::uint64_t out[STATE_WORDS]) {
        for (std::size_t i = 0; i < STATE_WORDS; ++i) out[i] = in[i];
        for (int r = 0; r < 2; ++r) {
            out[3] ^= _rotl(out[2] + _mix_k(3), 43);
            out[2] ^= _rotl(out[1] + _mix_k(2), 31);
            out[1] ^= _rotl(out[0] + _mix_k(1), 23);
            out[0] ^= _rotl(out[3] + _mix_k(0), 17);
        }
        for (std::size_t i = 0; i < STATE_WORDS; ++i) out[i] ^= _mix_k(i);
    }

    void seed_fixed(std::uint64_t seed) {
        std::uint64_t z = seed;
        for (std::size_t i = 0; i < STATE_WORDS; ++i) {
            z += 0x9e3779b97f4a7c15ULL;
            std::uint64_t x = z;
            x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
            x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
            s[i] = x ^ (x >> 31);
        }
        if ((s[0] | s[1] | s[2] | s[3]) == 0ULL) s[0] = 1ULL;
    }

    void seed_entropy() {
        std::random_device rd;
        for (std::size_t i = 0; i < STATE_WORDS; ++i) {
            const std::uint64_t hi = static_cast<std::uint64_t>(rd());
            const std::uint64_t lo = static_cast<std::uint64_t>(rd());
            s[i] = (hi << 32) | lo;
        }
        if ((s[0] | s[1] | s[2] | s[3]) == 0ULL) s[0] = 1ULL;
    }

    std::uint64_t next_u64() {
        const std::uint64_t result = _rotl(s[1] * 5ULL, 7) * 9ULL;
        const std::uint64_t t = s[1] << 17;
        s[2] ^= s[0];
        s[3] ^= s[1];
        s[1] ^= s[2];
        s[0] ^= s[3];
        s[2] ^= t;
        s[3] = _rotl(s[3], 45);
        return result;
    }

    static inline std::size_t seed_size(std::size_t elem_bytes) {
        return (STATE_BYTES + elem_bytes - 1) / elem_bytes;
    }

    template<typename ElemT, typename A>
    inline void put_seed(const A& arr) {
        using U = typename std::make_unsigned<ElemT>::type;
        std::uint64_t ext[STATE_WORDS] = {0ULL, 0ULL, 0ULL, 0ULL};
        const std::size_t elem_bytes = sizeof(ElemT);
        const std::size_t need = seed_size(elem_bytes);
        const std::size_t avail = static_cast<std::size_t>(arr.size());
        const std::size_t count = avail < need ? avail : need;
        for (std::size_t i = 0; i < count; ++i) {
            const std::uint64_t v = static_cast<std::uint64_t>(
                static_cast<U>(arr.flat_elem(static_cast<int>(i))));
            const std::size_t byte_off = i * elem_bytes;
            const std::size_t word_idx = byte_off / 8;
            const unsigned bit_shift = static_cast<unsigned>((byte_off % 8) * 8);
            ext[word_idx] |= (v << bit_shift);
        }
        _encode_state(ext, s);
    }

    template<typename ElemT, typename A>
    inline void get_seed(A& arr) const {
        using U = typename std::make_unsigned<ElemT>::type;
        std::uint64_t ext[STATE_WORDS] = {0ULL, 0ULL, 0ULL, 0ULL};
        _decode_state(s, ext);
        const std::size_t elem_bytes = sizeof(ElemT);
        const std::size_t need = seed_size(elem_bytes);
        const std::size_t avail = static_cast<std::size_t>(arr.size());
        const std::size_t count = avail < need ? avail : need;
        for (std::size_t i = 0; i < count; ++i) {
            const std::size_t byte_off = i * elem_bytes;
            const std::size_t word_idx = byte_off / 8;
            const unsigned bit_shift = static_cast<unsigned>((byte_off % 8) * 8);
            const U u = static_cast<U>(ext[word_idx] >> bit_shift);
            arr.flat_elem(static_cast<int>(i)) = static_cast<ElemT>(u);
        }
    }
};

inline _rng_engine& _rng_state() {
    static thread_local _rng_engine gen;
    return gen;
}

// ── Is this an ARRAY harvest? ───────────────────────────────────
//
// RANDOM_NUMBER's HARVEST is either a REAL scalar or a REAL array (F2018
// 16.9.157), and the two cases need different bodies, so each gets its own
// overload.  The array overloads spell their parameter ``X&``/``X&&``, so
// without a constraint on either, ``call random_number(a)`` with an array ``a``
// matches both and partial ordering cannot break the tie — hence the scalar
// overload below excludes arrays and this test is what excludes scalars.
// Disjoint by construction, so no call is ambiguous.
//
// The test is the runtime's ONE spelling for "an array-shaped operand":
// ``size()`` (element count) + ``flat_elem(i)`` (0-based, column-major element
// access) — the same pair write.h's has_size_and_bracket classifies an operand
// by, and the one ``f2c::arr``, ``farrs``/``farrs_view``, ``ptr_array``, the
// section views and the descriptor mirror all answer.  It is deliberately NOT
// ``data()``+``capacity()``: that pair is missing from exactly the two shapes
// this must reach — the native-Fortran DESCRIPTOR (``fortran_array``, which has
// a ``data`` FIELD and no ``data()`` member, and whose elements are addressed
// through its recorded span) and the descriptor's OWN section view — and it
// says nothing about element ORDER, while ``flat_elem`` is the accessor every
// view defines in column-major order.  ``size()`` alone would be too weak, and
// ``flat_elem``'s return type is what spells the element type the
// floating-point constraint below is applied to.
//
// It has to be spelled here rather than reused from write.h or
// fortran_descriptor.h: both are included AFTER this header, and ``arr`` itself
// is not even declared yet, so the signature is written on a dependent type.
//
// RANK- AND KIND-NEUTRAL by construction: every container answers it for any
// rank (a rank-2 array exposes the same two members), so ONE overload serves
// every rank and every storage the headers support.
//
// The element type must be FLOATING POINT, because that is the standard's own
// constraint on HARVEST and it is what keeps a container-shaped NON-array out:
// ``fstring``/``substr_proxy`` answer size()+flat_elem too, and a trait keyed
// on the shape alone would bind them to the array overload and write chars into
// the string's buffer.
template<typename A, typename = void>
struct _array_elem_type {
    using type = void;   // not an array container: no element type
};

template<typename A>
struct _array_elem_type<A, std::void_t<decltype(std::declval<A&>().size()),
                                       decltype(std::declval<A&>().flat_elem(0))>> {
    using type = std::remove_cv_t<std::remove_reference_t<
        decltype(std::declval<A&>().flat_elem(0))>>;
};

template<typename A>
struct _is_array_harvest
    : std::is_floating_point<typename _array_elem_type<A>::type> {};

inline void random_number(f2c_r4& r) {
    r = static_cast<f2c_r4>(_rng_state().next_u64() >> 40) * (1.0f / 16777216.0f);
}

inline void random_number(f2c_r8& r) {
    r = static_cast<f2c_r8>(_rng_state().next_u64() >> 11) * (1.0 / 9007199254740992.0);
}

template<typename T>
inline void random_number(common_ref<T> r) {
    T t;
    random_number(t);
    r = t;
}

// RANDOM_NUMBER into any real kind: the argument is the file's default REAL,
// or another kind not covered by the direct overloads above.  Arrays are
// excluded — they have their own overload below, and without the exclusion
// the two are ambiguous.
template<typename R,
         typename std::enable_if<!std::is_same<R, f2c_r4>::value &&
                                 !std::is_same<R, f2c_r8>::value &&
                                 !is_common_ref<std::decay_t<R>>::value &&
                                 !_is_array_harvest<R>::value, int>::type = 0>
inline void random_number(R& r) {
    f2c_r8 t;
    random_number(t);
    r = static_cast<R>(t);
}

// RANDOM_NUMBER into an ARRAY harvest (F2018 16.9.157): ONE draw per ELEMENT of
// HARVEST, in array element order.  The walk is the container's OWN
// ``flat_elem(i)`` over ``size()`` elements, and ``flat_elem`` is defined by
// every array shape in this runtime as the 0-based COLUMN-MAJOR element — so
// this walk IS "array element order" for every rank without the intrinsic
// knowing anything about the storage, and without assuming the elements are a
// contiguous run (a stepped or strided section view's elements are not).
//
// The draw itself is DELEGATED to the scalar overload for the element type, so
// the per-kind behaviour (the f2c_r4 form and the template that covers every
// other real kind) lives in exactly one place and this overload stays both rank-
// and kind-neutral.  That delegation is also why it must be declared after the
// two scalar overloads.
//
// Before this overload existed, an array bound the scalar body above, which
// does ``r = static_cast<R>(t)`` — ONE scalar draw, spread over the array: a
// rank-1 ``arr<T,1>`` silently came out all zeros after
// ``real :: x(3); call random_number(x)``, and a rank-2 one did not even
// compile.
template<typename A,
         typename std::enable_if<_is_array_harvest<A>::value, int>::type = 0>
inline void random_number(A& a) {
    const int n = static_cast<int>(a.size());
    for (int i = 0; i < n; ++i) random_number(a.flat_elem(i));
}

// RANDOM_NUMBER into an array SECTION: ``call random_number(a(2:5))`` lowers to
// the section accessor's return value, which is a non-owning VIEW and an
// RVALUE — a temporary.  An ``X&`` parameter cannot bind a temporary, so the
// overload above is not a candidate for it and the call does not build at all.
//
// This overload is that missing candidate, and it is DELIBERATELY the mirror of
// the one above rather than a second mechanism: the forwarded object still
// answers the same size()+flat_elem contract (every section view does — the
// section is a window onto the parent's storage, so writing an element through
// the view writes the parent's element), so it simply delegates to the lvalue
// overload and the whole array ORDER question stays answered in one place.
// The guard must be an lvalue-reference test, not another shape test: for an
// lvalue argument an ``A&&`` parameter deduces ``A`` to ``X&``, and switching
// this overload off there is exactly what keeps the two from being ambiguous.
template<typename A,
         typename std::enable_if<_is_array_harvest<A>::value &&
                                 !std::is_lvalue_reference<A>::value, int>::type = 0>
inline void random_number(A&& a) {
    random_number(a);   // ``a`` names the temporary: binds the A& overload
}

// RANDOM_SEED([SIZE, PUT, GET]) — F2018 16.9.157, an intrinsic SUBROUTINE
// whose three arguments are OPTIONAL, mutually exclusive and at most one per
// call.  Lowering emits either the zero-argument form ``f2c::random_seed()``
// or the 3-slot form ``f2c::random_seed(size, put, get)`` with omitted slots
// as ``nullptr`` (or runtime-checked conditional pointers when forwarding
// OPTIONAL dummies).
template<typename T>
struct _is_fortran_int
    : std::integral_constant<bool,
          std::is_integral<T>::value &&
          !std::is_same<T, bool>::value &&
          !std::is_same<T, char>::value> {};

template<typename A>
struct _is_int_array_seed
    : _is_fortran_int<typename _array_elem_type<std::remove_cv_t<A>>::type> {};

template<typename T,
         typename std::enable_if<_is_fortran_int<T>::value, int>::type = 0>
inline bool _random_seed_apply_size(T* out) {
    if (out == nullptr) return false;
    *out = static_cast<T>(_rng_state().seed_size(sizeof(T)));
    return true;
}

template<typename A,
         typename std::enable_if<_is_int_array_seed<A>::value, int>::type = 0>
inline bool _random_seed_apply_put(const A* arr) {
    if (arr == nullptr) return false;
    using ElemT = typename _array_elem_type<std::remove_cv_t<A>>::type;
    _rng_state().template put_seed<ElemT>(*arr);
    return true;
}

template<typename A,
         typename std::enable_if<_is_int_array_seed<A>::value, int>::type = 0>
inline bool _random_seed_apply_put(const A& arr) {
    using ElemT = typename _array_elem_type<std::remove_cv_t<A>>::type;
    _rng_state().template put_seed<ElemT>(arr);
    return true;
}

template<typename A,
         typename std::enable_if<_is_int_array_seed<A>::value, int>::type = 0>
inline bool _random_seed_apply_get(A* arr) {
    if (arr == nullptr) return false;
    using ElemT = typename _array_elem_type<std::remove_cv_t<A>>::type;
    _rng_state().template get_seed<ElemT>(*arr);
    return true;
}

template<typename A,
         typename std::enable_if<_is_int_array_seed<A>::value, int>::type = 0>
inline bool _random_seed_apply_get(A& arr) {
    using ElemT = typename _array_elem_type<std::remove_cv_t<A>>::type;
    _rng_state().template get_seed<ElemT>(arr);
    return true;
}

template<typename A,
         typename std::enable_if<_is_int_array_seed<std::remove_reference_t<A>>::value &&
                                 !std::is_lvalue_reference<A>::value, int>::type = 0>
inline bool _random_seed_apply_get(A&& arr) {
    return _random_seed_apply_get(arr);
}

inline void random_seed() {
    _rng_state().seed_entropy();
}

template<typename S, typename P, typename G>
inline void random_seed(S&& size_arg, P&& put_arg, G&& get_arg) {
    bool handled = false;
    if constexpr (!std::is_same_v<std::decay_t<S>, std::nullptr_t>) {
        handled = _random_seed_apply_size(std::forward<S>(size_arg)) || handled;
    } else {
        (void)size_arg;
    }
    if constexpr (!std::is_same_v<std::decay_t<P>, std::nullptr_t>) {
        handled = _random_seed_apply_put(std::forward<P>(put_arg)) || handled;
    } else {
        (void)put_arg;
    }
    if constexpr (!std::is_same_v<std::decay_t<G>, std::nullptr_t>) {
        handled = _random_seed_apply_get(std::forward<G>(get_arg)) || handled;
    } else {
        (void)get_arg;
    }
    if (!handled) random_seed();
}

// RANDOM_INIT(REPEATABLE, IMAGE_DISTINCT) — F2018 16.9.156, an intrinsic
// SUBROUTINE that RESEEDS the processor's generator.
//
// * REPEATABLE true -> the sequence must be reproducible from one run to the
//   next, so the seed is the FIXED one below rather than the entropy source.
//   false -> the processor picks it, i.e. the entropy source again, which is
//   what makes two RE-INITIALIZATIONS differ (gap_dg_random_init_2's
//   ``call random_init(.true., .false.)`` twice, expecting different draws
//   the second time).
// * IMAGE_DISTINCT is meaningful only for coarray images, which this runtime
//   does not model: every execution is image one, so the flag cannot change
//   the seed without contradicting the sequence REPEATABLE promises.
//
// The seed is drawn from the SAME generator object RANDOM_NUMBER reads and
// RANDOM_SEED resets (``_rng_state``), because the standard defines all three
// as acting on one processor state.
inline void random_init(f2c_l4 repeatable, f2c_l4 /*image_distinct*/) {
    if (repeatable) {
        _rng_state().seed_fixed(0x5eed1234ULL);
    } else {
        _rng_state().seed_entropy();
    }
}

// ETIME — gfortran extension, returns user+system CPU time
// CALL ETIME(ARRAY, TOTIM) — ARRAY(1) = user, ARRAY(2) = system, TOTIM = total
//
// The width is the ACTUAL's declared kind, so the overload set is a template
// rather than one pair of functions per kind.  Spelling them out for f2c_r4
// alone left every other kind uncompilable: the i8 configuration passes
// --int8 --real8, where a source's default REAL becomes an f2c_r8, and
// ``T1 = ETIME(TARRAY)`` then emitted ``f2c::etime(double*)`` with no
// candidate.  No r4-only test could see that (the one e2e case writes
// ``real(kind=4)``, which stays f2c_r4 under --real8).  A template covers
// every kind that can be emitted, which is the shape of the requirement.
template <typename T,
          typename std::enable_if<std::is_floating_point<T>::value, int>::type = 0>
inline void etime(T* array, T* totim) {
    struct tms cpu;
    times(&cpu);
    const T ticks = static_cast<T>(sysconf(_SC_CLK_TCK));
    array[0] = static_cast<T>(cpu.tms_utime) / ticks;
    array[1] = static_cast<T>(cpu.tms_stime) / ticks;
    *totim = array[0] + array[1];
}

// The FUNCTION form of the same intrinsic: ``T = ETIME(ARRAY)`` fills the
// ARRAY slots exactly as the subroutine does and RETURNS the total.  One
// computation, two shapes — gfortran provides both, and the corpus uses this
// one (LAPACK INSTALL/dsecnd_INT_ETIME.f, whose ``T1 = ETIME(TARRAY)``
// previously emitted a call no overload accepted).  Delegating to the
// subroutine keeps the two answers identical by construction.
template <typename T,
          typename std::enable_if<std::is_floating_point<T>::value, int>::type = 0>
inline T etime(T* array) {
    T total;
    etime(array, &total);
    return total;
}

// MVBITS(FROM, FROMPOS, LEN, TO, TOPOS) — F2018 16.9.140, an ELEMENTAL
// intrinsic SUBROUTINE.  FROM, FROMPOS, LEN and TOPOS are INTENT(IN) and TO
// is INTENT(INOUT): the LEN-bit field of FROM starting at FROMPOS replaces
// the same-width field of TO starting at TOPOS, and the bits of TO outside
// that field are unchanged.  Bit 0 is an integer's least significant bit,
// and the standard requires FROMPOS+LEN <= BIT_SIZE(FROM) and
// TOPOS+LEN <= BIT_SIZE(TO).
//
// Every FROMPOS/LEN/TOPOS carries its OWN kind (the standard's interface
// spells them k2/k3/k4) while FROM and TO share one (k1), so each is its own
// template parameter and the copy runs through the operand's UNSIGNED
// counterpart: a signed right shift would sign-extend FROM's field, and
// shifting a set bit up into the sign position of a signed integer is
// undefined.
//
// F and T are reduced through ``intrinsic_scalar_t`` first.  An operand may
// arrive as a REFERENCE WRAPPER — a COMMON-block member is a
// ``common_ref<T>`` — and ``std::make_unsigned`` only accepts an integer
// type, so the wrapper made the whole template ill-formed:
//
//     error: invalid use of incomplete type
//            'class std::__make_unsigned_selector<f2c::common_ref<int>, ...>'
//
// NASTRAN-95's mis/ifp1.f, ifp1c.f, ifp1e.f, ifp1xy.f and ifp1pc.f call
// ``MVBITS ( ..., K, L, JW(1), ...)`` with the FROM operand in COMMON, and
// each of those translation units failed to compile.
template <typename F, typename P, typename L, typename T, typename TP>
inline void mvbits(F from, P frompos, L len, T&& to, TP topos) {
    using FS = intrinsic_scalar_t<std::decay_t<F>>;
    using TS = intrinsic_scalar_t<std::decay_t<T>>;
    using UF = typename std::make_unsigned<FS>::type;
    using UT = typename std::make_unsigned<TS>::type;
    const UF uf = static_cast<UF>(from);
    UT ut = static_cast<UT>(to);
    const int fp = static_cast<int>(frompos);
    const int tp = static_cast<int>(topos);
    const int n = static_cast<int>(len);
    for (int i = 0; i < n; ++i) {
        const int sh = tp + i;
        const UT bit = static_cast<UT>((uf >> static_cast<unsigned>(fp + i)) & UF(1));
        ut = static_cast<UT>((ut & ~(UT(1) << sh)) | (bit << sh));
    }
    to = static_cast<TS>(ut);
}

// SYSTEM_CLOCK([COUNT, COUNT_RATE, COUNT_MAX]) — F2018 16.9.189, an intrinsic
// SUBROUTINE.  All three arguments are OPTIONAL and INTENT(OUT): COUNT is the
// value of the processor clock, COUNT_RATE the number of clock counts per
// second, and COUNT_MAX the largest value COUNT takes before it wraps.
//
// The clock is the STEADY clock at millisecond resolution.  The standard
// requires COUNT to advance as time passes and to wrap at COUNT_MAX, which
// only a monotonic source guarantees — a wall clock can step backwards, and
// then COUNT would decrease.  gfortran likewise answers COUNT_RATE = 1000.
// COUNT_MAX is COUNT's own type maximum: the standard requires the two to
// have the same kind (it is that kind which selects the rate), so they share
// a template parameter like FROMPOS/LEN/TOPOS do not.
template <typename C, typename R = C, typename M = C>
inline void system_clock(C* count = nullptr, R* rate = nullptr,
                         M* max = nullptr) {
    if (count != nullptr) {
        using UC = typename std::make_unsigned<C>::type;
        const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
        // The wrapping cast goes through C's UNSIGNED counterpart: the
        // standard states COUNT wraps to zero at COUNT_MAX, while a plain
        // narrowing cast is implementation-defined.
        *count = static_cast<C>(static_cast<UC>(static_cast<f2c_i8>(ms)));
    }
    if (rate != nullptr) *rate = static_cast<R>(1000);
    if (max != nullptr) *max = static_cast<M>(std::numeric_limits<C>::max());
}

// CALL SYSTEM_CLOCK() with every argument absent assigns nothing — there is
// no object to write, so the call is already complete.  The template above
// cannot be called this way (no argument deduces C), and all three arguments
// are optional in the standard.
inline void system_clock() {}

// RAND — Sun/HP Fortran extension, returns uniform random in [0, 1)
//
// The FLAG argument is OPTIONAL, and it is a RESET flag rather than a
// seed: a non-zero value restarts the generator's sequence, a missing one
// continues it.  So the state lives here, shared by the two spellings —
// the source reference writes either ``rand(flag)`` or, as in
// gap_dg_transfer_array_intrinsic_2's ``(/(rand(), i = 1, 16)/)``, a bare
// ``rand()``, and the second one needs a zero-argument form to call at all.
inline f2c_i4& _rand_state() {
    static f2c_i4 state = 0;
    return state;
}

inline f2c_r4 _rand_next() {
    f2c_i4& state = _rand_state();
    state = state * 1103515245 + 12345;
    return static_cast<f2c_r4>(state & 0x7fffffff) / 2147483648.0f;
}

inline f2c_r4 rand(f2c_i4 flag) {
    if (flag) _rand_state() = 0;
    return _rand_next();
}

inline f2c_r4 rand() { return _rand_next(); }

// (f2c_i4 IS int32_t, so a separate rand(int32_t) would be a redefinition
// of the rand(f2c_i4) overload above.)

// CONSTEXPR: KIND and the model inquiries read only the argument's TYPE, so
// their value is a compile-time fact the reference compiler folds.  That
// folding is observable — a branch guarded by ``SELECTED_REAL_KIND(...) /=
// KIND(...)`` over constants is dead, and gfortran drops the call inside it
// (a test whose arm names an undefined procedure still links).  Leaving them
// runtime-inline kept the branch alive in the generated C++ and the link
// failed on that never-taken call (gap_dg_selected_real_kind_2).
constexpr f2c_i4 kind(float) { return 4; }
constexpr f2c_i4 kind(double) { return 8; }
constexpr f2c_i4 kind(int) { return 4; }
constexpr f2c_i4 kind(long) { return 8; }
constexpr f2c_i4 kind(long long) { return 8; }
// The two narrow INTEGER widths.  KIND(x) is the kind of x's TYPE
// (F2018 16.9.100), and ``INTEGER*1``/``INTEGER*2`` are the kinds 1 and 2 —
// without these overloads ``KIND(count(mask, kind=1))`` fell through to the
// ``int`` overload through integral promotion and answered 4 (measured:
// gap_dg_zero_sized_8).
constexpr f2c_i4 kind(signed char) { return 1; }
constexpr f2c_i4 kind(unsigned char) { return 1; }
constexpr f2c_i4 kind(short) { return 2; }
constexpr f2c_i4 kind(unsigned short) { return 2; }
constexpr f2c_i4 kind(unsigned int) { return 4; }
constexpr f2c_i4 kind(unsigned long) { return 8; }
constexpr f2c_i4 kind(unsigned long long) { return 8; }
constexpr f2c_i4 kind(const char *) { return 1; }

// ── SELECTED_INT_KIND / SELECTED_REAL_KIND / SELECTED_CHAR_KIND ──────
//
// Each returns a KIND value, and F2018 16.9.167 / 16.9.169 / 16.9.166 make
// that result's type the DEFAULT INTEGER — the same rule LEN / INDEX /
// FLOOR / NINT state, and the same consequence: the result kind appears
// nowhere in the argument list, so it cannot be deduced and the CALLER names
// it.  ``R`` is that name (``f2c::selected_char_kind<f2c_i8>(...)`` under
// -i8); the default keeps every hand-written use compiling.
//
// Pinning the result to ``f2c_i4`` was a wrong-VALUE defect, not a width
// formality: ``kind(selected_char_kind(""))`` answered 4 under -i8 where the
// reference answers 8, because the inquiry reads the type of the value it is
// handed (measured: gap_dg_selected_char_kind_1's 11th assertion).
template<typename R = f2c_i4>
constexpr R selected_int_kind(f2c_i4 n) {
    return static_cast<R>((n <= 4) ? 4 : (n <= 9) ? 4 : 8);
}

// SELECTED_CHAR_KIND(NAME) — F2018 16.9.166.  One of the two character SETS
// this runtime models: ASCII (kind 1 on every supported target) and DEFAULT
// (the processor's default character kind, also 1 here).  The argument is a
// CHARACTER scalar, and its comparison follows Fortran's space-padded rule —
// trailing blanks of the actual do not take part — so the view's length, not
// a NUL terminator, bounds it.  Any other NAME, or a kind the processor does
// not support, answers -1 (the standard's "no such kind" value).
//
// Both spellings the generated code produces bind here: the CHARACTER
// variable (``fstring_view`` when the dummy is assumed-length) and the
// literal (``const char*``).  NAME is a Fortran name, so the comparison is
// case-INSENSITIVE (F2018 6.3.1: names are case insensitive) — the corpus
// writes ``selected_char_kind("defauLt")`` and expects 1.
inline f2c_i4 _selected_char_kind_name(const char* s, std::size_t len) {
    std::string n(s ? s : "", s ? len : 0);
    while (!n.empty() && n.back() == ' ') n.pop_back();
    for (char& c : n) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    if (n == "ascii" || n == "default") return 1;
    if (n == "iso_10646") return 4;
    return -1;
}
template<typename R = f2c_i4, typename S, typename = std::enable_if_t<
    std::is_convertible_v<decltype(std::declval<const S&>().data()),
                          const char*>>>
inline R selected_char_kind(const S& name) {
    return static_cast<R>(_selected_char_kind_name(name.data(), name.size()));
}
template<typename R = f2c_i4>
inline R selected_char_kind(const char* name) {
    return static_cast<R>(_selected_char_kind_name(
        name, name ? std::strlen(name) : 0));
}

// SELECTED_REAL_KIND([P, R, RADIX]) — F2018 16.9.170.  Answers the kind of a
// REAL type with at least P decimal digits of precision, decimal exponent
// range R, and RADIX; -1 when the precision is unavailable, -2 when the
// range is, -3 when the radix is, and -5 when NONE of the requested kinds
// exists — the standard's own encodings, which is why the negative answers
// are summed rather than short-circuited.
//
// The two real kinds this runtime has are SINGLE (f2c_r4: 6 digits, range
// 37) and DOUBLE (f2c_r8: 15 digits, range 307); a request beyond double
// therefore has no kind, and answers -1/-2 exactly as gfortran does for
// ``selected_real_kind(p=40)``.
template<typename R = f2c_i4>
constexpr R selected_real_kind(f2c_i4 p = 0, f2c_i4 r = 0,
                               f2c_i4 radix = 2) {
    if (radix != 2) return static_cast<R>(-5);   // no supported real type has another radix
    const bool ok4 = (p == 0 || p <= 6) && (r == 0 || r <= 37);
    if (ok4) return static_cast<R>(4);
    const bool p_ok8 = (p == 0 || p <= 15);
    const bool r_ok8 = (r == 0 || r <= 307);
    if (p_ok8 && r_ok8) return static_cast<R>(8);
    // Report WHICH request is unsatisfiable, the standard's three codes.
    f2c_i4 res = 0;
    if (p != 0 && p > 15) res += -1;
    if (r != 0 && r > 307) res += -2;
    return static_cast<R>(res == 0 ? -5 : res);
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
inline f2c_l4 ieee_is_nan(T x) {
    return f2c_l4(std::isnan(x) ? F2C_LOGICAL_TRUE_4 : 0);
}

// IEEE_IS_FINITE(X) — F2018 16.11.8: true iff X is finite, i.e. neither
// infinite nor NaN.  Deliberately the same shape as IEEE_IS_NAN directly
// above (a template over the argument's type, DEFAULT LOGICAL result), since
// the standard gives the two the same signature and the same module.
template<typename T>
inline f2c_l4 ieee_is_finite(T x) {
    return f2c_l4(std::isfinite(x) ? F2C_LOGICAL_TRUE_4 : 0);
}

// ── IEEE_SUPPORT_* — does the processor support the feature ───
//
// `IEEE_SUPPORT_INF(X)` / `IEEE_SUPPORT_NAN(X)` are INQUIRY procedures of
// the intrinsic module IEEE_ARITHMETIC: they ask whether the processor
// supports that class of value, and the standard lets the answer be a
// constant known at compile time (F2018 16.11.11).  Every target alforce
// emits for has IEEE infinities and NaNs, so the answer is TRUE — which is
// also what gfortran itself folds them to (measured at -O0, so not merely
// an optimisation).
//
// They are NOT in FORTRAN_INTRINSIC_TO_C: they arrive through
// `USE, INTRINSIC :: IEEE_ARITHMETIC`, so gfortran gives them MODULE-mangled
// linker names (`__ieee_arithmetic_MOD_ieee_support_inf_4`).  Emitting the
// plain Fortran spelling instead produced `ieee_support_inf_`, a symbol that
// exists nowhere — the link failure this fixes (SRC/ieeeck.cpp).
//
// The result is a DEFAULT LOGICAL (f2c_l4, -1 for true).
inline f2c_l4 ieee_support_inf(const f2c_r4&)  { return F2C_TRUE4; }
inline f2c_l4 ieee_support_inf(const f2c_r8&)  { return F2C_TRUE4; }
inline f2c_l4 ieee_support_inf(const f2c_c8&)  { return F2C_TRUE4; }
inline f2c_l4 ieee_support_inf(const f2c_c16&) { return F2C_TRUE4; }
inline f2c_l4 ieee_support_nan(const f2c_r4&)  { return F2C_TRUE4; }
inline f2c_l4 ieee_support_nan(const f2c_r8&)  { return F2C_TRUE4; }
inline f2c_l4 ieee_support_nan(const f2c_c8&)  { return F2C_TRUE4; }
inline f2c_l4 ieee_support_nan(const f2c_c16&) { return F2C_TRUE4; }

// NEW_LINE(C) — F2018 16.9.142: the character that ends output records for
// characters of the argument's kind.  On every platform this transpiler
// targets (Linux/macOS/Windows console) that is ASCII LF, and gfortran emits
// '\n' for it (verified: `gfortran -fdump-tree-original` renders
// `new_line('a')` as the constant 10).  The argument is a length-1 CHARACTER
// of any kind, which the call site lowers to whatever string form its source
// used (a `const char*` literal, an `fstring<1>`, ...), so it is taken
// generically and ignored — the result is the same for every kind here.
template<typename T>
inline char new_line(const T&) { return '\n'; }

} // namespace f2c
