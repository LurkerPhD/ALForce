# Argument Mismatch: Scalar/Array Passed as Array/Scalar

## Overview

Fortran compilers like ifort commonly allow passing a scalar where an array is
expected, and passing arrays of different shapes/dimensions. This spec documents
how the deepf2c transpiler handles these Fortran argument-mismatch patterns.

## Changes

### 1. Pointer-based array write expansion

When a bare array identifier (without explicit index) appears in a WRITE/PRINT
io_list and refers to a pointer-based array parameter, the code generator now
automatically expands it to an `f2c::ido` expression that iterates over all
elements:

```fortran
! Fortran source
subroutine sub(mat, m, n)
  real mat(m, n)
  write(6, '(6f6.1)') mat  ! bare array in io_list
end
```

```cpp
// Generated C++ (fixed)
f2c::write(6, "(6f6.1)"), f2c::ido(1, (m) * (n), [&](f2c_integer _f2c_fi) {
    return mat[(_f2c_fi - 1)];
});
```

Previously, the bare identifier `mat` was emitted directly, passing a raw
pointer (`double*`) to the write runtime, which caused compilation failure
since `write_default_fp` cannot call `.size()`/`.data()` on raw pointers.

Affected functions:
- `CppGenerator._print_items_str()` (PRINT statements)
- All WRITE branches (formatted, list-directed, unformatted, internal)
- New helper `_write_item_expr()` centralizes the expansion logic
- New helpers `_is_ptr_based_array()` and `_array_size_expr()` detect
  pointer-based arrays and compute total element count expressions

### 2. ArrayRef in call arguments

When an array reference like `arr1d(3)` appears as a function call argument
(which the Fortran parser may emit as a `FunctionCall` rather than `ArrayRef`
node), the code generator now passes the address of the element directly
(`&arr1d[(3 - 1)]`) instead of extracting the value into a temporary scalar.

```fortran
call sub_expects_array(arr1d(3), 4)  ! passes address of 3rd element
```

```cpp
SUB_EXPECTS_ARRAY(&arr1d[(3 - 1)], ...);  // directly passes address
// Previously: f2c_integer tmp = arr1d[(3 - 1)]; SUB_EXPECTS_ARRAY(&tmp, ...);
```

Affected function: `CppGenerator._emit_call()` — added `FunctionCall` branch
that detects array references disguised as function calls by checking
`_get_var_dim()`.

### 3. Column-major flat array storage

Multi-dimensional Fortran arrays are now stored as flat 1D C++ arrays with
column-major indexing, matching Fortran's memory layout for ABI compatibility.

```fortran
real arr2d(2, 3)
```

```cpp
// Before (row-major, breaks ABI when passed as flat pointer):
f2c_real arr2d[2][3] = {0};
// Access: arr2d[(i - 1)][(j - 1)]  // C++ row-major

// After (column-major, matches Fortran):
f2c_real arr2d[6] = {0};  // 2 * 3 = 6
// Access: arr2d[(i - 1) + (j - 1) * 2]  // column-major
```

This ensures that passing a multi-dimensional array to a subroutine via
`void*` produces the same flat memory order as Fortran.

Affected code:
- `CppGenerator._emit_declaration()` — multi-D arrays declared with flat size
- `CppGenerator._expr_str()` ArrayRef handler — always flattens to column-major
  for arrays with more than one dimension
