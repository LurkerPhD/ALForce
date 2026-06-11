# ALLOCATABLE Arrays

## Overview
Support for Fortran `ALLOCATABLE` attribute on arrays, including `ALLOCATE`/`DEALLOCATE` statements and array constructors `(/.../)`.

## Supported Syntax

### Declaration with ALLOCATABLE attribute
```fortran
integer, allocatable :: arr(:)
real, allocatable :: arr2(:)
```

Generated C++ uses `std::vector<f2c_integer>` or `std::vector<f2c_real>`:

```cpp
std::vector<f2c_integer> arr;
std::vector<f2c_real> arr2;
```

### ALLOCATE statement
```fortran
allocate(arr(11))
```

Generated C++:
```cpp
arr.resize(11);
```

### Array constructor assignment
```fortran
arr = (/1, 2, 3, 4, 5/)
```

Generated C++ uses initializer list syntax (auto-reallocates):
```cpp
arr = {1, 2, 3, 4, 5};
```

### PRINT of allocatable arrays
```fortran
print*, arr
```

Generated C++ leverages `std::vector` runtime support:
```cpp
f2c::write(6), arr;
```

## Lexer Changes
- Array constructor tokens `(/` and `/)` must be recognized as single `DELIMITER` tokens before the operators section, otherwise `/` is consumed as `OPERATOR` and `/)` is never matched.

## Parser Changes
- The `ALLOCATE` and `DEALLOCATE` keywords require dedicated branches in `parse_statement()` (were falling through to `parse_assignment_or_call()`).
- F90 attributes (including `ALLOCATABLE`) are now captured in `Declaration.attributes` instead of being skipped.
- F90 `STAT=` keyword in ALLOCATE/DEALLOCATE: `STAT` is tokenized as a KEYWORD, so `parse_allocate` and `parse_deallocate` must check both `IDENTIFIER` and `KEYWORD` kinds.

## Parser: F90 Module CONTAINS support
- `parse_module()` now handles F90 `CONTAINS` section inline, parsing contained `SUBROUTINE`/`FUNCTION` definitions into the Module's `contains` list.
- The generic `_parse_remaining_into_body()` also handles `CONTAINS` and returns the list of contained subprograms.

## Code Generation
- Deferred-shape dimensions `[:]` with ALLOCATABLE attribute → `std::vector<T>`.
- `Allocate` and `Deallocate` AST nodes emit `.resize()`, `.clear()`, `.shrink_to_fit()`.
- Multi-dimensional ALLOCATE (`allocate(mat(2, 3))`) multiplies all shape dimensions: `.resize((2) * (3))`.
- Module-contained subroutines (Module.contains) are now emitted by the code generator, including forward declarations and header ABI entries.
- Array constructor assignment to vectors uses the actual value count for `std::copy` size.

## Runtime
- Added `std::vector<T>` overload for `write_builder::operator,` in `write.h`.

## Status
- ✅ Test `test/allocatable.f` passes.
- ✅ Test `test/allocatable_f90.f90` passes (F90 free-format, ALLOCATE/DEALLOCATE with STAT=, array constructor, 1-D allocatable arrays).
