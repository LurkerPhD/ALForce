# Fix: INQUIRE(FILE=var) and missing runtime methods for file-based inquire

## 问题

`test/getfilein.f` has `INQUIRE(FILE=cname, FORM=cform, ACCESS=caccess, DIRECT=cdirect, EXIST=lexist, OPENED=lopen, NUMBER=numout, RECL=lrec)` where `cname` is a CHARACTER variable, not a string literal.

Two issues cause C++ build failure:

1. **Codegen wraps file variable in quotes**: `file_val` is always emitted as a quoted string literal (`f2c::inquire_file("cname")`), but when `FILE=cname` references a variable, it should be emitted without quotes (`f2c::inquire_file(cname)`). Both `FILE='x.txt'` (literal) and `FILE=var` (variable) were stored identically as plain strings in the AST, losing the distinction.

2. **Runtime `inquire_file_builder` incomplete**: Missing methods: `recl`, `nextrec`, `form`, `access`, `direct`, `sequential`, `blank`, `formatted`. The `inquire_unit_builder` had all of these, but `inquire_file_builder` only had `exist`, `opened`, `named`, `number`, `name`.

3. **FORM specifier not mapped**: `FORM=cform` in INQUIRE is a variable-returning specifier (output) but was stored as `"form": "cform"` (plain string) and ignored by codegen. Should map to `form_var` and be emitted like other CHARACTER-returning specifiers.

## 修复

### 1. Parser (`parser.py`)

In `_parse_inquire_specifier_value()`:
- Track token kind before consuming it; for `FILE`, store as `Identifier` dict when from `IDENTIFIER` token, keep plain string when from `STRING_LIT` token.
- Add `FORM → form_var` mapping so it's treated as a variable-returning specifier.

### 2. Codegen (`generator.py`)

In INQUIRE handler:
- When `file_val` is a dict (Identifier), emit `f2c::inquire_file(cname)` without quotes.
- When `file_val` is a string, emit `f2c::inquire_file("literal")` with quotes (preserves existing behavior).
- Add `("form_var", "form")` to the string CHARACTER specifiers list.

### 3. Runtime (`io.h`)

Add to `inquire_file_builder`:
- Fields: `recl_`, `nextrec_`, `form_buf/form_len`, `access_buf/access_len`, `direct_buf/direct_len`, `sequential_buf/sequential_len`, `blank_buf/blank_len`, `formatted_buf/formatted_len`
- Methods: `recl(int&)`, `recl(f2c_integer&)`, `nextrec(int&)`, `nextrec(f2c_integer&)`, `form(char*,int)`, `access(char*,int)`, `direct(char*,int)`, `sequential(char*,int)`, `blank(char*,int)`, `formatted(char*,int)`
- In destructor: derive `direct`/`sequential`/`access` from `info.access`, `form`/`formatted` from `info.form`, `blank` from `info.blank`, `recl` from `info.recl`, `nextrec` = 0.
- When file not open (unit_num <= 0): set `recl=0`, `nextrec=0`, string values to `"UNDEFINED"`/`"NO"`.

### 4. AST dataclass (`ast_nodes.py`)

Add `form_var: Any = None` field to `IoStatement`.

## 影响范围

- `deepf2c/ast_nodes.py`: 1 new field
- `deepf2c/parser/parser.py`: Token-kind tracking for FILE, FORM→form_var mapping
- `deepf2c/codegen/generator.py`: Variable vs literal detection for file, form_var handling
- `deepf2c/runtime/io.h`: 7 new method pairs, destructor logic for derived values
- Tests unblocked: `getfilein`
