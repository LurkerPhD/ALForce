# Fix: CHARACTER function return type from body declaration

## Problem

The test `character_function.f` defines a function whose return type is declared via a body declaration:

```fortran
function fun(num)
character fun*1
fun = 'x'
if (num .eq. 1) fun = 'y'
end
```

The codegen failed to scan the function body for a `CHARACTER` declaration matching the **function name** when no `return_type` was set on the AST node and no `RESULT()` clause existed. It fell through to Fortran implicit typing (`f` → `REAL`), generating a `f2c_real` return type.

**Expected Fortran output**:
```
y
 x
```

**Actual C++ output (before fix)**:
```
121.000000
   120.000000
```

(The ASCII values for 'y' and 'x' printed as reals.)

## Root Cause

Seven code locations had the same pattern: when `return_type` was empty, they only checked for a `result_name` declaration in the body but never checked for a declaration matching the **function name itself**.

### Locations affected

| Location | Lines (old) | Context |
|----------|-------------|---------|
| `_emit_function` | 4089-4108 | Main function ABI emission |
| `_emit_function_body_entries` | 4467-4485 | Entry wrappers inside Function body |
| Forward declarations (top-level) | 924-941 | Header forward decls |
| Forward declarations (contained) | 1034-1048 | Contained subprogram forward decls |
| Entry point forward decls | 1111-1119 | ENTRY inside Function body |
| Pre-scan `_func_ret_types` | 686-687 | Pre-scan return type map |
| `_generate_header` | 8598-8615 | Header ABI entry generation |
| C++ convenience wrapper | 8800-8813 | Header wrapper generation |
| Convenience wrapper call args | 8888-8893 | Hidden length arg for bare CHARACTER |

### Secondary bug: duplicated call site emission

There are **two** code paths for `FunctionCall` emission in `_expr_str`:
1. Inside `if not known_func:` block (line 8122) — handles unknown functions
2. At line 8268 `if name.upper() in _known_subroutines:` — handles known user functions

Since `fun` is registered in `_known_subroutines` (all functions/subroutines are), the code took path 2. My initial fix only applied to path 1.

## Fix

### 1. Helper function `_scan_function_body_return_type`

**File**: `deepf2c/codegen/generator.py`, after line 42

```python
def _scan_function_body_return_type(func: dict, name: str) -> str:
```

Scans the function body for a `Declaration` whose variable name matches either the `result_name` (from `RESULT()` clause) or the function name itself. Returns the `var_type` (e.g. `"CHARACTER"`) or `""`.

### 2. Applied the helper to all 7 locations

Replaced the duplicated hand-written scan logic with calls to `_scan_function_body_return_type`.

### 3. Added CHARACTER return handling to both `FunctionCall` code paths

Path 1 (line 8202) and Path 2 (line 8288): before generating the call string, check `_func_ret_types[name]` for character types (`"char"` or `"f2c::fstring<N>"`). If so, emit a temporary result buffer and prepend `&buffer, sizeof(buffer)` to the call arguments.

### 4. Fixed `_generate_header` convenience wrapper

- The wrapper's return type resolution now uses `_scan_function_body_return_type`.
- The hidden length argument for bare `CHARACTER` (no `*N`) now falls through to `"1"` (since bare CHARACTER = CHARACTER*1).
- The `CHARACTER*(*)` skip check now properly resolves the return type first.

## File Changes

| File | Change |
|------|--------|
| `deepf2c/codegen/generator.py:42` | Added `_scan_function_body_return_type()` helper function |
| `deepf2c/codegen/generator.py:713-719` | Pre-scan: use helper for `_func_ret_types` |
| `deepf2c/codegen/generator.py:729-736` | Pre-scan (contained): use helper |
| `deepf2c/codegen/generator.py:746-753` | Pre-scan (module-contained): use helper |
| `deepf2c/codegen/generator.py:965-971` | Forward decl: use helper |
| `deepf2c/codegen/generator.py:1047-1049` | Forward decl (contained): use helper |
| `deepf2c/codegen/generator.py:1121-1125` | Entry point forward decl: use helper |
| `deepf2c/codegen/generator.py:4113-4119` | `_emit_function`: use helper |
| `deepf2c/codegen/generator.py:4491-4497` | `_emit_function_body_entries`: use helper |
| `deepf2c/codegen/generator.py:8203-8214` | FunctionCall path 1: CHARACTER result buffer |
| `deepf2c/codegen/generator.py:8288-8301` | FunctionCall path 2: CHARACTER result buffer |
| `deepf2c/codegen/generator.py:8598-8602` | Header ABI entry: use helper |
| `deepf2c/codegen/generator.py:8800-8819` | Header wrapper: use helper + bare CHARACTER length |

## Impact

- **character_function**: `输出不一致` → ✅ PASS
- No regressions detected in other tests
