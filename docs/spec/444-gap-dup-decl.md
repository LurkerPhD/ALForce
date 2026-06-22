# gap_dup_decl: Fix COMMON variable duplicated in ENTRY function declarations

## Problem

When a subroutine has COMMON variables that also appear in a local type
declaration (e.g., `INTEGER CSTM, DUMMY` + `COMMON /A/ CSTM`), and the
subroutine has an ENTRY point, the generated C++ entry wrapper declared
`cstm` twice:

1. As a local variable from the parent's "shared from parent" declarations
2. As a COMMON reference via `_emit_common_refs()`

This caused "conflicting declaration" compile errors.

Additionally, `common_blocks.cpp` was not included in the C++ executable
sources, causing linker errors for `a_` and `b_`. And `LINKER_LANGUAGE CXX`
could not find `main()` when linking Fortran-compiled main programs with
C++ libraries.

## Root Cause

In `_emit_subroutine_entry()`, parent declarations were emitted with
`skip_names=param_names` but not `parent_common_names`. A declaration
like `INTEGER CSTM, DUMMY` was re-emitted even though `cstm` is a
COMMON variable, because `dummy` passed the COMMON check and caused
the entire statement to be appended to parent_decls.

## Fix

1. **Generator**: Added `parent_common_names` to `_emit_declaration()`
   "skip_names" parameter, so COMMON variables in shared declarations
   are not re-declared as local variables.
2. **CMakeLists.txt**: Added COMMON block detection and
   `common_blocks.cpp` inclusion. Changed `LINKER_LANGUAGE` from `CXX`
   to `Fortran` since the main program stays in Fortran and needs
   ifort's `for_main.o` for the `main()` entry point.

## Files Changed

- `src/codegen/generator.py`: Added `parent_common_names` to skip_names.
- `tests/gap_dup_decl/CMakeLists.txt`: common_blocks.cpp, Fortran linker.
