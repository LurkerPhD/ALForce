# PASS: Cray POINTER with undeclared pointee (pointee_undeclared)

## Problem Description

`test/pointee_undeclared.f` tests a Cray POINTER scenario where:

1. The pointer variable `A` comes from a COMMON block (`COMMON /test/ A`) — it is not declared locally in the subroutine.
2. The pointee `B` is declared only via `POINTER (A, B)` — it has no separate type declaration, only the `REAL BUF(5)` declaration for the actual array.
3. `A = LOC(BUF)` assigns the address of `BUF` to `A`, and `B` (associated with `A`) accesses the array.

Previously this test failed C++ compilation for two reasons:

1. **Pointee type mismatch**: The COMMON variable `A` is declared as `REAL` in the main program but used as an integer pointer holder (address storage) in the subroutine. The code generator resolved `A` to `f2c_real&` from COMMON, but the pointer assignment `A = LOC(BUF)` passes an `f2c_integer` (result of `LOC`) to a `f2c_real` — type mismatch during pointer update.

2. **COMMON variable re-declaration**: The pointer handler tried to emit `f2c_integer A;` for the pointer variable, conflicting with the COMMON reference `f2c_real& A`.

## Fix Approach

No code changes were needed — this test was fixed as a side effect of prior Cray POINTER fixes:

1. **cray_pointer5 fix** (commit c2c24d7): Added `self._common_var_names` tracking so that `_emit_pointer_stmt` skips pointer variables that are already declared in COMMON blocks. The pointer variable `A` from COMMON no longer gets a duplicate declaration.

2. **cray_pointer2 fix** (commit 2a0d3b1): Added `_pointee_map`, `_scan_pointer_decls`, and `_emit_pointer_stmt` machinery — these correctly handle the pointee declaration `B` even when it has no standalone type declaration, emitting `f2c_real* b = nullptr;` and the `reinterpret_cast`-based pointer association.

3. **pointee_character fix** (commit eb54e9f): Ensured that pointees with CHARACTER type use the correct `f2c::fstring<N>` type.

## Generated C++ (key excerpt)

```cpp
void F2C_ABI_PROC(func)() {
    f2c_real buf[5] = {0};
    f2c_integer& a = *reinterpret_cast<f2c_integer*>(test_ + 0);
    f2c_real* b = nullptr;
    b = reinterpret_cast<f2c_real*>(*reinterpret_cast<f2c_ptr_int*>(&a));
    a = f2c::loc(buf);
    b = reinterpret_cast<f2c_real*>(*reinterpret_cast<f2c_ptr_int*>(&a));
    buf[(1 - 1)] = 10.0;
    // ...
    f2c::write(6), "BUF: ", f2c::ido(1, (5), [&](f2c_integer _f2c_fi) { return buf[(_f2c_fi - 1)]; });
    f2c::write(6), "B : ", *b;
}
```

Key patterns:
- `a` is emitted as `f2c_integer&` from COMMON (correct for address storage)
- `b` is emitted as `f2c_real*` (correct pointee type matching `REAL BUF(5)`)
- The pointee association is updated after each pointer assignment
- Array write uses `f2c::ido` for element-by-element output

## File Changes

- `docs/spec/100-pointee-undeclared.md` — New spec documenting this PASS

## Impact

- `pointee_undeclared`: PASS (was C++ build failure → now builds and matches Fortran output)
- All existing Cray pointer tests (`cray_pointer2`, `cray_pointer4`, `cray_pointer5`, `pointee_character`) remain passing
