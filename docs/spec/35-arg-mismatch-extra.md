# Fortran Argument Mismatch: Extra Actual Arguments

## Problem

In Fortran (particularly ifort), a caller may pass **more** actual arguments than a subroutine/function declares as formal parameters. The callee simply ignores the extra arguments, which are passed on the stack/registers but never accessed.

This is a common extension used in legacy Fortran code, especially for interfaces where extra arguments may be conditionally passed.

## Test Case

`test/arg_mismatch_extra.f` — A subroutine `sub_few(a, b)` declares 2 parameters, but calls to it pass 3 or 4 arguments. The extra arguments are silently ignored by the callee.

## Implementation

### Phase: Code Generation (`codegen/generator.py`)

The generator already has a mechanism (`_call_arg_counts`) to count the maximum number of arguments passed to each subroutine across all call sites. This is used to generate function signatures with extra `void* _p_extra_N` parameters that match the max call count.

**Fix**: In `_emit_call()`, after building the ordered argument list, pad the call with `nullptr` for any extra parameters that the function signature has but this particular call does not provide. This ensures C++ compilation succeeds when different call sites pass different numbers of arguments.

### Key Logic

1. During the first pass (`generate()`), `_count_call_args()` scans all bodies to find the maximum argument count for each subroutine/function call.
2. In `_emit_subroutine()`, the function signature is generated with `max(declared_params, max_call_count)` parameters.
3. In `_emit_call()`, each call site is padded with `nullptr` to match the function's full parameter list.

### Example

Fortran source:
```fortran
subroutine sub_few(a, b)
  real a, b
  ...
end

call sub_few(x, y, z)     ! 3 args, subroutine expects 2
call sub_few(x, y, z, w)  ! 4 args, subroutine expects 2
```

Generated C++:
```cpp
void SUB_FEW(void* _p_a, void* _p_b, void* _p_extra_1, void* _p_extra_2) {
    f2c_real& a = *static_cast<f2c_real*>(_p_a);
    f2c_real& b = *static_cast<f2c_real*>(_p_b);
    // body uses only a and b; extra params are ignored
}

SUB_FEW(&x, &y, &z, nullptr);     // padded with nullptr
SUB_FEW(&x, &y, &z, &w);          // full args
```

## Status

✅ PASS — C++ compiles and output matches Fortran.
