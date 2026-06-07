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
using f2c_logical = int32_t;     // LOGICAL
using f2c_l1      = int8_t;      // LOGICAL*1
using f2c_l2      = int16_t;     // LOGICAL*2

// ── Complex types (Fortran memory layout) ──
struct f2c_complex  { f2c_real r, i; };
struct f2c_dcomplex { f2c_double r, i; };

// ── Intrinsic function wrappers ──
#include "intrinsics.h"

// ── Column-major array access ──
#define F2C_IDX2(i, j, d1) (((j)-1)*(d1) + ((i)-1))
#define F2C_IDX3(i, j, k, d1, d2) (((k)-1)*(d1)*(d2) + ((j)-1)*(d1) + ((i)-1))

// ── Runtime includes ──
#include "array.h"
#include "array_intrinsics.h"
#include "unit_manager.h"
#include "write.h"
#include "common_manager.h"
#include "fortran_string.h"
#include "stop.h"
