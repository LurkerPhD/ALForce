# gap_converted_extension_synth_vtab_slot_order

Source: `benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/type.F90`
(abstract `mchrg_model_type` with several type-bound procedures) +
`multicharge/charge.f90` (`get_charges` calling `mchrg_model%local_charge`) +
`test/unit/test_dftd4.f90` (`failing_eeq_model` extending `eeq_model`).
Prod cycle: `test/unit/test_dftd4.f90` (`Hessian charge failure`).

## Cross-file relationship

- `native_base_mod.f90` (listed in `f2c_convert.txt` for type context, compiled
  as native Fortran in the mixed binary) declares abstract `base_t` with four
  type-bound procedures and native `run_dispatch` calling `self%alpha(out)` on
  a `class(base_t)` dummy.
- `conv_ext.f90` (converted, compiled as C++) defines extension `local_ext_t`
  implementing the deferred bindings and passes a concrete object to native
  `run_dispatch`.
- `driver.f90` (native) calls external `run_test` and self-checks `RESULT: 5`.

## Root cause

`poly_gfortran_synth_vtab` builds the native-layout vtable for a converted-only
extension type from `poly_bindings` in Fortran declaration order
(`[zeta, alpha, mid, beta]`).  gfortran lays the same bindings out in its own
internal order (`[beta, zeta, mid, alpha]`), so a native type-bound call on
`class(base_t)` reads the wrong synthetic slot: `self%alpha(out)` lands on
`beta_impl` (result 24 instead of 5).  In the production case the mismatch is
acyclic enough to jump a type-bound call into `eeq::update` and SIGSEGV.

Fortran: PASS (`RESULT: 5 PASS`).
alforce: FAIL (DIFF, wrong slot dispatched).
