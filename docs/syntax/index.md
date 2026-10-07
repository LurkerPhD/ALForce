# ALForce Syntax Reference — Index

Comprehensive implementation docs for all Fortran→C++ syntax mappings.
Each file covers lexer, parser, AST, code generation, I/O handling, intrinsics, and edge cases.

> Parent docs: [`../architecture/README.md`](../architecture/README.md), [`../reference/codegen.md`](../reference/codegen.md), [`../reference/compatibility.md`](../reference/compatibility.md)
> Pipeline: Lexer → Parser → Semantic Analyzer → Code Generator → Runtime
> Source: `src/lexer/`, `src/parser/`, `src/semantic/`, `src/codegen/`

## Types (165 specs absorbed)

| File | Absorbed | Content |
|------|----------|---------|
| [`types/complex.md`](types/complex.md) | 28 specs | COMPLEX*8/16/32, parsing, codegen, I/O, intrinsics |
| [`types/logical.md`](types/logical.md) | 7 specs | LOGICAL, LOGICAL*1/4, .TRUE./.FALSE., dot ops |
| [`types/integer.md`](types/integer.md) | 10 specs | INTEGER, INTEGER*2/4/8, HOLLERITH, TRANSFER |
| [`types/double-precision.md`](types/double-precision.md) | 6 specs | DOUBLE PRECISION, REAL*8, D exponent |
| [`types/derived-types.md`](types/derived-types.md) | 7 specs | STRUCTURE/RECORD, TYPE, nested types |
| [`types/equivalence.md`](types/equivalence.md) | 1 spec | Type-punning via EQUIVALENCE |
| [`declarations/declaration.md`](declarations/declaration.md) | 14 specs | Variable initialization patterns |
| [`declarations/declaration.md`](declarations/declaration.md) | 6 specs | KIND parameter handling |
| [`types/integer.md`](types/integer.md) | 13 specs | Hollerith, hex, numeric literal parsing |
| [`types/integer.md`](types/integer.md) | 5 specs | TRANSFER intrinsic, bitwise copy |
| [`types/integer.md`](types/integer.md) | 2 specs | BYTE type processing |
| [`types/complex.md`](types/complex.md) | 2 specs | DOUBLE COMPLEX specifics |
| [`procedures/external.md`](procedures/external.md) | 4 specs | External function return type resolution |

## Declarations (90 specs absorbed)

| File | Absorbed | Content |
|------|----------|---------|
| [`declarations/common.md`](declarations/common.md) | 35 specs | COMMON blocks, cross-file, struct generation |
| [`declarations/equivalence.md`](declarations/equivalence.md) | 22 specs | EQUIVALENCE, union/buffer, cross-file |
| [`declarations/data.md`](declarations/data.md) | 12 specs | DATA statements, implied-DO, complex values |
| [`declarations/parameter.md`](declarations/parameter.md) | 11 specs | PARAMETER, constant folding |
| [`declarations/save.md`](declarations/save.md) | 2 specs | SAVE → static |
| [`declarations/declaration.md`](declarations/declaration.md) | 8 specs | Type declarations, implicit typing |

## I/O (153 specs absorbed)

| File | Absorbed | Content |
|------|----------|---------|
| [`io/general.md`](io/general.md) | 54 specs | Unit numbers, runtime system, direct access, NAMELIST |
| [`io/write.md`](io/write.md) | 23 specs | WRITE, formatting, non-advancing, internal write |
| [`io/read.md`](io/read.md) | 26 specs | READ, END=, internal read |
| [`io/format.md`](io/format.md) | 23 specs | FORMAT, edit descriptors, H format, carriage control |
| [`io/file-ops.md`](io/file-ops.md) | 14 specs | OPEN, CLOSE, INQUIRE, REWIND, BACKSPACE |
| [`io/implied-do.md`](io/implied-do.md) | 10 specs | Implied-DO in I/O and DATA |
| [`io/list-directed.md`](io/list-directed.md) | 3 specs | List-directed output, column management |
| [`io/error-handling.md`](io/error-handling.md) | — | ERR=, IOSTAT=, END= |

## Procedures (111 specs absorbed)

| File | Absorbed | Content |
|------|----------|---------|
| [`procedures/entry.md`](procedures/entry.md) | 24 specs | ENTRY, GOTO dispatch, cross-file entries |
| [`procedures/subroutine.md`](procedures/subroutine.md) | 17 specs | SUBROUTINE, CALL, expression args |
| [`procedures/intrinsics.md`](procedures/intrinsics.md) | 29 specs | Intrinsic function mapping |
| [`procedures/external.md`](procedures/external.md) | 12 specs | EXTERNAL declarations, type inference |
| [`procedures/cray-pointer.md`](procedures/cray-pointer.md) | 9 specs | Cray POINTER, LOC(), pointee aliasing |
| [`procedures/function.md`](procedures/function.md) | — | FUNCTION, result variable, RESULT clause |
| [`procedures/calling.md`](procedures/calling.md) | 6 specs | CALL, argument passing modes, temp lifetimes |
| [`procedures/alternate-return.md`](procedures/alternate-return.md) | 2 specs | Alternate return (*label), RETURN n |
| [`procedures/internal.md`](procedures/internal.md) | 6 specs | Internal procedures (CONTAINS) |
| [`f90-features/interface.md`](f90-features/interface.md) | 4 specs | Interface blocks |

## Arrays (20 specs absorbed)

| File | Absorbed | Content |
|------|----------|---------|
| [`arrays/general.md`](arrays/general.md) | 12 specs | Array types, dimensions, codegen |
| [`arrays/passing.md`](arrays/passing.md) | 4 specs | Array argument passing, assumed-size |
| [`arrays/sections.md`](arrays/sections.md) | 4 specs | Array sections/slices |

## Strings (38 specs absorbed)

| File | Absorbed | Content |
|------|----------|---------|
| [`strings/general.md`](strings/general.md) | 16 specs | CHARACTER, fstring, assignment, concatenation |
| [`strings/substrings.md`](strings/substrings.md) | — | Substring access/assignment |
| [`strings/assignment.md`](strings/assignment.md) | 4 specs | CHARACTER assignment rules |
| [`strings/arrays.md`](strings/arrays.md) | 1 spec | CHARACTER arrays |
| [`strings/hollerith.md`](strings/hollerith.md) | — | Hollerith constants |
| [`strings/pointer.md`](strings/pointer.md) | — | CHARACTER Cray pointer |
| [`strings/concat.md`](strings/concat.md) | — | Concatenation (//) |
| [`strings/passing.md`](strings/passing.md) | — | CHARACTER argument passing, hidden length |
| [`strings/intrinsics.md`](strings/intrinsics.md) | 1 spec | CHARACTER intrinsics: LEN, INDEX, LGE, etc. |

## Control Flow (25 specs absorbed)

| File | Absorbed | Content |
|------|----------|---------|
| [`control-flow/do.md`](control-flow/do.md) | 9 specs | DO loops, CONTINUE, shared terminal |
| [`control-flow/if.md`](control-flow/if.md) | 6 specs | Logical IF, Block IF, Arithmetic IF |
| [`control-flow/goto.md`](control-flow/goto.md) | 5 specs | GOTO, computed GOTO, assigned GOTO |
| [`control-flow/select-case.md`](control-flow/select-case.md) | 3 specs | SELECT CASE, CASE ranges |
| [`control-flow/operators.md`](control-flow/operators.md) | 2 specs | Dot operators (.EQ., .AND., .NOT.) |
| [`control-flow/misc.md`](control-flow/misc.md) | — | CONTINUE, STOP, PAUSE, RETURN, keyword shadowing |

## F90 Features (16 specs absorbed)

| File | Absorbed | Content |
|------|----------|---------|
| [`f90-features/general.md`](f90-features/general.md) | 3 specs | Free-format, IMPLICIT NONE, INTENT, :: |
| [`f90-features/module.md`](f90-features/module.md) | 2 specs | MODULE, CONTAINS |
| [`f90-features/use.md`](f90-features/use.md) | 3 specs | USE, ONLY, rename |
| [`f90-features/interface.md`](f90-features/interface.md) | — | INTERFACE blocks, GENERIC |
| [`f90-features/operator.md`](f90-features/operator.md) | 3 specs | OPERATOR overloading, ASSIGNMENT |
| [`f90-features/allocatable.md`](f90-features/allocatable.md) | 4 specs | ALLOCATABLE, POINTER, ALLOCATE/DEALLOCATE |
| [`f90-features/where.md`](f90-features/where.md) | 1 spec | WHERE construct |

---

**Runtime headers:** `src/runtime/` — `write.h`, `read.h`, `complex.h`, `string.h`, `array.h`, `file.h`
**Absorbed total:** ~590 of 603 specs → 43 docs in 9 categories (+ remaining raw specs in spec dirs for reference)

## Convention

Each doc follows this structure:

```
# Title

## Feature Name
Brief description of the Fortran syntax feature.

### Test Cases
- `test_name_1` — what it tests
- `test_name_2` — what it tests

### Fortran Pattern
```fortran
! Minimal example
```

### C++ Equivalent
```cpp
// Generated C++
```
```
