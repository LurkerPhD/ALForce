// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Common definitions
// Include this header in all generated C++ files.
// ═══════════════════════════════════════════════════════════════
#pragma once

// Disable Eigen internal assertions (bounds checking in operator() etc.)
// so that generated code can match Fortran's out-of-bounds semantics.
#ifndef EIGEN_NO_DEBUG
#define EIGEN_NO_DEBUG
#endif

// ── Standard headers ──
#include <cstdint>
#include <cstddef>   // for nullptr_t
#include <cstdio>
#include <cstdlib>
#include <cerrno>    // errno macro for C++ standard library compatibility
#include <cmath>
#include <limits>
#include <cstring>
#include <cstdarg>
#include <type_traits>
#include <vector>
#include <algorithm>

// ── Platform export macros ──
#if defined(_WIN32) || defined(_WIN64)
  #ifdef F2C_EXPORTS
    #define F2C_API __declspec(dllexport)
  #else
    #define F2C_API __declspec(dllimport)
  #endif
#else
  #define F2C_API __attribute__((visibility("default")))
#endif

// ── Character buffer helper (for CHARACTER*(*) function result) ──
// Copies a string to a char buffer with Fortran space-padding semantics
inline void f2c_strcpy(char* dst, size_t dst_len, const char* src, size_t src_len) {
    size_t copy = src_len < dst_len ? src_len : dst_len;
    if (copy) std::memcpy(dst, src, copy);
    for (size_t i = copy; i < dst_len; i++) dst[i] = ' ';
}

// ── Fortran type aliases (adjust to match compiler flags) ──
// Default: matches gfortran/ifort defaults on x86_64 Linux
// When -DF2C_REAL_IS_DOUBLE is defined (to match -fdefault-real-8),
// f2c_real becomes double instead of float.
// When -DF2C_INTEGER_IS_I8 is defined (to match -fdefault-integer-8),
// f2c_integer becomes int64_t instead of int32_t.

#ifdef F2C_INTEGER_IS_I8
using f2c_integer = int64_t;     // INTEGER (default kind) → int64_t (-i8)
#else
using f2c_integer = int32_t;     // INTEGER (default kind)
#endif
using f2c_len     = f2c_integer; // Hidden CHARACTER length parameter (same size)

using f2c_i1      = int8_t;      // INTEGER*1 / BYTE (always 1 byte)
using f2c_i2      = int16_t;     // INTEGER*2
using f2c_i4      = int32_t;     // INTEGER*4 (always 4 bytes)
using f2c_i8      = int64_t;     // INTEGER*8
using f2c_i16     = __int128;    // INTEGER*16 (GNU extension; gfortran-only)

#ifdef F2C_REAL_IS_DOUBLE
using f2c_real    = double;      // REAL (default kind) → double (-r8)
#else
using f2c_real    = float;       // REAL (default kind)
#endif

using f2c_r4      = float;       // REAL*4 (always 4 bytes)
using f2c_r8      = double;      // REAL*8 (always 8 bytes)
#if defined(F2C_REAL_IS_DOUBLE) && defined(F2C_FC_GFORTRAN)
// gfortran -fdefault-real-8 (-r8): DOUBLE PRECISION promoted to 16 bytes
// (ifort -r8 keeps DOUBLE PRECISION at 8 bytes)
using f2c_r16     = long double;
using f2c_double  = long double;
#else
using f2c_r16     = long double;
using f2c_double  = double;      // REAL*8, DOUBLE PRECISION (always 8 bytes
                                   // unless gfortran -fdefault-real-8 promotes to 16)
#endif
                                   // are 8 bytes (DOUBLE PRECISION is NOT promoted to 16 bytes).

using f2c_ptr_int = intptr_t;     // Pointer-sized integer (for Cray pointers, LOC())

// ── Type-erased IOSTAT variable ──
// Accepts both f2c_integer (default kind) and explicitly-kinded integers
// (e.g., f2c_i4) via template bind(). The IOSTAT value is always small
// enough to truncate safely.
struct iostat_var {
    void* ptr = nullptr;
    size_t elem_size = 0;

    bool is_bound() const { return ptr != nullptr; }

    template<typename T>
    void bind(T& v) {
        ptr = &v;
        elem_size = sizeof(T);
    }

    void assign(f2c_integer val) {
        if (!ptr) return;
        if (elem_size == sizeof(f2c_integer)) {
            *static_cast<f2c_integer*>(ptr) = val;
        } else if (elem_size == sizeof(int32_t)) {
            *static_cast<int32_t*>(ptr) = static_cast<int32_t>(val);
        } else if (elem_size == sizeof(int16_t)) {
            *static_cast<int16_t*>(ptr) = static_cast<int16_t>(val);
        } else if (elem_size == sizeof(int8_t)) {
            *static_cast<int8_t*>(ptr) = static_cast<int8_t>(val);
        }
    }
};

// LOGICAL: distinct type for template dispatch (Fortran .TRUE. = -1, .FALSE. = 0)
// With -fdefault-integer-8 (-i8), LOGICAL promotes to 8 bytes for both gfortran and ifort.
#ifdef F2C_INTEGER_IS_I8
using f2c_logical_t = int64_t;   // -i8: 8-byte logical
#else
using f2c_logical_t = int32_t;
#endif
struct f2c_logical {
    f2c_logical_t val;
    constexpr f2c_logical() : val(0) {}
    constexpr f2c_logical(f2c_logical_t v) : val(v) {}
    constexpr operator f2c_logical_t() const { return val; }
    explicit constexpr operator bool() const { return val != 0; }
    f2c_logical& operator=(f2c_logical_t v) { val = v; return *this; }
    f2c_logical operator!() const { return f2c_logical(val ? 0 : -1); }
    friend f2c_logical operator&&(f2c_logical a, f2c_logical b) { return f2c_logical(a.val && b.val ? -1 : 0); }
    friend f2c_logical operator||(f2c_logical a, f2c_logical b) { return f2c_logical(a.val || b.val ? -1 : 0); }
    friend f2c_logical operator&&(bool a, f2c_logical b) { return f2c_logical(a && b.val ? -1 : 0); }
    friend f2c_logical operator||(bool a, f2c_logical b) { return f2c_logical(a || b.val ? -1 : 0); }
    friend f2c_logical operator&&(f2c_logical a, bool b) { return f2c_logical(a.val && b ? -1 : 0); }
    friend f2c_logical operator||(f2c_logical a, bool b) { return f2c_logical(a.val || b ? -1 : 0); }
    friend f2c_logical operator==(f2c_logical a, f2c_logical b) { return f2c_logical(a.val == b.val ? -1 : 0); }
    friend f2c_logical operator!=(f2c_logical a, f2c_logical b) { return f2c_logical(a.val != b.val ? -1 : 0); }
    friend f2c_logical operator==(f2c_logical a, bool b) { return f2c_logical(static_cast<bool>(a) == b ? -1 : 0); }
    friend f2c_logical operator!=(f2c_logical a, bool b) { return f2c_logical(static_cast<bool>(a) != b ? -1 : 0); }
    friend f2c_logical operator==(bool a, f2c_logical b) { return f2c_logical(a == static_cast<bool>(b) ? -1 : 0); }
    friend f2c_logical operator!=(bool a, f2c_logical b) { return f2c_logical(a != static_cast<bool>(b) ? -1 : 0); }
};

using f2c_l1      = int8_t;      // LOGICAL*1
using f2c_l2      = int16_t;     // LOGICAL*2

// LOGICAL*8: distinct type (like f2c_logical) so list-directed output
// prints T/F.  gfortran and ifort both support LOGICAL*8 (8-byte logical).
struct f2c_l8 {
    int64_t val;
    constexpr f2c_l8() : val(0) {}
    constexpr f2c_l8(int64_t v) : val(v) {}
    constexpr operator int64_t() const { return val; }
    explicit constexpr operator bool() const { return val != 0; }
    f2c_l8& operator=(int64_t v) { val = v; return *this; }
    f2c_l8 operator!() const { return f2c_l8(val ? 0 : -1); }
    friend f2c_l8 operator&&(f2c_l8 a, f2c_l8 b) { return f2c_l8(a.val && b.val ? -1 : 0); }
    friend f2c_l8 operator||(f2c_l8 a, f2c_l8 b) { return f2c_l8(a.val || b.val ? -1 : 0); }
    friend f2c_l8 operator&&(bool a, f2c_l8 b) { return f2c_l8(a && b.val ? -1 : 0); }
    friend f2c_l8 operator||(bool a, f2c_l8 b) { return f2c_l8(a || b.val ? -1 : 0); }
    friend f2c_l8 operator&&(f2c_l8 a, bool b) { return f2c_l8(a.val && b ? -1 : 0); }
    friend f2c_l8 operator||(f2c_l8 a, bool b) { return f2c_l8(a.val || b ? -1 : 0); }
    friend f2c_l8 operator==(f2c_l8 a, f2c_l8 b) { return f2c_l8(a.val == b.val ? -1 : 0); }
    friend f2c_l8 operator!=(f2c_l8 a, f2c_l8 b) { return f2c_l8(a.val != b.val ? -1 : 0); }
    friend f2c_l8 operator==(f2c_l8 a, bool b) { return f2c_l8(a.val == static_cast<int64_t>(b) ? -1 : 0); }
    friend f2c_l8 operator!=(f2c_l8 a, bool b) { return f2c_l8(a.val != static_cast<int64_t>(b) ? -1 : 0); }
    friend f2c_l8 operator==(bool a, f2c_l8 b) { return f2c_l8(static_cast<int64_t>(a) == b.val ? -1 : 0); }
    friend f2c_l8 operator!=(bool a, f2c_l8 b) { return f2c_l8(static_cast<int64_t>(a) != b.val ? -1 : 0); }
};

using f2c_l16     = __int128;    // LOGICAL*16 (GNU extension; gfortran-only)

struct f2c_c32;

// ── Complex types (Fortran memory layout) ──
struct f2c_complex;
struct f2c_dcomplex {
    f2c_r8 r, i;   // Always 8 bytes per component (COMPLEX*16 = 16 bytes total)
    f2c_dcomplex() : r(0), i(0) {}
    f2c_dcomplex(int v) : r(static_cast<f2c_r8>(v)), i(0) {}
    f2c_dcomplex(f2c_r4 v) : r(static_cast<f2c_r8>(v)), i(0) {}
    f2c_dcomplex(f2c_r8 vr, f2c_r8 vi = 0) : r(vr), i(vi) {}
    f2c_dcomplex(const f2c_complex& o);
    f2c_dcomplex& operator=(f2c_r8 v) { r = v; i = 0; return *this; }
    f2c_dcomplex& operator=(int v) { r = static_cast<f2c_r8>(v); i = 0; return *this; }
    f2c_dcomplex& operator=(const f2c_complex& o);
    // Fortran COMPLEX-to-REAL assignment: take real part
    operator f2c_r8() const { return r; }
};
struct f2c_complex  {
    f2c_r4 r, i;   // Always 4-byte float per component (COMPLEX*8 = 8 bytes total)
    f2c_complex() : r(0), i(0) {}
    f2c_complex(int v) : r(static_cast<f2c_r4>(v)), i(0) {}
    f2c_complex(f2c_r4 vr, f2c_r4 vi = 0) : r(vr), i(vi) {}
    f2c_complex& operator=(f2c_r4 v) { r = v; i = 0; return *this; }
    f2c_complex& operator=(f2c_r8 v) { r = static_cast<f2c_r4>(v); i = 0; return *this; }
    f2c_complex& operator=(int v) { r = static_cast<f2c_r4>(v); i = 0; return *this; }
    // Fortran COMPLEX-to-REAL assignment: take real part
    operator f2c_r4() const { return r; }
    // Allow implicit conversion from f2c_dcomplex (narrowing double → float for COMPLEX*8)
    f2c_complex& operator=(const f2c_dcomplex& o) {
        r = static_cast<f2c_r4>(o.r);
        i = static_cast<f2c_r4>(o.i);
        return *this;
    }
};

// COMPLEX*32 (32 bytes total) — must be defined after f2c_complex and f2c_dcomplex
struct f2c_c32 {
    f2c_r16 r, i;
    f2c_c32() : r(0), i(0) {}
    f2c_c32(int v) : r(static_cast<f2c_r16>(v)), i(0) {}
    f2c_c32& operator=(const f2c_complex& o) {
        r = static_cast<f2c_r16>(o.r);
        i = static_cast<f2c_r16>(o.i);
        return *this;
    }
    f2c_c32& operator=(const f2c_dcomplex& o) {
        r = static_cast<f2c_r16>(o.r);
        i = static_cast<f2c_r16>(o.i);
        return *this;
    }
    size_t size() const { return sizeof(*this); }
    const void* data() const { return this; }
    void* data() { return this; }
};

// f2c_complex arithmetic with scalars (components are always f2c_r4 = float)
inline f2c_complex operator+(f2c_complex a, f2c_complex b) { return {a.r + b.r, a.i + b.i}; }
inline f2c_complex operator-(f2c_complex a, f2c_complex b) { return {a.r - b.r, a.i - b.i}; }
inline f2c_complex operator+(f2c_complex a) { return a; }
inline f2c_complex operator-(f2c_complex a) { return {-a.r, -a.i}; }
inline f2c_complex operator*(f2c_complex a, f2c_complex b) { return {a.r*b.r - a.i*b.i, a.r*b.i + a.i*b.r}; }
inline f2c_complex operator/(f2c_complex a, f2c_complex b) {
    double d = static_cast<double>(b.r)*b.r + static_cast<double>(b.i)*b.i;
    f2c_r4 rd = static_cast<f2c_r4>(d);
    return {static_cast<f2c_r4>((static_cast<double>(a.r)*b.r + static_cast<double>(a.i)*b.i) / d),
            static_cast<f2c_r4>((static_cast<double>(a.i)*b.r - static_cast<double>(a.r)*b.i) / d)};
}
inline f2c_complex operator+(f2c_complex a, f2c_real s) { return {a.r + static_cast<f2c_r4>(s), a.i}; }
inline f2c_complex operator-(f2c_complex a, f2c_real s) { return {a.r - static_cast<f2c_r4>(s), a.i}; }
inline f2c_complex operator*(f2c_complex a, f2c_real s) { return {a.r * static_cast<f2c_r4>(s), a.i * static_cast<f2c_r4>(s)}; }
inline f2c_complex operator/(f2c_complex a, f2c_real s) { return {a.r / static_cast<f2c_r4>(s), a.i / static_cast<f2c_r4>(s)}; }
inline f2c_complex operator+(f2c_real s, f2c_complex a) { return {static_cast<f2c_r4>(s) + a.r, a.i}; }
inline f2c_complex operator-(f2c_real s, f2c_complex a) { return {static_cast<f2c_r4>(s) - a.r, -a.i}; }
inline f2c_complex operator*(f2c_real s, f2c_complex a) { return {static_cast<f2c_r4>(s) * a.r, static_cast<f2c_r4>(s) * a.i}; }
inline f2c_complex operator/(f2c_real s, f2c_complex a) {
    // s / (zr,zi) = (s,0) / (zr,zi) = complex division, NOT element-wise
    double d = static_cast<double>(a.r)*a.r + static_cast<double>(a.i)*a.i;
    double sd = static_cast<double>(s);
    return {static_cast<f2c_r4>((sd * a.r) / d), static_cast<f2c_r4>((-sd * a.i) / d)};
}
// f2c_complex with integer scalars
inline f2c_complex operator+(f2c_complex a, int s) { return {a.r + static_cast<f2c_r4>(s), a.i}; }
inline f2c_complex operator-(f2c_complex a, int s) { return {a.r - static_cast<f2c_r4>(s), a.i}; }
inline f2c_complex operator*(f2c_complex a, int s) { return {a.r * static_cast<f2c_r4>(s), a.i * static_cast<f2c_r4>(s)}; }
inline f2c_complex operator/(f2c_complex a, int s) { return {a.r / static_cast<f2c_r4>(s), a.i / static_cast<f2c_r4>(s)}; }
inline f2c_complex operator+(int s, f2c_complex a) { return {static_cast<f2c_r4>(s) + a.r, a.i}; }
inline f2c_complex operator-(int s, f2c_complex a) { return {static_cast<f2c_r4>(s) - a.r, -a.i}; }
inline f2c_complex operator*(int s, f2c_complex a) { return {static_cast<f2c_r4>(s) * a.r, static_cast<f2c_r4>(s) * a.i}; }
inline f2c_complex operator/(int s, f2c_complex a) {
    // s / (zr,zi) = (s,0) / (zr,zi) = complex division, NOT element-wise
    double d = static_cast<double>(a.r)*a.r + static_cast<double>(a.i)*a.i;
    double sd = static_cast<double>(s);
    return {static_cast<f2c_r4>((sd * a.r) / d), static_cast<f2c_r4>((-sd * a.i) / d)};
}

inline f2c_dcomplex operator+(int s, f2c_dcomplex a) { return {static_cast<f2c_double>(s) + a.r, a.i}; }
inline f2c_dcomplex operator-(int s, f2c_dcomplex a) { return {static_cast<f2c_double>(s) - a.r, -a.i}; }
inline f2c_dcomplex operator*(int s, f2c_dcomplex a) { return {static_cast<f2c_double>(s) * a.r, static_cast<f2c_double>(s) * a.i}; }
inline f2c_dcomplex operator/(int s, f2c_dcomplex a) {
    double d = a.r*a.r + a.i*a.i;
    double sd = static_cast<double>(s);
    return {(sd * a.r) / d, (-sd * a.i) / d};
}
// f2c_complex comparison operators
inline f2c_logical operator==(f2c_complex a, f2c_complex b) { return f2c_logical(a.r == b.r && a.i == b.i ? -1 : 0); }
inline f2c_logical operator!=(f2c_complex a, f2c_complex b) { return f2c_logical(a.r != b.r || a.i != b.i ? -1 : 0); }
inline f2c_logical operator==(f2c_dcomplex a, f2c_dcomplex b) { return f2c_logical(a.r == b.r && a.i == b.i ? -1 : 0); }
inline f2c_logical operator!=(f2c_dcomplex a, f2c_dcomplex b) { return f2c_logical(a.r != b.r || a.i != b.i ? -1 : 0); }
// f2c_complex comparison with scalar (Fortran: imaginary part treated as zero)
inline f2c_logical operator==(f2c_complex a, f2c_real s) { return f2c_logical(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_complex a, f2c_real s) { return f2c_logical(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? -1 : 0); }
#ifndef F2C_REAL_IS_DOUBLE
// double → f2c_real (=float) and double → int are equally valid conversions,
// making operator==(f2c_complex, double) ambiguous without this overload.
inline f2c_logical operator==(f2c_complex a, double s) { return f2c_logical(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_complex a, double s) { return f2c_logical(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? -1 : 0); }
#endif
inline f2c_logical operator==(f2c_dcomplex a, f2c_double s) { return f2c_logical(a.r == s && a.i == f2c_r8{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_dcomplex a, f2c_double s) { return f2c_logical(a.r != s || a.i != f2c_r8{0} ? -1 : 0); }
#if defined(F2C_REAL_IS_DOUBLE) && defined(F2C_FC_GFORTRAN)
// gfortran -fdefault-real-8 promotes f2c_double to long double, so a plain
// double literal needs double→long double (promotion) while f2c_dcomplex→double
// (via operator f2c_r8) is equally valid — making operator==(f2c_dcomplex, double)
// ambiguous without this overload.
inline f2c_logical operator==(f2c_dcomplex a, double s) { return f2c_logical(a.r == static_cast<f2c_r8>(s) && a.i == f2c_r8{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_dcomplex a, double s) { return f2c_logical(a.r != static_cast<f2c_r8>(s) || a.i != f2c_r8{0} ? -1 : 0); }
#endif
inline f2c_logical operator==(f2c_complex a, int s) { return f2c_logical(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_complex a, int s) { return f2c_logical(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? -1 : 0); }
inline f2c_logical operator==(f2c_dcomplex a, int s) { return f2c_logical(a.r == static_cast<f2c_r8>(s) && a.i == f2c_r8{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_dcomplex a, int s) { return f2c_logical(a.r != static_cast<f2c_r8>(s) || a.i != f2c_r8{0} ? -1 : 0); }
// Mixed f2c_dcomplex ↔ f2c_complex comparisons
inline f2c_logical operator==(f2c_dcomplex a, f2c_complex b) { return f2c_logical(a.r == static_cast<f2c_r8>(b.r) && a.i == static_cast<f2c_r8>(b.i) ? -1 : 0); }
inline f2c_logical operator!=(f2c_dcomplex a, f2c_complex b) { return f2c_logical(a.r != static_cast<f2c_r8>(b.r) || a.i != static_cast<f2c_r8>(b.i) ? -1 : 0); }
inline f2c_logical operator==(f2c_complex a, f2c_dcomplex b) { return f2c_logical(static_cast<f2c_r8>(a.r) == b.r && static_cast<f2c_r8>(a.i) == b.i ? -1 : 0); }
inline f2c_logical operator!=(f2c_complex a, f2c_dcomplex b) { return f2c_logical(static_cast<f2c_r8>(a.r) != b.r || static_cast<f2c_r8>(a.i) != b.i ? -1 : 0); }

#ifndef F2C_REAL_IS_DOUBLE
// f2c_complex with f2c_double — needed when f2c_real is float (default) and f2c_double is double.
// When F2C_REAL_IS_DOUBLE, f2c_real == f2c_double == double, so the f2c_real overloads above suffice.
inline f2c_complex operator+(f2c_complex a, f2c_double s) { return {a.r + static_cast<f2c_r4>(s), a.i}; }
inline f2c_complex operator-(f2c_complex a, f2c_double s) { return {a.r - static_cast<f2c_r4>(s), a.i}; }
inline f2c_complex operator*(f2c_complex a, f2c_double s) { return {a.r * static_cast<f2c_r4>(s), a.i * static_cast<f2c_r4>(s)}; }
inline f2c_complex operator/(f2c_complex a, f2c_double s) { return {a.r / static_cast<f2c_r4>(s), a.i / static_cast<f2c_r4>(s)}; }
inline f2c_complex operator+(f2c_double s, f2c_complex a) { return {static_cast<f2c_r4>(s + a.r), static_cast<f2c_r4>(a.i)}; }
inline f2c_complex operator-(f2c_double s, f2c_complex a) { return {static_cast<f2c_r4>(s - a.r), static_cast<f2c_r4>(-a.i)}; }
inline f2c_complex operator*(f2c_double s, f2c_complex a) { return {static_cast<f2c_r4>(s * a.r), static_cast<f2c_r4>(s * a.i)}; }
inline f2c_complex operator/(f2c_double s, f2c_complex a) {
    double d = static_cast<double>(a.r)*a.r + static_cast<double>(a.i)*a.i;
    return {static_cast<f2c_r4>((s * a.r) / d), static_cast<f2c_r4>((-s * a.i) / d)};
}
#endif

// f2c_dcomplex conversion from f2c_complex (defined after f2c_complex is complete)
inline f2c_dcomplex::f2c_dcomplex(const f2c_complex& o) : r(static_cast<f2c_r8>(o.r)), i(static_cast<f2c_r8>(o.i)) {}
inline f2c_dcomplex& f2c_dcomplex::operator=(const f2c_complex& o) { r = static_cast<f2c_r8>(o.r); i = static_cast<f2c_r8>(o.i); return *this; }
inline f2c_dcomplex to_dcomplex(const f2c_complex& o) { return {static_cast<f2c_r8>(o.r), static_cast<f2c_r8>(o.i)}; }

// f2c_dcomplex compound assignment (needed by Eigen matmul)
inline f2c_dcomplex& operator+=(f2c_dcomplex& a, f2c_dcomplex b) { a.r += b.r; a.i += b.i; return a; }
inline f2c_dcomplex& operator-=(f2c_dcomplex& a, f2c_dcomplex b) { a.r -= b.r; a.i -= b.i; return a; }
inline f2c_dcomplex& operator*=(f2c_dcomplex& a, f2c_dcomplex b) { f2c_r8 tr = a.r*b.r - a.i*b.i; a.i = a.r*b.i + a.i*b.r; a.r = tr; return a; }
inline f2c_dcomplex& operator/=(f2c_dcomplex& a, f2c_dcomplex b) { f2c_double d = b.r*b.r + b.i*b.i; f2c_r8 tr = (a.r*b.r + a.i*b.i)/d; a.i = (a.i*b.r - a.r*b.i)/d; a.r = tr; return a; }

// f2c_dcomplex arithmetic with scalars
inline f2c_dcomplex operator+(f2c_dcomplex a, f2c_dcomplex b) { return {a.r + b.r, a.i + b.i}; }
inline f2c_dcomplex operator-(f2c_dcomplex a, f2c_dcomplex b) { return {a.r - b.r, a.i - b.i}; }
inline f2c_dcomplex operator+(f2c_dcomplex a) { return a; }
inline f2c_dcomplex operator-(f2c_dcomplex a) { return {-a.r, -a.i}; }
inline f2c_dcomplex operator*(f2c_dcomplex a, f2c_dcomplex b) { return {a.r*b.r - a.i*b.i, a.r*b.i + a.i*b.r}; }
inline f2c_dcomplex operator/(f2c_dcomplex a, f2c_dcomplex b) {
    f2c_double d = b.r*b.r + b.i*b.i;
    return {(a.r*b.r + a.i*b.i)/d, (a.i*b.r - a.r*b.i)/d};
}
inline f2c_dcomplex operator+(f2c_dcomplex a, f2c_double s) { return {a.r + s, a.i}; }
inline f2c_dcomplex operator-(f2c_dcomplex a, f2c_double s) { return {a.r - s, a.i}; }
inline f2c_dcomplex operator*(f2c_dcomplex a, f2c_double s) { return {a.r * s, a.i * s}; }
inline f2c_dcomplex operator/(f2c_dcomplex a, f2c_double s) { return {a.r / s, a.i / s}; }
inline f2c_dcomplex operator+(f2c_double s, f2c_dcomplex a) { return {s + a.r, a.i}; }
inline f2c_dcomplex operator-(f2c_double s, f2c_dcomplex a) { return {s - a.r, -a.i}; }
inline f2c_dcomplex operator*(f2c_double s, f2c_dcomplex a) { return {s * a.r, s * a.i}; }
inline f2c_dcomplex operator/(f2c_double s, f2c_dcomplex a) {
    double d = a.r*a.r + a.i*a.i;
    return {(s * a.r) / d, (-s * a.i) / d};
}
// gfortran -r8: f2c_double = long double ≠ double, so plain double literals
// (e.g. 0.0) are ambiguous between f2c_double and f2c_dcomplex overloads.
#if defined(F2C_REAL_IS_DOUBLE) && defined(F2C_FC_GFORTRAN)
inline f2c_dcomplex operator+(f2c_dcomplex a, double s) { return {a.r + s, a.i}; }
inline f2c_dcomplex operator-(f2c_dcomplex a, double s) { return {a.r - s, a.i}; }
inline f2c_dcomplex operator*(f2c_dcomplex a, double s) { return {a.r * s, a.i * s}; }
inline f2c_dcomplex operator/(f2c_dcomplex a, double s) { return {a.r / s, a.i / s}; }
inline f2c_dcomplex operator+(double s, f2c_dcomplex a) { return {s + a.r, a.i}; }
inline f2c_dcomplex operator-(double s, f2c_dcomplex a) { return {s - a.r, -a.i}; }
inline f2c_dcomplex operator*(double s, f2c_dcomplex a) { return {s * a.r, s * a.i}; }
inline f2c_dcomplex operator/(double s, f2c_dcomplex a) {
    double d = a.r*a.r + a.i*a.i;
    return {(s * a.r) / d, (-s * a.i) / d};
}
#endif
inline f2c_dcomplex operator+(f2c_dcomplex a, int s) { return {a.r + static_cast<f2c_double>(s), a.i}; }
inline f2c_dcomplex operator-(f2c_dcomplex a, int s) { return {a.r - static_cast<f2c_double>(s), a.i}; }
inline f2c_dcomplex operator*(f2c_dcomplex a, int s) { return {a.r * static_cast<f2c_double>(s), a.i * static_cast<f2c_double>(s)}; }
inline f2c_dcomplex operator/(f2c_dcomplex a, int s) { return {a.r / static_cast<f2c_double>(s), a.i / static_cast<f2c_double>(s)}; }

// Mixed f2c_dcomplex ↔ f2c_complex arithmetic: promote f2c_complex to f2c_dcomplex
inline f2c_dcomplex operator+(f2c_dcomplex a, f2c_complex b) { return {a.r + static_cast<f2c_r8>(b.r), a.i + static_cast<f2c_r8>(b.i)}; }
inline f2c_dcomplex operator-(f2c_dcomplex a, f2c_complex b) { return {a.r - static_cast<f2c_r8>(b.r), a.i - static_cast<f2c_r8>(b.i)}; }
inline f2c_dcomplex operator*(f2c_dcomplex a, f2c_complex b) { return {a.r*static_cast<f2c_r8>(b.r) - a.i*static_cast<f2c_r8>(b.i), a.r*static_cast<f2c_r8>(b.i) + a.i*static_cast<f2c_r8>(b.r)}; }
inline f2c_dcomplex operator/(f2c_dcomplex a, f2c_complex b) {
    f2c_double d = b.r*b.r + b.i*b.i;
    return {(a.r*static_cast<f2c_r8>(b.r) + a.i*static_cast<f2c_r8>(b.i))/d, (a.i*static_cast<f2c_r8>(b.r) - a.r*static_cast<f2c_r8>(b.i))/d};
}
inline f2c_dcomplex operator+(f2c_complex a, f2c_dcomplex b) { return {static_cast<f2c_r8>(a.r) + b.r, static_cast<f2c_r8>(a.i) + b.i}; }
inline f2c_dcomplex operator-(f2c_complex a, f2c_dcomplex b) { return {static_cast<f2c_r8>(a.r) - b.r, static_cast<f2c_r8>(a.i) - b.i}; }
inline f2c_dcomplex operator*(f2c_complex a, f2c_dcomplex b) { return {static_cast<f2c_r8>(a.r)*b.r - static_cast<f2c_r8>(a.i)*b.i, static_cast<f2c_r8>(a.r)*b.i + static_cast<f2c_r8>(a.i)*b.r}; }
inline f2c_dcomplex operator/(f2c_complex a, f2c_dcomplex b) {
    f2c_double d = b.r*b.r + b.i*b.i;
    return {(static_cast<f2c_r8>(a.r)*b.r + static_cast<f2c_r8>(a.i)*b.i)/d, (static_cast<f2c_r8>(a.i)*b.r - static_cast<f2c_r8>(a.r)*b.i)/d};
}

// f2c_dcomplex with C++ double — f2c_double is always `double`, so these would
// always duplicate the f2c_double overloads above. Removed to avoid redefinition.

// ── Intrinsic function wrappers ──

// ── PRESENT intrinsic (optional argument check) ──
// In gfortran ABI, absent optional args are passed as null pointers.
inline bool present_(const void* p) { return p != nullptr; }

// ── Implied-DO construct ──
#include "f2c_implied_do.h"

// ── DATA initialization helper ──
#include "f2c_data.h"

// ── Intrinsic function wrappers ──
#include "f2c_ptr_array.h"
#include "f2c_scalar_ptr.h"
#include "intrinsics.h"

// ── Native-Fortran array descriptor binding (ALLOCATABLE module vars) ──
#include "fortran_descriptor.h"

// ── Column-major array access ──
#define F2C_IDX2(i, j, d1) (((j)-1)*(d1) + ((i)-1))
#define F2C_IDX3(i, j, k, d1, d2) (((k)-1)*(d1)*(d2) + ((j)-1)*(d1) + ((i)-1))

// ── Fixed-size COMMON block array wrapper ─────────────────────
// Wraps a C array with Fortran semantics: scalar broadcast assignment,
// write_list compatibility (.data()/.capacity()), and 0-based [].

namespace f2c {

// ── Non-owning COMMON block reference for scalars ────────────
// Provides transparent access to a T stored at an offset within
// a COMMON block buffer.  Implicitly converts to T& so it can
// be used anywhere a plain T or T& is expected.
template<typename T>
struct common_ref {
    using value_type = T;
    T* _ptr;

    common_ref() : _ptr(nullptr) {}

    // Bind to COMMON block memory at base+offset, updating offset
    void _bind(char* base, int& offset) {
        _ptr = reinterpret_cast<T*>(base + offset);
        offset += static_cast<int>(sizeof(T));
    }

    // Transparent access: behaves like T&
    operator T&()             { return *_ptr; }
    operator const T&() const { return *_ptr; }
    T& operator=(const T& v)  { *_ptr = v; return *_ptr; }

    // common_ref-to-common_ref assignment copies the VALUE, not the pointer.
    // Without this, the implicit copy-assignment operator copies _ptr (pointer
    // aliasing), breaking COMMON blocks that have separate common_ref instances.
    common_ref& operator=(const common_ref& other) {
        *_ptr = *other._ptr;
        return *this;
    }

    // Cross-type assignment: common_ref<T> = common_ref<U>
    // Fortran allows implicit conversion between compatible types (e.g. COMPLEX = REAL
    // sets the imaginary part to zero). Without this, assignments like
    // common_ref<f2c_complex> = common_ref<float> fail to compile.
    template<typename U>
    common_ref& operator=(const common_ref<U>& other) {
        *_ptr = static_cast<T>(*other._ptr);
        return *this;
    }

    // Allow use in boolean contexts (if, while, etc.) for integer/logical types
    explicit operator bool() const { return static_cast<bool>(*_ptr); }

    // Allow ptr resolution
    T* operator&() { return _ptr; }

    // Forward len() for string types (needed by write.h)
    // Only enabled when T has a len() method
    template<typename U = T>
    auto len() const -> decltype(std::declval<U>().len(), size_t()) { return _ptr->len(); }

    // Forward substr() for string types (e.g. common_ref<fstring<N>>)
    template<typename U = T>
    auto substr(size_t lo, size_t hi) -> decltype(std::declval<U>().substr(lo, hi)) {
        return _ptr->substr(lo, hi);
    }

    // Forward substr_from() for string types
    template<typename U = T>
    auto substr_from(size_t lo) -> decltype(std::declval<U>().substr_from(lo)) {
        return _ptr->substr_from(lo);
    }
};

// common_ref<T> overloads for intrinsics that use template argument deduction.
// Without these, pow_int(common_ref<T>, int) would deduce T=common_ref<T> and fail.
template<typename T>
inline T pow_int(common_ref<T> x, f2c_integer m) {
    return f2c::pow_int(static_cast<T>(x), m);
}

// common_ref<f2c_logical> overloads for logical operators.
// Without these, `a || b` where both are common_ref<f2c_logical> is ambiguous
// between built-in operator||(bool, bool) and f2c_logical::operator||(f2c_logical, f2c_logical).
inline f2c_logical operator||(common_ref<f2c_logical> a, common_ref<f2c_logical> b) {
    return static_cast<f2c_logical>(a) || static_cast<f2c_logical>(b);
}
inline f2c_logical operator&&(common_ref<f2c_logical> a, common_ref<f2c_logical> b) {
    return static_cast<f2c_logical>(a) && static_cast<f2c_logical>(b);
}
inline f2c_logical operator||(bool a, common_ref<f2c_logical> b) {
    return f2c_logical(a) || static_cast<f2c_logical>(b);
}
inline f2c_logical operator&&(bool a, common_ref<f2c_logical> b) {
    return f2c_logical(a) && static_cast<f2c_logical>(b);
}
inline f2c_logical operator||(common_ref<f2c_logical> a, bool b) {
    return static_cast<f2c_logical>(a) || f2c_logical(b);
}
inline f2c_logical operator&&(common_ref<f2c_logical> a, bool b) {
    return static_cast<f2c_logical>(a) && f2c_logical(b);
}
inline f2c_logical operator&&(common_ref<f2c_logical> a, f2c_logical b) {
    return static_cast<f2c_logical>(a) && b;
}
inline f2c_logical operator||(common_ref<f2c_logical> a, f2c_logical b) {
    return static_cast<f2c_logical>(a) || b;
}
inline f2c_logical operator&&(f2c_logical a, common_ref<f2c_logical> b) {
    return a && static_cast<f2c_logical>(b);
}
inline f2c_logical operator||(f2c_logical a, common_ref<f2c_logical> b) {
    return a || static_cast<f2c_logical>(b);
}

// Fortran bitwise intrinsics: AND, OR, XOR, NOT, IAND, IOR, IEOR
// AND/IAND, OR/IOR, XOR/IEOR are respectively identical (Fortran generic vs specific).
// IAND/IOR/IEOR just forward to AND/OR/XOR.
// constexpr for use in PARAMETER initializers (Fortran named constants)
constexpr f2c_integer bit_and(f2c_integer a, f2c_integer b) { return a & b; }
constexpr f2c_integer bit_or(f2c_integer a, f2c_integer b) { return a | b; }
constexpr f2c_integer bit_xor(f2c_integer a, f2c_integer b) { return a ^ b; }
constexpr f2c_integer bit_not(f2c_integer a) { return ~a; }
constexpr f2c_integer bit_iand(f2c_integer a, f2c_integer b) { return bit_and(a, b); }
constexpr f2c_integer bit_ior(f2c_integer a, f2c_integer b) { return bit_or(a, b); }
constexpr f2c_integer bit_ieor(f2c_integer a, f2c_integer b) { return bit_xor(a, b); }

// Fortran BTEST(i, pos): test bit at position pos
constexpr f2c_logical btest(f2c_integer i, f2c_integer pos) {
    return f2c_logical((i >> pos) & 1);
}

// Fortran IBCLR(i, pos): clear (set to 0) bit at position pos
constexpr f2c_integer ibclr(f2c_integer i, f2c_integer pos) {
    return i & ~(static_cast<f2c_integer>(1) << pos);
}

// Fortran IBSET(i, pos): set (to 1) bit at position pos
constexpr f2c_integer ibset(f2c_integer i, f2c_integer pos) {
    return i | (static_cast<f2c_integer>(1) << pos);
}

// Fortran ISHFT(i, shift): logical shift. shift>0 → left, shift<0 → right
// Fortran semantics: ISHFT(i, shift) returns 0 when |shift| >= bit_size(i).
constexpr f2c_integer ishft(f2c_integer i, f2c_integer shift) {
    using UT = std::make_unsigned<f2c_integer>::type;
    constexpr int bits = static_cast<int>(sizeof(f2c_integer) * 8);
    if (shift > 0) {
        if (shift >= bits) return 0;
        return static_cast<f2c_integer>(static_cast<UT>(i) << shift);
    } else if (shift < 0) {
        if (-shift >= bits) return 0;
        return static_cast<f2c_integer>(static_cast<UT>(i) >> -shift);
    }
    return i;
}

// ── Fortran integer arithmetic (wrap-around) ──────────────────────
// Fortran integer + - * are two's-complement wrap-around, but C++ signed
// overflow is undefined behaviour — under -O2/-O3 the compiler may rewrite
// `a - b < 0` into `a < b` (valid only when overflow cannot happen), which
// changes the branch taken (e.g. arithmetic IF).  Lowering routes same-kind
// integer + - * through these helpers: they compute in the unsigned domain
// and cast back, which is well-defined and matches Fortran semantics.
template <typename T>
constexpr T iadd(T a, T b) {
    using U = typename std::make_unsigned<T>::type;
    return static_cast<T>(static_cast<U>(a) + static_cast<U>(b));
}
template <typename T>
constexpr T isub(T a, T b) {
    using U = typename std::make_unsigned<T>::type;
    return static_cast<T>(static_cast<U>(a) - static_cast<U>(b));
}
template <typename T>
constexpr T imul(T a, T b) {
    using U = typename std::make_unsigned<T>::type;
    return static_cast<T>(static_cast<U>(a) * static_cast<U>(b));
}

// ── Hollerith constant helper ──────────────────────────────
// Packs characters from a string literal into the target type,
// preserving the bit pattern (as Fortran does).
//   - For integral types: little-endian byte packing via bit shifts (constexpr-capable)
//   - For floating-point types: direct memcpy of the bytes into the value
// Usage: f2c::hollerith<f2c_integer>("UNPA")
//        f2c::hollerith<f2c_real>("EDGT")
template<typename T, int N, std::enable_if_t<std::is_integral_v<T>, int> = 0>
constexpr T hollerith(const char (&s)[N]) {
    T val = 0;
    int i = 0;
    // Pack provided characters into lower bytes
    for (; i < N - 1 && i < static_cast<int>(sizeof(T)); ++i) {
        val |= static_cast<T>(static_cast<unsigned char>(s[i])) << (i * 8);
    }
    // Pad remaining bytes with spaces (0x20) to match Fortran convention
    for (; i < static_cast<int>(sizeof(T)); ++i) {
        val |= static_cast<T>(0x20) << (i * 8);
    }
    return val;
}

template<typename T, int N, std::enable_if_t<std::is_floating_point_v<T>, int> = 0>
inline T hollerith(const char (&s)[N]) {
    // Pad remaining bytes with spaces (0x20) to match Fortran's Hollerith
    // convention, mirroring the integral specialization above.
    T val;
    std::memset(&val, 0x20, sizeof(T));
    size_t n = (N - 1 < sizeof(T)) ? N - 1 : sizeof(T);
    std::memcpy(&val, s, n);
    return val;
}

// ── COMMON block binder with comma-operator chaining ────────
// Usage:  F2C_COMMON(com), num, val;
// The macro creates a common_binder; each , var invokes var._bind().
struct common_binder {
    char* _base;
    int _offset;

    explicit common_binder(char* base) : _base(base), _offset(0) {}

    template<typename T>
    common_binder& operator,(T& var) {
        var._bind(_base, _offset);
        return *this;
    }
};

} // namespace f2c

// ═══════════════════════════════════════════════════════════════
//  f2c_arg — ABI-compatible void* argument helper
//  Pass scalar literals/expressions directly to void*-based ABI
//  functions without explicit temporaries.
//
//  Usage:
//    F2C_ABI_MODULE(mod, sub)(&arr, f2c_arg(5));
//
//  The temporary's lifetime is extended to the end of the full
//  expression, so the void* remains valid throughout the call.
//
//  For array views/temporaries that expose a data() pointer
//  (f2c::arr, slice_proxy, f2c_ptr_array, ...), the underlying
//  data buffer is passed instead of the view object's address —
//  matching Fortran pass-by-reference of the array-section storage.
// ═══════════════════════════════════════════════════════════════

// Trait: type exposes a pointer-returning data() (array views/temporaries)
template<typename T, typename = void>
struct f2c_has_data_ptr : std::false_type {};
template<typename T>
struct f2c_has_data_ptr<T, std::void_t<decltype(std::declval<T&>().data())>>
    : std::is_pointer<decltype(std::declval<T&>().data())> {};

// Plain scalar values → address of the value itself.
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<!f2c_has_data_ptr<D>::value, int> = 0>
inline void* f2c_arg(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(&val));
}

// Array views/temporaries (arr, slice_proxy, ...) → address of their data().
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<f2c_has_data_ptr<D>::value, int> = 0>
inline void* f2c_arg(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(val.data()));
}



// ── Convenience macro for binding COMMON block variables ─────
// Usage:  F2C_COMMON(com), num, val;
// The macro returns a parenthesized temporary common_binder;
// each , var binds the variable via operator, chaining.
// Parentheses prevent C++ declaration parsing (most vexing parse).
// The block-base symbol is a global ABI symbol (extern "C" char foo_[N]),
// so it is referenced with explicit :: qualification: a local symbol may
// legally shadow it (e.g. COMMON /SYSTEM/ SYSTEM — the member SYSTEM is
// escaped to system_ by safe_ident, colliding with the block base
// system_).  Name lookup without :: would bind the local symbol instead
// of the block base → common_binder(common_ref&) does not compile.
#define F2C_COMMON(block) (f2c::common_binder(::block##_))

// ── List-directed output format macros (override with -D at compile time) ──
// Match gfortran defaults: INTEGER→I12, REAL→F13.8, DOUBLE→1PE24.15E2
// Leading space matches Fortran list-directed spacing conventions.
#ifndef F2C_FMT_INTEGER
  #ifdef F2C_INTEGER_IS_I8
    #define F2C_FMT_INTEGER " %20ld"    // 20-char right-aligned (gfortran I20, INTEGER*8)
  #else
    #define F2C_FMT_INTEGER " %12d"     // 12-char right-aligned (gfortran I12)
  #endif
#endif
#ifndef F2C_FMT_REAL
  #define F2C_FMT_REAL    " %#.9g"      // list-directed: high precision
#endif
#ifndef F2C_FMT_DOUBLE
  #define F2C_FMT_DOUBLE  " %#.17g"     // list-directed: full double precision
#endif

// ── Runtime includes ──
#include "array.h"
#include "array_intrinsics.h"
#include "unit_manager.h"
#include "fortran_string.h"   // before write.h: write_list needs fstring<N>
#include "write.h"
#include "io.h"
#include "common_manager.h"
#include "namelist.h"
#include "stop.h"

namespace f2c {

// ── Hollerith constant: interpret N bytes as a bit pattern stored in f2c_real ──
inline f2c_real hollerith_to_real(const char* bytes, size_t count) {
    f2c_real result = f2c_real{0};
    size_t n = (count > sizeof(f2c_real)) ? sizeof(f2c_real) : count;
    std::memcpy(&result, bytes, n);
    return result;
}

// ── TRANSFER intrinsic (bit-level copy) ───────────────────────

// Specialization: copy bits into fstring (CHARACTER result)
template<typename T, size_t N>
inline fstring<N> transfer(const T& src, const fstring<N>& /*mold*/) {
    fstring<N> result;
    size_t copy_n = sizeof(T) < N ? sizeof(T) : N;
    std::memcpy(&result[0], &src, copy_n);
    return result;
}

// General: bit-level copy between POD types
template<typename T, typename U>
inline U transfer(const T& src, const U& /*mold*/) {
    U result = U{0};
    size_t copy_n = sizeof(T) < sizeof(U) ? sizeof(T) : sizeof(U);
    std::memcpy(&result, &src, copy_n);
    return result;
}

// ── common_ref forwarding for INDEX ───────────────────────────
// Template argument deduction does not consider user-defined implicit
// conversions, so INDEX on a COMMON-block CHARACTER (a
// common_ref<fstring<N>>) cannot match the fstring<N> overloads in
// fortran_string.h.  Unwrap common_ref arguments and re-dispatch —
// the same pattern as the pow_int forwarding at the top of this file.
template<size_t N, typename Sub>
inline f2c_integer index(common_ref<fstring<N>> s, const Sub& sub, bool back = false) {
    using U = typename detail::unwrap_common_ref<std::decay_t<const Sub&>>::type;
    const U unwrapped = static_cast<U>(sub);
    return f2c::index(static_cast<const fstring<N>&>(s), unwrapped, back);
}

// Symmetric: INDEX(fstring<N>, common_ref<fstring<M>>).
template<size_t N, size_t M>
inline f2c_integer index(const fstring<N>& s, common_ref<fstring<M>> sub, bool back = false) {
    return f2c::index(s, static_cast<const fstring<M>&>(sub), back);
}

} // namespace f2c

// ── Undefine C macros that conflict with common Fortran variable names ──
// <cerrno> defines errno as a macro (e.g. (*__errno_location())), which
// prevents using "errno" as a Fortran variable name in generated code.
#ifdef errno
#undef errno
#endif
