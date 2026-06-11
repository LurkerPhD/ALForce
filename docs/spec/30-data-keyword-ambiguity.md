# DATA Keyword Ambiguity: Array Reference vs DATA Statement

## Summary
Fixed a parser bug where variable `data` (used as an array name) was
always treated as a `DATA` statement keyword, causing array assignments
like `data(i,j) = i + 10*j` to be silently dropped.

## Root Cause
In the lexer, `data` is always tokenized as `KEYWORD "DATA"` since it's
a Fortran reserved word. When the parser's `parse_statement()` encounters
a `DATA` keyword, it unconditionally routes to `parse_data()`.

For the assignment `data(i,j) = i + 10*j`:
- `parse_data()` consumes `DATA` and looks for identifier targets
- Next token is `(`, not an identifier, so no targets are parsed
- The loop falls through to `else: self.advance()` consuming everything
  up to EOL including `= i + 10 * j`
- Result: a `DataStmt` node with zero targets and zero values — the
  assignment is lost

## Fix
In `parse_statement()`, before routing to `parse_data()`, check if
the keyword `DATA` is followed by `(` (indicating an array reference).
Use save/restore (`self.pos`) to advance past `DATA`, check the next
token, then restore position and dispatch correctly.

```python
elif value == "DATA":
    saved = self.pos
    self.advance()
    is_array_ref = (self.peek().kind == TokenKind.DELIMITER and
                    self.peek().value == "(")
    self.pos = saved
    if is_array_ref:
        return self.parse_assignment_or_call()
    return self.parse_data()
```

## Status
- `test/arr_float_2.f` — **PASS** (was DIFF)
