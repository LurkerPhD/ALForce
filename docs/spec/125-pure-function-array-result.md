# Pure Function with Array Result Value

## Problem

`test/pure_function.f90` defines a module with a `pure` function `pure_normalize(v, n) result(w)` where `w` is an array of runtime-determined size `n`. The original C++ code generator:

1. Emitted a scalar `f2c_real _result_val` instead of an array for the function result
2. Did not declare the result variable `w` (an array), causing "not declared in this scope" errors
3. Used `f2c::arr1d` wrapper for array arguments, but `arr1d` had no `operator[]`, causing "no match for operator[]" errors
4. Generated incompatible function signatures between header and implementation (scalar return vs. void with hidden result param)

## Fix Approach

Two changes were needed:

### 1. Runtime: Add `operator[]` to `arr1d` (`runtime/array.h`)

Added zero-based `operator[]` to `arr1d<T>` for direct element access via `data[i * stride]`, matching the existing `operator()` (1-based) and `at()` methods.

### 2. Generator: Handle Array-Valued Function Results (`codegen/generator.py`)

**Detection**: Check the function body for a `RESULT` variable declared with dimensions, to identify array-returning functions.

**ABI Signature**: When result is an array:
- Add a hidden `void* _result` as the first parameter (matching gfortran's array-result calling convention)
- Change return type to `void` (result written through the hidden pointer)
- Inside the function body, cast the hidden pointer to the correct element type:  
  `f2c_real* w = static_cast<f2c_real*>(_result);`

**Expression Handling**: In `_expr_str`, array result variables use their pointer name directly instead of `_result_val`.

**Assignment Target**: When assigning to a result array variable (e.g., `w(i) = ...`), use the pointer variable directly rather than redirecting to `_result_val`.

**Return Statement**: For array-returning functions, skip the `return _result_val;` emission (function is `void`).

**Header Declaration**: Generate `void func_name(void* _result, void* _p1, ...)` instead of `return_type func_name(void* _p1, ...)`.

**Call Site**: When calling an array-returning function in an array assignment context:
- Create a temp array: `f2c_real tmp[N] = {0};`
- Pass `&tmp[0]` as the hidden first argument
- Copy from temp to target via `std::copy`

## Files Changed

- **`deepf2c/runtime/array.h`**: Added `operator[]` to `arr1d`
- **`deepf2c/codegen/generator.py`**: Multiple changes:
  - Added `_array_return_funcs` tracking set
  - Array return detection before ABI signature building
  - Hidden result pointer emission in function body
  - Call site handling for array-returning functions
  - Header generation for array-returning function declarations
  - `_expr_str` result variable handling
  - Assignment target redirection for array results
  - Return statement suppression for void-returning array functions

## Impact

- ✅ `test/pure_function.f90` — PASS (was C++ build failure)
- All other tests unaffected (pass/fail status unchanged)
