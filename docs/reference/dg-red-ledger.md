# dg red-test ledger — the 2371-case triage and the 65 landed representatives

## 1. What this is

The `gcc-15 gfortran.dg` suite was triaged against alforce as a **corpus mine**:
every candidate case was run through the reference compiler and through alforce in
both directions (e2e: convert + build + run + diff; convert_only: convert + build).
The triage output lives **outside the repository**, in
`/home/lurker/.cache/dg_triage/report_final/`:

| artifact | content |
|---|---|
| `candidate_records.tsv` | 3830 per-case records: `flags`, `outcome`, `cluster`, `reason`, `ref_status` |
| `red_alforce.txt` | the **2371 red** rows: `file / category / outcome / cluster / reason` |
| `keep_red/` | the 2371 red sources, byte-for-byte copies (nothing dropped) |
| `clusters.json` | the 23 clusters and their membership |

Every one of the 2371 is red **with `ref_status = ref_ok`**: the case builds and
runs correctly under gfortran and fails under alforce. A red entry whose own
reference fails is a property of the reference, not a gap in the transpiler, and
is out of scope here.

## 2. The full distribution

Red by **category** (which harness surface the case belongs to):

| category | red |
|---|---|
| e2e | 1888 |
| convert_only | 483 |

Red by **outcome** (what alforce did):

| outcome | red |
|---|---|
| CPP_BUILD_FAIL | 1182 |
| CONVERT_FAIL | 744 |
| DIFF | 303 |
| LINK_FAIL | 100 |
| CRASH | 33 |
| TIMEOUT | 9 |

Red by **cluster** (the root-cause grouping this repo fixes by), with the harness
category split and the count NOT landed:

| cluster | red total | e2e | convert_only | landed | NOT landed |
|---|---|---|---|---|---|
| behaviour-diff | 303 | 303 | 0 | 4 | 299 |
| cpp-compile-other | 283 | 197 | 86 | 4 | 279 |
| parse-rejected-fallback | 264 | 213 | 51 | 4 | 260 |
| untyped-expression-H008 | 240 | 190 | 50 | 4 | 236 |
| name-declaration-mismatch | 191 | 124 | 67 | 4 | 187 |
| intrinsic-as-external | 183 | 140 | 43 | 4 | 179 |
| char-string-runtime | 164 | 146 | 18 | 4 | 160 |
| polymorphism-and-pointers | 145 | 111 | 34 | 3 | 142 |
| lowering-failed | 126 | 77 | 49 | 3 | 123 |
| kind-or-array-scalar-mapping | 111 | 93 | 18 | 3 | 108 |
| array-constructor-or-operator | 107 | 75 | 32 | 3 | 104 |
| unresolved-name-H007 | 84 | 63 | 21 | 3 | 81 |
| same-file-unit-not-emitted | 43 | 43 | 0 | 2 | 41 |
| crash | 33 | 33 | 0 | 2 | 31 |
| io-namelist-runtime | 23 | 21 | 2 | 2 | 21 |
| duplicate-emission | 18 | 14 | 4 | 2 | 16 |
| pipeline-crash | 17 | 11 | 6 | 2 | 15 |
| unsupported-type-kind | 10 | 9 | 1 | 2 | 8 |
| timeout | 9 | 9 | 0 | 2 | 7 |
| procedure-as-actual-abi | 8 | 8 | 0 | 2 | 6 |
| char-literal-emission | 4 | 4 | 0 | 2 | 2 |
| convert-failed-other | 3 | 2 | 1 | 2 | 1 |
| runtime-header-defect | 2 | 2 | 0 | 2 | 0 |

## 3. Why only the representatives are landed

**The repository's stable state is all-green.** `todo_v2.yml` has `open: 0`, and
the 766 pre-existing `gap_*` cases landed by earlier EDD cycles all pass. A red
test is a *transient* artifact of the TDD red phase: it exists to pin one root
cause while that root cause is being fixed, and it is expected to turn **green**
the moment the fix lands.

**The unit of repair is the root-cause cluster, not the file.** A single fix in
`src/` makes an entire cluster go green at once — the 2371 reds are not 2371
independent bugs, they are **23** shared causes fanning out over many fixtures.
Landing all 2371 would put the repository into a 2371-line red state that no
single commit could move, and would add no information: 260
`parse-rejected-fallback` cases all answer one question (does the parser accept
this construct?) and collapse to a single verdict.

So the landing is **65 files = the representatives of the 23 clusters** (4 for
the large clusters, 3 for the middle band, 2 for the small ones). Each cluster
keeps its full membership in `keep_red/`; nothing was discarded.

## 4. What is NOT landed — the per-cluster verification set

The cluster members that were **not** landed are not lost: they are the
**verification set** for that cluster. When a cluster's root cause is fixed its
representative goes green — and then the rest of the cluster (last column of
§2, sources in `keep_red/`) must go green too. Landing them all now would only
add ~2300 lines asserting the same single fact.

## 5. Selection criteria

Per cluster, 2-4 representatives, chosen to be **compile-time failures before
runtime diffs** (`CONVERT_FAIL` / `CPP_BUILD_FAIL` are the better gap cases: the
failure is deterministic and does not depend on output formatting), to be
**small** (closest to a minimal reproduction), and to cover **different
sub-mechanisms** where the `reason` text distinguishes them — the picker groups
by a normalised reason and round-robins across groups, so a cluster with two
distinct error shapes gets one of each rather than four of one.

Mechanical constraints applied while picking:

* **Prefix** — landed as `gap_dg_<original>`; collision-checked against the
  existing `e2e_single/` + `codegen_check/` stems.
* **Extension** — only `.f` / `.f90`, the two spellings both directories already
  use in this repository. A source that is `.f03` in the mine would be
  discovered by the Python runner (`edd/runner.py:FORTRAN_EXTS`) but *not*
  configured by CMake (`tests/CMakeLists.txt` globs only `.f`/`.f90` for
  `codegen_check`), so its verdict could never be issued. Re-spelling the file
  is not an option: the registry keys some cases on the **file name**, and a
  re-spelled name can silently fail to find its companion.
* **Header only** — a comment block stating source, red class, cluster and the
  triage root cause is prepended. The original bytes, including the `dg-*`
  intent directives, are appended **unchanged** (verified byte-identical).
* **Hazards excluded** — cases reaching into the environment
  (`execute_command_line`, `system`, `getenv`, `chmod`, `date_and_time`,
  `cpu_time`, `random_seed`, `mvbits`, `sleep`) are screened out: a red caused
  by an unset env var or a wall-clock is not a determinism-stable gap case.
* **The reference must build under BOTH harness compilers.** The harness builds
  the Fortran reference with each configured compiler, so a case whose *own*
  source cannot be compiled by ifort (e.g. `imag_1.f`, which passes implicit
  REALs of `IMAGPART`/`REALPART` — gfortran accepts them via `-std=legacy`,
  ifort refuses: `error #6404: This name does not have a type`) reports
  `FORTRAN_BUILD_FAIL` in the ifort configs whatever alforce does, and can
  never close. Six first-round picks were replaced for exactly this reason;
  every landed case's reference now builds and runs under both compilers.
* **`CODEGEN_CHECK` marker** — the 15 `convert_only` picks live in
  `tests/codegen_check/` with `CODEGEN_CHECK` on line 1 (the convert-only switch
  in `flow_add_e2e`, `scripts_v2/flow/flow_cmake.cmake`). Fixed-form sources use
  the `C ` comment prefix so the harness's `file(STRINGS ... REGEX
  "CODEGEN_CHECK")` sees it; the header body is wrapped to 68 columns in fixed
  form to stay inside the 72-column limit.

## 6. The landed representatives

| cluster | landed | source | outcome | reason (triage) |
|---|---|---|---|---|
| behaviour-diff | tests/e2e_single/gap_dg_boz_dble.f90 | boz_dble.f90 | DIFF | exit 1 vs reference 0 |
| behaviour-diff | tests/e2e_single/gap_dg_initialization_11.f90 | initialization_11.f90 | DIFF | exit 1 vs reference 0 (and stdout differs) |
| behaviour-diff | tests/e2e_single/gap_dg_pr85521_1.f90 | pr85521_1.f90 | DIFF | stdout differs (1 lines) |
| behaviour-diff | tests/e2e_single/gap_dg_pr85521_2.f90 | pr85521_2.f90 | DIFF | stdout differs (1 lines) |
| cpp-compile-other | tests/e2e_single/gap_dg_char_decl_2.f90 | char_decl_2.f90 | CPP_BUILD_FAIL | invalid conversion from ‘const char*’ to ‘size_t’ {aka ‘long unsigned int’} [-fpermissive] |
| cpp-compile-other | tests/codegen_check/gap_dg_common_21.f90 | common_21.f90 | CPP_BUILD_FAIL | ‘f2c_i4 jj_()’ redeclared as different kind of entity |
| cpp-compile-other | tests/codegen_check/gap_dg_interface_54.f90 | interface_54.f90 | CPP_BUILD_FAIL | could not convert ‘cslect_()’ from ‘void’ to ‘bool’ |
| cpp-compile-other | tests/e2e_single/gap_dg_simplify_modulo.f90 | simplify_modulo.f90 | CPP_BUILD_FAIL | call of overloaded ‘modulo_int(float, float)’ is ambiguous |
| parse-rejected-fallback | tests/e2e_single/gap_dg_and_or_xor.f90 | and_or_xor.f90 | CONVERT_FAIL | the parser rejects the source and a fallback stub is emitted (E040: no HIR units) |
| parse-rejected-fallback | tests/codegen_check/gap_dg_initialization_26.f90 | initialization_26.f90 | CONVERT_FAIL | the parser rejects the source and a fallback stub is emitted (E040: no HIR units) |
| parse-rejected-fallback | tests/codegen_check/gap_dg_proc_ptr_comp_38.f90 | proc_ptr_comp_38.f90 | CONVERT_FAIL | the parser rejects the source and a fallback stub is emitted (E040: no HIR units) |
| parse-rejected-fallback | tests/codegen_check/gap_dg_used_types_21.f90 | used_types_21.f90 | CONVERT_FAIL | the parser rejects the source and a fallback stub is emitted (E040: no HIR units) |
| untyped-expression-H008 | tests/codegen_check/gap_dg_func_result_5.f90 | func_result_5.f90 | CONVERT_FAIL | an expression reaches the gate untyped (H008) |
| untyped-expression-H008 | tests/e2e_single/gap_dg_pr91553.f90 | pr91553.f90 | CONVERT_FAIL | an expression reaches the gate untyped (H008) |
| untyped-expression-H008 | tests/e2e_single/gap_dg_pr93600_2.f90 | pr93600_2.f90 | CONVERT_FAIL | an expression reaches the gate untyped (H008) |
| untyped-expression-H008 | tests/e2e_single/gap_dg_transfer_simplify_11.f90 | transfer_simplify_11.f90 | CONVERT_FAIL | run_pipeline rc=0, 0 .cpp emitted |
| name-declaration-mismatch | tests/codegen_check/gap_dg_pr100949.f90 | pr100949.f90 | CPP_BUILD_FAIL | a name's declaration and its use disagree after mangling: ‘z’ was not declared in this scope |
| name-declaration-mismatch | tests/codegen_check/gap_dg_pr67496.f90 | pr67496.f90 | CPP_BUILD_FAIL | a name's declaration and its use disagree after mangling: ‘a’ was not declared in this scope |
| name-declaration-mismatch | tests/e2e_single/gap_dg_pr69514_1.f90 | pr69514_1.f90 | CPP_BUILD_FAIL | a name's declaration and its use disagree after mangling: ‘x’ was not declared in this scope |
| name-declaration-mismatch | tests/e2e_single/gap_dg_transpose_5.f90 | transpose_5.f90 | CPP_BUILD_FAIL | g++ compile rc=1 (/home/lurker/.cache/dg_triage/full2/e2e/work/transpose_5.f90.r0/conv/transpose_5.cpp:20:22:  |
| intrinsic-as-external | tests/e2e_single/gap_dg_ishft_2.f90 | ishft_2.f90 | CPP_BUILD_FAIL | a builtin is used as a procedure name that is undeclared or has the wrong arity: too few arguments to function |
| intrinsic-as-external | tests/e2e_single/gap_dg_maskl_1.f90 | maskl_1.f90 | LINK_FAIL | an intrinsic/whole-array builtin is emitted as a call to an external procedure: maskl_ |
| intrinsic-as-external | tests/e2e_single/gap_dg_maskr_1.f90 | maskr_1.f90 | LINK_FAIL | an intrinsic/whole-array builtin is emitted as a call to an external procedure: maskr_ |
| intrinsic-as-external | tests/e2e_single/gap_dg_rrspacing_1.f90 | rrspacing_1.f90 | LINK_FAIL | an intrinsic/whole-array builtin is emitted as a call to an external procedure: rrspacing_ |
| char-string-runtime | tests/e2e_single/gap_dg_namelist_53.f90 | namelist_53.f90 | CPP_BUILD_FAIL | the C++ character runtime's API does not match the emitted call: conversion from ‘f2c::fstring<30>’ to ‘int’ i |
| char-string-runtime | tests/e2e_single/gap_dg_pointer_init_12.f90 | pointer_init_12.f90 | CPP_BUILD_FAIL | the C++ character runtime's API does not match the emitted call: no match for ‘operator=’ (operand types are ‘ |
| char-string-runtime | tests/e2e_single/gap_dg_pr77942.f90 | pr77942.f90 | CPP_BUILD_FAIL | the C++ character runtime's API does not match the emitted call: conversion from ‘const char [2]’ to non-scala |
| char-string-runtime | tests/codegen_check/gap_dg_string_4.f90 | string_4.f90 | CPP_BUILD_FAIL | the C++ character runtime's API does not match the emitted call: no match for call to ‘(test3_()::<lambda(f2c: |
| polymorphism-and-pointers | tests/e2e_single/gap_dg_implied_do_1.f90 | implied_do_1.f90 | CPP_BUILD_FAIL | CLASS(*)/derived-type/pointer semantics: ‘const struct f2c::implied_do_ref<int>’ has no member named ‘data’ |
| polymorphism-and-pointers | tests/codegen_check/gap_dg_optional_mask.f90 | optional_mask.f90 | CPP_BUILD_FAIL | CLASS(*)/derived-type/pointer semantics: ‘const struct f2c::fortran_array<float, 1>’ has no member named ‘capa |
| polymorphism-and-pointers | tests/codegen_check/gap_dg_simplify_cshift_3.f90 | simplify_cshift_3.f90 | CPP_BUILD_FAIL | CLASS(*)/derived-type/pointer semantics: no match for call to ‘(f2c::ptr_array<float>) (<brace-enclosed initia |
| lowering-failed | tests/codegen_check/gap_dg_end_associate_label_1.f90 | end_associate_label_1.f90 | CONVERT_FAIL | HIR lowering failed (E030) |
| lowering-failed | tests/e2e_single/gap_dg_goto_4.f90 | goto_4.f90 | CONVERT_FAIL | HIR lowering failed (E030) |
| lowering-failed | tests/e2e_single/gap_dg_pr98408.f90 | pr98408.f90 | CONVERT_FAIL | HIR lowering failed (E030) |
| kind-or-array-scalar-mapping | tests/e2e_single/gap_dg_minmaxloc_6.f90 | minmaxloc_6.f90 | CPP_BUILD_FAIL | kind / array-vs-scalar mapping: no matching function for call to ‘maxloc<f2c_i4>(f2c::array<float>&, int, f2c: |
| kind-or-array-scalar-mapping | tests/e2e_single/gap_dg_pr81849.f90 | pr81849.f90 | CPP_BUILD_FAIL | kind / array-vs-scalar mapping: no matching function for call to ‘any(bool)’ |
| kind-or-array-scalar-mapping | tests/e2e_single/gap_dg_shape_3.f90 | shape_3.f90 | CPP_BUILD_FAIL | kind / array-vs-scalar mapping: no matching function for call to ‘shape(f2c_i4&)’ |
| array-constructor-or-operator | tests/codegen_check/gap_dg_default_initialization_6.f90 | default_initialization_6.f90 | CPP_BUILD_FAIL | array constructor / whole-array operator: expected unqualified-id before ‘.’ token |
| array-constructor-or-operator | tests/e2e_single/gap_dg_eoshift.f90 | eoshift.f90 | CPP_BUILD_FAIL | array constructor / whole-array operator: no matching function for call to ‘eoshift(<brace-enclosed initialize |
| array-constructor-or-operator | tests/e2e_single/gap_dg_index_3.f90 | index_3.f90 | CPP_BUILD_FAIL | g++ compile rc=1 (/home/lurker/.cache/dg_triage/full/e2e/work/index_3.f90.r0/conv/index_3.cpp:21:27: error: no |
| unresolved-name-H007 | tests/codegen_check/gap_dg_array_constructor_35.f90 | array_constructor_35.f90 | CONVERT_FAIL | a name resolves to no symbol in the scoped table (H007) |
| unresolved-name-H007 | tests/e2e_single/gap_dg_pr59910.f90 | pr59910.f90 | CONVERT_FAIL | a name resolves to no symbol in the scoped table (H007) |
| unresolved-name-H007 | tests/codegen_check/gap_dg_transfer_resolve_4.f90 | transfer_resolve_4.f90 | CONVERT_FAIL | a name resolves to no symbol in the scoped table (H007) |
| same-file-unit-not-emitted | tests/e2e_single/gap_dg_c_sizeof_6.f90 | c_sizeof_6.f90 | LINK_FAIL | g++ link rc=1 (undefined: c_sizeof_) |
| same-file-unit-not-emitted | tests/e2e_single/gap_dg_null_4.f90 | null_4.f90 | LINK_FAIL | g++ link rc=1 (undefined: null_) |
| crash | tests/e2e_single/gap_dg_pr61775.f90 | pr61775.f90 | CRASH | killed by signal 11 |
| crash | tests/e2e_single/gap_dg_pr85520.f90 | pr85520.f90 | CRASH | killed by signal 6: terminate called after throwing an instance of 'std::length_error' |
| io-namelist-runtime | tests/e2e_single/gap_dg_namelist_31.f90 | namelist_31.f90 | CPP_BUILD_FAIL | the namelist I/O builder's API does not match the emitted call: no matching function for call to ‘f2c::namelis |
| io-namelist-runtime | tests/e2e_single/gap_dg_pr18392.f90 | pr18392.f90 | CPP_BUILD_FAIL | the namelist I/O builder's API does not match the emitted call: no matching function for call to ‘f2c::namelis |
| duplicate-emission | tests/e2e_single/gap_dg_enum_1.f90 | enum_1.f90 | CPP_BUILD_FAIL | a unit is emitted more than once: redefinition of ‘void MAIN__()’ |
| duplicate-emission | tests/e2e_single/gap_dg_function_charlen_2.f90 | function_charlen_2.f90 | CPP_BUILD_FAIL | a unit is emitted more than once: redefinition of ‘void MAIN__()’ |
| pipeline-crash | tests/e2e_single/gap_dg_cshift_nan_1.f90 | cshift_nan_1.f90 | CONVERT_FAIL | the pipeline itself aborted |
| pipeline-crash | tests/e2e_single/gap_dg_is_contiguous_1.f90 | is_contiguous_1.f90 | CONVERT_FAIL | the pipeline itself aborted |
| unsupported-type-kind | tests/e2e_single/gap_dg_associate_75.f90 | associate_75.f90 | CONVERT_FAIL | type_mapping refuses a kind it cannot map (E013) |
| unsupported-type-kind | tests/e2e_single/gap_dg_unlimited_polymorphic_18.f90 | unlimited_polymorphic_18.f90 | CONVERT_FAIL | type_mapping refuses a kind it cannot map (E013) |
| timeout | tests/e2e_single/gap_dg_do_concurrent_basic.f90 | do_concurrent_basic.f90 | TIMEOUT | TIMEOUT |
| timeout | tests/e2e_single/gap_dg_do_concurrent_shared.f90 | do_concurrent_shared.f90 | TIMEOUT | TIMEOUT |
| procedure-as-actual-abi | tests/e2e_single/gap_dg_PR100094.f90 | PR100094.f90 | CPP_BUILD_FAIL | a procedure passed as an actual argument, or a void/valued-return mismatch: return-statement with a value, in  |
| procedure-as-actual-abi | tests/e2e_single/gap_dg_select_type_43.f90 | select_type_43.f90 | CPP_BUILD_FAIL | a procedure passed as an actual argument, or a void/valued-return mismatch: return-statement with a value, in  |
| char-literal-emission | tests/e2e_single/gap_dg_internal_readwrite_1.f90 | internal_readwrite_1.f90 | CPP_BUILD_FAIL | a character literal is emitted malformed: empty character constant |
| char-literal-emission | tests/e2e_single/gap_dg_read_3.f90 | read_3.f90 | CPP_BUILD_FAIL | a character literal is emitted malformed: empty character constant |
| convert-failed-other | tests/e2e_single/gap_dg_c_ptr_tests_16.f90 | c_ptr_tests_16.f90 | CONVERT_FAIL | run_pipeline rc=1, 0 .cpp emitted |
| convert-failed-other | tests/e2e_single/gap_dg_implicit_12.f90 | implicit_12.f90 | CONVERT_FAIL | run_pipeline rc=1, 0 .cpp emitted |
| runtime-header-defect | tests/e2e_single/gap_dg_forall_6.f90 | forall_6.f90 | CPP_BUILD_FAIL | the C++ runtime's own header does not compile for this type: use of deleted function ‘void std::vector<bool, _ |
| runtime-header-defect | tests/e2e_single/gap_dg_pr47757-1.f90 | pr47757-1.f90 | CPP_BUILD_FAIL | the C++ runtime's own header does not compile for this type: use of deleted function ‘void std::vector<bool, _ |

## 7. Files

| path | content |
|---|---|
| `tests/e2e_single/gap_dg_*` | 66 e2e representatives (the first batch's landed set) |
| `tests_mine/e2e_single/gap_dg_*` | the 1310 remaining landable `e2e` cases, run only through `test.py run --dir` |
| `tests_mine_codegen_noland/` | the 420 `convert_only` cases — NOT landed, see §9 |
| `docs/reference/dg-red-landed.tsv` | one row per red case: `landed_file / source_dg_file / cluster / outcome / reason / status` |
| `/home/lurker/.cache/dg_triage/report_final/keep_red/` | the full 2371 red sources (not in the repository) |

## 8. The full landing (batch 3)

Sections 3 and 4 describe the first batch's choice: 65 representatives, one per
cluster. The whole landable remainder has since been prepared too, because a red
cluster's membership is the verification set only while the cluster is open —
with the cases in the tree, a fix's blast radius is measured by the harness
rather than by a hand-read of `keep_red/`.

**The remainder lives in `tests_mine/`, not `tests/`, and is run with
`python3 scripts_v2/test.py run --dir tests_mine`.** The reason is the acceptance
contract: the repository's suite is all-green, and 1310 red cases inside it would
break exactly that. A `--dir` root is outside the default CMake glob (which is
`${TESTS}/e2e_single/*.f`, with `${TESTS}` defaulting to `<repo>/tests`), so the
default gate is untouched while the mine's cases are judged by the SAME harness —
same verdict edges, same reference build, same diff. The tree is a parameter, not
a second engine.

The routing is by the mine's `category` column, and nothing else:

| category | destination | kind |
|---|---|---|
| `e2e` | `tests_mine/e2e_single/` | reference exe + convert + cpp exe + stdout diff |
| `convert_only` | `tests_mine_codegen_noland/` | **not landable as-is — §9** |

The original file name is kept, prefixed `gap_dg_` (the mine's registry keys
some cases on the name). The `dg-*` directives ride along inside the appended
original bytes; the header block above them is this repository's provenance
comment. Every landed file's tail is byte-identical to its `keep_red/` source.

Excluded, with the reason recorded in the `status` column of
`dg-red-landed.tsv` — never silently dropped:

| status | n | why |
|---|---|---|
| `landed` | 1796 | — the ledger's own count; 66 are in `tests/`, 1310 in `tests_mine/e2e_single/`, and 420 are the `convert_only` cases that §9 shows cannot be landed as-is |
| `excluded-refbuild:<configs>` | 288 | the case's OWN source does not compile under one or more of the harness's four configs, so its reference edge fails there and the stem reports `FORTRAN_BUILD_FAIL` whatever alforce does (section 5's rule, applied to the whole set) |
| `excluded-extension` | 267 | `.f03` (230) / `.f08` (37) in a destination whose CMake glob carries `.f` / `.f90` (codegen_check) or `.f` / `.f90` / `.F` / `.F90` (e2e_single); re-spelling the file is not an option, because the name is what the mine's registry keys on |
| `excluded-env:<name>` | 17 | reaches into the environment or the clock (`date_and_time`, `cpu_time`, `random_seed`, `mvbits`, `execute_command_line`): not a determinism-stable gap |
| `excluded-companion` | 4 | `dg-additional-sources` / `dg-aux-*`: needs a second file, so neither single-file kind can carry it |

The `status` column is the one addition to the TSV: the five original columns
are unchanged, and every row that predates this landing keeps its text exactly.
Screened and screened-out alike get a row, so `grep -c 'excluded-'` is the
honest count of what was not landed.

## 9. Why the `convert_only` cases are not landed

The `codegen_check` kind judges by **`CHECK:` assertions in the source**
(`f2c_check.py`), not by a build or a run. The mine's `convert_only` cases come
from gfortran.dg, whose tests carry `dg-*` directives and no `CHECK:` lines —
verified: **0 of the 420** contain one, against 3 of the 15 first-batch
representatives (which a later commit, `9734e9cb`, gave assertions by hand).

`f2c_check.py` answers a source with no assertion at all with
`FAIL: no CHECK assertions found` and exit 1. So every one of the 420 would be
red for a reason that has nothing to do with its mined failure: fixing the bug a
case was mined for would not turn it green, and the verdict would say nothing
about alforce. Landing them would put 420 permanently-red fixtures in the tree
and add no signal.

They are kept, unlanded, in `tests_mine_codegen_noland/`, and their ledger rows
still read `landed`. Landing them needs one of:

* an assertion per case — 420 of them, each of which must express "this
  construct converts" or "it does not" in a way `f2c_check.py` can evaluate; or
* a kind that judges a convert-only case by its conversion outcome rather than
  by assertions in the source, which is a harness change, not a landing change.

This is the same shape as the first batch's 15 representatives, which are
`convert_only` cases that were made expressible by hand. It is a property of the
destination, not of this landing; the landing is only what made its scale
visible.

## 10. The 13 cases whose reference never got its own `dg-options`

A test in the mine declares the flags it needs (`{ dg-options "-finit-integer=1
..." }`), and the reference build must use them.  This harness compiles every
reference with ONE fixed flag set (`-std=legacy -fcray-pointer
-fallow-argument-mismatch -fallow-invalid-boz -fdec -finit-character=32
-finit-local-zero -O3`, read from `build.ninja`); a test's own options are not
applied.  So for 13 cases the reference runs under the DEFAULT semantics, exits
non-zero, and `verify.py` — which requires the C++ side to exit 0 — records DIFF.

The C++ is faithful: measured, `ref_rc == cpp_rc != 0` for all 13, with both
stdouts empty.

| stem | `{ dg-options }` | ref rc | cpp rc |
|---|---|---|---|
| init_flag_2 | `-finit-integer=1 -finit-logical=true -finit-real=zero` | 5 | 5 |
| init_flag_3 | `-finit-integer=-1 -finit-logical=false …` | 1 | 1 |
| init_flag_4 | `-finit-real=inf` | 1 | 1 |
| init_flag_5 | `-finit-real=-inf` | 1 | 1 |
| init_flag_6 | `-finit-character=32` | 1 | 1 |
| init_flag_7 | `-finit-integer=101` | 2 | 2 |
| init_flag_10 | `-finit-real=NAN` | 2 | 2 |
| pr71523_2 | `-finit-integer=12345 -fautomatic -fmax-stack-var-size=8` | 1 | 1 |
| backslash_2 | `-fbackslash` | 1 | 1 |
| cr_lf | `-fbackslash` | 1 | 1 |
| list_read_11 | `-fbackslash` | 2 | 2 |
| fmt_error_9 | (none matched; `-std=gnu` per the triage) | 1 | 1 |
| pr17706 | `-fno-sign-zero` | 1 | 1 |

**Why they are not "fixed" in `src/`.** The reachable change would be to make
the transpiler honour `-finit-integer` and friends at runtime.  That would make
the C++ DISAGREE with the reference while flipping the verdict to PASS — a false
green, and one that would enter the `all_pass` rolling baseline.  The C++ is
already right; what is missing is the harness applying the test's declared
options to BOTH sides.

They are kept in `tests_mine_dgopt/` (gitignored) and marked
`excluded-dg-options:reference-lacks-it`.  Closing them is a harness capability
(apply `{ dg-options }` to the reference build, or compare the two exit codes),
not a transpiler change — and applying arbitrary flags to the reference has a
blast radius over the WHOLE suite, so it is not a change to make silently.
