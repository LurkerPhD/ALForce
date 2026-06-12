# 100: Function RESULT Clause Support

## Problem

The Fortran `RESULT(name)` clause in function declarations (e.g., `function add(a, b) result(c)`) was not parsed or handled by the transpiler. This caused:

1. **Wrong return value**: The RESULT clause variable name (`c`) was treated as a regular local variable while `_result_val` was returned uninitialized, producing wrong output (0 instead of the computed value).
2. **Wrong return type**: For functions without a type prefix (e.g., `function multiply(a, b) result(c)`), the return type was inferred from the function name using Fortran implicit typing rules. `multiply` starts with `m`, which falls in the `i-n` implicit INTEGER range, causing the return type to be `f2c_integer` instead of `f2c_real`.
3. **Spurious body statement**: The `RESULT(c)` was parsed as an `ArrayRef` node (`RESULT[c]`) in the function body, producing dead code.

## Fix Approach

Three components were modified:

### 1. Parser (`parser/parser.py`)

Added `RESULT(name)` clause parsing in both `parse_function()` and `_parse_typed_function()` methods. The result variable name is stored in the new `result_name` field of the `Function` AST node, and the clause is no longer emitted as a body statement.

### 2. AST Node (`ast_nodes.py`)

Added `result_name: str = ""` field to the `Function` dataclass, serialized automatically by `ast_to_dict()`.

### 3. Generator (`codegen/generator.py`)

Three related fixes:

- **Result variable redirection**: `_emit_function()` now sets `self.current_result_name` from `func["result_name"]`. The assignment handler (`_emit_statement`) and expression handler (`_expr_str`) redirect references to the result variable name to `_result_val`, just like the function name itself.

- **Skip local declaration**: The result variable name is added to `skip_decl` and `_func_skip_set` in `_emit_function()`, and to `implicit_skip` in `_emit_contained_subprogram_as_lambda()`, preventing a redundant local variable declaration.

- **Return type from result declaration**: When `return_type` is empty and the function has a `result_name`, the body is scanned for an explicit declaration of the result variable to determine the return type, instead of relying solely on implicit typing from the function name.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/ast_nodes.py` | Added `result_name` field to `Function` |
| `deepf2c/parser/parser.py` | Parse `RESULT(name)` in `parse_function()` and `_parse_typed_function()` |
| `deepf2c/codegen/generator.py` | Redirect result variable assignments to `_result_val`, skip local declaration, infer return type from result variable declaration, fix header generation |

## Impact

- **New PASS**: `module_simple`
- **Regression**: None observed — `add_reals`, `array_ops`, `module_contains`, `module_use_only` all unaffected
