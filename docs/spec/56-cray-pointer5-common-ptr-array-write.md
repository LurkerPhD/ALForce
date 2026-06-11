# Fix cray_pointer5: Cray pointer in COMMON block + array write

## Problem Description

`test/cray_pointer5.f` failed C++ compilation with two errors:

1. **Duplicate `ptr` declaration**: The variable `ptr` appears both in a Cray POINTER statement and in a COMMON block (`common /system/ ptr, b`). The COMMON handler emits `f2c_integer& ptr` as a reference, and the pointer handler also emits `f2c_integer ptr;`, causing a conflicting declaration error.

2. **Array write of Cray pointer pointee**: `write(*,*) a` passes the pointee array `a` (declared as `f2c_integer*`) directly to `f2c::write(6), a;`. The runtime `write.h` cannot handle raw pointers — it tries to call `.size()` and `.data()` on a non-class type.

## Fix Approach

### 1. Track COMMON variable names in generator class

Added `self._common_var_names: set` to the `CodeGenerator.__init__` method to persistently track which variable names belong to COMMON blocks across the current function scope.

Populated `self._common_var_names = common_names` in all four places where `common_names` is collected:
- `_emit_main` (line ~1576)
- `_emit_contained_subprogram_as_lambda` (line ~1912)
- `_emit_subroutine` (line ~2236)
- `_emit_function` (line ~2620)

### 2. Skip pointer variable declaration if it's a COMMON var

Modified `_emit_pointer_stmt` to check both `self._emitted_vars` and `self._common_var_names` before emitting the pointer variable declaration:

```python
if ptr_name not in self._emitted_vars and ptr_name not in self._common_var_names:
    self._emit(f"f2c_integer {_safe_ident(ptr_name)};")
```

### 3. Recognize pointees in `_is_ptr_based_array`

Added a check at the start of `_is_ptr_based_array` to return `True` for any variable that is a Cray pointer pointee (in `self._pointee_map`), regardless of dimension type:

```python
if name.lower() in self._pointee_map:
    return True
```

This causes `_write_item_expr` to expand pointee array writes to `f2c::ido(1, N, [&](f2c_integer _f2c_fi) { return a[(_f2c_fi - 1)]; })`, which correctly writes all array elements.

### 4. Handle FREE as intrinsic subroutine

Added `FREE` → `f2c::fortran_free` mapping in `_emit_call` so that `call free(ptr)` is correctly emitted instead of being skipped with a comment.

## File Changes

### `deepf2c/codegen/generator.py`
- Added `self._common_var_names = set()` in `__init__`
- Set `self._common_var_names = common_names` in `_emit_main`, `_emit_contained_subprogram_as_lambda`, `_emit_subroutine`, and `_emit_function`
- Modified `_emit_pointer_stmt` to skip pointer vars in COMMON
- Modified `_is_ptr_based_array` to return `True` for pointees
- Added `FREE` intrinsic subroutine handling in `_emit_call`

### `PROGRESS.md`
- Toggled `cray_pointer5` from `[ ]` to `[x]`
- Decreased `❌ C++编译失败 (build)` from 108 → 107
- Increased `✅ 已完成 (PASS)` from 230 → 231

## Impact

- **cray_pointer5**: PASS (was C++ build failure)
- Existing Cray pointer tests (`cray_pointer2`, `cray_pointer4`) unaffected — they don't use COMMON blocks or bare array writes
