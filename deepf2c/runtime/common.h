// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Common definitions
// Include this header in all generated C++ files.
// ═══════════════════════════════════════════════════════════════
#pragma once

// ── Standard headers ──
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <cstring>
#include <cstdarg>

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

// ── Fortran type aliases (adjust to match compiler flags) ──
// Default: matches gfortran/ifort defaults on x86_64 Linux
// When -DF2C_REAL_IS_DOUBLE is defined (to match -fdefault-real-8),
// f2c_real becomes double instead of float.
// When -DF2C_INTEGER_IS_I8 is defined (to match -fdefault-integer-8),
// f2c_integer becomes int64_t instead of int32_t.

#ifdef F2C_INTEGER_IS_I8
using f2c_integer = int64_t;     // INTEGER, INTEGER*4 → int64_t (-i8)
#else
using f2c_integer = int32_t;     // INTEGER, INTEGER*4
#endif

using f2c_i2      = int16_t;     // INTEGER*2
using f2c_i8      = int64_t;     // INTEGER*8

#ifdef F2C_REAL_IS_DOUBLE
using f2c_real    = double;      // REAL, REAL*4 → double (-r8)
#else
using f2c_real    = float;       // REAL, REAL*4
#endif

using f2c_double  = double;      // REAL*8, DOUBLE PRECISION

// LOGICAL: distinct type for template dispatch (Fortran .TRUE. = -1, .FALSE. = 0)
struct f2c_logical {
    int32_t val;
    constexpr f2c_logical() : val(0) {}
    constexpr f2c_logical(int32_t v) : val(v) {}
    constexpr operator int32_t() const { return val; }
    constexpr operator bool() const { return val != 0; }
    f2c_logical& operator=(int32_t v) { val = v; return *this; }
};

using f2c_l1      = int8_t;      // LOGICAL*1
using f2c_l2      = int16_t;     // LOGICAL*2

// ── Complex types (Fortran memory layout) ──
struct f2c_complex  { f2c_real r, i; };
struct f2c_dcomplex { f2c_double r, i; };

// ── Intrinsic function wrappers ──
#include "intrinsics.h"

// ── Implied-DO construct ──
#include "f2c_implied_do.h"

// ── DATA initialization helper ──
#include "f2c_data.h"

// ── Column-major array access ──
#define F2C_IDX2(i, j, d1) (((j)-1)*(d1) + ((i)-1))
#define F2C_IDX3(i, j, k, d1, d2) (((k)-1)*(d1)*(d2) + ((j)-1)*(d1) + ((i)-1))

// ── Fixed-size COMMON block array wrapper ─────────────────────
// Wraps a C array with Fortran semantics: scalar broadcast assignment,
// write_list compatibility (.data()/.capacity()), and 0-based [].

namespace f2c {

template<typename T, int N>
struct f2c_common_arr {
    T _d[N];

    // Default-initialize to zero
    f2c_common_arr() { for (int i = 0; i < N; i++) _d[i] = T{}; }

    // Scalar broadcast: arr = 42 sets all elements
    void operator=(T val) { for (int i = 0; i < N; i++) _d[i] = val; }

    // 1-based Fortran indexing
    T& operator()(int i) { return _d[(i) - 1]; }
    const T& operator()(int i) const { return _d[(i) - 1]; }

    // 0-based C++ indexing
    T& operator[](int i) { return _d[i]; }
    const T& operator[](int i) const { return _d[i]; }

    // write.h compatibility: simulates f2c_string interface
    int capacity() const { return N; }
    const T* data() const { return _d; }
    T* data() { return _d; }
};

} // namespace f2c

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
#include "fortran_string.h"   // before write.h: write_list needs f2c_string<>
#include "write.h"
#include "io.h"
#include "common_manager.h"
#include "stop.h"
