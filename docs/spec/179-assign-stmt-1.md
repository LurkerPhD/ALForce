# assign_stmt_1 passes — ASSIGN + assigned GOTO combined

## Problem

`test/assign_stmt_1.f` was listed as 输出不一致 (DIFF) in PROGRESS.md, but the generated C++ already produces correct output matching Fortran.

The test uses both `ASSIGN` and `GOTO i` in sequence within a single program: it ASSIGNs label 15, GOTOs to it (falling through to label 20), then reassigns to label 40 and GOTOs again.

## Root Cause

This test was conceptually fixed by spec #96 (`96-assign-goto-and-goto-forms.md`), which added `is_assign_stmt` to the AST and switched assigned GOTO to use a runtime `switch` statement on `_f2c_assign_<var>`. The PROGRESS.md checkbox was simply never updated.

## Verification

```bash
python3 run.py assign_stmt_1 --int8 --real8 --clean
# Result: PASS
```

Fortran output:
```
 jumped into label 15.
 jumped into label 20.
 jumped into label 25.
 jumped into label 30.
```

C++ output matches exactly.

## File Changes

None — code was already fixed by spec #96.

## Impact

- **PASS**: `assign_stmt_1` (was 输出不一致)
- No regressions
