# Pure Module Array Function ABI Name at Call Site

## Problem

`test/pure_function.f90` failed C++ compilation with error:

```
pure_normalize_ was not declared in this scope
```

The generated C++ called `pure_normalize_` (hardcoded gfortran-style `_` suffix) instead of the correct ABI-mangled name `F2C_ABI_MODULE(pure_mod, pure_normalize)`.

## Root Cause

In `deepf2c/codegen/generator.py`, the `_emit_assignment` method (around line 6523) handles array-returning function calls on the RHS of array assignments. It contained a hardcoded ABI name construction:

```python
abi = fn_name.lower() + "_"
```

This worked for top-level (non-module) functions, but failed for module-contained procedures where `self._abi_name(fn_name)` must be used to generate the correct `F2C_ABI_MODULE(...)` prefix.

The same pattern was already correctly used in other call sites (`_emit_function_call` at line 8923, `_emit_call` at line 6954, `_expr_str` at line 9565), but the array-returning call site in `_emit_assignment` was missed.

## Fix

Changed line 6523 from:

```python
abi = fn_name.lower() + "_"
```

to:

```python
abi = self._abi_name(fn_name)
```

## Files Changed

- **`deepf2c/codegen/generator.py`** — Fixed ABI name generation in `_emit_assignment` for array-returning function calls on RHS of array assignments. Uses `self._abi_name()` instead of hardcoded `_` suffix.

## Impact

- ✅ `test/pure_function.f90` — PASS (was C++ build failure)
- All other tests unaffected (pass/fail status unchanged)
