# function_no_arg_with_common_in_expression: Fix COMMON variable re-declaration in function

## Problem Description

`test/function_no_arg_with_common_in_expression.f` failed with C++ build failure.
The function `jfun()` uses a COMMON block variable `i` and assigns to the function
result `jfun`. The generated C++ had a conflicting declaration:

```cpp
f2c_integer& i = *reinterpret_cast<f2c_integer*>(c_ + 0);  // COMMON ref
f2c_integer i = {0};  // duplicate! Error: conflicting declaration
f2c_integer jfun = {0};  // unnecessary - maps to _result_val
```

Root cause: in `_emit_function()` (generator.py), the `_func_skip_set` used for
implicit variable collection did NOT include:
1. `common_names` — variables already declared via COMMON blocks
2. The function's own name (`name.lower()`) — which maps to `_result_val`

The function name was only skipped when `is_char_star_return` was true, not
for regular scalar-return functions.

## Fix Approach

Three changes in `_emit_function()`:

1. **Collect declared names**: Added a loop to collect all explicitly declared
   variable names (matching the pattern in `_emit_subroutine()`).

2. **Expand `_func_skip_set`**: Added `declared_func`, `common_names`, and
   `{name.lower()}` (function name) to the skip set used by
   `_collect_stmt_names()` and `_collect_first_uses()`. Previously only
   `param_names` and module vars were in this set.

3. **Add `common_names` check**: Added `vlow in common_names` to the emission
   loop guard, preventing COMMON block variables from being emitted as local
   variable declarations after the COMMON reference.

## File Changes

### `deepf2c/codegen/generator.py`

**Edit 1** — Collect declared names (after `equiv_names`, inside `_emit_function()`):
```python
# Before: (nothing)
# After:
declared_func = set()
for stmt in body:
    if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
        for vi in stmt.get("variables", []):
            if isinstance(vi, dict):
                declared_func.add(vi.get("name", "").lower())
```

**Edit 2** — Expand `_func_skip_set`:
```python
# Before:
_func_skip_set = param_names | set(v.lower() for v in _func_module_vars) | _sf_names | _sf_params
if self.current_result_name:
    _func_skip_set = _func_skip_set | {self.current_result_name}
if is_char_star_return:
    _func_skip_set = _func_skip_set | {name.lower()}
# After:
_func_skip_set = (declared_func | common_names | param_names
                  | set(v.lower() for v in _func_module_vars) | _sf_names | _sf_params)
if self.current_result_name:
    _func_skip_set = _func_skip_set | {self.current_result_name}
_func_skip_set = _func_skip_set | {name.lower()}
```

**Edit 3** — Add `common_names` check in implicit variable emission:
```python
# Before:
if vlow in param_names or vlow in self._do_vars or vlow in equiv_names or vlow in _func_module_vars:
    continue
# After:
if vlow in param_names or vlow in self._do_vars or vlow in equiv_names or vlow in _func_module_vars or vlow in common_names:
    continue
```

## Impact

- `function_no_arg_with_common_in_expression.f` now PASSES (was C++ build failure)
- No existing tests regressed
