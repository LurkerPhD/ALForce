# 114: Module CONTAINS with Nested Internal Functions

## Problem

`test/module_contains.f90` failed C++ compilation (`undefined reference to main`). The test has a Fortran module with `CONTAINS` that contains a function (`circle_area`) which itself has a nested `CONTAINS` with an internal function (`pi_value`), followed by a standalone `program test_contains` that `use`s the module.

Three issues prevented the test from passing:

1. **Parser: `_parse_typed_function` and `parse_function` lacked CONTAINS handling** — unlike `parse_subroutine`, they did not handle inner CONTAINS sections. This caused the nested function `pi_value` to leak to the module scope instead of being nested inside `circle_area`.

2. **Parser: Module body END filter incomplete** — the module body loop in `parse_module` checks for `END MODULE` vs `END INTERFACE`/`END TYPE` etc., but was missing `"FUNCTION"` and `"SUBROUTINE"` from the exclusion list. This caused `END FUNCTION circle_area` to be mistaken for `END MODULE`, causing the module to exit prematurely. The subsequent `program test_contains` was never parsed.

3. **Codegen: `self.current_function` not preserved around contained subprogram lambdas** — when a function with `CONTAINS` is emitted, contained subprograms are emitted as C++ lambdas. `_emit_contained_subprogram_as_lambda` overwrites `self.current_function` but does not restore it. After the lambda emission, the parent function's body statements check `self.current_function` for result-variable redirection, so assignments to the function name (e.g., `circle_area = ...`) were not redirected to `_result_val`.

## Fix

### Fix 1: Add CONTAINS handling to `parse_function` (parser.py)

Added CONTAINS handling to `parse_function` after `_parse_remaining_into_body`, mirroring the pattern in `parse_subroutine`. The handler:
- Checks for `CONTAINS` keyword after body parsing
- Parses contained SUBROUTINE/FUNCTION/type-prefixed-FUNCTION into `func.contains`
- Consumes `END [FUNCTION] [name]` after the CONTAINS section
- Calls `_extract_entries(func)` afterward

### Fix 2: Add CONTAINS handling to `_parse_typed_function` (parser.py)

Same fix as Fix 1 but for `_parse_typed_function` (used for type-prefixed functions like `REAL FUNCTION`).

### Fix 3: Add FUNCTION/SUBROUTINE to module END exclusion list (parser.py)

Added `"FUNCTION"` and `"SUBROUTINE"` to the exclusion list at the module body END check, so `END FUNCTION` and `END SUBROUTINE` are not mistaken for the module's `END`.

### Fix 4: Preserve `self.current_function` in code generator (generator.py)

Saved and restored `self.current_function` around the `_emit_contained_subprogram_as_lambda` calls in both `_emit_subroutine` and `_emit_function`, so the parent function's body statements still use the correct function name for result-variable redirection.

### Fix 5: Pass `contained_subs` for module-contained functions (generator.py)

When emitting functions/subroutines from a module's `contains` list, pass their own `contains` lists as `contained_subs` so nested contained subprograms are emitted as lambdas.

## Files Changed

- `deepf2c/parser/parser.py`:
  - `parse_function()`: Added CONTAINS handling (lines 548-602)
  - `_parse_typed_function()`: Added CONTAINS handling (lines 640-695)
  - `parse_module()` END exclusion list: Added `"FUNCTION"`, `"SUBROUTINE"` (line 640)

- `deepf2c/codegen/generator.py`:
  - `_emit_subroutine()`: Added `_saved_cur_func` save/restore (line 2945-2948)
  - `_emit_function()`: Added `_saved_cur_func` save/restore (line 3379-3382)
  - `_emit_unit()` for Module: Pass `contained_subs` when emitting contains items (lines 1047-1049)

## Impact

- `test/module_contains.f90`: PASS (was: C++编译失败)
- No regressions introduced — the parser now correctly handles nested CONTAINS in functions, allowing internal procedures to be nested at any level within modules and standalone functions.
