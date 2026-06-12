# KIND Parameter Support

## Problem

`test/kind_parameter.f90` uses several Fortran features related to type kind parameters:
1. **`KIND()` intrinsic** — `kind(1.0)`, `kind(1.0d0)`, `kind(1)`, `kind('a')`
2. **`SELECTED_INT_KIND()` intrinsic** — `selected_int_kind(12)`
3. **KIND suffix on literals** — `1.0_sp`, `2.0_dp`, `42_i4`, `10000000000_i8`
4. **`CHARACTER(kind=ck, len=10)` declaration** — with both `kind=` and `len=` specifiers

Before the fix, the pipeline failed at C++ build stage with:
- Narrowing conversion errors (e.g., `{'a'}` → `f2c_integer`)
- JSON serialization leaking into generated code (Python dict syntax)
- Incorrect parsing of `character(kind=ck, len=10)` — `kind` and `len` were treated as variable names instead of type specifiers
- `_dp` suffix corrupted to `_ep` by blanket `d`→`e` replacement
- Fortune kind suffixes `_sp`, `_dp`, `_i4`, `_i8` output as-is in C++

## Changes

### 1. Fix `d` / `D` → `e` / `E` exponent replacement (`parser.py`)

**File**: `deepf2c/parser/parser.py:3629-3635`

The original code used `tok.value.replace("D", "E").replace("d", "e")` which blindly replaced **all** `d`/`D` characters including those in kind suffixes (e.g., `_dp` → `_ep`). The fix splits on `_` first, only applying the replacement to the part before any kind suffix:

```python
parts = tok.value.split("_", 1)
clean = parts[0].replace("D", "E").replace("d", "e")
if len(parts) > 1:
    clean = clean + "_" + parts[1]
```

### 2. Fix `CHARACTER(kind=..., len=...)` parsing (`parser.py`)

**File**: `deepf2c/parser/parser.py:1368-1422`

The CHARACTER-type block only recognized `LEN=` specifiers or the shorthand `CHARACTER(N)`. `KIND=` was unrecognized, causing `kind` to be consumed as a variable name and the rest of the declaration (`=ck, len=10) :: str`) to be misparsed.

The fix replaces the single-specifier logic with a while-loop that accepts `KIND=`, `LEN=`, or bare `(N)` in any order, separated by commas. Each specifier value is resolved from `_param_values` if possible.

### 3. Evaluate `KIND()` and `SELECTED_INT_KIND()` at transpile time (`generator.py`)

**File**: `deepf2c/codegen/generator.py`

Two changes:

**a) In `_expr_str()` (FunctionCall handler):** Added special cases before the generic `FORTRAN_INTRINSIC_TO_C` lookup:
- `KIND(x)`: evaluates based on argument's literal type:
  - REAL → `self.real_width` (4 or 8)
  - DOUBLE → 8
  - INTEGER → `self.int_width` (4 or 8)
  - CHARACTER → 1
  - Also handles identifier arguments by looking up type info from symbol tables.
- `SELECTED_INT_KIND(n)`: returns kind value based on digit precision (≤2→1, ≤4→2, ≤9→4, else→8).
- `SELECTED_REAL_KIND(n)`: returns kind value (≤6→4, ≤15→8, else→16).

**b) In `_collect_param_values()`:** Extended the internal `_resolve()` function to handle `FunctionCall` nodes with the same KIND/SELECTED_INT_KIND/SELECTED_REAL_KIND logic, enabling transitive PARAMETER resolution (e.g., `ck = kind('a')` → `character(kind=ck, ...) → kind=1`).

### 4. Strip Fortran kind suffixes from literal output (`generator.py`)

**File**: `deepf2c/codegen/generator.py`

Added suffix stripping for REAL, DOUBLE, and INTEGER literal values:
- `1.0_sp` → `1.0`
- `2.0_dp` → `2.0`
- `42_i4` → `42`
- `10000000000_i8` → `10000000000`

The kind suffix is meaningful only to the Fortran compiler; in C++ the type is determined by the variable declaration, not the literal suffix.

### 5. Fix `FunctionCall` initial value emission (`generator.py`)

**File**: `deepf2c/codegen/generator.py:6643-6658`

When a `FunctionCall` (like `kind(1.0)`) was used as an inline initial value, the code checked for a struct-constructor pattern (BinaryOp with `=`), and for all other FunctionCalls fell through to `str(inline_init)` which serialized the AST dict as Python source code. Changed to use `self._expr_str(inline_init)` which properly evaluates intrinsics.

## Impact

- `kind_parameter` test now: **PASS**
- No regressions in other tests (parser: 644/650 OK, unchanged)
- Parser count: 650 total, 644 OK, 6 FAIL (all pre-existing)
