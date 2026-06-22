# gap_degree_nested_do: Fix DO loop terminal label placement for nested loops

## Problem

When an arithmetic IF inside a nested DO loop jumps to the outer DO loop's
terminal label (e.g. `IF (JG(J)) 100,100,50` where 100 is the outer DO
loop's terminal), the generated C++ code placed `label_100:` **before** the
`for (...)`, causing `goto label_100` to re-initialize the loop variable,
resulting in an infinite loop.

## Root Cause

`_emit_statement()` in `src/codegen/generator.py` emitted all statement
labels before the statement itself. For DoLoop statements, the label should
be a terminal label (per Fortran semantics), placed **inside** the loop body
before the closing brace — not before the loop header.

Additionally, `_emit_goto()` emitted `continue;` for gotos targeting DO loop
terminal labels, but `continue` only applies to the innermost loop. This
could not correctly handle goto-ing an outer loop's terminal.

## Fix

1. **`_emit_statement()`**: Skip label emission for `DoLoop` statements.
2. **`_emit_do()`**: Emit DO terminal labels **inside** the loop body,
   before the closing `}`, so `goto label_100` jumps to the loop terminal
   and falls through to the for-loop increment/check — matching Fortran
   semantics.
3. **`_emit_goto()`**: Always use `goto label_X` (removed `continue;`
   special case for DO loop labels).

## Files Changed

- `src/codegen/generator.py`: Label emission logic in `_emit_statement()`,
  `_emit_do()`, and `_emit_goto()`.
