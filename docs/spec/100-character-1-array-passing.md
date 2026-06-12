# Fix: CHARACTER*1 array passing and write output

## Problem

The test `character_1_array_passing.f` passes a `CHARACTER*1` array (size 2) from a main program to a subroutine, which then writes the array elements with `WRITE(6, *)`.

**Expected Fortran output**: `Xy` (characters concatenated without separators)

**Actual C++ output (before fix)**:
1. **C++ build failed** — the call site passed `strs1[0].data(), strs1[0].capacity()` (2 arguments) to a function that only took one `void*` parameter.
2. **After fixing the build, output was `X y`** — erroneous space between characters due to IDO handler using `write_default_fp` instead of `write_one_default`.

## Root Cause

Two separate bugs in the codegen and runtime:

### Bug 1: `_prescan_char_star_params` misidentifies bare CHARACTER as CHARACTER*(*)

**File**: `deepf2c/codegen/generator.py`, line 1508

For `CHARACTER strs1(2)` (bare CHARACTER without `*N`):
- `decl.length = 0` (no `*N` qualifier)
- `vi.char_len = 0` (no per-variable length)
- `cl = 0 or 0 = 0`
- The check `if cl <= 0:` treated `cl = 0` as CHARACTER*(*), but `0` means "default length 1", not `-1` (assumed-length).

**Fix**: Changed `if cl <= 0:` to `if cl < 0:`.

**Impact**: Bare CHARACTER arrays were incorrectly marked as CHARACTER*(*), causing the call site to generate the two-argument pass pattern (`data() + capacity()`) instead of a simple pointer pass.

### Bug 2: `is_array_param` excludes character arrays

**File**: `deepf2c/codegen/generator.py`, lines 3027 and 3508

The expression:
```python
is_array_param = (pname_low in param_dims or
    (pname_low in param_array_usage and not is_char)) and not is_char
```

The trailing `and not is_char` prevented character parameters with dimensions from being treated as arrays (pointer cast). Instead, they fell through to the scalar reference case:
```cpp
f2c::fstring<1>& strs1 = *static_cast<f2c::fstring<1>*>(_p_strs1);
```

**Fix**: Added a check after `is_array_param`:
```python
if not is_array_param and is_char and pname_low in param_dims:
    is_array_param = True
```

**Impact**: Character arrays with explicit dimensions are now correctly cast as array pointers (`f2c::fstring<N>*`) instead of scalar references (`f2c::fstring<N>&`).

### Bug 3: IDO handler uses `write_default_fp` instead of `write_one_default`

**File**: `deepf2c/runtime/write.h`, lines 996 and 1018

The `write_builder::operator,` for `implied_do_ref<T>` and `implied_do<F>` used `write_default_fp(fp, val)` for list-directed output. This free function always adds a leading space when writing `fstring<N>` values — even for the first item in an IDO representing a character array.

In contrast, `write_one_default` has `prev_char` tracking for character items: it adds a space only when the previous item was NOT a character type. For consecutive character items (like elements of a character array), no separator space is added.

**Fix**: Changed `write_default_fp(fp, val)` to `this->write_one_default(val)` in both IDO handlers.

**Impact**: Character array elements written via IDO are now correctly output without separator spaces, matching Fortran list-directed output behavior.

## File Changes

| File | Change |
|------|--------|
| `deepf2c/codegen/generator.py:1508` | `if cl <= 0:` → `if cl < 0:` |
| `deepf2c/codegen/generator.py:3026-3027` | Added `is_array_param` correction for character arrays with dimensions |
| `deepf2c/codegen/generator.py:3507-3508` | Added `is_array_param` correction for character arrays with dimensions |
| `deepf2c/runtime/write.h:996` | `write_default_fp(fp, val)` → `this->write_one_default(val)` in `implied_do_ref` handler |
| `deepf2c/runtime/write.h:1018` | `write_default_fp(fp, val)` → `this->write_one_default(val)` in `implied_do` handler |

## Impact

- **character_1_array_passing**: `输出不一致` → ✅ PASS
- **write_star**: Fixed as side effect (went from DIFF to PASS) — same root cause
- No regressions detected in other character or I/O tests
