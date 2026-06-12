# Case 100: derived_type_nested.f90 — Nested derived types with CHARACTER fields and array slices

## Problem

`test/derived_type_nested.f90` defines a module with multiple derived types where:
- `address` contains `CHARACTER*20` and `CHARACTER*10` fields
- `person` contains an `address` as a nested type member
- `outer` contains a `type(inner)` member named `in` (a Fortran keyword) and `type(inner) :: items(3)` as an array

The main program:
- Assigns CHARACTER strings to nested derived type members
- Calls a subroutine that prints nested member values
- Uses `o%items(1:3)%value` array slice in a WRITE statement

Three issues prevented conversion:

1. **CHARACTER\*N fields in struct members**: The codegen used `_c_type("CHARACTER")` which maps to `char` for struct members, ignoring the declared character length. This caused compilation errors because `f2c_string<N>` is needed instead.

2. **Member names that are Fortran keywords**: The member `in` is tokenized as KEYWORD `IN` (uppercase). In derived type member access, the name was stored uppercase (`IN`), but the struct definition used lowercase (`in`). Since C++ is case-sensitive, this caused "no member named 'IN'" errors.

3. **Array subscript on member access in I/O lists**: `o%items(1:3)%value` in a WRITE statement uses an array slice (range `1:3`) on a member access chain. The expression parser (`parse_expression()`) didn't handle `()` after `%member`, so it left `(1:3)%value` unconsumed. The I/O list codegen didn't expand range indices into `f2c::ido` loops.

4. **Array subscript on member access in assignments**: `o%items(1)%value = 1.0` in `parse_assignment_or_call()` created a bare `MemberArrayRef` dict without handling the trailing `%value` member access and `=` assignment.

## Changes

### 1. `deepf2c/parser/parser.py` — Expression parser: `%member(indices)` support

**`parse_expression()`** (lines ~3367): After consuming `%member`, check for `(` and parse array subscripts. Convert `MemberAccess` to `MemberArrayRef` dict (same pattern used in `parse_assignment_or_call()`). Lowercase member names (Fortran is case-insensitive, struct members use lowercase).

**`parse_assignment_or_call()`** (lines ~2104): After creating `MemberArrayRef` for `name%member(indices)`, handle trailing `%member` chains and assignment `= value`. Also lowercase member names for consistency.

### 2. `deepf2c/codegen/generator.py` — Struct member CHARACTER length

**`_emit_type_declaration()`** (line ~6049): When `var_type == "CHARACTER"` and `char_len > 0`, emit `f2c::fstring<N>` instead of `char`. Also apply `_safe_ident()` to member names.

### 3. `deepf2c/codegen/generator.py` — I/O list array slice expansion

**`_write_item_expr()`** (line ~309): Handle `MemberAccess(target=MemberArrayRef, member='value')` where `MemberArrayRef` has range indices `[[lo, hi]]`. Generate `f2c::ido(lo, hi, [&](f2c_integer _f2c_fi) { return target.member[(_f2c_fi - 1)].member; })`.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/parser/parser.py` | Add `%member(indices)` handling in `parse_expression()`, fix `parse_assignment_or_call()` for assignment to member array |
| `deepf2c/codegen/generator.py` | Fix `_emit_type_declaration()` for CHARACTER fields, fix `_write_item_expr()` for member array slice I/O |

## Status

`derived_type_nested.f90` — ✅ PASS (was convert/build/diff failure → now all pass)
