# gap_proc_name_if_only - procedure-colliding local used only in IF conditions

Cross-file name-collision gap extracted from `benchmarks/NASTRAN-95`:

- `mds/dbmmgr.f` declares `INTEGER CASE / 4HCASE /` - a local variable with a
  Hollerith DATA value - and uses it only in `IF (NAME .EQ. CASE)` conditions.
- `mis/case.f` defines `SUBROUTINE CASE`, so `CASE` is a procedure name
  project-wide.

## Why multi-file

The failure only appears when both units are converted together.  With
`SUBROUTINE CASE` present, `global_symbols.is_procedure('case')` is true, and
the lowering declaration guard (`is_procedure(vname) and not used_as_variable`)
skips the local `CASE` declaration.  `used_as_variable` stays false because the
usage annotation (`collect_hir_var_names`) never recurses into
`HirIf.condition` - `CASE` appears only in IF conditions and is never assigned.
The reference `case_` is still emitted, so the generated `usecase.cpp` fails to
compile: `'case_' was not declared in this scope`.

A variable of the same name used in an *assignment* (as in
`gap_cross_file_var`) is collected by `collect_hir_var_names` and therefore
keeps its declaration - this test's discriminator is the IF-condition-only
usage.

## Files

| file           | role                                              |
|----------------|---------------------------------------------------|
| `case.f`       | `SUBROUTINE CASE` (the colliding procedure name)  |
| `usecase.f`    | local `INTEGER CASE / 4HCASE /`, IF-only usage    |
| `driver.f`     | Fortran main calling USECASE (stays Fortran)      |
| `f2c_convert.txt` | lists `case.f` + `usecase.f` for conversion    |

Expected: Fortran PASS (prints `NO MATCH` / `MATCH`), C++ build FAIL
(`case_` not declared).
