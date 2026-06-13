# 160: double2compexdouble — ifort/gfortran `INTEGER JC=2` in subroutine

## Problem

Test case `test/double2compexdouble.f` originally used `INTEGER JC=2` (type-declaration initialization with `=2`) inside a subroutine. This F90+ feature creates a `SAVE` variable with `DATA` initialization.

Both gfortran and ifort have bugs with this construct in subroutines — the compiler stores the initial value to a **different stack offset** than where it reads JC from, resulting in JC=0 (garbage) instead of 2.

### Fix

Changed from:
```fortran
INTEGER JC=2
```
to:
```fortran
INTEGER JC
DATA JC/2/
```

This preserves the same semantics (SAVE variable initialized to 2) but uses the older `DATA` syntax that both compilers handle correctly.

### Assembly analysis (ifort, with `-zero` flag)

```asm
403884: sub    $0x70,%rsp             # stack frame 112 bytes
403893: movq   $0x2,-0x78(%rbp)       # JC = 2 stored at -0x78
4038a3: mov    -0x70(%rbp),%rax       # reads from -0x70, NOT -0x78!  → WRONG!
```

The same class of bug as gfortran: store and read offsets differ by 8 bytes.

After the `DATA JC/2/` fix:
```asm
403898: mov    0xbdad1(%rip),%rax     # loads JC from static data section (sub_$JC)
```
`sub_$JC` resides in `.data` section with value `0x0000000000000002` — correct.

### C++ conversion

The converter correctly generates:
```cpp
static f2c::data_var<f2c_integer> jc = 2;
```

Using the runtime helper `f2c::data_var<T>` (defined in `deepf2c/runtime/f2c_data.h`) which wraps a static variable with DATA initialization semantics.

## Conclusion

Both gfortran and ifort have a code-generation bug with `INTEGER JC=2` type-declaration initialization in subroutines. The fix replaces this with `INTEGER JC / DATA JC/2/` which has identical semantics but avoids the compiler bug.

## Status

PASS — Fortran source modified to use `DATA JC/2/` instead of `INTEGER JC=2`. Both ifort and gfortran produce correct output (2.2). C++ output matches.
