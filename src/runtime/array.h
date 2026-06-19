// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Array Descriptors (1D, 2D, 3D)
// All operators expanded inline. Auto-generated for correctness.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstdint>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <cstdio>
#include <new>
#include <type_traits>

// Forward declaration: data_var<T> defined in f2c_data.h (included before this via common.h)
// Constructor overloads below accept data_var<T>* for DATA-initialized arrays.
namespace f2c {
template<typename T> struct data_var;
}

#include "array_v2.h"  // Unified Eigen-based array types (f2c::arr with owning/view modes)


// ── data_var<T>: wrapper for DATA-initialized scalars ─────────
