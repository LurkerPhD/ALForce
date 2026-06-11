# decl_before_if: Variable Declaration Hoisting Across If Branches

## Problem

`test/decl_before_if.f` defines a subroutine with an implicit variable `num` that is
assigned inside a `if/then/else` block and used after the `if`. The original codegen
placed the declaration+assignment only inside the `then` branch, causing C++ scope
errors because `num` was undeclared in the `else` branch and after the `if`.

**Generated (broken) C++**:
```cpp
if (f2c_logical(num_max > 41)) {
    f2c_integer num = 41;  // scope: if-block only
} else {
    num = num_max;          // ERROR: 'num' not declared
}
f2c::write(6, "(i2)"), num;  // ERROR: 'num' not declared
```

## Fix

Modified `_emit_if()` in `codegen/generator.py` to:

1. Scan all branches (then, else_if, else) for implicit variable names that are in
   `_pending_merge_decls`.
2. Hoist those declarations before the `if` block, so the variable is in scope
   across all branches and after the `if`.

Two helper methods were added for reusable name collection:
- `_collect_var_refs()` — walks statement trees (IfBlock, DoLoop, Assignment, Call,
  IoStatement) collecting variable names.
- `_collect_expr_var_refs()` — walks expression subtrees collecting variable names.

**Generated (fixed) C++**:
```cpp
f2c_integer num = {0};
if (f2c_logical(num_max > 41)) {
    num = 41;
} else {
    num = num_max;
}
f2c::write(6, "(i2)"), num;
```

## Files Changed

- `deepf2c/codegen/generator.py` — `_emit_if()` now hoists `_pending_merge_decls`
  variables referenced in any if-branch; added `_collect_var_refs()` and
  `_collect_expr_var_refs()` helpers.

## Impact

- **New PASS**: `decl_before_if`
- **Risk**: Low — hoisting is conservative (only fires for variables in
  `_pending_merge_decls`), and the zero-initialization `= {0}` is harmless.
