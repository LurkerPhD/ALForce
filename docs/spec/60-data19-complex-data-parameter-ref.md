# Fix data_19: Complex literal with PARAMETER reference in DATA statement

## Problem Description

`test/data_19.f` was a C++ compilation failure. The test case:

```fortran
program prog
      parameter(one=1)
      complex cnum
      data cnum /(one,2)/
      write(*,*)one
      write(*,*)cnum
      end
```

The DATA statement `data cnum /(one,2)/` initializes `cnum` with the complex value `(1, 2)` where `one` is a PARAMETER constant. The generated C++ code was:

```cpp
static f2c::data_var<f2c_dcomplex> cnum = 2;  // wrong: only imag part captured
```

This caused a C++ compilation error because `f2c::data_var<f2c_dcomplex>` cannot be initialized from `int`.

### Root Cause

The parser's `parse_data()` method only accepted numeric literals (`INTEGER_LIT`, `REAL_LIT`, `DOUBLE_LIT`) as the real/imag parts of a complex literal within DATA statements. When encountering `(one,2)`, `one` is an `IDENTIFIER` token (not a literal), so the complex literal parsing failed and skipped the parenthesized expression entirely. Only the subsequent literal `2` was captured as the value.

## Fix Approach

### File: `deepf2c/parser/parser.py`

Modified the complex literal detection in `parse_data()` to also accept `IDENTIFIER` tokens (PARAMETER references) as real/imag parts of a complex literal:

```python
elif self.match(TokenKind.DELIMITER, "("):
    self.advance()  # consume (
    re_val, im_val = None, None
    if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT):
        re_val = self.parse_literal().value
    elif self.peek().kind == TokenKind.IDENTIFIER:
        re_val = self.advance().value  # PARAMETER name
    if re_val is not None and self.match(TokenKind.DELIMITER, ","):
        self.advance()  # consume ,
        if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT):
            im_val = self.parse_literal().value
        elif self.peek().kind == TokenKind.IDENTIFIER:
            im_val = self.advance().value
        if im_val is not None and self.match(TokenKind.DELIMITER, ")"):
            self.advance()  # consume )
            ds.values.append(Literal(value=(re_val, im_val), lit_type="COMPLEX"))
            continue
    # Fallback: skip unrecognized parenthesized expression
    depth = 1
    while depth > 0 and self.peek().kind not in (TokenKind.EOL, TokenKind.EOF): ...
```

Also improved the fallback skip logic to properly consume the entire parenthesized expression using depth counting instead of a single `advance()`.

### File: `deepf2c/codegen/generator.py`

Relaxed the complex tuple check in `_data_value_to_cpp()` to allow string (identifier) elements in complex tuples:

```python
# Before: not isinstance(raw[0], str) — rejected identifier refs
if isinstance(raw, (tuple, list)) and len(raw) == 2 and not isinstance(raw[0], str):
    ...

# After: only skip HOLLERITH tuples
if isinstance(raw, (tuple, list)) and len(raw) == 2:
    if not (isinstance(raw[0], str) and raw[0] == "HOLLERITH"):
        return ctype + "{" + str(raw[0]) + ", " + str(raw[1]) + "}"
```

This allows `("one", 2)` to generate `f2c_dcomplex{one, 2}` where `one` is the constexpr PARAMETER.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/parser/parser.py` | Extended complex literal parsing in `parse_data()` to accept IDENTIFIER tokens; improved fallback skip logic |
| `deepf2c/codegen/generator.py` | Relaxed complex tuple check in `_data_value_to_cpp()` to allow string identifier elements |

## Impact Status

- ✅ `data_19` — New PASS
- ⬜ Other tests — Unchanged
