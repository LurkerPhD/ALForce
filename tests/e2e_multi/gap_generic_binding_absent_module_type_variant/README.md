# gap_generic_binding_absent_module_type_variant

**Failure**: `F2C_FAIL` — `error[H008]: unit 'VGA_USE' contains an untyped
expression (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None`, and no
`.cpp` is produced.

**Source**: `benchmarks/016-json-fortran/json-fortran/`
* `test/jf_test_17.F90` — the failing stem (`call json%print(p, ...)` is a
  GENERIC type-bound reference on a type declared in an absent module).
* `src/json_value_module.F90` — declares `json_core` and its generics.

## Why this variant exists

It is the same gap as `gap_generic_binding_absent_module_type`, but the generic
`accum` names THREE specifics that differ in **arity AND dummy form**:

| specific | dummies (after the passed object) |
| --- | --- |
| `add_vals` | `REAL(8) :: a(:)` (assumed-shape → ABI descriptor) + `INTEGER :: n` |
| `add_one`  | `INTEGER :: k` (one scalar; different arity) |
| `add_txt`  | `CHARACTER(*) :: s` (+ hidden length slot) |

The base test's `put` has two specifics that differ only in SCALAR kind
(`put_real` / `put_int`), so its three call sites exercise neither an array
descriptor nor a hidden CHARACTER length. This variant adds that axis: each
dispatched call must carry the right ABI (a rank-1 descriptor for `add_vals`, a
length slot for `add_txt`, one scalar for `add_one`), so it verifies the native
dummies were resolved to their REAL types, not merely that some specific was
selected.

Its sibling `gap_generic_binding_absent_module_type_splitdim_variant` is the
one that catches the "resolve the dummies without populating the symbol table"
shallow fix; this variant is caught by that fix too but does not by itself
separate it from the base test.

Measured (`scripts_v2/test.py run <name>`; each row is the ONLY change to the
tree relative to the fix's parent):

| tree | base test | **variant** |
| --- | --- | --- |
| unmodified (no fix) | CPP_BUILD_FAIL | **CPP_BUILD_FAIL** |
| H008 exemption for `HirMemberAccess` (proxy A) | CPP_BUILD_FAIL | **CPP_BUILD_FAIL** |
| `select_generic_target` "first specific" fallback (proxy B) | DIFF | **CPP_BUILD_FAIL** |
| root fix (`SymbolCollectorPass` + `ParamTypeResolutionPass` in the native derivation chain) | PASS | **PASS** |

## Why this must be multi-file

The unit under conversion only *uses* a type; the type is declared in a module
that is **not part of the conversion set** — the mandatory intermediate state of
the EDD layering (`scripts_v2/edd/dependency.py::producer_ready`). The module
lives under `include/`, which the helper adds to the pipeline's `--include-dir`,
so it stays **visible** to `use` resolution while being **absent** from the
conversion set — the same shape as json-fortran's `src/` tree.

## Files

| file | converted? | role |
| --- | --- | --- |
| `include/vga_mod.f90` | no (visible, not converted) | declares `acc_t`; `accum` is a GENERIC binding over three specifics |
| `vga_use.f90` | **yes** (`f2c_convert.txt`) | the consumer — three `a%accum(...)` calls reaching three specifics |
| `vga_driver.f90` | no | Fortran entry point + self-check |

## Expected

* Fortran: compiles and runs on all suite configs, prints `sum = 16.0`,
  `last = 6`, `vga PASS`, exit 0.
* alforce: the consumer converts; the mixed Fortran+C++ build links and runs,
  output byte-identical to the Fortran reference.
