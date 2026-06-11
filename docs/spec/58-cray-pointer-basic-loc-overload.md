# Fix cray_pointer_basic: Cray pointer LOC intrinsic and pointee type inference

## Problem Description

`test/cray_pointer_basic.f` was a C++ compilation failure. The test exercises basic Cray pointer operations:

1. **Cray pointer assignment via subroutine**: `call get_loc(arr, parr)` followed by pointee access
2. **Cray pointer direct assignment**: `parr2 = loc(arr(2))` with array pointee access
3. **Modification through Cray pointer**: Writing through pointee then reading original array

Three separate issues caused the failure:

### Issue A: Pointee not registered in merged declarations
When a pointee (e.g. `arr_ref`, `arr2`) was not explicitly declared with a type statement, it was not added to the `merged` declaration dict in `_merge_declarations`. This meant the implicit type inference code in `_emit_declaration` never ran, and the pointee type defaulted to `f2c_integer` in `_emit_pointer_stmt` regardless of Fortran implicit rules (e.g. `arr_ref` starting with 'a' → REAL).

### Issue B: Subroutine parameter Cray pointer type
In `subroutine get_loc(var, ptr)`, the parameter `ptr` appears in a `POINTER (ptr, dummy)` statement, making it a Cray pointer variable (integer address holder). The codegen cast it using implicit Fortran type rules (`ptr` starts with 'p' → REAL), but it should always be `f2c_integer` since pointer variables hold addresses.

### Issue C: `loc()` with pointer-type arguments
The `f2c::loc(T& x)` template returns `&x` (address of the variable). When `x` is a pointer (array parameter cast as `f2c_real*`), this returns the address of the pointer variable itself — NOT the address the pointer points to. Fortran `LOC(var)` on an array parameter should return the address of the first element.

For example, in `get_loc`:
```fortran
subroutine get_loc(var, ptr)
real var(5)
ptr = loc(var)
```

`var` is cast to `f2c_real*` in C++. `f2c::loc(var)` returns `&var` (address of the local pointer), but Fortran `LOC(var)` returns the address of `var(1)`.

### Issue D: Missing pointee update after subroutine calls
When a Cray pointer variable is modified through a subroutine call (e.g. `call get_loc(arr, parr)`), the pointee `arr_ref` was not updated after the call returned. The pointee update mechanism only existed in `_emit_assignment` for direct assignments, not after subroutine calls.

## Fix Approach

### Fix A — Add pointees to merged declarations
Modified `_merge_declarations` in `generator.py`: when a PointerStmt is processed and the pointee is not yet in `merged`, add an entry with empty `var_type` and the declared dimensions. This ensures the implicit type inference code in `_emit_declaration` registers the correct Fortran type.

### Fix B — Cray pointer parameter type detection
In `_emit_subroutine`, after computing the parameter type, check if the parameter name is a Cray pointer variable (in `_pointee_map.values()`). If so, override the type to `"f2c_integer"`.

### Fix C — Pointer overload of `loc()` in runtime
Added a pointer overload of `loc()` in `runtime/intrinsics.h`:
```cpp
template<typename T>
inline f2c_integer loc(T* x) {
    return static_cast<f2c_integer>(reinterpret_cast<uintptr_t>(x));
}
```
This overload is preferred by C++ overload resolution when the argument is a pointer value, returning the address the pointer points to — matching Fortran LOC semantics for array parameters.

### Fix D — Pointee update after subroutine calls
In `_emit_call`, after the subroutine call is emitted, scan the arguments for Cray pointer variable names. For each match, emit a `reinterpret_cast` to update the associated pointee pointer.

### Additional fix — Skip pointer variable re-declaration for parameters
In `_emit_pointer_stmt`, when a pointer variable name is already registered in `_local_var_types` (because it was declared as a subroutine parameter), skip emitting an additional declaration. This prevents conflicting declarations of the form `f2c_integer ptr;` alongside `f2c_integer& ptr` from the parameter cast.

## File Changes

### `deepf2c/codegen/generator.py`
- `_merge_declarations`: Added pointees not in `merged` with empty var_type
- `_emit_subroutine`: Cray pointer variable parameters use `f2c_integer` type
- `_emit_pointer_stmt`: Skip pointer variable declaration if already in local_var_types
- `_emit_call`: After call, update pointees for passed Cray pointer arguments
- `_expr_str` (Identifier): Scalar pointees dereference with `*` prefix

### `deepf2c/runtime/intrinsics.h`
- Added `loc(T* x)` overload returning the pointer value cast to integer

### `PROGRESS.md`
- Toggled `cray_pointer_basic` from `[ ]` to `[x]`
- Decreased `❌ C++编译失败 (build)` from 106 → 105
- Increased `✅ 已完成 (PASS)` from 232 → 233

## Impact

- **cray_pointer_basic**: PASS (was C++编译失败)
- **cray_pointer1..6, cray_pointer_common, cray_pointer_common_equivalence**: No regressions
- The pointer overload of `loc()` affects all generated code using the LOC intrinsic — array parameter addresses are now correctly returned as pointer values
- Pointee updates after subroutine calls affect any case where a Cray pointer is modified through a subroutine call
