# gap_scalar_alloc_component_layout

Source: `benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/type.F90`
(`mchrg_model_type`: `real(wp), allocatable :: kcnrad` followed by
`class(ncoord_type), allocatable :: ncoord` / `ncoord_en`).
Prod cycle: `build/_deps/multicharge-src/test/unit/test_pbc.f90` (CRASHED —
`multicharge-tester pbc` SIGSEGVs in `mctc_ncoord_type::ncoord` at
`type.f90:229`).

## Cross-file relationship

- `mod_scalar_alloc_layout.f90` (native, NOT in `f2c_convert.txt`) declares
  `type :: holder_t` with `real(8), allocatable :: weight` followed by
  `real(8) :: trailing`, plus native `fill_holder` which writes `trailing`.
- `conv_use.f90` (converted) declares a local `holder_t`, allocates `weight`,
  sets `trailing = 5.0`, calls native `fill_holder` (which sets
  `trailing = 7.0`), and returns `trailing`.
- `driver.f90` (native) is the self-checking entry point.

## Root cause

gfortran gives a scalar ALLOCATABLE component an 8-byte descriptor (one data
pointer; DWARF: `kcnrad` at 384, `ncoord` at 392).  alforce emits it as
`f2c::scalar_ptr<T>` = 16 bytes `{ T* ptr_; bool owned_; }`, so every component
after a scalar ALLOCATABLE component is shifted by 8 bytes in the generated
struct (`trailing` at offset 16 in C++ vs 8 in gfortran).  The native write
lands at offset 8 (inside the C++ descriptor) and the converted read at
offset 16 still sees the pre-call value.

Fortran: PASS (`total=7.0000...E+00 PASS`).
alforce: FAIL (`total=5.0000...E+00`).
