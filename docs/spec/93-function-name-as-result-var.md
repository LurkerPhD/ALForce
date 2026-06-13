# Fix: Function name used as result variable in subroutine call arguments

## Problem

`test/function_calls_with_its_name_as_arg.f` failed with **C++编译失败**:

```fortran
      function ifun(iarg)
      ifun = 12
      call sub(ifun, iarg)
      end

      subroutine sub(n1, n2)
      write(6, *) n1, n2
      end

      program prog
      write(6, *) ifun(34)
      end
```

Generated C++ had `SUB(&ifun, &iarg)` which referenced `ifun` as a function name (not as a variable), causing a C++ compile error: `'ifun' was not declared in this scope`.

### Nested I/O issue

After fixing C++ compilation, a further gfortran limitation was discovered: gfortran deadlocks when a function called from within a `WRITE` statement performs its own I/O (`call sub(...)` → `write(...)` inside function `ifun`). The C++ version handles this correctly. The test outputs cannot be compared due to the Fortran runtime hang.

## Fix approach

### 1. Function result variable reference in expressions (`_expr_str`)

In `_expr_str`, when an `Identifier` node matches the current function name, return `"_result_val"` instead of the function name. This mirrors the existing logic in the assignment handler (line ~3700).

### 2. Function result variable addressing in call arguments (`_emit_call`)

In `_emit_call`, when an Identifier argument matches the current function name, use `&_result_val` for the address-of argument instead of `&function_name`.

### 3. Implicit function return type inference

The function `ifun` starts with 'I', which by Fortran default implicit typing rules should be `INTEGER`, but the AST's `return_type` was empty (""). Added default implicit type inference at all locations where `return_type` is read:

- `_emit_function`
- `_emit_function_body_entries`
- `_generate_header` (three locations: ABI entries, convenience wrappers, entry declarations)

The inference follows standard Fortran rules: names starting with I-N → INTEGER, others → REAL.

## Files changed

- `deepf2c/codegen/generator.py`:
  - `_expr_str`: Map `Identifier` matching `self.current_function` to `"_result_val"`
  - `_emit_call`: Map `arg_name == self.current_function` to `&_result_val`
  - `_emit_function`: Apply implicit typing to empty `return_type`
  - `_emit_function_body_entries`: Apply implicit typing to empty `return_type`  
  - `_generate_header`: Apply implicit typing to empty `return_type` in 3 locations

## Test impact

- `function_calls_with_its_name_as_arg`: C++ build fixed (previously C++编译失败). Later fully PASSed after the convenience wrapper bug fix (see `95-convenience-wrapper-wrong-unit.md`).
- No regressions in existing passing tests.
