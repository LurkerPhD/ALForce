# Fortran Argument Mismatch: Mixed Extra and Fewer Arguments

## Problem

Some Fortran code may contain call sites that pass **more** arguments than declared alongside others that pass **fewer** arguments. The compiled C++ must handle both cases simultaneously — padding with extra `void*` parameters for the maximum observed call count, while also supplying zero-initialized dummy variables when the caller passes fewer args than the callee expects.

## Test Case

`test/mismatch_args.f` — A program that demonstrates both mismatch patterns:

| Subroutine | Declared Params | Main Call | Branch Call | Mismatch Type |
|-----------|----------------|-----------|-------------|---------------|
| `foo_mis(a)` | 1 | `call foo_mis(1,2)` — 2 args | — | Extra args |
| `bar_mis(a,b)` | 2 | — | `call bar_mis(1)` — 1 arg (untaken) | Fewer args |

Key detail: the `bar_mis(1)` call is guarded by `if(flag)then` where `flag = .False.`, so the missing-argument code path is never executed at runtime. This allows the generated C++ to pass a zero-initialized dummy without affecting output, as long as it compiles.

## Implementation

No code changes were needed — the existing mechanisms in `codegen/generator.py` already handle this case:

1. **Extra args** (for `foo_mis`): The `_count_call_args` pass records that `FOO_MIS` is called with 2 arguments. The generated signature includes an extra `void* _p_extra_1` parameter. The call site passes both real arguments.

2. **Fewer args** (for `bar_mis`): The `_emit_call` logic detects `arg_idx >= len(arg_strs)` and generates a zero-initialized dummy variable of type `f2c_integer`, passing its address as the missing second argument.

### Generated Code

```cpp
// Subroutine with extra param (max call count > declared params)
void FOO_MIS(void* _p_a, void* _p_extra_1) {
    f2c_integer& a = *static_cast<f2c_integer*>(_p_a);
    f2c::write(6), "foo_mis", a;
}

// Call site passes all args
{
    f2c_integer _f2c_arg_1 = 1;
    f2c_integer _f2c_arg_2 = 2;
    FOO_MIS(&_f2c_arg_1, &_f2c_arg_2);
}

// Missing arg filled with dummy (in untaken branch)
{
    f2c_integer _f2c_arg_3 = 1;
    f2c_integer _f2c_missing_4 = {0};
    BAR_MIS(&_f2c_arg_3, &_f2c_missing_4);
}
```

## Status

✅ PASS — C++ compiles and output matches Fortran.
