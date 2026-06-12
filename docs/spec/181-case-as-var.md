# case_as_var passes — CASE as Fortran variable name (soft keyword handling)

## Problem

`test/case_as_var.f` was listed as 输出不一致 (DIFF) in PROGRESS.md.

The Fortran code declares `integer case(5,5)` — using `case` as a variable name. In Fortran, `CASE` is a soft keyword: it only has special meaning inside `SELECT CASE` constructs, but can be used as an ordinary identifier elsewhere. The transpiler incorrectly handled this in three places.

## Root Causes

### 1. Lexer: CASE treated as hard keyword

`CASE` was in `FORTRAN_KEYWORDS` in `deepf2c/lexer/lexer.py`, so it was always tokenized as `TokenKind.KEYWORD` instead of `TokenKind.IDENTIFIER`. This caused the parser to skip `CASE(2,3) = a(3)` entirely (the parser's `parse_statement` falls through to `else: skip statement` for unmatched keywords).

### 2. Parser: SELECT CASE handling not updated for soft keywords

`_parse_select()` and `_peek_case_or_end()` in `deepf2c/parser/parser.py` only checked for `TokenKind.KEYWORD` when looking for `CASE` inside `SELECT CASE` constructs.

### 3. Codegen: `_write_item_expr` bypassed `_safe_ident` for array variable names

`_write_item_expr()` in `deepf2c/codegen/generator.py` used the raw identifier name `iname` instead of `_safe_ident(iname)` when generating array output in I/O list. Since `case` is a C++ reserved keyword, this produced `case[...]` instead of `case_[...]`.

### 4. Codegen: `_expr_str` ArrayRef used safe-escaped name for dimension lookup

In `_expr_str()` for `ArrayRef` nodes, the variable name was passed through `_safe_ident()` before dimension lookup (`_get_var_dim(name)`). Since dimensions are stored under the original name (e.g. `"case"`), looking up `"case_"` failed to find them, causing 2D array subscripts to generate `a[i][j]` (double-bracket) instead of flattened column-major `a[i + j*d1]`.

### 5. Codegen: Scalar-to-array assignment fell through without emission

In `_emit_assignment()`, the `elif val_str:` branch handling scalar-to-array assignment only had handlers for `BinaryOp` and `FunctionCall` RHS. A simple scalar literal like `132` assigned to an array (`a = 132`) fell through without emitting any code.

### 6. Codegen: `_collect_assign_stmt_vars` crashed on SelectCase cases

`_collect_assign_stmt_vars()` in `_emit_program` assumed `case` branches were dicts with `.get("body", [])`, but `SelectCase.cases` stores them as `[selectors, body]` lists, causing `AttributeError: 'list' object has no attribute 'get'`.

## Fixes

### `deepf2c/lexer/lexer.py`

- Moved `"CASE"` from `FORTRAN_KEYWORDS` to `SOFT_KEYWORDS` — CASE is now lexed as `TokenKind.IDENTIFIER` instead of `TokenKind.KEYWORD`, allowing it to be used as a variable name.

### `deepf2c/parser/parser.py`

- `_parse_select()`: Changed `self.expect(TokenKind.KEYWORD, "CASE")` to accept both KEYWORD and IDENTIFIER for the CASE token after SELECT.
- `_peek_case_or_end()`: Updated both the label and non-label paths to check for `TokenKind.IDENTIFIER` (in addition to `TokenKind.KEYWORD`) when matching `CASE`, `DEFAULT`, `ENDSELECT`, and `END SELECT`.

### `deepf2c/codegen/generator.py`

- `_write_item_expr()`: Changed `iname` to `_safe_ident(iname)` when generating the array reference in I/O list code.
- `_expr_str()` ArrayRef: Changed dimension/stride lookups to use `name_raw` (original name) instead of `name` (safe-escaped), so `_get_var_dim("case")` succeeds for variables whose names are C++ keywords.
- `_emit_assignment()`: Added `else:` clause after the `elif FunctionCall:` block to handle scalar values (literal/identifier) assigned to arrays, emitting `std::fill(...)`.
- `_collect_assign_stmt_vars()`: Fixed SelectCase body iteration to handle `[selectors, body]` list format and also recurse into `default_body`.

## Verification

```bash
python3 run.py case_as_var --int8 --real8 --clean
# Result: PASS

# No regression in SELECT CASE tests:
python3 run.py select_case1 select_case2 select_case_example nested_select_if_demo --int8 --real8 --clean
# Result: All PASS
```

## File Changes

### `deepf2c/lexer/lexer.py`

- Moved `"CASE"` from `FORTRAN_KEYWORDS` to `SOFT_KEYWORDS`

### `deepf2c/parser/parser.py`

- `_parse_select()`: Accept both KEYWORD and IDENTIFIER for CASE
- `_peek_case_or_end()`: Accept IDENTIFIER kind alongside KEYWORD

### `deepf2c/codegen/generator.py`

- `_write_item_expr()`: Use `_safe_ident(iname)` for array name in I/O list
- `_expr_str()` ArrayRef: Use `name_raw` for dimension lookup
- `_emit_assignment()`: Add else branch for scalar-to-array fill emission
- `_collect_assign_stmt_vars()`: Fix SelectCase iteration for list-format branches

## Impact

- **PASS**: `case_as_var` (was 输出不一致)
- No regressions — all SELECT CASE tests continue to pass
