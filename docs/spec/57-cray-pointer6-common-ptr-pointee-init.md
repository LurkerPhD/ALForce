# Fix cray_pointer6: Cray pointer pointee initialization from COMMON reference

## Problem Description

`test/cray_pointer6.f` had a DIFF (empty output from C++ version) caused by uninitialized Cray pointer pointees.

The test defines three subroutines sharing a COMMON block `/DBCXXX/` that holds a Cray pointer variable `dbcwork`:

- **`bar`**: Allocates 80 bytes via `malloc`, stores result in `dbcwork`, writes values
- **`foo`**: Uses `dbcwork` via three Cray pointer pointees (`DBCXXX_iz`, `DBCXXX_dz`, `DBCXXX_rz`) to print values and address differences
- **`baz`**: Frees the memory

In `foo`, `dbcwork` is a COMMON block variable (implicitly typed `REAL` by Fortran rules). The generated C++ code emitted:

```cpp
f2c_real& dbcwork = *reinterpret_cast<f2c_real*>(dbcxxx_ + 0);
f2c_integer* dbcxxx_iz = nullptr;
f2c_double* dbcxxx_dz = nullptr;
f2c_real* dbcxxx_rz = nullptr;
```

The pointees were all `nullptr` because:

1. `dbcwork` is declared as a **reference** from the COMMON block (not a regular variable), so there's no assignment statement to trigger the existing pointee auto-update mechanism in `_emit_assignment` (lines 3036-3041).
2. The existing mechanism only triggers when the pointer variable is assigned a value, but COMMON references don't involve assignments — they're reference declarations.

## Fix Approach

### Read raw bits through the COMMON reference

When a pointer variable is a COMMON variable, its pointee needs to be initialized immediately after declaration by reading the raw bits of the COMMON reference as an integer address.

Added code in `_emit_pointer_stmt` (after the pointee is declared as `nullptr`) that checks if `ptr_name` is in `self._common_var_names`. If so, it emits:

```cpp
pointee = reinterpret_cast<pointee_type*>(*reinterpret_cast<f2c_integer*>(&ptr_name));
```

This reads the raw bytes of the COMMON block variable (which actually holds a malloc'd address) as an `f2c_integer`, then casts it to the appropriate pointee pointer type. This is necessary because the COMMON variable's declared type (e.g. `f2c_real`) is unrelated to its content as a Cray pointer address holder.

## File Changes

### `deepf2c/codegen/generator.py`
- Modified `_emit_pointer_stmt` to emit pointee initialization from COMMON pointer variables via raw-bit reinterpret_cast

### `PROGRESS.md`
- Toggled `cray_pointer6` from `[ ]` to `[x]`
- Decreased `❌ C++编译失败 (build)` from 107 → 106
- Increased `✅ 已完成 (PASS)` from 231 → 232

## Impact

- **cray_pointer6**: PASS (was DIFF/empty output)
- Existing Cray pointer tests (`cray_pointer2`, `cray_pointer4`, `cray_pointer5`) unaffected — they don't use COMMON pointer variables without assignments
- All Cray pointer pointees in functions where the pointer is a COMMON reference will now be auto-initialized
