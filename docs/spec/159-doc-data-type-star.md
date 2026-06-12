# 159: Support `doc_data_type_star.f` — BYTE keyword and type*N kinds

## Problem

The test case `test/doc_data_type_star.f` declares variables using the `BYTE` type keyword and various `*N` kind suffixes (`integer*1`, `real*16`, `complex*32`). The pipeline failed to convert this file because:

1. `BYTE` keyword was not recognized by the lexer/parser → parsed as `Identifier` (`byte`) and `Identifier` (`b_var`) rather than a `Declaration`, causing `b_var` to be implicitly typed as `REAL`.
2. `integer*1` / `BYTE` type mapping → `f2c_i1` typedef was missing from runtime.
3. `real*16` type mapping → `f2c_r16` typedef was missing from runtime.
4. `complex*32` type mapping → `f2c_c32` struct was missing from runtime.
5. The codegen's `kind_map` dictionaries were missing INTEGER kind=1, REAL kind=16, and COMPLEX kind=32 entries.
6. The type size utility `_size_of_type()` was missing `INTEGER*1`, `BYTE`, `REAL*16`, `COMPLEX*8`, `COMPLEX*32` entries.

## Changes

### `deepf2c/lexer/lexer.py`
- Added `"BYTE"` to the `FORTRAN_KEYWORDS` set.

### `deepf2c/parser/parser.py`
- Added `"BYTE"` to all type-keyword dispatch tuples so `BYTE` is routed to `parse_declaration()`.

### `deepf2c/ast_nodes.py`
- Added `BYTE` → `f2c_i1`, `INTEGER*1` → `f2c_i1`, `REAL*16` → `f2c_r16`, `COMPLEX*32` → `f2c_c32` to `FORTRAN_TO_C_TYPE`.
- Added corresponding entries to `FORTRAN_TO_C_SIZE`.

### `deepf2c/runtime/common.h`
- Added `using f2c_i1 = int8_t;` (INTEGER*1 / BYTE).
- Added `using f2c_r16 = long double;` (REAL*16).
- Added `struct f2c_c32 { f2c_r16 r, i; ... }` (COMPLEX*32) with assignment operators from `f2c_complex`/`f2c_dcomplex` and `.size()` / `.data()` for write compatibility.

### `deepf2c/codegen/generator.py`
- Updated all 12 `kind_map` dictionaries to include `INTEGER: {1: "INTEGER*1", ...}`, `REAL: {16: "REAL*16", ...}`, `COMPLEX: {32: "COMPLEX*32", ...}`.
- Updated `_size_of_type()` with `INTEGER*1`, `BYTE`, `REAL*16`, `COMPLEX*8`, `COMPLEX*16`, `COMPLEX*32`.
- Added `kind=1` to INTEGER kind_map in `_size_of_type()`.

## Status

PASS — all phases (convert, build, diff) pass with `--int8 --real8`.
