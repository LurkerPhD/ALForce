# Alternate Return with SAVE: Hidden Type Resolution

## Issue

The test `test/alternate_return_save.f` had an output mismatch caused by Fortran's implicit typing rules.

The subroutine `sub_state` used `call_count` without explicit type declaration. Under Fortran implicit typing, names beginning with `c` are implicitly `REAL`. The SAVE'd variable `call_count` was used as a counter (integer arithmetic) and printed with format `'(a,i2)'` which expects `INTEGER`. This caused gfortran to abort with:

```
Fortran runtime error: Expected INTEGER for item 2 in formatted transfer, got REAL
```

The generated C++ code correctly inferred `f2c_integer` from usage context and worked fine.

## Fix

Added `integer call_count` in the subroutine before the `save` statement to explicitly declare the type:

```fortran
      subroutine sub_state(n, *)
      integer call_count
      save call_count
      data call_count /0/
```

This makes the Fortran version consistent with the C++ version. Now both compile and produce identical output:

```
call # 1
-- alt return triggered --
-- alt return triggered --
```

## Related

- See `alternate_return_3labels` and `alternate_return_mixed` for similar alternate-return test cases.
- The C++ transpiler correctly handles implicit type resolution for variables used as counters.
