# Fortran Argument Mismatch: Fewer Actual Arguments

## Problem

In Fortran, a caller may pass **fewer** actual arguments than a subroutine/function declares as formal parameters. The callee then accesses whatever garbage values reside on the stack or in registers for the missing arguments. This is **undefined behavior** but works "in practice" in some compilers like ifort.

When converting to C++, the generated C++ fails to compile because the function signature expects N parameters but the call site only passes M < N arguments.

## Test Case

`test/arg_mismatch_fewer.f` — A program that calls subroutines with fewer arguments than declared:

| Call Site | Declared Params | Actual Args | Behavior |
|-----------|----------------|-------------|----------|
| `call sub_expects_3(x, y)` | 3 | 2 | Missing `c` reads garbage |
| `call sub_expects_4(x)` | 4 | 1 | Missing `b,c,d` read garbage |
| `call sub_implicit(x, y)` | 4 | 2 | Missing `c,d` read garbage |

## Implementation

### Phase: Code Generation (`codegen/generator.py`)

**Fix**: In `_emit_call()` in `generator.py`, when iterating through the callee's declared parameters and we run out of actual arguments, generate a zero-initialized dummy variable of type `f2c_real` and pass its address instead of silently skipping the parameter.

### Key Logic

1. During call emission, the generator iterates through the callee's formal parameter list and pairs each parameter with an actual argument.
2. When `arg_idx >= len(arg_strs)` (not enough actual args), instead of skipping the parameter, a local `f2c_real` dummy variable is created and its address is passed.
3. This allows the callee to safely dereference the void* pointer (reading zero instead of garbage), matching the same pattern of padding used for the "extra arguments" case (where `nullptr` is used for unused trailing parameters).

### Example

Fortran source:
```fortran
subroutine sub_expects_3(a, b, c)
  real a, b, c
  write(6, '(a,3f6.1)') 'got: ', a, b, c
end

call sub_expects_3(x, y)  ! only 2 args, subroutine expects 3
```

Generated C++:
```cpp
void SUB_EXPECTS_3(void* _p_a, void* _p_b, void* _p_c) {
    f2c_real& a = *static_cast<f2c_real*>(_p_a);
    f2c_real& b = *static_cast<f2c_real*>(_p_b);
    f2c_real& c = *static_cast<f2c_real*>(_p_c);
    f2c::write(6, "(a,3f6.1)"), "got: ", a, b, c;
}

{
    f2c_real _f2c_missing_1 = {0};
    SUB_EXPECTS_3(&x, &y, &_f2c_missing_1);
}
```

## Limitations

The generated dummy variable is always of type `f2c_real`. This works correctly when:
- The missing parameter expects `f2c_real` (same size, same interpretation)
- The missing parameter expects `f2c_integer` (same size with `--int8`; reads zero bits as integer 0)

CHARACTER-type parameters may not work correctly as the `f2c::fstring<N>` type has a different layout from `f2c_real`.

Since the original Fortran behavior is **undefined** (reading garbage/uninitialized values), exact output matching is fundamentally impossible. The ifort reference program segfaults in `sub_expects_4` when accessing the second uninitialized parameter (`forrtl: severe (174): SIGSEGV`). This means even the Fortran reference output is incomplete/invalid.

## Status

⊘ 黑名单 (blacklisted) — C++ compiles and runs without crashing, producing output for all calls. Fortran (ifort/gfortran) exits (possibly with crash) after `sub_expects_4`, producing only 3 lines of partial output (the remaining write statements never execute). The undefined behavior of calling subroutines with fewer arguments is a fundamental ABI/language difference that cannot be resolved at the transpiler or runtime level.

### Verification

```
$ python3 run.py --fc ifort --int8 --real8 --clean arg_mismatch_fewer
# Already PASS: convert + C++ build
# DIFF: Fortran output incomplete (3 lines), C++ output complete (6 lines)

$ python3 run.py --fc gfortran --int8 --real8 --clean arg_mismatch_fewer
# Same results as ifort
```

Both compilers produce identical partial Fortran output (3 lines), while C++ runs to completion with zero-initialized dummy variables. The outputs can never match due to the undefined behavior in the original Fortran source.
