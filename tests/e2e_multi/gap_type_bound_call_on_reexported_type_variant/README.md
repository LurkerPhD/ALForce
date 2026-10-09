# gap_type_bound_call_on_reexported_type_variant

**Discriminating variant of** `gap_type_bound_call_on_reexported_type`. Same
failure (`H008`, untyped `HirMemberAccess`, no `.cpp`) and same facade axis, plus
one extra declaration that separates the authority fix from the obvious proxies.

**Source**: `benchmarks/016-json-fortran/json-fortran/`
* `test/jf_test_19.F90` — the failing stem (type-bound calls on `json_core`).
* `src/json_module.F90:71` — the facade: `use json_value_module` re-exports
  `json_core`, which is declared in `src/json_value_module.F90:158`.

## What this variant adds

`include/vrt_decl.f90` declares a **second** public derived type, `other_t`,
whose only binding is named `vrt_pad` — and the facade re-exports **only**
`box_t`. The consumer calls a **top-level external** `vrt_pad` (defined in
`vrt_driver.f90`), and that external prints a different marker than the module's
namesake binding.

That name collision is the discriminating axis: the call must stay
`F2C_ABI_PROC(vrt_pad)` (the bare `vrt_pad_` symbol the driver defines). Two
proxies mangle it to `F2C_ABI_MODULE(vrt_decl, vrt_pad)` (the native module's
symbol, with `other_t`'s pass-object descriptor) and print the wrong marker:

1. **Drop the USE import predicate** on the re-exported module's procedure set —
   `vrt_pad` is a procedure the target module exports, so it leaks.
2. **Propagate the bindings of every struct the target carries**, instead of
   only the structs this USE actually imports — `other_t` is not imported, but
   its binding leaks anyway.

The authority — USE association carries a derived type together with the
procedures it **binds** (F2018 12.5.1), and nothing else — propagates only
`binding_target_names` of the *imported* types, so both proxies fail.

## Files

| file | converted? | role |
| --- | --- | --- |
| `include/vrt_decl.f90` | no (visible, not converted) | declares `box_t` (bindings `put` (generic) / `get_value`) **and** `other_t` (binding `vrt_pad`) |
| `include/vrt_facade.f90` | no (visible, not converted) | facade: `use vrt_decl, only: box_t` + `public :: box_t` |
| `vrt_use.f90` | **yes** (`f2c_convert.txt`) | consumer: `use vrt_facade, only: box_t`, `call b%put(...)` / `b%get_value()`, and `call vrt_pad(...)` (top-level external) |
| `vrt_driver.f90` | no | Fortran entry point + the top-level `vrt_pad` + self-check |

## Why this must be multi-file

Same reason as the base case: the declaring module stays Fortran while a consumer
converts (`scripts_v2/edd/dependency.py::producer_ready`), reached only through a
facade that re-exports the type. Both modules live under `include/`, on the
pipeline's `--include-dir`, so they stay **visible** to `use` resolution while
being **absent** from the conversion set.

## Expected

* Fortran: compiles and runs on all suite configs, prints `driver pad 2.50`,
  `value = 2.5000`, `vrt PASS`, exit 0, empty stderr.
* alforce (before the fix): no `vrt_use.cpp` — `H008` untyped `HirMemberAccess`.
* alforce (proxy fixes above): `vrt_use.cpp` builds but prints `module pad …` →
  DIFF.
