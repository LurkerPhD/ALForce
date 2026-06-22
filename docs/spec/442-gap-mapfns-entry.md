# gap_mapfns_entry: Fix FUNCTION ENTRY points parsing and code generation

## Problem

FUNCTION with multiple ENTRY points (e.g., bit operations AND, ANDF, ORF,
etc.) had two issues:

1. **Parser**: `parse_entry()` only checked `TokenKind.IDENTIFIER` for
   the entry name, but entry names like `AND` are tokenized as
   `TokenKind.KEYWORD`, so the name was never read.

2. **Parser**: `parse_function()` called `_extract_entries()` twice.
   The second call wiped the `entries` list because the Subroutine
   nodes had already been removed from the body.

3. **Generator**: `_emit_subroutine_entry()` always returned `void`
   for non-alt-return entries, even when the parent was a Function.
   Entry wrappers for Functions should return the function's return
   type (e.g., `f2c_integer`).

4. **Generator**: Entry forward declarations and header declarations
   used `"REAL"` as the default return type for all entries, ignoring
   Fortran implicit typing rules (i-n → INTEGER).

5. **Generator**: Entry wrappers emitted the shared trailing body even
   when the entry body had an explicit RETURN, causing errors when
   the shared body referenced variables not declared in the entry's
   scope (e.g., COMPLF references `j` from LSHIFT's params).

## Fix

**Parser**:
- `parse_entry()`: Accept both `IDENTIFIER` and `KEYWORD` tokens.
- `parse_function()`: Only call `_extract_entries()` when CONTAINS
  section was actually parsed (to avoid wiping the entries list).

**Generator**:
- `_emit_subroutine_entry()`: Use parent Function's return type
  (or per-entry explicit type from declarations) instead of `void`.
- Forward declarations: Apply implicit typing (i-n → INTEGER)
  when `return_type` is not explicitly set.
- Shared body: Skip trailing body emission when the entry body
  already contains a RETURN statement (no fall-through possible).

## Files Changed

- `src/parser/parser.py`: `parse_entry()` name token check;
  `parse_function()` double `_extract_entries()` protection.
- `src/codegen/generator.py`: Entry return type determination,
  forward declaration type, header type, shared body skip on RETURN.
