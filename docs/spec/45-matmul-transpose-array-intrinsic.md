# Fix: MATMUL/TRANSPOSE array intrinsic support

## 问题

`MATMUL` and `TRANSPOSE` were not in `FORTRAN_INTRINSIC_TO_C` map,
causing the codegen to treat them as array references instead of function
calls. Additionally, array assignment codegen had multiple issues:

1. String replacement for array wrappers had no word boundaries, causing
   `_aw_mgconv` → `_aw_mg_aw_conv` when `conv` substring was replaced
2. Array-to-array assignments for `FunctionCall` RHS were not supported
   (only `BinaryOp` was handled with arr1d wrappers)
3. The `flats` variable for pointer-to-first-element used `[0]*N` for N
   dimensions, but flat C arrays need only `[0]`

## 修复

1. Added `MATMUL` and `TRANSPOSE` to `FORTRAN_INTRINSIC_TO_C`
2. Added `FunctionCall` branch in array assignment handler to generate
   arr1d/arr2d wrappers and copy results
3. Used `_local_var_types` lookup for correct element type in wrappers
4. Fixed string replacement with regex `\b` word boundaries
5. Changed `flats` from `[0][0]...` to simple `[0]`

## 影响

- C++ build fix: `call_matmul_para` (now DIFF due to uninitialized memory)
- Zero-initialization (`= {0}`) for all local and COMMON arrays was later added in commit 6eb0208 (Fix stack overflow for large local arrays), which resolved the uninitialized memory DIFF — now PASS.
