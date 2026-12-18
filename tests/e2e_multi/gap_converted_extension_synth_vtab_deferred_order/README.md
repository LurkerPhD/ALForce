# gap_converted_extension_synth_vtab_deferred_order

Source: `benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/type.F90`
(abstract `mchrg_model_type` with concrete bindings `solve`, `add_charge_hessian`,
`add_model_hessian`, `local_charge` and deferred bindings `update`, `get_xvec`,
`get_xvec_derivs`, `get_coulomb_matrix`, `get_coulomb_derivs`) +
`multicharge/model/eeq.f90` (converted extension `eeq_model` while `type.F90`
stays native Fortran).
Prod cycle: `build/_deps/multicharge-src/src/multicharge/model/eeq.f90`
(CRASHED: native `multicharge_model_type::solve`'s `call self%update(...)` at
`type.F90:225` dispatches `get_coulomb_derivs`, which then dereferences a null
`dadl`/`atrace` descriptor).

## Cross-file relationship

- `native_base_mod.f90` (listed in `f2c_convert.txt` for type context, compiled
  as native Fortran in the mixed binary) declares abstract `base_t` with two
  concrete type-bound procedures (`solve`, `local`) and three DEFERRED bindings
  (`update`, `get_x`, `get_y`).  Native `run_dispatch` calls `self%update(out)`
  on a `class(base_t)` dummy through gfortran's class vtable.
- `conv_ext.f90` (converted, compiled as C++) defines extension `local_ext_t`,
  implementing all three deferred bindings, and passes a concrete object to
  native `run_dispatch`.  No native compiler emits its `__vtab` symbol, so
  alforce synthesizes a gfortran-layout vtable.
- `driver.f90` (native) calls external `run_test` and self-checks `RESULT: 7`.

## Root cause

`poly_gfortran_synth_vtab` matches the parent's concrete bindings against the
parent native vtable by procedure address (`solve` -> slot 1, `local` -> slot
2).  The DEFERRED bindings have NULL addresses in the parent's native vtable,
so they cannot be matched.  The post-order BST completion is ambiguous (5
possible gfortran slot orders satisfy the two known slots), and the code
accepts the completion only when it is UNIQUE; otherwise it assigns the free
bindings in declaration order to the remaining slots:
`[update, solve, local, get_x, get_y]`.
gfortran's real slot order is `[get_y, solve, local, update, get_x]`, so the
native `self%update` call reads slot 3 and executes `get_x` (in production:
reads slot 6 = `get_coulomb_derivs` for `update`).  With the same integer
signature the discrepancy is a deterministic wrong-value DIFF (14 instead of
7); in production the mismatched argument lists make it a SIGSEGV.

Fortran: PASS (`RESULT: 7 PASS`).
alforce: FAIL (DIFF: `RESULT: 14`, slot 3 dispatches get_x).
