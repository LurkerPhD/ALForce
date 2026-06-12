# Fix ASSIGN statement, assigned GOTO runtime, and goto_forms C++ build failure

## Problem

Five test cases failed:

| Test | Previous Status | Symptom |
|------|----------------|---------|
| `goto_forms` | C++编译失败 | `goto` jumps cross variable initialization (`f2c_integer j = 1;`) → C++ compilation error |
| `stmt_with_goto` | C++编译失败 | Same root cause — `goto` across implicit variable declaration |
| `goto_assigned_2` | C++编译失败 | ASSIGN treated as integer assignment + assigned GOTO used compile-time dict |
| `assign_goto` | 输出不一致 | ASSIGN overwrote integer value; assigned GOTO compared integer value instead of label value |
| `goto_assigned_1` | 输出不一致 | Same as assign_goto — ASSIGN mis-handled |

## Root Causes

### 1. Implicit declarations emitted inline caused "crosses initialization" C++ error

The code generator emitted implicit variable declarations at their first-use point in the function body. When `goto` statements jumped past these inline declarations, C++ rejected it:

```cpp
// Generated code before fix:
goto label_20;             // ← jumps over j's declaration
f2c_integer j = 1;          // ← crosses initialization error
label_10:
...
```

**Fix**: Emit ALL implicit variable declarations upfront at the top of the function (matching Fortran's scoping rules), before any executable statements or labels.

### 2. ASSIGN statement treated as regular integer assignment

The parser produced `Assignment(target=i, value=Literal(15))` for `ASSIGN 15 TO i`. The code generator then emitted `i = 15;`, which overwrote the integer value. In Fortran, `ASSIGN` sets a separate "label value" (used only by assigned GOTO) that does not affect the integer value.

**Fix**: 
- Added `is_assign_stmt: bool = False` field to `Assignment` AST node
- Parser sets `is_assign_stmt=True` for ASSIGN statements
- Code generator skips integer assignment for ASSIGN — instead emits `_f2c_assign_var = label;` (runtime label variable)
- Declares `f2c_integer _f2c_assign_<varname> = {0};` at function top

### 3. Assigned GOTO used compile-time label dictionary

Originally, assigned GOTO (`goto i`) used a compile-time `_assign_labels` dict that recorded the last ASSIGNed label at code-generation time. This broke when ASSIGN appeared in conditional branches (e.g., `if ... assign 10 to i ... else if ... assign 20 to i ...`), because only the last-assigned value was captured.

**Fix**: The assigned GOTO (`goto i`) now generates a `switch (_f2c_assign_i) { case 10: goto label_10; ... default: break; }` that reads the runtime label variable.

## File Changes

### `deepf2c/ast_nodes.py`
- Added `is_assign_stmt: bool = False` field to `Assignment` dataclass — marks assignments originating from Fortran `ASSIGN` statements.

### `deepf2c/parser/parser.py`
- `parse_assign()`: Sets `is_assign_stmt=True` on the returned `Assignment` node.

### `deepf2c/codegen/generator.py`
- **`_emit_body()`**, **`_emit_subroutine()`**, **`_emit_function()`**: 
  - Emit all implicit variable declarations upfront (not inline at first-use), to avoid C++ "crosses initialization" errors.
  - Scan for ASSIGN statement variables and emit `f2c_integer _f2c_assign_<vname> = {0};` declarations.
- **`_emit_assignment()`**: For `is_assign_stmt=True`, emit `_f2c_assign_<vname> = <label>;` instead of integer assignment. Skip integer-value side effects.
- **`_emit_goto()`**: For assigned GOTO, emit `switch (_f2c_assign_<var>) { case lbl: goto label_lbl; ... default: break; }` using the runtime label variable.
- Removed the now-unused `_assign_labels` dictionary field.

## Impact

- **PASS** (5 tests newly passing):
  - `goto_forms` (was C++编译失败)
  - `stmt_with_goto` (was C++编译失败)
  - `goto_assigned_2` (was C++编译失败)
  - `assign_goto` (was 输出不一致)
  - `goto_assigned_1` (was 输出不一致)
- **No regressions**: `goto_back`, `goto_computed`, `goto_last_do`, `if_endif`, `if_else_endif`, `do_enddo`, `add_reals`, `print`, `write_star` all still pass
