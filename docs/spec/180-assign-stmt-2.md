# assign_stmt_2 passes — Recursive ASSIGN variable collection into IfBlock

## Problem

`test/assign_stmt_2.f` was listed as 输出不一致 (DIFF) in PROGRESS.md. The test failed at C++ build phase with:

```
error: '_f2c_assign_i' was not declared in this scope
```

The Fortran code uses `ASSIGN 10 TO i` inside an `IF` block, then `GO TO i` (assigned GOTO) at the top level.

## Root Cause

The ASSIGN statement was nested inside an `IfBlock`'s `then_body`, but the code that collects ASSIGN statement variable names (`assign_vars`) only iterated over top-level body items. Since the ASSIGN was inside the IfBlock, the variable `i` was never added to `assign_vars`, and therefore `_f2c_assign_i` was never declared.

The same issue existed in three places:
- `_emit_program` (line ~2828)
- `_emit_subroutine` (line ~3763)
- `_emit_function` (line ~4405)

Meanwhile, `_collect_all_labels` (used for label collection) already handled recursive scanning into IfBlock and DoLoop — the inconsistency was the root cause.

## Fix

Added a new recursive helper method `_collect_assign_stmt_vars(self, body, assign_vars)` that scans for `is_assign_stmt` flags inside compound statements:

- `IfBlock` — recurses into `then_body`, `else_body`, and `else_if_blocks`
- `DoLoop` — recurses into `body`
- `SelectCase` — recurses into each case `body`

This mirrors the existing recursive pattern in `_collect_all_labels`.

Replaced the three flat `for stmt in body:` loops with calls to this new helper.

## Verification

```bash
python3 run.py assign_stmt_2 --int8 --real8 --clean
# Result: PASS
```

## File Changes

### `deepf2c/codegen/generator.py`

- Added `_collect_assign_stmt_vars(self, body, assign_vars)` — recursive helper to find ASSIGN variables inside compound statements
- `_emit_program`: replaced flat iteration with `self._collect_assign_stmt_vars(body, assign_vars)`
- `_emit_subroutine`: replaced flat iteration with `self._collect_assign_stmt_vars(body, assign_vars)`
- `_emit_function`: replaced flat iteration with `self._collect_assign_stmt_vars(main_body, assign_vars)`

## Impact

- **PASS**: `assign_stmt_2` (was 输出不一致)
- No regressions — only widened the scope of ASSIGN variable detection
