# Standard-surface inventory — the Fortran feature surface for an alforce sweep

**What this file is.** A candidate list of Fortran features that a systematic
"does alforce support this?" sweep should probe, with the evidence pointer for
each. **What it is not:** a claim about what alforce supports or does not
support. Nothing here was obtained by running a probe; every coverage verdict
is a *keyword or filename* observation, so a row marked `low` means "something
in `tests/` mentions it", not "alforce implements it correctly". The
machine-readable companion is `standard-surface-inventory.tsv` (886 rows).

The last 25 defects fixed in this project were ~20 semantic (argument passing
and ABI descriptor association, allocation + allocation status, pointer /
allocatable association, defined assignment and defined operators, I/O
specifier semantics and internal I/O, FORMAT interpretation, character length
semantics, whole-array and section semantics, finalization). That is why the
list is not syntax-only: it carries a deliberate `semantics` category
(151 rows) alongside the standard's productions.

## Sources used

| Source | Path (KB / repo) | What it contributed |
|---|---|---|
| Fortran 2018 grammar as used by Flang | KB `刀盾` → `compiler-source/../flang-docs/f2018-grammar.md` | The full R-rule set: **481** productions across clauses 6–15, parsed out of the document (chapter is the first digit of the rule number) |
| gfortran parser | KB `刀盾` → `compiler-source/gfortran/{match,primary,arith,st,data,trans-common}.cc` | The **only** place a rule number is tied to a gfortran routine. Whole-file grep found exactly **3** annotated rules: `F03:R455` derived-type-spec (`match.cc:2421`), `F03:R401` type-spec (`match.cc:2501`), `F2018:R874` common-block-object (`match.cc:6391`). Plus an uncited set of rule numbers appearing in comments: R626, R755, R838, R840–R841, R849–R850, R855–R857, R901, R927, R930, R1150, R1160–R1162 |
| Standard intrinsic procedures (categorised) | KB `刀盾` → `flang-docs/Intrinsics.md` | The standard (2018) intrinsic **function** names, plus the intrinsic **subroutines** (MVBITS, CPU_TIME, the ATOMICS, the CO_* collectives, …) |
| Fortran feature history | KB `刀盾` → `flang-docs/FortranFeatureHistory.md` | The `first_std` attribution: which feature appeared in FORTRAN 77 / F90 / F95 / F2003 / F2008 / F2018. This is the *only* source I had for feature-to-version, and it is a prose list, not the standard |
| Intrinsic modules | KB `刀盾` → `gfortran-manual/02-内建函数与类型.md` §9 | The five intrinsic modules (ISO_C_BINDING, ISO_FORTRAN_ENV, IEEE_ARITHMETIC, IEEE_EXCEPTIONS, IEEE_FEATURES) |
| Intrinsic name → runtime table | repo `src/intrinsics.py` | `FORTRAN_INTRINSIC_TO_C` (221 keys) plus `ARRAY_VALUED_INTRINSICS`, `INTEGER_RETURNING_INTRINSICS`, `ARRAY_TRANSFORM_INTRINSICS`. "Mapped" in this inventory means "a key of that dict" |
| Existing cases | repo `tests/` (≈1576 files directly under `tests/e2e_single/` and 310 multi-file directories under `tests/e2e_multi/`; ≈2670 Fortran sources in all) | Coverage verdicts, by filename token and by keyword presence. **The count is a snapshot: the tree is being edited concurrently and moved between two reads during this scan** |
| The corpora | repo `benchmark/{012-NASTRAN-95, 013-MYSTRAN, 014-lapack, 015-wannier90, 016-json-fortran, 017-toml-f, 018-arpack-ng, 020-test-drive}` | "used by a corpus" verdicts (see the corpus table below), and the priority axis |

Every corpus's `f2c_state.json` was read for the conversion state only:
**build/nastran 1831 PASS, build/mystran 1964 PASS, build/lapack 6794 PASS,
build/jsonfortran 59 PASS, build/arpackng 99 PASS, build/tomlof 49 PASS,
build/wannier90 39 PASS, build/test_drive 5 PASS — no stem in a non-PASS state.**
So *no conversion failure can be used to raise a row's priority*; priority is
driven entirely by corpus-source keyword presence and the absence of a test.

## Method

1. **Grammar.** `f2018-grammar.md` was parsed (line-anchored `R\d{3,4}`
   followed by continuation lines, terminated by a blank line). This yields 481
   rules; the distribution is in the table below. For each rule a *primary
   keyword* was derived from the first distinctive uppercase terminal in the
   production body (falling back to the rule-name head when the body has no
   uppercase terminal, e.g. `component-initialization`).
2. **Dedupe.** For each row, coverage was looked for by *reading*, in three
   forms, and the form is recorded in `covered_by`:
   - a test filename containing a distinctive token of the rule name
     (`name-match`, e.g. `R1159 continue-stmt` → `assign_stmt_1.f`) — weak;
   - a test file containing the primary keyword as a whole word (`keyword:`);
   - nothing.
   For intrinsics, coverage is "is it a key of `FORTRAN_INTRINSIC_TO_C`", and
   separately whether the name appears anywhere in `src/` at all.
   For the semantics rows, coverage is a cited gap test (every cited path was
   verified to exist) plus a keyword scan for a corpus signal.
3. **Corpus use.** Every `.f`/`.f90`/`.F`/`.F90`/`.for`/`.inc` under each
   corpus root was scanned for the row's keyword as a whole word. The scan is
   **case-insensitive and comment-blind**: `!` comments, `C`-in-column-1
   comments and `.mod`/build-output trees are all included (the `020-test-drive`
   corpus additionally contains duplicated `.selfcheck/tree` and `build/`
   copies of the same sources, so its counts are inflated). A keyword hit is
   therefore *evidence of a mention*, not proof of a live construct — see the
   intrinsic false-positive note below for how much that matters.
4. **Priority.** `high` = a corpus keyword signal AND no test coverage;
   `medium` = uncovered but no corpus signal; `low` = covered. For intrinsics a
   name that is a `FORTRAN_INTRINSIC_TO_C` key (or handled structurally) is
   `low` by definition.

## Counts

| category | rows | high | medium | low |
|---|---:|---:|---:|---:|
| `syntax` | 481 | 4 | 106 | 371 |
| `intrinsic` | 249 | 0 | 88 | 161 |
| `intrinsic-module` | 5 | 0 | 5 | 0 |
| `semantics` | 151 | 16 | 14 | 121 |
| **total** | **886** | **20** | **213** | **653** |

Rows sorted by category, then id (category names in alphabetical order, as
specified). `first_std` is populated for 477 of 886 rows; 409 are blank, and
237 of those are syntax rows — see "What could not be enumerated".

### Syntax rows per clause

| clause (flang chapter) | label | rules |
|---|---|---:|
| 0 | lexical, R0001–R0003 | 3 |
| 4 | boilerplate, R401–R403 | 3 |
| 5 | program units and procedures, R501–R516 | 16 |
| 6 | tokens, names, constants, R601–R620 | 12 |
| 7 | types, declarations, specification, R701–R776 | 76 |
| 8 | declarations and attributes, R801–R874 | 74 |
| 9 | data objects, allocation, expressions, execution, R901–R942 | 42 |
| 1 | clauses 10–15 (their rule numbers all start with a `1`): R1001–R1544 | 255 |
| | — of which clause 10 expressions 55, clause 11 execution constructs 82, clause 12 I/O statements 31, clause 13 FORMAT 21, clause 14 program units 22, clause 15 procedures 44 | |

Note on the chapter digit: `f2018-grammar.md` numbers clauses 10–15 as
R1001…R1544, so the first digit is `1` for all of them. The clause column
carries that digit as-is; the mapping to the real clause is in the table above.

Syntax coverage detail: 371 rows matched by a test filename, 48 only by a
keyword, **62 with no coverage at all**; **261 rows have a corpus keyword
signal**; **58 rows have no signal in either `tests/` or the corpora**.

## Notable groupings

### 1. The 82 intrinsics with no mapping and no reference in `src/`

Absence from `FORTRAN_INTRINSIC_TO_C` is **not** proof of non-support (the name
may be folded, or handled structurally, or resolved elsewhere), so these are
candidates for measurement, not findings:

ACOSH, ASINH, ATANH, ATOMIC_ADD, ATOMIC_AND, ATOMIC_CAS, ATOMIC_DEFINE,
ATOMIC_FETCH_ADD, ATOMIC_FETCH_AND, ATOMIC_FETCH_OR, ATOMIC_FETCH_XOR,
ATOMIC_OR, ATOMIC_REF, ATOMIC_XOR, BESSEL_J0, BESSEL_J1, BESSEL_JN,
BESSEL_Y0, BESSEL_Y1, BESSEL_YN, BGE, BGT, BLE, BLT, COSHAPE, CO_BROADCAST,
CO_MAX, CO_MIN, CO_REDUCE, CO_SUM, CTAN, DCOSH, DERF, DERFC, DERFC_SCALED,
DPROD, DSHIFTL, DSHIFTR, DSINH, ERFC_SCALED, EVENT_QUERY, EXECUTE_COMMAND_LINE,
EXTENDS_TYPE_OF, FAILED_IMAGES, FINDLOC, FRACTION, GET_COMMAND, GET_TEAM,
HYPOT, IANY, IMAGE_INDEX, IMAGE_STATUS, IPARITY, ISHFTC, IS_CONTIGUOUS,
LCOBOUND, LEADZ, LOG_GAMMA, MASKL, MASKR, MERGE_BITS, NUM_IMAGES,
OUT_OF_RANGE, PARITY, POPCNT, POPPAR, QERF, QERFC, QERFC_SCALED, RANDOM_INIT,
REDUCE, RRSPACING, SAME_TYPE_AS, SET_EXPONENT, SHIFTA, SHIFTL, SPACING,
STOPPED_IMAGES, TEAM_NUMBER, THIS_IMAGE, TRAILZ, UCOBOUND.

Seven further names are handled by a mechanism other than the table and are
recorded as `low` with the mechanism in `notes`: `NULL` (an initialization
form), `SELECTED_REAL_KIND` / `SELECTED_CHAR_KIND` (constant-folded),
`STORAGE_SIZE` / `BIT_SIZE` / `LBOUND` / `UBOUND` (members of
`INTEGER_RETURNING_INTRINSICS`, `src/intrinsics.py:121` — note that membership
makes the result *type* known at fold time; it is not the same thing as a
runtime implementation, so these four deserve a probe of their own despite
being `low` here).

Six names produced a **call-form false positive** and are marked
`unverified`/`medium`: `IALL`, `IBITS`, `SCALE`, `RANK`, `SHIFTR` (the
"call sites" are array-element or identifier references in the LAPACK/MYSTRAN
sources) and `NORM2` (the only hit is the text of a comment). They are listed
as candidates because I could not establish the negative by reading alone.

### 2. The 20 `priority=high` rows (uncovered AND corpus-exercised)

16 are semantic areas and 4 are syntax rules; there is no high-priority
intrinsic (every intrinsic with a corpus signal is either mapped or a
false positive).

| id | row | corpus signal |
|---|---|---|
| sem-0014 | dummy argument: CLASS(*) unlimited polymorphic | probe keyword too generic — verify |
| sem-0031 | ALLOCATE(SOURCE=) / MOLD= | all 8 corpora |
| sem-0042 | ASSOCIATED() inquiry | all 8 corpora |
| sem-0043 | NULLIFY | 015, 016, 017 |
| sem-0054 | defined I/O generic (READ/WRITE(FORMATTED)) | all 8 corpora (probe generic) |
| sem-0055 | USE-defined-operator rename | all 8 corpora (probe generic) |
| sem-0092 | PACK / UNPACK / SPREAD / CSHIFT / EOSHIFT semantics | most corpora |
| sem-0093 | reduction intrinsics with DIM / MASK | most corpora |
| sem-0094 | MAXLOC / MINLOC with DIM / MASK / BACK | 013 and others |
| sem-0108 | FINAL / finalization | all 8 corpora (probe generic) |
| sem-0115 | enum / ENUMERATOR, BIND(C) | 015-wannier90 |
| sem-0123 | SUBMODULE | 013-MYSTRAN, 015-wannier90 |
| sem-0133 | TRANSFER semantics | most corpora |
| sem-0137 | C_LOC on an object's storage | 015-wannier90 (probe generic) |
| sem-0139 | ISO_C_BINDING C_LOC / C_ASSOCIATED / C_FUNLOC / C_F_POINTER | probe keyword too generic — verify |
| sem-0140 | ISO_FORTRAN_ENV kinds and units | probe keyword too generic — verify |
| syn-0208 | R1416 submodule | 013, 015 |
| syn-0209 | R1417 submodule-stmt | 013, 015 |
| syn-0350 | R761 enumerator-def-stmt | 017-toml-f |
| syn-0351 | R762 enumerator | 017-toml-f |

Two of the 16 semantic rows are high on a *literal* corpus hit of
`SUBMODULE` (syn-0208/0209 and sem-0123 independently agree), which is the
strongest single signal in the table: MYSTRAN and wannier90 contain submodule
sources and no test in `tests/` is named for one.

### 3. The semantics rows and where they came from

The 151 semantic areas are grouped as: argument passing / ABI descriptor
association (28), allocation (12), pointer and association (9), defined
assignment and operators (6), I/O statement and specifier semantics (21),
CHARACTER semantics (9), array whole/section semantics (17), types / layout /
dispatch (13), modules and use (10), intrinsic procedure semantics (12),
intrinsic modules (4), program structure and storage (10). Each row carries the
one-line question a probe must answer and a probe keyword; the corpora were
scanned for that keyword. 121 of the 151 are `low` because a gap test with a
matching name exists (e.g. `tests/e2e_single/gap_allocate_already_allocated_stat.f90`
for `ALLOCATE: already-allocated, no STAT`); **a cited test is not a claim that
it passes** — no test was run, per the constraint that `scripts_v2/test.py` must
not be invoked.

### 4. Corpus keyword presence, by corpus

Keywords matched per corpus in the whole-source scan (`syntax` and `semantics`
needle set combined): LAPACK and MYSTRAN exercise the widest surface (both
include the full LAPACK source tree, which is why `SCALE`/`RANK`/`SHIFTR`
produce false positives); `020-test-drive` is the narrowest and its directory
tree contains duplicated and generated copies.

## What could not be enumerated

- **`first_std` for 409 rows.** The standard's own clause text was not
  available: the KB holds the Flang *grammar* (`f2018-grammar.md`, which
  carries no per-rule version) and the Flang *feature history* (a prose list).
  I attributed 477 rows by matching rule/intrinsic names to that list, and left
  409 blank rather than guess. The 4 rules gfortran annotates are the only
  `first_std` values anchored in a compiler source file.
- **Rule numbers beyond what the grammar and the three gfortran comments
  gave.** No clause text, so no rule-to-requirement mapping, no constraint
  numbers, and no per-rule semantic description. gfortran's `match.cc` in the
  KB is a *whole* file, but only 3 of its comments carry a rule number.
- **The standard's Table 16.x split** (specific vs generic intrinsics,
  restricted vs unrestricted specific names). `Intrinsics.md` explains the
  category ("unrestricted specific", "restricted specific") but the
  per-name table was not retrievable, so the `kind` column does not record it.
- **Per-entity coverage of the intrinsic modules.** Only the module names are
  inventoried; the entity lists in `semantic_question`/`notes` come from the
  gfortran manual's one-line summary, not from a standard table, and I did not
  sweep them individually.
- **Whether any row actually works.** No probe was written and no test was run
  (both forbidden by the task). Every `low` verdict is "a test mentions this",
  not "this is correct".
- **Corpus use is a keyword scan, not a parse.** Comments, inactive
  preprocessor branches and vendored copies are all counted; a keyword present
  in a comment counts as a mention. The `probe:` strings in `notes` are the
  intended probes, not what was run.
- **`semantic_question` is empty for `syntax`/`intrinsic` rows** by the
  schema; some of those rows nonetheless have a semantic question (e.g. the
  assumed-size `*` bound, the `VALUE` attribute), and those questions were
  moved into the `semantics` category instead.
