# gap_generic_binding_absent_module_type

**Failure**: `F2C_FAIL` — `error[H008]: unit 'GBA_USE' contains an untyped
expression (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None`, and no
`.cpp` is produced.

**Source**: `benchmarks/016-json-fortran/json-fortran/`
* `test/jf_test_17.F90` — the failing stem. `call json%print(p,int(error_unit,IK))`
  is a **generic** type-bound reference (`print` is declared
  `generic,public :: print => json_print_to_console, ...`).
* `src/json_value_module.F90` — declares `json_core` (and the generics
  `print` / `get` / `add` / `update` / `rename` / …)

## Why this must be multi-file

The unit under conversion only *uses* a type; the type is declared in a module
that is **not part of the conversion set**. A single-file case cannot express
that: with the module in the same file (or in the same conversion set) the type
resolves and everything converts.

That state is not an artefact of the test — it is the mandatory intermediate
state of the EDD layering. `scripts_v2/edd/dependency.py::producer_ready`
allows a MODULE producer to be converted only after **every** project-internal
consumer of every module it defines has reached PASS:

```python
for module_name in self.module_defs[stem]:
    for consumer in self.module_consumers.get(module_name, ()):
        if statuses.get(consumer) != st.STATE_PASS:
            return False          # producer stays Fortran
```

So while a consumer is being converted, the module that declares the type it
uses is *always* still Fortran. The test reproduces the corpus shape exactly:
the module lives under `include/`, which the helper adds to the pipeline's
`--include-dir`, so it stays **visible** to `use` resolution while being
**absent** from the conversion set — the same situation as json-fortran's
`src/` tree, where `json_value_module.F90` is on the include path but not among
the files the pipeline is asked to convert.

## Files

| file | converted? | role |
| --- | --- | --- |
| `include/gba_mod.f90` | no (visible, not converted) | declares `box_t`; `put` is a **generic** binding (`put => put_real, put_int`) |
| `gba_use.f90` | **yes** (`f2c_convert.txt`) | the consumer — `call b%put(...)` generic type-bound calls |
| `gba_driver.f90` | no | Fortran entry point + self-check |

## Root cause

`ExprTypeResolutionPass` resolves a designator's type by looking the name up in
the scoped symbol table. When the declaring module is absent from the conversion
set, no scope ever contributed `box_t`, so the type of `b` is unknown. A
**non-generic** type-bound reference still ends up typed, but a **generic** one
does not: its result type requires selecting a specific among the binding's
targets, and with the type's declaration absent the member lookup is left with
`cpp_type=None`. The pre-lowering HIR gate rejects untyped nodes (H008), the
generator refuses the unit, and no `.cpp` is emitted.

This is a distinct H008 cause from the ones already covered by
`gap_host_scope_shadowed_by_module_scope`, `gap_generic_binding_intrinsic_actual`,
`gap_kind_conditional_branch_generic_dispatch` and `gap_intrinsic_char_actual`:
those are *the declaration is present but resolved wrongly*. Here **the
declaration is not present at all**, and the reference is a generic binding.

## Discriminating axis (measured, `scripts_v2/run_pipeline.py`)

The module is always reachable (it is on the include path); the only variable is
whether it is a conversion **input**.

| conversion input / call form | result |
| --- | --- |
| `gba_use.f90` only, `call b%put(2.5_dp)` (generic) | **H008**, no `.cpp` |
| `gba_use.f90` only, `call b%put_real(2.5_dp)` (non-generic) | **0 errors**, `.cpp` produced |
| `gba_use.f90` + the module, either form | **0 errors**, `.cpp` produced |
| plain component reads (`p%x`) on an absent type | **H008**, no `.cpp` |
| plain USE'd module *procedure* / module *variable*, module not an input | **0 errors** |

The second row is the localisation: an unconverted module alone is not the
trigger — a non-generic binding on the very same absent type converts. It is
specifically a **generic type-bound binding on a derived type whose declaring
module is not in the conversion set**. The fourth row is the separate,
already-covered case `gap_absent_module_derived_type_member` (plain member
access on an absent type); this case adds the generic-binding axis that the
production stem `jf_test_17` hits.

## Expected

* Fortran: compiles and runs on all suite configs, prints `value = 1.0000`,
  `gba PASS`, exit 0, empty stderr.
* alforce: `CPP_BUILD_FAIL` — `gba_use.cpp` is never produced, so
  `f2c_gap_generic_binding_absent_module_type_cpp` has no translation unit.
