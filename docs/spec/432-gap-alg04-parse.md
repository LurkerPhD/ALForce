# gap_alg04_parse: Fix parenthesized expression in function call arguments

## Problem

When a function call argument contained a parenthesized expression with a
trailing binary operator (e.g., `FOO(1.0, (2.0 + 3.0) * 0.5)`), the parser
failed with "Expected DELIMITER at '*'" and produced 0 program units.

## Root Cause

`_parse_expression_list()` in `src/parser/parser.py` had special depth-
tracking code for `(` and `)` that manually advanced past parentheses
without delegating to `parse_expression()`. This meant the expression
`(2.0 + 3.0)` was consumed as "skip `(`, skip `)`" but the trailing
binary operator `* 0.5` was left as an orphan token. The Pratt parser's
precedence climbing in `parse_expression()` already handles
`(sub-expr) * const` correctly — the depth-tracking bypassed it.

## Fix

Removed the manual `(`/`)` depth-tracking in `_parse_expression_list()`
and added `(` as an expression-starting token that delegates to
`parse_expression()`. This allows `(2.0 + 3.0) * 0.5` to be parsed as a
single `BinaryOp` via Pratt precedence climbing.

## Files Changed

- `src/parser/parser.py`: Removed depth-tracking for `(`/`)` in
  `_parse_expression_list()`; added `(` handling via `parse_expression()`.
