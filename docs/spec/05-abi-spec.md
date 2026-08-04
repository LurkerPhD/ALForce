# DeepF2C — ABI Equivalence Specification

> Spec companion to `docs/compatibility.md`.  States the ABI contract the
> generated C++ must satisfy to be drop-in compatible with gfortran/ifort
> binaries built from the same Fortran source.

## 1. Core Strategy: `extern "C"` + `void*`

Every generated procedure is an `extern "C"` function taking `void*`
parameters and dereferencing them to typed references:

```cpp
extern "C" void my_sub_(void* a, void* b, void* result) {
    auto& ra = *static_cast<f2c_real*>(a);
    auto& rb = *static_cast<f2c_real*>(b);
    *static_cast<f2c_real*>(result) = ra + rb;
}
```

Rationale: Fortran permits weak type mismatches at call sites (e.g. INTEGER
passed where REAL is declared).  `void*` defers type checking to runtime,
matching Fortran's ABI-level behavior.

## 2. Name Mangling (`src/abi/mangle.py`)

| Entity | gfortran/ifort (Linux) | Notes |
|--------|------------------------|-------|
| `MY_SUB` | `my_sub_` | lowercase + `_` |
| `my_sub_` (already suffixed) | `my_sub__` | double `_` to avoid collision |
| Named COMMON `/foo/` | `foo_` | |
| Blank COMMON | `__BLNK__` / `_BLNK__` | |
| MODULE procedure | `__mod_MOD_sub` (gfortran) / `mod_mp_sub_` (ifort) | |

The mangling table is centralized in `src/abi/mangle.py`; the emitter calls
`emit_abi_func_name()` — never hardcodes suffix rules inline.

## 3. Parameter Passing Classes (`src/abi/calling.py`)

`HirCallArg.arg_abi` classifies each argument:

| Class | Passing form |
|-------|--------------|
| `scalar` | `&var` |
| `array` | `var.data()` |
| `char_star` | `var.data()` + hidden CHARACTER length |
| `char_star_null` | `nullptr` + zero length (non-CHARACTER → `CHARACTER*(*)`) |
| `external_func` | `reinterpret_cast<void*>(&func_)` |
| `literal` | `f2c_arg(x)` |
| `subroutine_dummy` | through function pointer |

### Hidden CHARACTER length

`CHARACTER*(*)` dummy arguments carry a trailing hidden integer length
parameter (gfortran convention).  `src/abi/calling.py` appends it; call sites
forward the caller's length.  `CharLenPass` identifies assumed-length dummies.

### Alternate return (`*` label)

`*` alternate-return parameters are not value arguments: the call site passes
the branch index, and the callee returns it so the caller can dispatch on it.
See `docs/syntax/procedures/alternate-return.md`.

## 4. COMMON Storage ABI

COMMON blocks are emitted as **weak storage arrays** (`char name_[SIZE]` in a
shared `common_blocks.h`) plus per-function `F2C_COMMON` bindings, rather than
as C++ structs.  A single strong definition lives in `common_blocks.cpp`.
Blank COMMON links to one shared `__BLNK__` instance across translation units.

Layout authority: **`CommonLayoutPass`** (`ctx.common_layouts`), declaration
order, largest-size-wins merge across units.

## 5. EQUIVALENCE ABI

EQUIVALENCE groups share storage via `reinterpret_cast` chains over a common
buffer (union semantics).  `EquivAnalyzerPass` + `src/lowering/equiv_hir.py`
(union-find + BFS) compute byte offsets.

## 6. BLOCK DATA ABI

BLOCK DATA initialization runs before `main` via
`__attribute__((constructor))` (`BlockDataGenPass`).

## 7. Type Mapping (`src/type_mapping.py`)

| Fortran | C++ |
|---------|-----|
| `INTEGER` | `f2c_integer` |
| `REAL` | `f2c_real` |
| `DOUBLE PRECISION` | `f2c_double` (or `f2c_r8` per flag) |
| `COMPLEX` | `f2c_complex` |
| `DOUBLE COMPLEX` | `f2c_dcomplex` |
| `LOGICAL` | `f2c_logical` |
| `CHARACTER*N` | `f2c_string<N>` / `char` (N=1) |

Type selection follows `TypeMappingFlags(int_width, real_width, compiler,
name_suffix)` — the single source of truth.  Kind widths (`INTEGER*8`, `REAL*8`)
map to the widened fundamental types; bare `COMPLEX` follows the real width.

## 8. Compiler Flag Contract

- `-i8` / `-r8` widen `f2c_integer` / `f2c_real` and must match the flags the
  Fortran reference binary was built with.
- `-fno-automatic` (gfortran) turns local variables into `static` (SAVE-like).
- Flag changes require re-verification against the full benchmark suite; they
  are design constraints, not tunable knobs.
