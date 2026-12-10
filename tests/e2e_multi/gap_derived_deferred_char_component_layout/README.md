# gap_derived_deferred_char_component_layout

A derived type whose **first** component is a deferred-length
`ALLOCATABLE CHARACTER` and whose second component is a scalar `INTEGER`.

## Files

| File | Role |
|---|---|
| `gap_dt_char_mod.f90` | the MODULE: `TYPE NAMED_SUITE_T` with `NAME` (deferred-length char) then `ID` (integer); module array `SUITES(:)` |
| `gap_dt_char_setter.f90` | the **converted** setter — writes `SUITES(1)%ID = 42` |
| `gap_dt_char_main.f90` | native driver — allocates `SUITES`, sets `ID=7`, calls the setter, self-checks `ID==42` |

Only `gap_dt_char_setter.f90` is linked as C++ (`f2c_convert.txt` lists all
three so the type layout is resolved); the module and main stay native
Fortran. This is the same split as the fftpack corpus, where
`testdrive.F90` stays native and only the driver `main.f90` is converted.

## Why multi-file

The defect is a **derived-type layout disagreement** between gfortran and the
ALForce-generated C++ struct, which only manifests when a converted unit
touches a record that native Fortran allocated. A single-file case cannot
show it: the converted code would use its own struct throughout and agree
with itself.

## Measured layout (gfortran 13.3, `-O0` and `-O2` identical)

```
type :: suite_t; character(len=:), allocatable :: name; integer :: id; end type

gfortran:  { data@0, id@8, len@16 }   sizeof=24   (hidden len trailing)
alforce:   { len@0, data@8, id@16 }   sizeof=24   (f2c::fortran_char inline)
```

`sizeof` agrees but the integer's offset does not (`8` vs `16`), so the
converted write lands in gfortran's hidden character-length slot.

## Failure

```
Fortran:   id=42  / PASS: id=42
alforce:   id=7   / FAIL: id mismatch
```

In the production fftpack run the same mismatch made the converted
`main.cpp` read `testsuite_type%collect` (a procedure pointer) out of the
wrong slot — `0x5`, the length of `"check"` — and call it, a `SIGSEGV` in
every ctest case.
