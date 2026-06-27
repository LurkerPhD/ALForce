# Fix: ENTRY point assigned-GOTO label handling in generated C++

## Problem

When a Fortran SUBROUTINE contains multiple ENTRY points and uses ASSIGN / GO TO with assigned labels, the generated C++ code has two issues:

1. **Missing labels in entry functions**: assigned-GOTO targets (`label_90`, `label_240`, etc.) and shared labels (`label_10`, `label_50`, etc.) are not emitted in entry wrapper functions (`gbtran`, `glbbas`), causing "label used but not defined" compile errors.

2. **Missing forward declarations**: external subroutine calls (`read`, `bckrec`, `mesage`, `mpyl`) inside entry function shared bodies lack local forward declarations.

3. **Wrong entry body position detection**: `_compute_entry_positions` matches entry bodies from the **end** of the parent body (reverse order), finding incorrect matches for short 1-2 statement patterns deep inside shared bodies.

4. **Backward-GOTO not handled**: when an entry's trailing body contains `GO TO label_X` where label_X is **before** the entry position in the parent body, that label's code is excluded from the generated function.

## Root cause

`deepf2c/codegen/generator.py` `_emit_subroutine_entry` method.

## Fix

### generator.py changes

1. `_compute_entry_positions`: match from **beginning** in forward order with `_next_search_start` tracking, and skip the first match (re-inserted copy) to find the second (original).

2. In `_emit_subroutine_entry` (has_params path):
   - Add backward-GOTO detection: scan the shared body for Goto/ArithmeticIf that reference labels before `_shared_start`, and extend `_shared_start` to include those labels.
   - Recompute `_scan_shared`, `_goto_target_labels`, `_all_func_labels`, and implicit variable declarations **after** backward-GOTO adjustment.
   - Add assigned-GOTO labels from `_all_func_labels` + `allowed_labels` to `_goto_target_labels`.
   - Remove external subroutine names from `_known_subroutines` and `_extern_sub_decls` so they get local forward declarations inside the entry function.

3. Parent declaration type lookup: include DIMENSION-only declarations (vt="") when collecting parameter types for entry functions, so that array parameters (e.g., PONT(3)) are emitted as `f2c::arr<f2c_real>` instead of scalar `f2c_real&`.

## Files changed

- `src/codegen/generator.py`: `_compute_entry_positions`, `_emit_subroutine_entry`, parent declaration collection loop
