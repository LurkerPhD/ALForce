# Fix data_20: Nested implied-DO in DATA statement

## Problem Description

`test/data_20.f` was a C++ compilation failure testing nested implied-DO in a DATA statement:

```fortran
program prog
dimension nums(2,3)
data ((nums(i,j),j=1,3),i=1,2) /1,2,3,4,5,6/
write(6, '(i1)') nums
end
```

The parser correctly parses the nested implied-DO into an `ImpliedDo` AST node whose `body` is itself an `ImpliedDo` (inner loop `j=1,3`). However, the codegen's `_emit_data_stmt()` method only handled a single level of `ImpliedDo`, producing flattened code that referenced the inner loop variable `j` without declaring it:

```cpp
// DATA implied-DO (i=1,2)
{
    f2c_integer _di_i = 1;
    { f2c_integer i = _di_i; nums[(i - 1) + (j - 1) * (2)] = 1; }  // ERROR: j undeclared
    ...
}
```

This caused C++ compilation failure with: `error: 'j' was not declared in this scope`.

## Fix Approach

Added nested ImpliedDo handling to `_emit_data_stmt()` in `generator.py`. When the `body` of an `ImpliedDo` is itself an `ImpliedDo`, the method delegates to two new helpers:

1. **`_emit_data_nested_implied_do()`** — Creates a `static const` values array with the appropriate C++ type and a counter variable, then calls the recursive loop emitter.
2. **`_emit_data_nested_implied_do_loop()`** — Recursively emits nested `for` loops. When the body is another `ImpliedDo`, it recurses; otherwise it emits the leaf assignment reading from the values array.

Generated code for the test case:

```cpp
// DATA nested implied-DO
{
    static const f2c_integer _di_vals[6] = {1, 2, 3, 4, 5, 6};
    f2c_integer _di_idx = 0;
    for (f2c_integer i = 1; i <= 2; i += 1) {
        for (f2c_integer j = 1; j <= 3; j += 1) {
            nums[(i - 1) + (j - 1) * (2)] = _di_vals[_di_idx];
            _di_idx++;
        }
    }
}
```

This mirrors the pattern already used by `_emit_blockdata_ido()` for BLOCK DATA units, and the values array type is determined by `_data_value_c_type()` which inspects the `lit_type` of the first value (supports INTEGER, REAL, DOUBLE, COMPLEX, CHARACTER, LOGICAL).

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/codegen/generator.py` | Add nested ImpliedDo detection in `_emit_data_stmt()`; add `_data_value_c_type()`, `_emit_data_nested_implied_do()`, and `_emit_data_nested_implied_do_loop()` methods |

## Impact

- **PASS**: data_20 now compiles and produces output matching Fortran baseline (was: C++编译失败)
- All 5 previously passing DATA tests (data_01, data_16, data_21, data_31, data_32) continue to pass
- All other passing tests unaffected
