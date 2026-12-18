# gap_mixed_unregistered_native_vtab_tag

Source: `benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/type.F90`
(`mchrg_model_type` / `eeq_model` / `eeqbc_model`) + `param.f90`
(`new_eeq2019_model`).
Prod cycle: `build/_deps/multicharge-src/test/unit/test_pbc.f90` (CRASHED —
`multicharge-tester pbc eeq-dadr-ice` SIGABRTs with
`alforce runtime: a polymorphic type tag is not an alforce token
(unregistered native compiler type_info in the descriptor)`).

## Cross-file relationship

- `mod_native_hier.f90` (native, NOT in `f2c_convert.txt`) declares abstract
  `base_t` with extensions `a_t` and `b_t`, and a native factory `make_a`
  that fills a `class(base_t), allocatable` with an `a_t` (descriptor
  `_vptr` = gfortran's `__vtab_..._A_t`).
- `conv_use.f90` (converted) calls the native factory and runs a `SELECT TYPE`
  whose only concrete guard is `b_t`.  `a_t` is never named in the converted
  unit.
- `driver.f90` (native) is the self-checking entry point.

## Root cause

alforce's runtime resolves a descriptor's second word only if it is an f2c
`poly_type*` token or a native vtab already registered via
`poly_tag_derived<T>()`.  Registration happens when the converted TU
instantiates that token.  When the only guard names `b_t`, `poly_tag_derived<b_t>()`
is instantiated and `b_t`'s vtab registered, but the dynamic `a_t`'s vtab is
never registered; `resolve_poly_tag` returns null and `has_foreign_tag()`
triggers `poly_abort_foreign_tag()` (SIGABRT) instead of selecting
`CLASS DEFAULT`.

Fortran: PASS (`RESULT: 1 7 PASS`).
alforce: FAIL (SIGABRT before printing anything).
