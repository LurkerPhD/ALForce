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

using f2c_integer = int32_t;     // INTEGER, INTEGER*4
using f2c_i2      = int16_t;     // INTEGER*2
using f2c_i8      = int64_t;     // INTEGER*8
using f2c_real    = float;       // REAL, REAL*4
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

// ── List-directed output format macros (override with -D at compile time) ──
// Match gfortran defaults: INTEGER→I12, REAL→F13.8, DOUBLE→1PE24.15E2
#ifndef F2C_FMT_INTEGER
  #define F2C_FMT_INTEGER "%12d"       // 12-char right-aligned (gfortran I12)
#endif
#ifndef F2C_FMT_REAL
  #define F2C_FMT_REAL    "%13.8f"     // 13-char, 8 decimal places (gfortran F10.8)
#endif
#ifndef F2C_FMT_DOUBLE
  #define F2C_FMT_DOUBLE  "%24.15E"    // 24-char scientific (gfortran 1PE24.15E2)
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
