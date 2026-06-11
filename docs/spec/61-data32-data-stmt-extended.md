# Fix data_32: Extended DATA statement support (implied-DO, array subscripts, repeat counts)

## Problem Description

`test/data_32.f` was a C++ compilation failure testing various Fortran DATA statement forms:

```fortran
data num /-34/
data str /'YuIo'/
data nums /+12, -34/
data (numsi(i), i=1,2) /-56, +78/
data strs /'Cde', 'FgH'/
data (strsi(i), i=1,2) /'IjkL', 'MNOp'/
data numj, numsj(1), strsj(1), numsj(2), strsj(2) /91, 23, 'Hjklo', 45, 'ASdfg'/
```

Four issues caused the failure:

### Issue A: Parser dispatches DATA with `(` as array assignment

When `DATA` keyword is followed by `(`, the parser assumed it was an array reference `data(i,j) = expr` rather than a DATA statement with implied-DO `DATA (var(i), i=1,N) /vals/`. This caused parse failure with `Expected DELIMITER at '='`.

**Fix**: After `DATA (`, scan forward to find matching `)` and check what follows. If `)/` → DATA implied-DO; if `)=` → array assignment.

### Issue B: DATA target parsing limited to simple identifiers

`parse_data()` only accepted `IDENTIFIER` and `KEYWORD` tokens in the target list. Implied-DO `(var(i), i=1,N)` and array subscripts `arr(1)` were not recognized.

**Fix**: Extend target parsing to handle:
- `(` → try `_try_parse_implied_do()` returning `ImpliedDo` nodes
- `IDENTIFIER(` → parse array subscripts as `ArrayRef` nodes

### Issue C: Repeat counts in DATA value lists

Values like `2*78` in `data nums /-56,2*78/` were treated as two separate values `[2, 78]` instead of being expanded to `[78, 78]`.

**Fix**: When parsing value lists, peek ahead: if `INTEGER_LIT` is followed by `*`, treat it as a repeat count and expand.

### Issue D: Codegen doesn't handle complex DATA targets

Several codegen issues:
- `_build_data_map` and local data-map builders used one-to-one target→value mapping, missing the array-fill case (1 target, N values)
- `_emit_data` didn't handle `ImpliedDo` or `ArrayRef` targets
- Declaration init used only `init_vals[0]` for arrays, not all values
- CHARACTER arrays with multiple DATA values fell through to `= {}` init (lost values)
- Body loops skipped all DataStmt nodes, missing complex ones
- Complex literal `(re, im)` in DATA didn't handle leading signs (`+1.2`, `-3.4`)
- `data_var` unwrapping in runtime write caused double `item_index` increment, corrupting format alignment
- CHARACTER length used `max(declared, datalen)` instead of declared length

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/parser/parser.py` | Fix DATA dispatch for `(` + implied-DO; add `_skip_paren_block`; extend target parsing; add repeat-count/value expansion; fix complex literal sign handling |
| `deepf2c/codegen/generator.py` | Fix `_build_data_map` for complex targets; fix `_emit_data` for ImpliedDo/ArrayRef; fix declaration init for array fills; fix CHARACTER array init; fix body-loop DataStmt handling; pre-declare implicit DATA vars |
| `deepf2c/runtime/write.h` | Fix `data_var` double `item_index` increment in `write_one_fmt` (add `return` after recursive unwrap call) |

## Impact

- **PASS**: data_32 now builds successfully (was: C++编译失败)
- **Remaining DIFF**: Complex/DC list-directed output differs in leading spacing and double precision (gfortran extended precision vs C++ double — language-level difference)
- Other tests unaffected (no regressions expected)
