# inquire.f Test Case Fix

## What was fixed

`test/inquire.f` tests INQUIRE with various specifiers: NAME, EXIST, OPENED, ACCESS, SEQUENTIAL, DIRECT, BLANK, for both unit-based and file-based queries.

### BUILD FAIL → DIFF

The test transitioned from BUILD FAIL to DIFF. The C++ now compiles and produces output with all INQUIRE values populated correctly.

### 4 Components Modified

#### 1. AST Nodes (ast_nodes.py)
Added 8 INQUIRE-specific fields to `IoStatement`: `exist_var`, `opened_var`, `name_var`, `named_var`, `sequential_var`, `direct_var`, `number_var`, `access_var`, `blank_var`.

#### 2. Parser (parser.py)
- Added dedicated `elif kw == "INQUIRE"` handler that properly extracts parenthesized specifiers
- Added `_parse_inquire_specifier_value()` method that stores variable-returning specifiers as `Identifier` dicts (not string values)
- Added INQUIRE specifiers to keyword classification

#### 3. Generator (generator.py)
- Added INQUIRE emission in `_emit_io()` for both `inquire(unit)` and `inquire_file(file)` with chainable specifiers
- Added `_current_char_params` to track CHARACTER parameters for `len()` intrinsic conversion (len → .capacity())
- Fixed `_emit_function` to properly handle implicit declarations (DO loop variable `i` was undeclared)

#### 4. Runtime (io.h)
- Added `inquire_unit_builder` methods: `access()`, `sequential()`, `direct()`, `blank()`
- Added `inquire_file_builder` methods: `opened()`, `name()`
- Changed `bool*` members to `f2c_logical*` with overloads for both `bool&` and `f2c_logical&`
- Added `_inq_copy()` helper for space-padded INQUIRE string output
- Fixed `write_one_fmt` char type in wrap-around path (prevents %s+char segfault)

### Remaining known issue
The `istring_tail` function uses `character*(*)` and `len()` returns `capacity()` of `fstring<1>` ABI cast instead of the actual caller's buffer size. This causes the `len(s)` → `s.capacity()` mapping to return 1 instead of 1024, resulting in substring logic differences.
