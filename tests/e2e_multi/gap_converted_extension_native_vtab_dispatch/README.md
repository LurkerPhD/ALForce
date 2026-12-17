# gap_converted_extension_native_vtab_dispatch

Source: `benchmark/027-dftd4/dftd4/test/unit/test_dftd4.f90`
(`failing_eeq_model` extends `eeq_model`, overriding `get_coulomb_matrix`) +
`benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/charge.f90`
(`get_charges` calling `mchrg_model%local_charge`).
Prod cycle: `test/unit/test_dftd4.f90` (CRASHED — `dftd4-tester dftd4
"Hessian charge failure"` SIGSEGVs in native `multicharge_charge::get_charges`
line 77 while dispatching a type-bound procedure on `class(mchrg_model_type)`).

## Cross-file relationship

- `native_base_mod.f90` (listed in `f2c_convert.txt` for pipeline type context,
  compiled as native Fortran in the mixed binary) declares abstract `base_t`
  with deferred binding `compute`, and native `run_dispatch` that calls
  `self%compute(out)` on a `class(base_t)` dummy through gfortran's class vtable.
- `conv_ext.f90` (converted, compiled as C++) defines extension `local_ext_t`,
  overrides `compute`, and external `run_test` passes a concrete `local_ext_t`
  to `run_dispatch`.  Because the extension type only exists in the converted
  unit, no native compiler emits its `__vtab_conv_ext_mod_Local_ext_t` symbol;
  the weak extern resolves to NULL.
- `driver.f90` (native) is the self-checking entry point; it calls the external
  `run_test` with an implicit interface, so no converted module `.mod` is needed.

## Root cause

When a converted unit creates a `class(base_t)` descriptor for a type whose
native vtab symbol is absent (weak extern resolves to NULL), `poly_tag_derived<T>()`
records `tag->native_vtab == nullptr`, and `class_desc::set_tag` stores the f2c
`poly_type*` token in the descriptor's `_vptr` slot.  Native Fortran code does
not know that encoding: a type-bound call on the `class(base_t)` dummy reads a
function pointer out of the gfortran vtable referenced by `_vptr`.  Interpreting
`poly_type` as a gfortran vtable yields a garbage function pointer (in prod, the
crash PC landed on `f2c::poly_bindings<failing_eeq_model>::table(...)::_t`), so
the native side jumps into data and SIGSEGVs.

Fortran: PASS (`RESULT: 7 PASS`).
alforce: FAIL (SIGSEGV in native dispatch).
