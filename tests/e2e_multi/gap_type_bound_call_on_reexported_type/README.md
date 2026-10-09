# gap_type_bound_call_on_reexported_type

**Failure**: `F2C_FAIL` — `error[H008]: unit 'TRF_USE' contains an untyped
expression (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None`, and no
`.cpp` is produced.

**Source**: `benchmarks/016-json-fortran/json-fortran/`
* `test/jf_test_19.F90` — the failing stem. `call json%matrix_info(...)`,
  `json%deserialize(...)`, `json%get(...)` are **type-bound** calls on
  `json_core`.
* `src/json_module.F90:71` — the **facade**: `use json_value_module` (no
  `only:`), so `use json_module` re-exports `json_core`.
* `src/json_value_module.F90:158` — where `json_core` is actually **declared**
  (`type,public :: json_core`).

## Why this must be multi-file

The unit under conversion only *uses* a type; the type is declared in a module
that is **not part of the conversion set**, and it is reached through a second,
**facade** module that re-exports it. A single-file case cannot express that:
with the declaring module in the same conversion set the type resolves and
everything converts.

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
both modules live under `include/`, which the helper adds to the pipeline's
`--include-dir`, so they stay **visible** to `use` resolution while being
**absent** from the conversion set.

## Files

| file | converted? | role |
| --- | --- | --- |
| `include/trf_decl.f90` | no (visible, not converted) | **declares** `box_t` (bindings `put` (generic) / `get_value`) |
| `include/trf_facade.f90` | no (visible, not converted) | **facade**: `use trf_decl, only: box_t` + `public :: box_t` — re-exports the type |
| `trf_use.f90` | **yes** (`f2c_convert.txt`) | the consumer — `use trf_facade, only: box_t`, then `call b%put(...)` / `b%get_value()` |
| `trf_driver.f90` | no | Fortran entry point + self-check |

## Root cause

`ExprTypeResolutionPass` learns a USE'd name from the module **named on the USE
line** — here `trf_facade`. That module does not *declare* `box_t`; it
`use`s it from `trf_decl` and re-exports the name. When that module is absent
from the conversion set it contributes nothing to the scoped symbol table, so
the declaration of `box_t` never enters the conversion's symbol scope and the
type of `b` stays unknown. A plain component read (`o%value`) still ends up
typed, but a **type-bound** reference does not: resolving it requires the
type's bindings, and with the declaration absent the member lookup is left with
`cpp_type=None`. The pre-lowering HIR gate rejects untyped nodes (H008), the
generator refuses the unit, and no `.cpp` is emitted.

## Discriminating axis (measured, `scripts_v2/run_pipeline.py`)

The modules are always reachable (they are on the include path); the only
variable is **which module the USE line names** and whether it is a conversion
**input**.

| consumer's USE / call form | conversion input | result |
| --- | --- | --- |
| `use trf_facade, only: box_t` + `call b%put(...)` | `trf_use.f90` only | **H008**, no `.cpp` |
| `use trf_decl, only: box_t` + `call b%put(...)` | `trf_use.f90` only | **0 errors**, `.cpp` |
| `use trf_facade, only: box_t` + `call b%put_real(...)` (non-generic) | `trf_use.f90` only | **H008**, no `.cpp` |
| `use trf_facade, only: box_t` + `o%value = 2.5` (component access) | `trf_use.f90` only | **0 errors**, `.cpp` |
| `use trf_facade, only: box_t` + `call b%put(...)` | `trf_use.f90` + `trf_decl.f90` | **0 errors**, `.cpp` |
| `use trf_facade, only: box_t` + `call b%put(...)` | `trf_use.f90` + `trf_facade.f90` | **0 errors**, `.cpp` |

Row 2 is the localisation: it is the **facade**, not "an unconverted module",
that breaks resolution — naming the module that actually declares the type
converts cleanly even though it is equally absent from the conversion set.
Row 3 shows the trigger is **type-bound at all** (the generic-binding axis of
`gap_generic_binding_absent_module_type` is *not* required here, so this is not
a duplicate of it). Row 4 shows a plain component access on the very same type
converts. Rows 5–6 show that bringing either module into the conversion set
fixes it; they cannot be committed as a test because a converted producer
closure is forbidden by the layering (see `f2c_convert.txt`), which is why the
test stays consumer-only.

Sibling coverage: `gap_generic_binding_absent_module_type` (`jf_test_17`) is
the case where the consumer names the **declaring** module directly and the
reference is a **generic** binding; `gap_absent_module_derived_type_member` is
the plain-component-access case. This case adds the **re-export facade** axis
that production stem `jf_test_19` hits.

## Expected

* Fortran: compiles and runs on all suite configs, prints `value = 2.5000`,
  `trf PASS`, exit 0, empty stderr.
* alforce: `CPP_BUILD_FAIL` — `trf_use.cpp` is never produced, so
  `f2c_gap_type_bound_call_on_reexported_type_cpp` has no translation unit.
