# .NEQV. Priority Handling in Unspaced Expressions

## Problem

`test/neqv_priority.f` would not parse. The Fortran source contains expressions like `a.eq.1.neqv.b.eq.2` (no spaces around operator dots). The lexer's `_lex_number()` method consumed `1.` as a real literal (`REAL_LIT`), even when the dot was followed by an alpha character starting a dotted operator (e.g. `.neqv.`). The remaining tokens were then misparsed:

```
Before fix: a, .EQ., 1. (REAL), NEQV (keyword), .B. (op), EQ (keyword), .2 (REAL)
After fix:  a, .EQ., 1  (INT), .NEQV., b, .EQ., 2  (INT)
```

## Changes

### `deepf2c/lexer/lexer.py` — `_lex_number()` lookahead

When `_lex_number()` encounters a `.` inside what could be a numeric literal, it now checks whether the following character is an alpha letter that is **not** `E` or `D`. If so, the dot is **not** consumed as part of the number, allowing the main lexer loop to handle it as the start of a dotted operator (e.g. `.NEQV.`, `.EQ.`, `.AND.`).

The check is:
```python
if next_c.isalpha() and next_c.upper() not in "ED":
    break
```

This avoids breaking valid Fortran constructs:
- `1.5` → next char is `5` (digit) → consumes dot → REAL_LIT
- `1.e5` → next char is `e` (in "ED") → consumes dot → REAL_LIT
- `1.neqv` → next char is `n` (alpha, not E/D) → **stops**, returns `1` as INTEGER_LIT, `.neqv.` handled as operator

## Impact

| Metric | Before | After |
|--------|--------|-------|
| neqv_priority | FAIL (parse) | PASS |
| Parser OK | 644/650 | 645/650 |
| Regressions | — | None |
