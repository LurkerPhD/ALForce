# 161: PARAMETER 表达式在 COMMON 块维度中的求值

## Problem

Test case `test/dynamic_parameters_3.f` fails with **convert失败** — the conversion succeeds but the COMMON block size is wrong when a PARAMETER value is an expression involving another PARAMETER.

### Fortran source

```fortran
      program prog
      integer base_size
      parameter(base_size=3)
      parameter(nums_size=base_size*2)
      common /com/ nums(nums_size)
      do i=1,nums_size
        nums(i) = 13 + i * 5
      enddo
      write(6, *) nums
      end
```

### Root cause

The Fortran code has two PARAMETER declarations:
- `parameter(base_size=3)` — literal value
- `parameter(nums_size=base_size*2)` — expression value (`base_size * 2`)

The COMMON block `/com/` uses `nums(nums_size)` where `nums_size` is resolved via the second PARAMETER.

In `codegen/generator.py`, both `_build_common_block_info()` and `_emit_common_refs()` collected PARAMETER values only when `initial_value.__type__ == "Literal"`. Expression-valued PARAMETERs (BinaryOp: `base_size * 2`) were silently skipped, so `nums_size` was never added to `param_map`.

When resolving the COMMON block dimension `["nums_size"]`, the code fell back to `int("nums_size")` which raised `ValueError`, leaving the element count at the default `1`. The COMMON block was allocated as 8 bytes (1 integer × 8 bytes with `--int8`) instead of the required 48 bytes (6 integers × 8 bytes).

### Generated C++ before fix

```cpp
char com_[8] = {0};
// ...
f2c::common_arr<f2c_integer, 1>& nums = // ... only 1 element
```

## Fix approach

Added a static method `_eval_param_expr` to the `CppGenerator` class that recursively evaluates PARAMETER expressions:

```python
@staticmethod
def _eval_param_expr(expr, pmap) -> int:
    if not isinstance(expr, dict):
        return int(expr)  # bare int
    if expr.get("__type__") == "Literal":
        return int(expr.get("value", 0))
    if expr.get("__type__") == "Identifier":
        return int(pmap.get(expr.get("name", "").lower(), 0))
    if expr.get("__type__") == "BinaryOp":
        op = expr.get("op", "")
        left = CppGenerator._eval_param_expr(expr.get("left", 0), pmap)
        right = CppGenerator._eval_param_expr(expr.get("right", 0), pmap)
        if op == "+": return left + right
        if op == "-": return left - right
        if op == "*": return left * right
        if op == "/": return left // right
    if expr.get("__type__") == "UnaryOp":  # Handle e.g. -5
        op = expr.get("op", "")
        operand = CppGenerator._eval_param_expr(expr.get("operand", 0), pmap)
        if op == "-": return -operand
        if op == "+": return operand
    return 0
```

Supporting operations:
- `+`, `-`, `*`, `/` for BinaryOp
- Unary `+`, `-` for UnaryOp
- Literal and Identifier lookup

Replaced the `if isinstance(pv, dict) and pv.get("__type__") == "Literal":` guard in three locations:
1. `_build_common_block_info()` — cross-unit COMMON block size computation
2. `_emit_common_refs()` — per-function COMMON variable offset computation  
3. BlockData initializer handling — COMMON block DATA initialization in BLOCK DATA subprograms

### Generated C++ after fix

```cpp
char com_[48] = {0};
// ...
f2c::common_arr<f2c_integer, 6>& nums = // ... 6 elements
```

## Files changed

| File | Change |
|------|--------|
| `deepf2c/codegen/generator.py` | Added `_eval_param_expr` static method; updated 3 PARAMETER-processing sites to use it |
| `docs/spec/161-parameter-expr-eval-for-common-block.md` | This spec doc |

## Impact

- **Fixed**: `dynamic_parameters_3` now PASSes (was convert失败)
- **All 5 dynamic_parameters tests pass** (dynamic_parameters_1–5)
- **No regressions**: All existing COMMON block tests (common_0–5, common_symbol_names, common_variants, commons_in_single_line, etc.) continue to PASS
