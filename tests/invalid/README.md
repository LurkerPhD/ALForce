# tests/invalid — cases gfortran itself declares unsupported or expected-to-fail

**Reference material only. Nothing in this directory is compiled or executed.**

## 1. What this is

Every `dg-do run` case in the gfortran testsuite is written to be run *somewhere*
and to pass *there*. Some of them say, in the test directives themselves, that
they do not hold on every target — they are skipped, they require a capability
the target may not have, or they are expected to fail. Those directives are
gfortran's own statement about its support for the construct in the file, so a
transpiler cannot be judged against them: a red here would record a property of
the test's guard, not a defect of the transpiler.

This directory is the **reference** half of a split. The other half — cases
whose only directive is a plain `dg-do run` and which therefore assert
behaviour unconditionally — is the **golden** half, staged outside the repo at
`/home/lurker/dg_golden/golden/`.

## 2. Why each file is here

A file is here when it carries at least one of these directives:

| directive | what it says | files |
|---|---|---|
| `dg-do run { ... }` | a **conditional** `dg-do`: the case is run only when the target/feature selector matches, so elsewhere gfortran itself declares it unrunnable | 57 |
| `dg-require-effective-target ...` | the case requires a target capability that may be absent | 46 |
| `dg-skip-if ...` | an explicit skip | 4 |
| `dg-xfail-if` / `dg-xfail-run-if` / `xfail` inside a dg selector | "expected to fail" | 8 |

The counts overlap — a file may declare more than one guard — so they do not sum:

```
57  dg-do run { ... }            (guarded)
46  dg-require-effective-target
 4  dg-skip-if
 8  xfail, in either position   (-> 7 of them inside a dg-do run guard,
                                    1 a dg-xfail-run-if directive)
---
   union after de-duplication: 102
```

Measured overlap (files declaring more than one reason):

```
dg-do-run-guarded + xfail                          4
dg-do-run-guarded + dg-require-effective-target    2
dg-do-run-guarded + dg-require-effective-target + xfail   3
dg-require-effective-target + dg-skip-if           1
```

The per-file directive that put each file here is in the table below; the same
list is machine-readable in `_reasons.tsv` (one row: `file<TAB>reason;reason`).

**One measured near-miss, recorded so the rule is not applied by keyword:** nine
files contain the string `xfail`, but only eight carry it as a directive.
`default_format_1.f90` says "Test XFAILed on Darwin because the system's
printf() lacks ..." in a *prose* comment while its directive is a plain
`dg-do run` — so it belongs to the golden half. Any keyword search for `xfail`
would have mis-sorted it.

## 3. These files are not built, and not run

Nothing in this directory participates in either gate, and that is a property of
the existing configuration rather than a promise:

* `tests/CMakeLists.txt` globs `e2e_single/`, `codegen_check/`,
  `codegen_check_multi/`, `runtime/`, `e2e_gen/` and the `e2e_multi/`
  subdirectories. It does not glob `tests/invalid/`, so no CMake target,
  no conversion and no ctest entry is created from this directory.
* `pytest.ini` sets `testpaths = tests/unit .github/skills`, so the Python
  suite does not collect this directory either.
* `scripts_v2/util/check_no_scratch_debris.py`'s rule set flags only `out`/`_out`/`ref`
  directories, build extensions, a Fortran source at the repo **root**, and an
  untracked ELF at the root. A Fortran fixture under `tests/` is legitimate
  project content by that rule.

**One consequence worth knowing before this directory is populated:**
`scripts_v2/edd/gitguard.py` treats **untracked** files under `tests/` as dirty
(`CRITICAL_PATHS = ['src/', 'tests/']`, and `git_dirty` is
`modified + untracked + deleted`). An EDD run started with `--fix` **aborts** on
a dirty critical path. So these files must be committed (or kept outside the
checkout until then) before a `--fix` cycle is started; a non-`--fix`
verification run only warns.

## 4. Provenance and licence

| | |
|---|---|
| upstream | `https://github.com/gcc-mirror/gcc` |
| branch | `releases/gcc-15` |
| path | `gcc/testsuite/gfortran.dg` |
| local clone | `/home/lurker/.claude/jobs/c7c0bdd2/tmp/gcc15_dg` (sparse checkout of that path) |
| staged subset | `/home/lurker/dg_golden/files/` (2078 files, md5-verified against the clone) |
| this directory | the 102 of those 2078 that declare a guard, copied byte-identically |

Files are copied with their upstream names unchanged and their contents
untouched; the copy was verified byte-for-byte (md5) against the staged subset.
The `! { dg-... }` directives at the top of each file are gfortran's own test
annotations and are part of the upstream text.

These are GCC testsuite files and are covered by the **GNU General Public
License** as part of GCC. They are reproduced here as a reference corpus of test
inputs. Their presence does not place this directory, or the rest of this
repository, under the GPL, but anyone redistributing them — in this repository
or in a derived work — should carry GCC's licence and attribution with them.
Recorded as a fact about the source, not as a claim that they may be
redistributed without conditions.

## 5. The files

| `ISO_Fortran_binding_13.f90` | `dg-do-run-guarded` |
| `PR19872.f` | `dg-do-run-guarded` |
| `advance_6.f90` | `dg-do-run-guarded` |
| `array_constructor_23.f` | `dg-require-effective-target` |
| `backspace_1.f` | `dg-do-run-guarded` |
| `backspace_2.f` | `dg-do-run-guarded` |
| `backspace_6.f` | `dg-do-run-guarded` |
| `backspace_7.f90` | `dg-do-run-guarded` |
| `bessel_7.f90` | `dg-do-run-guarded` |
| `block_6.f08` | `dg-do-run-guarded` |
| `boz_15.f90` | `dg-require-effective-target` |
| `chmod_1.f90` | `dg-do-run-guarded` |
| `chmod_2.f90` | `dg-do-run-guarded` |
| `comma.f` | `dg-do-run-guarded` |
| `complex_read.f90` | `dg-do-run-guarded` |
| `cshift_large_1.f90` | `dg-require-effective-target` |
| `date_and_time_4.f90` | `dg-require-effective-target` |
| `dec_math_5.f90` | `dg-require-effective-target` |
| `default_format_2.f90` | `dg-do-run-guarded`, `dg-require-effective-target` |
| `default_format_denormal_1.f90` | `dg-do-run-guarded` |
| `default_format_denormal_2.f90` | `dg-do-run-guarded`, `dg-require-effective-target` |
| `dtio_12.f90` | `dg-do-run-guarded` |
| `endfile.f90` | `dg-do-run-guarded` |
| `endfile_3.f90` | `dg-do-run-guarded` |
| `eoshift_large_1.f90` | `dg-require-effective-target` |
| `f2003_io_1.f03` | `dg-do-run-guarded` |
| `findloc_8.f90` | `dg-do-run-guarded` |
| `fmt_cache_1.f` | `dg-do-run-guarded` |
| `fmt_t_7.f` | `dg-do-run-guarded` |
| `ftell_3.f90` | `dg-do-run-guarded` |
| `gamma_4.f90` | `dg-require-effective-target` |
| `implicit_class_1.f90` | `dg-skip-if` |
| `inquire_10.f90` | `dg-do-run-guarded` |
| `inquire_5.f90` | `dg-do-run-guarded` |
| `internal_pack_2.f90` | `dg-require-effective-target` |
| `internal_pack_3.f90` | `dg-require-effective-target` |
| `intrinsic_pack_2.f90` | `dg-require-effective-target` |
| `intrinsic_pack_3.f90` | `dg-require-effective-target` |
| `intrinsic_spread_2.f90` | `dg-require-effective-target` |
| `intrinsic_spread_3.f90` | `dg-require-effective-target` |
| `intrinsic_unpack_2.f90` | `dg-require-effective-target` |
| `intrinsic_unpack_3.f90` | `dg-require-effective-target` |
| `io_real_boz_3.f90` | `dg-require-effective-target` |
| `large_integer_kind_1.f90` | `dg-require-effective-target` |
| `large_integer_kind_2.f90` | `dg-require-effective-target` |
| `large_real_kind_1.f90` | `dg-require-effective-target` |
| `large_real_kind_form_io_1.f90` | `dg-require-effective-target` |
| `large_real_kind_form_io_2.f90` | `dg-do-run-guarded`, `dg-require-effective-target` |
| `leadz_trailz_2.f90` | `dg-require-effective-target` |
| `list_directed_large.f90` | `dg-require-effective-target` |
| `list_read_6.f90` | `dg-do-run-guarded` |
| `namelist_23.f90` | `dg-do-run-guarded` |
| `namelist_41.f90` | `dg-do-run-guarded` |
| `namelist_42.f90` | `dg-do-run-guarded` |
| `namelist_66.f90` | `dg-do-run-guarded` |
| `namelist_89.f90` | `dg-do-run-guarded` |
| `namelist_utf8.f90` | `dg-do-run-guarded` |
| `nan_7.f90` | `dg-require-effective-target`, `dg-skip-if` |
| `nint_2.f90` | `dg-xfail` |
| `norm2_3.f90` | `dg-require-effective-target` |
| `open_errors.f90` | `dg-do-run-guarded` |
| `open_readonly_1.f90` | `dg-do-run-guarded` |
| `overwrite_1.f` | `dg-do-run-guarded` |
| `pr120158.f90` | `dg-do-run-guarded` |
| `pr35944-2.f90` | `dg-require-effective-target` |
| `pr47757-2.f90` | `dg-do-run-guarded` |
| `pr47757-3.f90` | `dg-do-run-guarded` |
| `pr47878.f90` | `dg-do-run-guarded` |
| `pr98076.f90` | `dg-require-effective-target` |
| `promotion_3.f90` | `dg-require-effective-target` |
| `promotion_4.f90` | `dg-require-effective-target` |
| `random_3.f90` | `dg-require-effective-target` |
| `read_comma.f` | `dg-do-run-guarded` |
| `read_eof_1.f90` | `dg-do-run-guarded` |
| `read_eof_3.f90` | `dg-do-run-guarded` |
| `real4-10-real8-10.f90` | `dg-do-run-guarded` |
| `real4-10-real8-16.f90` | `dg-do-run-guarded`, `dg-require-effective-target` |
| `real4-10.f90` | `dg-do-run-guarded` |
| `real4-16-real8-10.f90` | `dg-do-run-guarded`, `dg-require-effective-target` |
| `real4-16-real8-16.f90` | `dg-require-effective-target` |
| `real4-16.f90` | `dg-require-effective-target` |
| `real8-10.f90` | `dg-do-run-guarded` |
| `real8-16.f90` | `dg-require-effective-target` |
| `record_marker_2.f` | `dg-do-run-guarded` |
| `selected_logical_kind_3.f90` | `dg-require-effective-target` |
| `shape_9.f90` | `dg-require-effective-target` |
| `stat_1.f90` | `dg-skip-if` |
| `stat_2.f90` | `dg-skip-if` |
| `static_linking_1.f` | `dg-require-effective-target` |
| `streamio_15.f90` | `dg-do-run-guarded` |
| `transpose_reshape_r10.f90` | `dg-require-effective-target` |
| `unf_io_convert_3.f90` | `dg-require-effective-target` |
| `unformatted_recl_1.f90` | `dg-do-run-guarded` |
| `unformatted_subrecord_1.f90` | `dg-do-run-guarded` |
| `unsigned_21.f90` | `dg-require-effective-target` |
| `unsigned_21_be.f90` | `dg-require-effective-target` |
| `unsigned_44.f90` | `dg-require-effective-target` |
| `unsigned_write.f90` | `dg-require-effective-target` |
| `vector_subscript_3.f90` | `dg-do-run-guarded` |
| `widechar_IO_3.f90` | `dg-do-run-guarded` |
| `write_back.f` | `dg-do-run-guarded` |
| `write_rewind_1.f` | `dg-do-run-guarded` |
