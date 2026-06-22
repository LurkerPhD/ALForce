# gap_do_var_as_assign: Declare DO-loop variable as local when also used as assignment target

## Problem

When a Fortran variable is used as both a DO loop index (`DO 110 I = ...`)
and as a regular assignment target (`I = 6 - II`) inside a different DO
loop, the generator emitted `for (f2c_integer i = 1; ...)` which scoped
`i` to the for-loop body. Later references to `i` in other loops found
no declaration, causing a C++ compile error.

## Root Cause

`_emit_program()` in `src/codegen/generator.py` only removed explicitly-
declared variables from `_do_vars` (so they get a local declaration outside
the for-loop). It did not remove variables that appear as plain assignment
targets — unlike `_emit_subroutine_body()` which already handled this case.

For implicit (undeclared) variables, `_do_vars` retained `i`, causing:
1. The local-variable emission skipped `i` (assuming it'll be declared in
   for-init)
2. `_emit_do()` emitted `for (f2c_integer i = ...)` (declaration in
   for-init)
3. `i = 6 - ii` in another DO loop found no declaration in scope

## Fix

Added `_do_vars -= _plain_assign_targets` to `_emit_program()`, matching
the existing logic in `_emit_subroutine_body()`. This collects all
plain-assignment targets (across Assignment/DoLoop/IfBlock bodies) and
removes them from `_do_vars`, so they get proper local declarations at
function scope.

## Files Changed

- `src/codegen/generator.py`: Added plain-assignment-target detection and
  `_do_vars` removal in `_emit_program()`.
