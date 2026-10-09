# gap_generic_binding_absent_module_type_splitdim_variant

**Failure**: `F2C_FAIL` — `error[H008]: unit 'SDM_USE' contains an untyped
expression (HirMemberAccess)`, and no `.cpp` is produced.

**Source**: `benchmarks/016-json-fortran/json-fortran/test/jf_test_17.F90` (a
GENERIC type-bound reference on a type declared in a module absent from the
conversion set).

## Why this variant exists — the discriminating axis

The generic `feed` names two specifics of **equal arity** whose non-object
dummies have the **same element type** (`REAL(8)`), differing only in **rank**:

| specific | dummies (after the passed object) |
| --- | --- |
| `take_arr` | `REAL(8) :: a` + separate `dimension a(4)` (rank 1) + `INTEGER n` |
| `take_scalar` | `REAL(8) :: x` (rank 0) + `INTEGER n` |

The array dummy is written in the **F77 split form**: the `dimension a(4)`
statement is separate from the type line. The array-ness therefore lives on
the **symbol table** (`SymbolCollectorPass`), not on the type declaration line
that `HirDeclaration.variables[i]` carries.

That is what makes this case a *discriminating* variant rather than a copy:
a shallow fix that runs the param resolver on the derivation context **without
first populating `global_symbols`** types the rank-1 dummy as a scalar
`f2c_r8`; the scalar actual `2.5d0` then "matches" `take_arr`, the reference is
emitted as a rank-1 array call, and — because the wrong specific gives the
reference a type — the H008 gate passes and a **wrong call is silently
produced**. gfortran runs `take_scalar` for this source.

Measured (`scripts_v2/test.py run <name>`; each row is the ONLY change to the
tree relative to the fix's parent):

| tree | base | generic variant | **splitdim variant** |
| --- | --- | --- | --- |
| no fix | FAIL (CPP_BUILD) | FAIL (CPP_BUILD) | FAIL (CPP_BUILD) |
| param resolver added, `global_symbols` NOT populated (shallow) | PASS | PASS | **DIFF** |
| dependency-satisfying prefix (`SymbolCollectorPass` + param resolver) | PASS | PASS | **PASS** |

## Why this must be multi-file

The unit under conversion only *uses* a type; the type is declared in a module
that is **not part of the conversion set** — the mandatory intermediate state
of the EDD layering (`scripts_v2/edd/dependency.py::producer_ready`). The module
lives under `include/` (on the pipeline's `--include-dir`) but is not a
conversion input.

## Files

| file | converted? | role |
| --- | --- | --- |
| `include/sdm_mod.f90` | no (visible, not converted) | declares `bag_t`; `feed` is generic over a rank-1 and a rank-0 specific |
| `sdm_use.f90` | **yes** (`f2c_convert.txt`) | the consumer — one scalar `b%feed(...)` call |
| `sdm_driver.f90` | no | Fortran entry point + self-check |

## Expected

* Fortran: compiles and runs on all suite configs, prints `total = 17.5`,
  `sdm PASS`, exit 0.
* alforce: the consumer converts, dispatches the scalar actual to
  `take_scalar` (gfortran's choice), and the mixed build's output is
  byte-identical to the Fortran reference.
