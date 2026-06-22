# gap_do_var_scope: Fix missing END statement in documentation-only test

## Problem

The `gap_do_var_scope` test was created as a documentation-only test
to verify the DO-loop variable scope hoisting fix, but was missing
the `END` statement. This caused ifort to fail to compile it (no
executable generated), and the stale cached output from a previous
run had unrelated content ("I=6 J=90"), causing a persistent DIFF.

## Fix

Added `END` statement to make the test a valid Fortran program that
compiles correctly with ifort and produces no output (matching the
empty PROGRAM body).

## Files Changed

- `tests/gap_do_var_scope.f`: Added missing `END` statement.
