// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Common definitions
// Include this header in all generated C++ files.
// ═══════════════════════════════════════════════════════════════
#pragma once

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

using f2c_i1      = int8_t;      // INTEGER*1 / BYTE (always 1 byte)
using f2c_i2      = int16_t;     // INTEGER*2
using f2c_i4      = int32_t;     // INTEGER*4 (always 4 bytes)
using f2c_i8      = int64_t;     // INTEGER*8

#ifdef F2C_REAL_IS_DOUBLE
using f2c_real    = double;      // REAL (default kind) → double (-r8)
#else
using f2c_real    = float;       // REAL (default kind)
#endif

using f2c_r4      = float;       // REAL*4 (always 4 bytes)
using f2c_r8      = double;      // REAL*8 (always 8 bytes)
using f2c_r16     = long double; // REAL*16 (16 bytes)
using f2c_double  = double;      // REAL*8, DOUBLE PRECISION (always 8 bytes)
                                   // With -fdefault-real-8 (-r8), both REAL and DOUBLE PRECISION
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
};

using f2c_l1      = int8_t;      // LOGICAL*1
using f2c_l2      = int16_t;     // LOGICAL*2

struct f2c_c32;

// ── Complex types (Fortran memory layout) ──
struct f2c_complex;
struct f2c_dcomplex {
    f2c_r8 r, i;   // Always 8 bytes per component (COMPLEX*16 = 16 bytes total)
    f2c_dcomplex& operator=(const f2c_complex& o);
};
struct f2c_complex  {
    f2c_r4 r, i;   // Always 4-byte float per component (COMPLEX*8 = 8 bytes total)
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
// f2c_complex with integer scalars
inline f2c_complex operator+(f2c_complex a, int s) { return {a.r + static_cast<f2c_r4>(s), a.i}; }
inline f2c_complex operator-(f2c_complex a, int s) { return {a.r - static_cast<f2c_r4>(s), a.i}; }
inline f2c_complex operator*(f2c_complex a, int s) { return {a.r * static_cast<f2c_r4>(s), a.i * static_cast<f2c_r4>(s)}; }
inline f2c_complex operator/(f2c_complex a, int s) { return {a.r / static_cast<f2c_r4>(s), a.i / static_cast<f2c_r4>(s)}; }
inline f2c_complex operator+(int s, f2c_complex a) { return {static_cast<f2c_r4>(s) + a.r, a.i}; }
inline f2c_complex operator-(int s, f2c_complex a) { return {static_cast<f2c_r4>(s) - a.r, -a.i}; }
inline f2c_complex operator*(int s, f2c_complex a) { return {static_cast<f2c_r4>(s) * a.r, static_cast<f2c_r4>(s) * a.i}; }

// f2c_complex comparison operators
inline f2c_logical operator==(f2c_complex a, f2c_complex b) { return f2c_logical(a.r == b.r && a.i == b.i ? -1 : 0); }
inline f2c_logical operator!=(f2c_complex a, f2c_complex b) { return f2c_logical(a.r != b.r || a.i != b.i ? -1 : 0); }
inline f2c_logical operator==(f2c_dcomplex a, f2c_dcomplex b) { return f2c_logical(a.r == b.r && a.i == b.i ? -1 : 0); }
inline f2c_logical operator!=(f2c_dcomplex a, f2c_dcomplex b) { return f2c_logical(a.r != b.r || a.i != b.i ? -1 : 0); }
// f2c_complex comparison with scalar (Fortran: imaginary part treated as zero)
inline f2c_logical operator==(f2c_complex a, f2c_real s) { return f2c_logical(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_complex a, f2c_real s) { return f2c_logical(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? -1 : 0); }
inline f2c_logical operator==(f2c_dcomplex a, f2c_double s) { return f2c_logical(a.r == s && a.i == f2c_r8{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_dcomplex a, f2c_double s) { return f2c_logical(a.r != s || a.i != f2c_r8{0} ? -1 : 0); }
inline f2c_logical operator==(f2c_complex a, int s) { return f2c_logical(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_complex a, int s) { return f2c_logical(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? -1 : 0); }
inline f2c_logical operator==(f2c_dcomplex a, int s) { return f2c_logical(a.r == static_cast<f2c_r8>(s) && a.i == f2c_r8{0} ? -1 : 0); }
inline f2c_logical operator!=(f2c_dcomplex a, int s) { return f2c_logical(a.r != static_cast<f2c_r8>(s) || a.i != f2c_r8{0} ? -1 : 0); }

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
#endif

// f2c_dcomplex conversion from f2c_complex (defined after f2c_complex is complete)
inline f2c_dcomplex& f2c_dcomplex::operator=(const f2c_complex& o) { r = static_cast<f2c_r8>(o.r); i = static_cast<f2c_r8>(o.i); return *this; }
inline f2c_dcomplex to_dcomplex(const f2c_complex& o) { return {static_cast<f2c_r8>(o.r), static_cast<f2c_r8>(o.i)}; }

// f2c_dcomplex arithmetic with scalars
inline f2c_dcomplex operator+(f2c_dcomplex a, f2c_dcomplex b) { return {a.r + b.r, a.i + b.i}; }
inline f2c_dcomplex operator-(f2c_dcomplex a, f2c_dcomplex b) { return {a.r - b.r, a.i - b.i}; }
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
inline f2c_dcomplex operator+(f2c_dcomplex a, int s) { return {a.r + static_cast<f2c_double>(s), a.i}; }
inline f2c_dcomplex operator-(f2c_dcomplex a, int s) { return {a.r - static_cast<f2c_double>(s), a.i}; }
inline f2c_dcomplex operator*(f2c_dcomplex a, int s) { return {a.r * static_cast<f2c_double>(s), a.i * static_cast<f2c_double>(s)}; }
inline f2c_dcomplex operator/(f2c_dcomplex a, int s) { return {a.r / static_cast<f2c_double>(s), a.i / static_cast<f2c_double>(s)}; }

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
#include "intrinsics.h"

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

    // Allow ptr resolution
    T* operator&() { return _ptr; }
};

// ── Non-owning COMMON block array view ──────────────────────
// Wraps a pointer to N elements of T residing in a COMMON block.
// Does NOT own the memory — bind() connects it to the COMMON buffer.
// Provides Fortran-style 1-based indexing, .data() / .capacity()
// for write.h compatibility, and scalar broadcast assignment.
template<typename T, int N>
struct common_arr {
    T* _data;

    common_arr() : _data(nullptr) {}

    // Bind to COMMON block memory at base+offset, updating offset
    void _bind(char* base, int& offset) {
        _data = reinterpret_cast<T*>(base + offset);
        offset += static_cast<int>(sizeof(T) * N);
    }

    // Scalar broadcast: arr = 42 sets all elements (only when bound)
    void operator=(T val) { for (int i = 0; i < N; i++) _data[i] = val; }

    // Initializer list: arr = {1, 2, 3}
    void operator=(std::initializer_list<T> il) {
        int n = static_cast<int>(il.size()) < N ? static_cast<int>(il.size()) : N;
        std::copy(il.begin(), il.begin() + n, _data);
    }

    // 1-based Fortran indexing
    T& operator()(int i) { return _data[(i) - 1]; }
    const T& operator()(int i) const { return _data[(i) - 1]; }

    // 0-based C++ indexing
    T& operator[](int i) { return _data[i]; }
    const T& operator[](int i) const { return _data[i]; }

    // write.h compatibility
    int capacity() const { return N; }
    const T* data() const { return _data; }
    T* data() { return _data; }

    // Address-of: returns pointer to the data (not the struct itself)
    // Required for ABI compatibility when a COMMON array is passed
    // by address to a subroutine (e.g. &field1).
    T* operator&() { return _data; }
    const T* operator&() const { return _data; }
};

// ═══════════════════════════════════════════════════════════════
//  common_arr2d<T, D1, D2> — 2D COMMON block array view
//  Preserves column-major shape: a(i,j) = data[(j-1)*D1 + (i-1)]
// ═══════════════════════════════════════════════════════════════
template<typename T, int D1, int D2>
struct common_arr2d {
    T* _data;

    common_arr2d() : _data(nullptr) {}

    void _bind(char* base, int& offset) {
        _data = reinterpret_cast<T*>(base + offset);
        offset += static_cast<int>(sizeof(T) * D1 * D2);
    }

    void operator=(T val) { for (int i = 0; i < D1 * D2; i++) _data[i] = val; }
    void operator=(std::initializer_list<T> il) {
        int n = static_cast<int>(il.size()) < D1*D2 ? static_cast<int>(il.size()) : D1*D2;
        std::copy(il.begin(), il.begin() + n, _data);
    }

    // Column-major 1-based Fortran indexing
    T& operator()(int i, int j) { return _data[(j-1) * D1 + (i-1)]; }
    const T& operator()(int i, int j) const { return _data[(j-1) * D1 + (i-1)]; }

    // 0-based flat access
    T& operator[](int i) { return _data[i]; }
    const T& operator[](int i) const { return _data[i]; }

    int size() const { return D1 * D2; }
    int capacity() const { return D1 * D2; }
    const T* data() const { return _data; }
    T* data() { return _data; }

    T* operator&() { return _data; }
    const T* operator&() const { return _data; }
};

// ═══════════════════════════════════════════════════════════════
//  common_arr3d<T, D1, D2, D3> — 3D COMMON block array view
//  Column-major: a(i,j,k) = data[(k-1)*D1*D2 + (j-1)*D1 + (i-1)]
// ═══════════════════════════════════════════════════════════════
template<typename T, int D1, int D2, int D3>
struct common_arr3d {
    T* _data;

    common_arr3d() : _data(nullptr) {}

    void _bind(char* base, int& offset) {
        _data = reinterpret_cast<T*>(base + offset);
        offset += static_cast<int>(sizeof(T) * D1 * D2 * D3);
    }

    void operator=(T val) { for (int i = 0; i < D1 * D2 * D3; i++) _data[i] = val; }
    void operator=(std::initializer_list<T> il) {
        int n = static_cast<int>(il.size()) < D1*D2*D3 ? static_cast<int>(il.size()) : D1*D2*D3;
        std::copy(il.begin(), il.begin() + n, _data);
    }

    // Column-major 1-based Fortran indexing
    T& operator()(int i, int j, int k) { return _data[(k-1) * D1 * D2 + (j-1) * D1 + (i-1)]; }
    const T& operator()(int i, int j, int k) const { return _data[(k-1) * D1 * D2 + (j-1) * D1 + (i-1)]; }

    T& operator[](int i) { return _data[i]; }
    const T& operator[](int i) const { return _data[i]; }

    int size() const { return D1 * D2 * D3; }
    int capacity() const { return D1 * D2 * D3; }
    const T* data() const { return _data; }
    T* data() { return _data; }

    T* operator&() { return _data; }
    const T* operator&() const { return _data; }
};

// ═══════════════════════════════════════════════════════════════
//  col_arr2d<T, D1, D2> — Column-major 2D stack array
//  Owns its storage; a(i,j) = _data[(j-1)*D1 + (i-1)]
// ═══════════════════════════════════════════════════════════════
template<typename T, int D1, int D2>
struct col_arr2d {
    T _data[D1 * D2] = {};

    T& operator()(int i, int j) { return _data[(j-1) * D1 + (i-1)]; }
    const T& operator()(int i, int j) const { return _data[(j-1) * D1 + (i-1)]; }
    T& operator[](int i) { return _data[i]; }
    const T& operator[](int i) const { return _data[i]; }

    int size() const { return D1 * D2; }
    int capacity() const { return D1 * D2; }
    T* data() { return _data; }
    const T* data() const { return _data; }
    T* operator&() { return _data; }
    const T* operator&() const { return _data; }
};

// ═══════════════════════════════════════════════════════════════
//  col_arr3d<T, D1, D2, D3> — Column-major 3D stack array
//  a(i,j,k) = _data[(k-1)*D1*D2 + (j-1)*D1 + (i-1)]
// ═══════════════════════════════════════════════════════════════
template<typename T, int D1, int D2, int D3>
struct col_arr3d {
    T _data[D1 * D2 * D3] = {};

    T& operator()(int i, int j, int k) { return _data[(k-1) * D1 * D2 + (j-1) * D1 + (i-1)]; }
    const T& operator()(int i, int j, int k) const { return _data[(k-1) * D1 * D2 + (j-1) * D1 + (i-1)]; }
    T& operator[](int i) { return _data[i]; }
    const T& operator[](int i) const { return _data[i]; }

    int size() const { return D1 * D2 * D3; }
    int capacity() const { return D1 * D2 * D3; }
    T* data() { return _data; }
    const T* data() const { return _data; }
    T* operator&() { return _data; }
    const T* operator&() const { return _data; }
};

// Fortran bitwise intrinsics: AND, OR, XOR, NOT, IAND, IOR, IEOR
// constexpr for use in PARAMETER initializers (Fortran named constants)
constexpr f2c_integer bit_and(f2c_integer a, f2c_integer b) { return a & b; }
constexpr f2c_integer bit_or(f2c_integer a, f2c_integer b) { return a | b; }
constexpr f2c_integer bit_xor(f2c_integer a, f2c_integer b) { return a ^ b; }
constexpr f2c_integer bit_not(f2c_integer a) { return ~a; }
constexpr f2c_integer bit_iand(f2c_integer a, f2c_integer b) { return a & b; }
constexpr f2c_integer bit_ior(f2c_integer a, f2c_integer b) { return a | b; }
constexpr f2c_integer bit_ieor(f2c_integer a, f2c_integer b) { return a ^ b; }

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
constexpr f2c_integer ishft(f2c_integer i, f2c_integer shift) {
    using UT = std::make_unsigned<f2c_integer>::type;
    if (shift > 0) {
        return static_cast<f2c_integer>(static_cast<UT>(i) << shift);
    } else if (shift < 0) {
        return static_cast<f2c_integer>(static_cast<UT>(i) >> -shift);
    }
    return i;
}

// Fortran MAXVAL(arr): maximum value in an array
template<typename T, std::size_t N>
inline T maxval(const T (&arr)[N]) {
    T m = arr[0];
    for (std::size_t i = 1; i < N; i++) if (arr[i] > m) m = arr[i];
    return m;
}

// ── COMMON block binding helper ─────────────────────────────
// Sequentially binds each variable to the COMMON buffer at
// increasing offsets.  Used by the F2C_COMMON macro.
inline void common_bind_vars(char* /*base*/, int& /*offset*/) {}

template<typename T, typename... Rest>
inline void common_bind_vars(char* base, int& offset, T& var, Rest&... rest) {
    var._bind(base, offset);
    common_bind_vars(base, offset, rest...);
}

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
// ═══════════════════════════════════════════════════════════════
template<typename T>
inline void* f2c_arg(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(&val));
}



// ── Convenience macro for binding COMMON block variables ─────
// Usage:  F2C_COMMON(com, num, val)
// Expands to:
//   do {
//       int _f2c_ofs_ = 0;
//       f2c::common_bind_vars(com_, _f2c_ofs_, num, val);
//   } while(false)
#define F2C_COMMON(block, ...) \
    do { \
        int _f2c_ofs_ = 0; \
        f2c::common_bind_vars(block##_, _f2c_ofs_, __VA_ARGS__); \
    } while(false)

// ── List-directed output format macros (override with -D at compile time) ──
// Match gfortran defaults: INTEGER→I12, REAL→F13.8, DOUBLE→1PE24.15E2
// Leading space matches Fortran list-directed spacing conventions.
#ifndef F2C_FMT_INTEGER
  #define F2C_FMT_INTEGER " %12d"       // 12-char right-aligned (gfortran I12)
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

} // namespace f2c
