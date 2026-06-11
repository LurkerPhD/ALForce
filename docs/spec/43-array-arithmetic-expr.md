# Fix: Array arithmetic expressions in function call arguments

## 问题

1. **Parser bug**: `_parse_expression_list()` called `parse_primary()` for identifier tokens in expression lists (function arguments), which only parsed a single primary expression without consuming subsequent binary operators. This caused `dot_product(xnorm, point-c1)` to be parsed as 3 args (`xnorm`, `point`, `-c1`) instead of 2 (`xnorm`, `point - c1`).

   Fix: Change `parse_primary()` → `parse_expression()` so that `point-c1` in a function argument list is correctly parsed as a single binary expression.

2. **Codegen bug**: When generating C++ for array assignments with complex RHS involving array arithmetic (e.g., `point = point - xnorm * dot_product(xnorm, point - c1)`), the codegen emitted `std::fill(&point[0], &point[0] + N, expr)` where `expr` contained raw C array arithmetic (`point - c1` → pointer subtraction).

   Fix: When the RHS of an array assignment is a `BinaryOp` or `FunctionCall` involving array variables, generate `f2c::arr1d<T>` wrapper views and evaluate the expression using `arr1d` operator overloads, then `std::copy` the result back.

## 文件变更

- `deepf2c/parser/parser.py` — `_parse_expression_list()`: `parse_primary()` → `parse_expression()`
- `deepf2c/codegen/generator.py` — Array assignment path: detect array operations in RHS and use `arr1d<T>` wrappers

## 影响

- Tests unblocked from build-fail: `array_operations` (now DIFF - Fortran runtime crash due to `PARAMETER` + `DIMENSION` conflict in test source)
