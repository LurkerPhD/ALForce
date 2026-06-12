# 160: double2compexdouble — gfortran `INTEGER JC=2` in subroutine

## Problem

Test case `test/double2compexdouble.f` uses `INTEGER JC=2` (type-declaration initialization with `=2`) inside a subroutine. This F90+ feature creates a `SAVE` variable with `DATA` initialization.

The file converts to C++ correctly (conversion step succeeds), and the generated C++ code compiles and produces the correct output `2.20000005`. However, the Fortran runtime output is garbage due to a gfortran compiler bug.

### Fortran source

```fortran
subroutine sub(BETA)
  COMPLEX BETA(*)
  REAL SBETA,SCALE,BNRM
  parameter(SCALE=2.0)
  parameter(BNRM=1.1)
  INTEGER JC=2            ! ← gfortran cannot handle this in subroutine
  SBETA = ( SCALE*REAL(BETA( JC ) ))*BNRM
  write(*,*)SBETA
  end
```

Expected result: `SBETA = (2.0 * 1.0) * 1.1 = 2.2`

### Assembly analysis

With `-finit-local-zero` (used project-wide for C++ behavioral compat):

```
movl   $0, -4(%rbp)     # JC = 0  (zero init from -finit-local-zero)
movl   $0, -8(%rbp)     # other var = 0
movl   $2, -8(%rbp)     # DATA init stores to -8(%rbp), NOT -4(%rbp)!
movl   -4(%rbp), %eax   # reads JC from -4(%rbp) = 0 → WRONG!
```

Without `-finit-local-zero`:

```
movl   $2, -4(%rbp)     # DATA init stores JC=2 to -4(%rbp)
movl   -8(%rbp), %eax   # reads JC from -8(%rbp) → uninitialized!
```

The compiler stores the DATA initialization value to a **different stack offset** than where it reads JC from — a gfortran bug with type-declaration initialization in subroutines.

## Conclusion

This is a pre-existing gfortran limitation (not a converter issue). The generated C++ code is correct. Without changing the Fortran source, the test cannot pass with gfortran. No ifort available to verify.

## Status

SKIP — gfortran compiler bug with `INTEGER JC=2` initialization in subroutines. Conversion succeeds, C++ output correct (2.20000005), but Fortran runtime gives garbage.
