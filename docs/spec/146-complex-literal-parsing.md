# 146 — Fix complex literal `(re, im)` parsing and `_parse_expression_list` keyword handling

## Problem

Three test cases failed at the pipeline conversion step (`convert失败`):

| Test | Failure message |
|------|----------------|
| `test/ccos.f` | `Expected ')' at line 6, col 15: ','` |
| `test/clog.f` | Similar — `(re, im)` complex literal not parsed |
| `test/csqrt.f` | Same — `(re, im)` complex literal not parsed |

All three use Fortran complex literal syntax `(real_part, imag_part)` in assignment expressions. The parser's `parse_expression` treated `(...)` as a parenthesized expression and failed when encountering the `,` separator.

Additionally, `_parse_expression_list` did not handle `TokenKind.KEYWORD` tokens, causing Fortran keywords like `REAL` to be silently skipped when used as function arguments inside complex-related function calls (e.g., `CMPLX(REAL(i*2), REAL(i*3))`).

## Root Cause

Two bugs in `deepf2c/parser/parser.py`:

1. **Missing complex literal detection in `parse_expression`** (line ~3300): When parsing `(expr, expr)`, the parser consumed `(`, parsed the first expression, then called `self.expect(DELIMITER, ")")` which failed because the next token was `,`. Fix: after parsing the first expression, check for `,` — if present, parse the second expression and return a `Literal(value=(left, right), lit_type="COMPLEX")`.

2. **`_parse_expression_list` skips `KEYWORD` tokens** (line ~3557): Function argument lists use `_parse_expression_list` to parse comma-separated expressions. It only recognized `IDENTIFIER`, `INTEGER_LIT`, `REAL_LIT`, `DOUBLE_LIT`, and `STRING_LIT` as expression-starting tokens, omitting `KEYWORD`. Fix: add `TokenKind.KEYWORD` to the recognized token types.

## Changes

### `deepf2c/parser/parser.py`

1. **`parse_expression`**: Modified the parenthesized-expression branch to detect complex literals:
   - After parsing the first expression inside `()`, check if next token is `,`
   - If so, parse the second expression, expect `)`, and return `Literal(value=(left, right), lit_type="COMPLEX")`
   - Both `left` and `right` are stored as AST nodes for the generator to process

2. **`_parse_expression_list`**: Added `TokenKind.KEYWORD` to the condition at the expression-parsing branch:
   ```python
   elif tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, ...)
   ```

### `deepf2c/codegen/generator.py`

**`_expr_str` for COMPLEX literals**: Modified the complex literal output to call `self._expr_str()` on each component when they are dicts (AST nodes), enabling recursive evaluation of complex expressions like `f2c_complex{1.0f, 1.0f}`.

### `deepf2c/runtime/write.h`

**Negative-value formatting in `fortran_list_real`**: Fixed a truncation bug where negative values with absolute value < 1.0 lost their last significant digit. The `substr` bound used `SigDigits + 2` for the `-0.xxx` format, but negative values need `SigDigits + 3` to account for the leading `-` sign.

## Impact

| Test | Before | After | Reason |
|------|--------|-------|--------|
| `test/ccos.f` | ❌ convert失败 | ✅ PASS | Complex literal `(1.0, 1.0)` now parsed |
| `test/clog.f` | ❌ convert失败 | ✅ PASS | Complex literal `(re, im)` now parsed |
| `test/csqrt.f` | ❌ convert失败 | ✅ PASS | Complex literal `(re, im)` now parsed |
| `test/complex_compare_integer.f` | ❌ convert失败 | ✅ PASS | `KEYWORD` handling in `_parse_expression_list` enabled `REAL(i*2)` function args |
| All other complex tests | ❌ convert失败 | ❌ convert失败 | Other issues remain (type mismatches, blacklisted) |
| Other tests previously passing | ✅ PASS | ✅ PASS | No regressions |
