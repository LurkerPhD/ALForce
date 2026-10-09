# gap_absent_module_derived_type_member

**Failure**: `F2C_FAIL` — `error[H008]: unit 'DTM_USE' contains an untyped
expression (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None`, and no
`.cpp` is produced.

**Source**: `benchmarks/016-json-fortran/json-fortran/`
* `test/jf_test_15.F90` — the failing stem (`json%initialize(...)`,
  `json%get(...)`, `json%check_for_errors(...)`, `file1%move(file2)`, …)
* `src/json_value_module.F90` — declares `json_core` / `json_value`
* `src/json_file_module.F90` — declares `json_file`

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
uses is *always* still Fortran — and, more than that, it is not in this
conversion run's input file list at all.

## Files

| file | converted? | role |
| --- | --- | --- |
| `dtm_mod.f90` | no (left Fortran) | declares `cell_t` and its type-bound bindings |
| `dtm_use.f90` | **yes** (`f2c_convert.txt`) | the consumer — member accesses on `cell_t` |
| `dtm_driver.f90` | no | Fortran entry point + self-check |

## Root cause

`ExprTypeResolutionPass` resolves a designator's type by looking the name up in
the scoped symbol table. When the declaring module is absent from the conversion
set, no scope ever contributed `cell_t`, so the type of `c` is unknown and
**every** member access on it (`c%add_amount`, `c%amount`, `c%scaled_weight`)
is left with `cpp_type=None`. The pre-lowering HIR gate rejects untyped nodes
`(C4/H008)`, the generator refuses the unit, and no `.cpp` is emitted.

This is a distinct H008 cause from the ones already covered by
`gap_host_scope_shadowed_by_module_scope`, `gap_generic_binding_intrinsic_actual`,
`gap_kind_conditional_branch_generic_dispatch` and
`gap_intrinsic_char_actual`: those are *the declaration is present but
resolved wrongly*. Here **the declaration is not present at all**.

## Discriminating axis (measured, `scripts_v2/run_pipeline.py`)

| conversion set | result |
| --- | --- |
| `dtm_use.f90` **alone** | **H008 ×N**, no `.cpp` |
| `dtm_use.f90` + `dtm_mod.f90` | **0 errors**, `dtm_use.cpp` produced |
| `dtm_mod.f90` alone | 0 errors |
| a unit that only calls a plain USE'd module *procedure* and touches a module *variable* (no derived type), module absent | **0 errors** |
| a unit that reads plain derived-type *components* (`p%x`), module absent | **H008**, no `.cpp` |

The last two rows are the localisation: it is not "module use with an absent
module" that fails (procedures and module variables convert fine), it is
specifically **member access on a derived type whose declaring module is
absent from the conversion set** — the type-bound bindings are one instance of
that, plain component reads are another.

## Expected

* Fortran: compiles and runs on all 4 configs, prints `amount = 7`,
  `weight = 5.0000`, `dtm PASS`, exit 0, empty stderr.
* alforce: `CPP_BUILD_FAIL` — `dtm_use.cpp` is never produced, so
  `f2c_gap_absent_module_derived_type_member_cpp` has no translation unit.
