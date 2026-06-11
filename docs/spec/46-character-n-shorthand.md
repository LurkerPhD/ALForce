# Fix: Support CHARACTER(N) shorthand without LEN=

## 问题

Fortran allows `CHARACTER(5) STR4` as shorthand for `CHARACTER(LEN=5) STR4`.
The parser only handled `CHARACTER(LEN=5)` with explicit `LEN=` keyword,
causing the bare `CHARACTER(5)` to be parsed as CHARACTER with length=0.
This resulted in STR4 being typed as `f2c_real` instead of `f2c_string<5>`.

## 修复

In `_parse_declaration`, the `CHARACTER(LEN=N)` branch at line 682:
when the token inside parens is an `INTEGER_LIT` (not `LEN` keyword),
treat it as the character length directly.

```python
elif self.peek().kind == TokenKind.INTEGER_LIT:
    # CHARACTER(N) shorthand without LEN=
    length = int(self.advance().value)
```

## 影响

- New PASS: `character_assign`
