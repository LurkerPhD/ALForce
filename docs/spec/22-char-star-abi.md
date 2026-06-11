# CHARACTER*(*) Assumed-Length Parameter ABI

## Problem

Fortran `CHARACTER*(*)` (assumed-length character) parameters have no
compile-time length.  The transpiler mapped them to `std::string&` on
the callee side, but callers passed `f2c::fstring<N>*`, causing
undefined behaviour and silent output loss.

## Solution

### Callee side

`CHARACTER*(*)` parameters are still emitted as `std::string&` casts
from `void*`.  The cast is valid because the caller now passes a
`std::string`.

### Caller side

When calling a subroutine whose Nth parameter is `CHARACTER*(*)`, the
code generator wraps the argument `f2c::fstring<N>` in a `std::string`
temporary using `data()` and `capacity()`, then passes `&tmp_name`:

```cpp
std::string _f2c_cs_2(short_.data(), short_.capacity());
SUB_CHAR_STAR(&_f2c_cs_2);
```

The parameter index is recorded during subroutine emission in
`_char_star_params` (dict: `sub_name → set of 0-based param indices`).

## Testing

Test case `arg_mismatch_string` exercises:
- CHARACTER*5 → CHARACTER*10 parameter (`short`)
- CHARACTER*30 → CHARACTER*20 parameter (`long`)
- CHARACTER*5 → CHARACTER*(*) parameter (via std::string wrapper)
- CHARACTER*30 → CHARACTER*(*) parameter (via std::string wrapper)

## Related

- `codegen/generator.py`: `_char_star_params` dict, index-based arg
  wrapping in `_emit_call()`
- `test/arg_mismatch_string.f`
