# gap_int_param / gap_int_param_2: Reset _used_labels in _emit_program

## Problem

The subroutine `A82INT` (and its ENTRY `K82INT`) had statements at
labels 60 and 80 (FORMAT and RETURN statements). When emitted first,
these labels were added to `_used_labels`. When the `PROGRAM PROG` body
was emitted next, it also had statements at labels 60 and 80 (alternate
return target WRITE statements), but the label-emission logic at line
7080 checked `self._used_labels` and skipped them because they were
already added during the subroutine/entry emission.

This caused `goto label_60` and `goto label_80` in `main()` to have no
matching label declarations, resulting in a C++ compile error.

## Root Cause

`_emit_program()` did not reset `_used_labels`, unlike every other
function body emitter (`_emit_subroutine_body`, `_emit_function_body`,
and the entry lambda emitters all reset `_used_labels = set()` at their
start). Since subroutines and entries are emitted before the program via
`_emit_unit()`, their labels leaked into the program's label namespace.

## Fix

Added `self._used_labels = set()` at the start of `_emit_program()`,
matching the pattern used by all other function body emitters.

## Files Changed

- `src/codegen/generator.py`: Added `_used_labels` reset in
  `_emit_program()`.
