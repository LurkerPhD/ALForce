# C++ Keyword Sanitization for Variable Names

## Problem

Fortran allows identifiers that collide with C++ reserved keywords,
such as `short`, `long`, `class`, `delete`, `new`, etc.  The generated
C++ code would fail to compile when a Fortran variable uses one of
these names.

## Solution

A `CXX_KEYWORDS` set enumerates all C++ reserved words, and
`_safe_ident()` appends an underscore suffix (`_`) when a Fortran
identifier matches one of them.  This is applied at every code emission
point:

- **Variable declarations** — `_emit_declaration()`
- **Expression identifiers** — `_expr_str()` for `Identifier` and `ArrayRef`
- **Assignment targets** — `_emit_assignment()`
- **Subroutine call arguments** — `_emit_call()`

## Related

- `codegen/generator.py`: `CXX_KEYWORDS` set, `_safe_ident()` function
