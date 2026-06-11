# Fix data_17: Complex literal in DATA statement and COMPLEX type promotion with --real8

## Problem Description

`test/data_17.f` was a C++ compilation failure. The test case:

```fortran
complex cnum1
complex*8 cnum2, cnum3
data cnum1, cnum2 /(1,2), (3,4)/
data cnum3 /(5,6)/
write(6, *) cnum1
write(6, *) cnum2
write(6, *) cnum3
end
```

Two issues caused the failure:

### Issue A: Complex literals in DATA statements not parsed

The parser's `parse_data()` method treated each token inside a DATA value list as a separate scalar value. Complex literals `(re, im)` were flattened into two separate integer/real values:
- `data cnum1, cnum2 /(1,2), (3,4)/` → 4 separate integer values `[1, 2, 3, 4]` for 2 targets
- The codegen paired values[i] with targets[i], giving cnum1=1, cnum2=2 (wrong)

The fix: detect `(literal, literal)` patterns in the DATA value list and create a single `Literal` node with `lit_type="COMPLEX"` and `value=(re, im)`.

### Issue B: `COMPLEX` (no kind) type promotion with --real8

With `--real8`, gfortran's `-fdefault-real-8` promotes `complex` (no explicit kind) to `COMPLEX*16` (double-double). The codegen's `_c_type()` mapped both `COMPLEX` and `COMPLEX*8` to `f2c_complex`, causing output mismatch:
- cnum1 (Fortran `complex` with `--real8`) → double precision output
- cnum2/cnum3 (Fortran `complex*8`) → single precision output  
- All C++ variables → `f2c_complex` → single precision formatting

The fix: in `_c_type()`, when `--real8` is active, map bare `COMPLEX` to `f2c_dcomplex` (via `COMPLEX*16` lookup).

## Fix Approach

### File: `deepf2c/parser/parser.py`

In `parse_data()`, added a case in the value parsing loop to detect `(re, im)` as complex literals:

```python
elif self.match(TokenKind.DELIMITER, "("):
    self.advance()  # consume (
    if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT):
        re_lit = self.parse_literal()
        if self.match(TokenKind.DELIMITER, ","):
            self.advance()
            if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT):
                im_lit = self.parse_literal()
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
                    ds.values.append(Literal(value=(re_lit.value, im_lit.value), lit_type="COMPLEX"))
                    continue
```

### File: `deepf2c/codegen/generator.py`

1. **`_c_type()`**: When `self.real_width == 8` and `fort_type == "COMPLEX"`, return `f2c_dcomplex` instead of `f2c_complex`.

2. **`_data_value_to_cpp()`**: Handle `(re, im)` tuples/lists (may be list after JSON round-trip) by emitting aggregate initialization: `f2c_complex{re, im}`.

3. **`_emit_declaration()`**: Use `_data_value_to_cpp()` instead of `str(v)` for non-HOLLERITH DATA initializer values.

4. **`_expr_str()`**: Handle `lit_type == "COMPLEX"` for Literal nodes by emitting `f2c_complex{re, im}`.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/parser/parser.py` | Added complex literal detection in `parse_data()` value parsing |
| `deepf2c/codegen/generator.py` | Fixed `_c_type()`, `_data_value_to_cpp()`, `_emit_declaration()`, `_expr_str()` for complex DATA values and --real8 COMPLEX promotion |

## Impact Status

- ✅ `data_17` — New PASS
- ⬜ Other tests — Unchanged (data_15/16 were already failing before this change)
