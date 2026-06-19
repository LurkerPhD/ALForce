// ═══════════════════════════════════════════════════════════════
// Eigen compatibility wrapper for deepf2c
// Handles -i8 / -r8 type mapping for Eigen.
// ═══════════════════════════════════════════════════════════════
#pragma once

#include <Eigen/Dense>

namespace f2c {

// Use f2c_integer for Eigen index type when compatible
using EigenIndex = Eigen::Index;

// Default alignment — Eigen handles it automatically.
// We just need to ensure the scalar types match.

} // namespace f2c
