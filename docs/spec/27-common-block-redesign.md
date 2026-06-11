# COMMON Block Redesign — Extern C Buffer with Local References

## Summary
Redesigned COMMON block handling to use a per-block extern "C" `char[]`
buffer with typed offset-based access, replacing the old approach of
individual `static` variables at file scope.

This ensures:
- **Global uniqueness**: one extern C symbol per COMMON block (e.g. `com_`),
  shared across all translation units
- **Multi-file sharing**: all `.cpp` files use the same linker symbol
- **Fortran/C++ ABI compatibility**: the symbol name matches gfortran's
  convention (`name_`), enabling mixed Fortran/C++ linking
- **Different layout support**: each function accesses the buffer via
  offset/layout, allowing different COMMON declarations in different units

## Motivation
The old approach emitted `static f2c_integer varname = {0};` at file scope
in each `.cpp` file. This meant each translation unit had its own *copy*
of the COMMON variables, breaking multi-file and mixed Fortran/C++ usage.

## Changes

### Runtime (`runtime/common_manager.h`)
- Added `common_block` struct wrapping a `char*` data pointer and `size_t`
  total size. Provides template methods `at<T>(byte_offset)` for typed
  read/write access at a given byte offset into the buffer.

### Generator (`generator.py`)

**New helper methods**:
- `_fortran_type_size(fort_type, kind, char_len)` — returns byte size of
  a Fortran type, respecting `-i8`/`-r8` defaults
- `_common_block_name(raw_name)` — returns the ABI symbol (`com` → `com_`,
  blank → `__BLNK_`)
- `_build_common_block_info(units)` — scans all units for COMMON declarations,
  DIMENSION statements, and type declarations; resolves PARAMETER references
  in dimensions; computes per-variable offset/size/type and total block size
- `_emit_common_refs(common_names, body)` — emits local typed references
  into the extern C buffer at the start of each function body:
  ```cpp
  f2c_integer& num = *reinterpret_cast<f2c_integer*>(com_ + 0);
  f2c::common_arr<f2c_integer, 6>& ifeat =
      *reinterpret_cast<f2c::common_arr<f2c_integer, 6>*>(com_ + 8);
  ```

**Modified functions**:
- `_emit_common_scope_vars()` → no-op (replaced by `_build_common_block_info`)
- `_emit_program()`, `_emit_subroutine()`, `_emit_function()` — collect
  COMMON variable names and call `_emit_common_refs` + COMMON DATA emission
- `_emit_unit()` — added `BlockData` handler that emits
  `__attribute__((constructor))` initialization for COMMON DATA
- `_generate_common_blocks_h()` — generates extern C char array declarations
  (e.g. `extern char com_[8];`)
- `_generate_common_blocks_cpp()` — generates char array definitions
  (e.g. `char com_[8] = {0};`)
- Include `common_blocks.h` is emitted when COMMON blocks exist

## Design

For COMMON block `/myblock/` with variables `a` (INTEGER), `b` (REAL):
```fortran
common /myblock/ a, b
```

The generated files provide:
```cpp
// common_blocks.h
extern "C" { extern char myblock_[16]; }

// common_blocks.cpp  
char myblock_[16] = {0};
```

Each function that uses the COMMON block gets local references:
```cpp
void SUB() {
    f2c_integer& a = *reinterpret_cast<f2c_integer*>(myblock_ + 0);
    f2c_real& b = *reinterpret_cast<f2c_real*>(myblock_ + 8);
    // ... use a and b as normal
}
```

All functions share the same `myblock_` buffer, ensuring global uniqueness.

## Status
- `test/common_0.f` — **PASS**
- `test/common_1.f` — **PASS**
- `test/common_2.f` — **PASS**
- `test/common_5.f` — **PASS**
- `test/character_array_in_common.f` — **PASS**
- Pre-existing DIFF/FAIL for complex cases (equivalence, format diffs)
