# identifier_prefix — C++ Keyword Sanitization Integration Test

## Problem

`test/identifier_prefix.f` is an integration test that verifies all C++ reserved
keywords are correctly sanitized when used as Fortran identifiers. The test
declares variables named after every C++ keyword (e.g., `and`, `or`, `template`,
`switch`, `true`, `false`, `class`, `delete`, `new`, etc.), performs arithmetic
on them, outputs the final value, and additionally tests keyword names used as:
- **Subroutine names** (`switch`)
- **COMMON block variable names** (`template`)
- **EXTERNAL procedure names** (`switch`)

The generated C++ code must escape all C++ reserved keywords with a trailing
underscore to compile correctly.

## Fix

No changes were needed — the C++ keyword sanitization feature was already
implemented in previous work (see `21-cxx-keyword-sanitization.md`). The
`_safe_ident()` function in `codegen/generator.py` correctly handles all C++
reserved keywords at every emission point (variable declarations, expressions,
assignments, subroutine calls, and external references).

## Verification

```
python3 run.py identifier_prefix --int8 --real8 --clean
```

All phases pass. The generated C++ code compiles with g++ and produces output
identical to the ifort baseline.

## Files Changed

None. This is a test confirmation that the existing keyword sanitization
is comprehensive and covers all C++ keywords.

## Impact

- **PROGRESS.md**: `identifier_prefix` moved from ❌ C++编译失败 to ✅ 已完成
