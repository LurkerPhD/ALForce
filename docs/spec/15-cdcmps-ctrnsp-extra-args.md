# Fixed: Cross-file call with more args than subroutine params (mis/cdcmps → CTRNSP)

## Problem

`mis/cdcmps.f` calls `CTRNSP` with 7 arguments, but `mis/ctrnsp.f` defines `SUBROUTINE CTRNSP`
with only 6 parameters.  Fortran allows calling a subroutine with more arguments than declared
parameters — the extra arguments are simply ignored by the callee.

The deepf2c generator's cross-file forward declaration logic used `call_arg_counts` (the number
of arguments at the call site) to pad the forward declaration with extra `void* _p_extra_N`
parameters.  This created a conflicting declaration:

- The header `mis/ctrnsp.h` (generated from `ctrnsp.f`) declares `ctrnsp_` with **6** void* params
- The `.cpp` file `cdcmps.cpp` declared `ctrnsp_` with **7** void* params (matching the call site)

Result: compiler error `conflicting declaration of C function 'void ctrnsp_(...)'.

## Fix

Two changes in `src/codegen/generator.py`:

### 1. Cross-file forward declarations (line ~1777)

Removed the `max(actual_param_count, call_arg_counts[name])` padding.  Cross-file forward
declarations must match the actual definition, not the call site.  The definition's header is
already `#include`d — a conflicting declaration is both unnecessary and broken.

### 2. Call-site argument emission (`_emit_call`, line ~10692)

Added a "cross-file" guard to prevent passing more arguments than the subroutine definition has
parameters.  For cross-file calls (where the callee is defined in a different `.f` file) the
extra arguments are silently dropped, matching Fortran semantics.

For same-file calls the existing padding logic (both forward declaration and definition get
extra `_p_extra_N` params) is preserved unchanged.

## Files Changed

| File | Change |
|------|--------|
| `src/codegen/generator.py` | Two changes: (1) removed `call_arg_counts` padding in forward-decl emission; (2) added cross-file guard in `_emit_call` |
| `docs/spec/15-cdcmps-ctrnsp-extra-args.md` | This spec doc |

## Verification

- NASTRAN-95 `mis/cdcmps`: PASS — builds and all 132 benchmark tests pass
- Full regression (i4): 725 PASS, 0 FAIL, 0 DIFF, 29 SKIP
- Full regression (i8): 725 PASS, 0 FAIL, 0 DIFF, 29 SKIP
