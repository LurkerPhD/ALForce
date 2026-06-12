# Fix: COMMON /BLANK/ Parsing — `BLANK` as Keyword Token

## Problem

`test/complex_bug.f` failed at the **parse** step with:

```
Expected OPERATOR at line 6, col 15: 'BLANK'
```

This is on the `COMMON /BLANK /  N,M` statement. `BLANK` is listed in `FORTRAN_KEYWORDS` (it is a Fortran I/O specifier keyword), so the lexer emits it as `TokenKind.KEYWORD` rather than `TokenKind.IDENTIFIER`. The `parse_common()` method only checked for `TokenKind.IDENTIFIER` when reading a common block name, so it skipped the name `BLANK` and then failed trying to match the closing `/`.

## Fix

**File: `deepf2c/parser/parser.py`** — `parse_common()` method at line 1579.

Changed:
```python
if self.peek().kind == TokenKind.IDENTIFIER:
```
to:
```python
if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
```

This is consistent with the rest of the parser, where `TokenKind.KEYWORD` is accepted alongside `TokenKind.IDENTIFIER` in dozens of other locations (assignments, variable lists, type declarations, etc.).

## Impact

- **`test/complex_bug.f`**: CONVERT → C++ BUILD → PASS
- No other test files are affected by this change.
