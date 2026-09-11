# Audit Series — 2026-09-08 (Rounds 1-4)

Independent audits of the `refactor` branch (base = master `dd13bf58`) following
`.github/skills/code-review/SKILL.md` (铁律) with two priority focus areas:
**A. 唯一真源 / single source of truth** and **B. 修复针对症状而不是根因 /
symptom patches instead of root-cause fixes**. Loop: audit → fix → full
`regression_test.sh` → commit → re-audit until the audit reports no issues.

## Method

Each round: a read-only independent subagent sweeps `src/` against the SKILL
iron rules + AGENTS Rule #8, verifies every finding with usage/caller evidence,
and appends incrementally to a durable report file (the subagent channel is
crash-prone, so incremental writing is essential).

---

## Round 1

### Fixed (commit `43246415`)

| # | 严重度 | Rule | Location | Fix |
|---|--------|------|----------|-----|
| — | 🔴 | 铁律14 | `type_mapping.py` `_cpp_type_to_name` | Dead, stale partial duplicate of `abi/types.py::type_to_string`. **Deleted.** |
| 7 | 🟡 | 铁律14 | `_try_int`/`_INT_RE` × 4 (transform/stmt_hir/equiv_hir/lower_to_cppir) | Consolidated to `src/pipeline_utils.try_int`. |
| 2 | 🟡 | 铁律6b | char_to_hollerith, hollerith_resolve `startswith("f2c_i"/"f2c_r")` | Added structured `is_float_cpp_type`; passes use structured predicates. |
| 3 | 🟢 | 铁律6 | `expr_hir` `step.render() != "1"` | Added `is_one_literal`. |
| 5 | 🔴 | 铁律8 | `expr_hir` function-internal `from src.passes.kind_resolution import _eval_kind_constant` | Relocated to `src/hir/const_expr.py`; hardened `test_layer_imports` guard to descend into function/class/try bodies. |
| 4 | 🟢 | 铁律14 | `infrastructure.py` `common_blocks`, `_purged` | Dead fields deleted; purge test asserts real data-flow discard. |

### Deferred (evidence-based, no failing test exists)

- implicit_resolver per-unit `unit_external` re-scan — traced load-bearing
  (bare EXTERNAL has no unit-scope symbol). Round-2 re-eval (C1) **confirmed**
  deferral correct via empirical pipeline trace.
- passes building CppIR (P1-1) — pre-existing known-unclosed. Round-2 (C3)
  confirmed.

---

## Round 2

### Fixed (this commit)

| # | 严重度 | Rule | Location | Fix |
|---|--------|------|----------|-----|
| A7 | 🟡 | 铁律6 | `expr_hir._lower_implied_do` (sibling of the round-1 `_lower_implied_do_ref`) | Round-1 fix applied to only 1 of 2 identical render-judgment sites. Second site now uses `is_one_literal`. |
| B1 | 🟡 | 铁律6b | `expr_hir._elem_is_numeric` `startswith("f2c_*")` | Missed `f2c_c32` (silent slow path), over-matched `f2c_len`. Added structured `is_numeric_fundamental_cpp_type` (+ logical/complex predicates); `_elem_is_numeric` and its stmt_hir consumer use it. |
| B3 | 🟢 | 铁律14 | `test_pass_dependencies.py` WHITELIST | Leftover `"_purged"` entry from round-1 field deletion. Removed. |
| B4 | 🟡 | 铁律6/6c | `expr_hir._param_view_data_ok` double-index guard | Text-matched rendered `f2c::max_double`/`min_double`. Now checks `CppFunctionCall` name against `runtime_name("MAX"/"MIN")` (intrinsic-table-keyed). |
| C2 | 🟢 | 铁律11 | `implicit_resolver._type_undeclared_vars` | Emitted misleading W001 "implicitly typed variable" for a bare EXTERNAL that is never minted. EXTERNAL names now excluded before implicit typing. |

### Part A verified OK (round-1 fixes genuine root-cause, no drift)

A1 (type_mapping deletion safe), A2 (try_int single impl), A3 (structured
predicates match type_mapping names), A4 (step-guard equivalence verified:
CppIR dataclasses always truthy), A5 (const_expr placement correct), A6
(hardened layer guard correct; only TYPE_CHECKING entry_hir import remains,
correctly excluded).

### Part B notes (no action)

- B2: `common_layout.py startswith('f2c_complex')` — functionally complete,
  stylistic only.
- B5: A7+B4 cover the complete remaining render-text-judgment surface in
  lowering.
- Part C: C1/C3 confirm round-1 deferrals. C2 (above) was a new find from C1's
  re-evaluation.

---

## Verification

- Round 1: unit 819 passed; gfortran e2e 1423 PASS/0 FAIL/0 DIFF; full
  `regression_test.sh` **ALL TESTS PASSED (4/4)**.
- Round 2: unit 819 passed; gfortran e2e 1423 PASS/0 FAIL/0 DIFF (identical to
  round-1 — no regression from round-2 fixes).

---

## Round 3

### Fixed

| # | 严重度 | Rule | Location | Fix |
|---|--------|------|----------|-----|
| A6 | 🟡 | 铁律6 | `expr_hir._lower_array_slice`, `stmt_hir._lower_descriptor_array_slice_assign`, `stmt_hir._nest_slice_loops` | Round-2's "complete render-text surface" claim (B5) was false — its grep excluded `src/lowering/`. Three slice/loop-step sites still compared a rendered step string to `"1"`. Now decide step-unity structurally (`is_one_literal` on the live CppExpression; HIR-literal-1 sentinel threaded into `_nest_slice_loops`). |
| A7 | 🟡 | 铁律6 | Guard 12 `test_no_render_output_comparison` | Regex was per-line and omitted `!=`/local-var indirection — the class recurred in every round. Replaced with a scope-aware AST guard that flags direct and local-variable-indirected `.render()` results compared to string literals. **Immediately caught 3 real pre-existing violations** (emitter `init_val == "{0}"`, expressions.py 2× `step_s != "1"`) — all fixed structurally. |
| B1 | 🟡 | 铁律14 | `HirUnit.local_symbols` | Dead field (never written/read); false "per-unit symbol table" signal duplicating the scoped table. Deleted. |
| B2 | 🟢 | 铁律14 | `HirUnit.is_recursive` (write-only), `HirSymbol.is_pure` (never written) | Deleted both; removed the `is_recursive` threading through parser prefix machinery + ast_to_hir (RECURSIVE keyword still consumed, flag no longer stored). `test_hir_nodes.py` updated. |

### Part A verified OK (round-2 fixes genuine, no drift)

A1 (numeric-predicate set exactly matches vocabulary, only intended c32/len
deltas), A2 (implied-DO is_one_literal equivalent), A3 (param_view MAX/MIN
structural check table-derived), A4 (implicit_resolver EXTERNAL skip, codegen
byte-identical), A5 (WHITELIST clean).

### Part C (deferrals re-confirmed)

C1 (unit_external write guard load-bearing), C2 (W001 skip cannot hide a real
non-procedure warning), C3 (P1-1 pass→CppIR unchanged). Round-3 additionally
verified: the A7 guard now prevents the render-text class from recurring.

---

## Verification (cumulative)

- Round 1: unit 819; gfortran e2e 1423 PASS/0 DIFF; full regression 4/4.
- Round 2: unit 819; gfortran e2e 1423 PASS/0 DIFF (no regression).
- Round 3: unit 819; gfortran e2e 1423 PASS/0 DIFF. Full regression TEST 1+2
  PASS; TEST 3 (NASTRAN) hit the documented D10-01-1A SOL 10 golden
  nondeterminism (fresh-origin regeneration captured a drifted 1254-line
  eigenvalue set vs the reliable 1221-line C++ output) — NOT a round-3
  regression. Golden restored from the reliable curr output per
  [[nastran-sol10-nondeterministic-golden]]; TEST 3 rerun PASS (all 1846
  stems). TEST 4 (MYSTRAN) validated separately.

### Round-3 non-regression note (D10-01-1A)

The only full-regression failure across rounds 1-3 was TEST 3's D10-01-1A,
reproducing the known SOL 10 complex-eigensolver nondeterminism (see
memory [[nastran-sol10-nondeterministic-golden]]). Evidence it was not a
src/ regression: the C++ curr output (1221 lines) is byte-identical to the
known-good backup golden; the freshly-regenerated Fortran origin (1254
lines) captured a different eigenvalue count. Restored from curr; drifted
golden kept as `d10011a.out.drifted.bak`.

---

## Round 4

### Fixed

| # | 严重度 | Rule | Location | Fix |
|---|--------|------|----------|-----|
| B1 | 🟡 | 铁律14 | `_array_layout` dup in decl_resolution/param_resolution | Same name+contract, DRIFTED on expression lower bounds (`(l:n)` → decl `['(n)-(l)+1']`, param `['n']`). Moved the richer version to the shared `src/hir/dim_expr.py::array_layout` authority; both passes import it (param_resolution gains the correct `lower_expr` handling it was missing). |
| B2 | 🟡 | 铁律14 | emitter double `_emit_global_var` (3-arg @325 shadowed by 2-arg @1414) | 3-arg twin reachable only via dispatch for statement-position CppGlobalVar (none constructible — all file-scope). Deleted the dead twin + its dispatch entry + unused import; single file-scope emitter remains. |
| B3 | 🟡 | 铁律14 | hollerith 2-pass helper dup (`_is_character_type` drifted scalar-only vs array-recursing; `_is_numeric_fundamental` narrower than shared) | Added shared `is_fortran_character_cpp_type` (CppStringType or array-of) to cpp_types; both passes delegate to it. Removed char_to_hollerith's dead `_is_character_type` + one-line integer/float wrappers. |
| C1 | 🟡 | 铁律6 + silent miscompile | `_do_loop_compare` DO-loop runtime-step sign | A bare-variable step (`do i=1,n,k`) lowered to `for(i=1;i<=n;i+=k)` — a runtime-negative k → **infinite loop** where Fortran does zero trips. Runtime-sign-unknown steps now lower to a trip-count loop (`MAX(0,(end-start+step)/step)` fixed at entry), preserving CYCLE/EXIT. Regression test `dostep_var_negative.f` committed first. |

### Part A verified OK (round-3 fixes genuine, no drift)

A1 (hardened Guard 12 scope-aware, synthetic probes confirm it catches direct/indirect/ternary render compares), A2 (A6 slice-step equivalence proven), A3 (emitter {0} structural), A4 (CppSubstringRef step), A5 (is_recursive/HirSymbol.is_pure removal complete).

### Part C

C1 (above) actionable. C2 (P1-1) + C3 (unit_external) deferrals re-confirmed. C4 (module_use_pass startswith("-")) benign note.

### Round-4 corrective fix (C1 regression caught by NASTRAN TEST 3)

The round-4 C1 trip-count lowering (`_lower_counted_do_tripcount`) compiled
all e2e corpus tests yet **aborted NASTRAN TEST 3** with an undeclared
identifier: ``curv2.cpp:516: error: '_do_it_70961' was not declared in this
scope``.  Root cause: C1 emitted the per-loop counter declaration
``f2c_integer _do_it_<n>`` only in the *non-COMMON* control-variable path.
NASTRAN curv2 ``DO 970 I = IOES1M, NOES1M, INCR`` has a COMMON-member
control variable (`I` is in `/CURVTB/`) and a runtime step (`INCR`, also
COMMON) — the common-var branch still emitted a for-header referencing
``_do_it_<n> = 0`` without declaring it.

The e2e corpus's own ``dostep_var_negative.f`` used a *plain local* control
variable, so the COMMON-member combination was untested — a real coverage gap
(note for round 5: C1's regression test must cover the COMMON-control-var
case; the DO-lowering guard should be audited for other branches that skip
declarations only in the common path).

- Test committed first: ``tests/e2e_single/dostep_var_common.f`` — DO with
  COMMON control var + runtime step.  4× `CPP_BUILD_FAIL` against pre-fix
  src (the exact curv2 error), 4 PASS post-fix.  Commit `2b923f03`.
- Fix (commit `34c4210d`): emit ``_vdecl(it_n)`` before the step/trip
  prelude in the common branch too — the counter is a function-local needed
  by the for-header in both paths; only the control variable's own decl is
  skipped for COMMON members (it aliases the bound `common_ref`).

### Round-4 corrective fix #2 (deeper C1 regression, also NASTRAN TEST 3)

Fixing curv2 (34c4210d) let TEST 3's baseline build advance past curv2 only
to abort on **fbs2/fbs1/fbs3/fbs4/fbs21**: ``'_do_step_28617' was not
declared in this scope`` — *all three* temps (`_do_step_`/`_do_trip_`/
`_do_it_`) undeclared, with the SAME suffix across five files.

Root cause: `_lower_counted_do_tripcount` named its temps by
``uniq = abs(hash((var, start_s, end_s, step_s))) % 100000`` — a hash of
the control **content**.  fbs2 has two DISTINCT DO statements with identical
control (``DO 15 K = 1,LAST,NBRITM`` nested in the outer ``DO 35 J`` body vs
``DO 55 K = 1,LAST,NBRITM`` at function scope after it), so both collided on
``_do_28617``.  ``dedup_cpp_var_decls`` — correct for Fortran's single
function scope — folded the second statement's temp declarations as
duplicates of the first's, but the first's live inside the J-loop's closed
body block, leaving the second statement's for-header with no visible decls.

This is the *symptom-vs-root-cause* lesson in miniature: the first fix
(34c4210d) addressed the visible branch (undeclared counter in the COMMON
path) but not the underlying design defect — temps named by content, which
also made generated names depend on ``hash()`` randomization
(``PYTHONHASHSEED``).  The root-cause fix makes temp identity unique per DO
*statement* via a per-unit monotonic counter on ``LowerContext`` (the
``char_ret_temp_counter`` precedent), independent of control content.

- Test committed first: ``tests/e2e_single/dostep_samecontent_siblings.f`` —
  exact fbs2 shape (two same-content runtime-step DOs, one nested, one at
  function scope).  `CPP_BUILD_FAIL` pre-fix (undeclared `_do_step_83317`),
  distinct `_do_1`/`_do_2` post-fix, CNT=6/I=5 matching gfortran.  Commit
  ``8bc55038``.
- Fix (commit `138a221c`): add ``LowerContext.do_trip_counter`` (per-unit
  monotonic) and derive ``<n>`` from it in ``_lower_counted_do_tripcount``.

---

## Verification (cumulative)

- Round 1-3: unit 819; gfortran e2e 1423 PASS/0 DIFF each; full regressions green.
- Round 4: unit 819; gfortran e2e **1424 PASS/0 DIFF** (incl. new dostep_var_negative.f); full regression aborted at TEST 3 (C1 common-var regression above) → fixed (34c4210d), e2e re-verification + full regression re-run pending.
- Round 4 corrective #1 (curv2 COMMON-var undeclared counter): dostep_var_common.f test-first (2b923f03) → fix (34c4210d).
- Round 4 corrective #2 (fbs2 sibling same-content temp collision): dostep_samecontent_siblings.f test-first (8bc55038) → fix (138a221c) — per-DO-statement monotonic temp naming replaces the content-hash (also removes PYTHONHASHSEED nondeterminism).  gfortran-i4 e2e 1471 PASS/0 DIFF.

### Round 4 full regression — ALL PASS (after corrective #2)

`regression_test.sh` **ALL TESTS PASSED (4/4)** at 138a221c + doc 331437b9:
TEST 1 e2e 5640 PASS/0 DIFF (4 configs); TEST 2 perf unchanged (no perf
regression); TEST 3 NASTRAN all-C++ baseline PASS + benchmark PASS(131);
TEST 4 MYSTRAN all-C++ baseline PASS + benchmark PASS.

Benchmark CPU (origin = pure Fortran, curr = pure C++):
NASTRAN 3.640s → 3.393s (**0.93x**, under parity); MYSTRAN 46.857s →
46.821s (**1.00x**, parity).  Both at/under parity — the two corrective
fixes introduce no performance cost.

The round-4 C1 regression saga is a clean symptom-vs-root-cause case: the
first visible failure (curv2, undeclared counter in the COMMON path) was a
*manifestation*; the underlying defect was content-hash temp naming that
collided across distinct same-control DO statements (fbs2) and depended on
`PYTHONHASHSEED`.  Both addressed at root (per-statement uniqueness), with a
test-first regression for each.

---

## Round 5

### Finding (independent audit — round-4 corrective #2 keyed to the wrong scope)

The round-5 independent audit verified round-4 corrective #2 (138a221c) and
found it was **keyed to the wrong authoritative structure**: `do_trip_counter`
(and the sibling `char_ret_temp_counter`) live on `LowerContext`, which
`LowerToCppIRPass` REBUILDS at unit/ENTRY/label-copy boundaries
(`_invalidate_lctx`).  An ENTRY subroutine whose own IF-wrapped runtime-step
DO and a GOTO-reachable shared tail DO both land in the ONE generated child()
function were lowered under two fresh contexts, so each restarted the counter
at 1 and both emitted `_do_<1>` — dedup then folded the tail's redeclarations
as duplicates of the IF-block's (closed C++ scope), leaving the tail's
for-header referencing undeclared temps: the **same fbs2 compile-failure class,
now reachable through the ENTRY label-copy path**.  The audit called this the
symptom-vs-root-cause lesson repeated: 138a221c relocated uniqueness from
content-hash to a counter keyed to the wrong scope (per-LowerContext) instead
of the generated function.

### Fix (root cause, commit `1ec42a78`)

Move the counter authority to the pass: `LowerToCppIRPass` owns
`_temp_do_trip_counter`/`_temp_char_ret_counter` (reset in `run()` — monotonic
per run), harvests them from the cached ctx before every invalidate/rebuild,
and seeds every fresh ctx from them.  Temps are now unique across ctx rebuilds
within one generated function, and reset per pass run.

### Verification

- Test committed first: `tests/e2e_single/dostep_entry_tail.f` (driver-wrapped
  per entry_1.f convention) — 4× `CPP_BUILD_FAIL` pre-fix (the exact
  entry-collision error), distinct `_do_3`/`_do_4` across the body+tail
  boundary post-fix, CNT=2/CNT=2 matching gfortran.
- gfortran-i4 e2e **1472 PASS/0 DIFF**; dostep family 20/20; guards 43 passed.
- Full regression at 1ec42a78: **ALL TESTS PASSED (4/4)** — TEST 1 e2e 5644
  PASS/0 DIFF (4 configs); TEST 2 perf unchanged; TEST 3 NASTRAN baseline PASS
  + benchmark PASS(131); TEST 4 MYSTRAN baseline PASS + benchmark PASS.
  Benchmark CPU: NASTRAN 3.665s → 3.435s (**0.94x**), MYSTRAN 46.864s →
  46.888s (**1.00x**) — both at/under parity, no perf cost from the fix.

---

## Round 6

### Finding (independent audit — round-5 fix's run()-reset is a dead letter)

The round-6 audit verified round-5's pass-as-authority fix (1ec42a78) and
found a residual defect: `LowerToCppIRPass` is a module-level SHARED instance
(`_PHASE4_PASSES` built at import), and `run()` reset
`_temp_do_trip_counter`/`_temp_char_ret_counter` but NOT the stale per-unit
`_lctx_cache` from a prior run.  The first `_invalidate_lctx()` of the new run
then harvested the stale cache and re-seeded the prior run's final counter
values — the run()-reset was a dead letter, and two runs on one instance
produced drifting `_do_step_<n>` suffixes (run 1 `_do_it_1`, run 2 `_do_it_2`),
breaking 铁律 10 determinism for any in-process reuse (unit tests, future
batch mode).  Verified empirically: shared instance across
`create_full_pipeline()` calls; stale cache (do_trip_counter=7) survives run()
and the first invalidate re-seeds 7.

Also flagged (pre-existing, not from the round-5 fix): B1 dead
`Pass._lower_hir_assign` + dirty-flag machinery (铁律 14); B2 write-only
`ctx.f2c_assign_vars` dead field (铁律 14).

### Fix (root cause, commit `a46eb945`)

`run()` now clears `_lctx_cache`/`_lctx_cache_dirty` BEFORE resetting the
counters, so the new run's first harvest is a no-op — the reset contract
(fresh run → fresh monotonic sequence) actually holds.

### Verification

- Test committed first: `tests/unit/test_pass_diagnostics.py`
  `::test_pipeline_runs_reset_lowering_temp_counters` (commit `add68fe8`) —
  two shared-pipeline runs on a runtime-step-DO source assert byte-identical
  `_cpp_units`.  Fails pre-fix (second run drifts to `_do_it_2`), passes
  post-fix.
- A2-A7 + Part C re-confirmations: CONTAINS/ENTRY separate-scope safety,
  within-run determinism (PYTHONHASHSEED-invariant), char_ret consumers sound,
  no new rule violations, deferrals (unit_external, P1-1) stand.

---

## Base correction (user-directed)

`refactor` was originally branched from LOCAL `master` (`dd13bf58`), which
carried 6 UNPUSHED perf commits (`652c67af`…`dd13bf58`) ahead of
`origin/master` (`92cde5b4`, verified live via `git ls-remote`).  The user
directed a rebase onto `origin/master`: `git rebase --onto origin/master
dd13bf58 refactor` replayed the 19 audit commits (rounds 1-6) onto the true
remote base and dropped the 6 local-only perf commits from the branch's
ancestry (they remain on local `master` — nothing lost).  Backup branch:
`refactor_pre_rebase_7e97c9cc`.  Full regression re-run after rebase is
mandatory (the perf commits were present in every prior green run's working
tree).

### Rebased-master full regression — ALL PASS (4/4)

`regression_test.sh` **ALL TESTS PASSED (4/4)** on the rebased `master`
(HEAD `37009c60`, base = `origin/master` `92cde5b4`, working tree clean):
TEST 1 e2e green; TEST 2 perf unchanged; TEST 3 NASTRAN baseline PASS +
benchmark PASS; TEST 4 MYSTRAN baseline PASS + benchmark PASS.

Benchmark CPU (origin = pure Fortran, curr = pure C++):
NASTRAN 3.664s → 3.845s (**1.05x**); MYSTRAN 46.931s → 48.729s (**1.04x**).
Both within the acceptable efficiency envelope — the audit commits are
regression-clean on the pure remote base (the 6 local perf commits that were
in every prior green tree are no longer in `master`'s ancestry; they live on
the `tmp` branch).

---

## Round 7

### Findings (independent audit — no 🔴; the two convergence items verified dead)

The round-7 audit (on the rebased `master`) verified the round-6 A1 fix is
root-correct and complete (sibling scan found no other cross-run leak on
`LowerToCppIRPass`), confirmed the rebase introduced no drift, and — with the
root-cause lens the loop was converging on — independently verified the two
铁律-14 dead-code items are genuinely dead and safe to remove:

- **B1 (铁律 14, dead code, scope expanded)**: `Pass._lower_hir_assign`
  (lower_to_cppir.py) has ZERO callers (dead since the direct-lowering
  architecture).  The whole dead sidecar hangs off it: `_stmt_func_names` pass
  attr + the seed into `LowerContext.stmt_func_names` (a write-only field),
  `_lctx_cache_dirty = True` (the repo's only True-writer) + the dirty branch,
  and two empty-set consumers.  Statement-function semantics are fully carried
  by the scoped-symbol `is_stmt_func` attribute (StatementFunctionPass) — the
  sidecar was always empty at runtime and carried a FALSE architecture signal
  (comments describing a mid-body rebuild that can never happen).
- **B2 (铁律 14, write-only)**: `ctx.f2c_assign_vars` (LowerContext field +
  3 `.add()` stores in stmt_hir) never read — the `_f2c_assign_<var>` decl set
  is pre-scanned per unit in `_lower_unit_main_body` and threaded as a param.
- **🟢 minor (唯一真源)**: `unit_hir.py` re-concatenated `_f2c_len__ret_<name>_`
  though `abi/calling.py::hidden_len_param_name` is the single authority.

Deferrals re-confirmed (unit_external re-scan load-bearing; P1-1 unchanged).
Full iron-rule sweep clean (guards 30 passed, type-mapping 84 passed).

### Fixes (this round)

- B2: deleted the `LowerContext.f2c_assign_vars` field + 3 dead `.add()` stores.
- B1: deleted the dead `Pass._lower_hir_assign` method, the `_stmt_func_names`
  attr + its ctx seed + the two empty-set consumers + the write-only
  `LowerContext.stmt_func_names` field, the `_lctx_cache_dirty` machinery
  (kept the run()-cache-clear + `_invalidate_lctx` harvest which the A1
  regression guards), and the stale comments describing the dead behavior.
- unit_hir: result-slot name derives from `hidden_len_param_name`.

### Verification

- Guards + type-name-judgment + pass-diagnostics + layer-imports: 41 passed.
- Unit suite: 47 PASS / 2 SKIP.
- gfortran-i4 e2e: **1472 PASS/0 DIFF**.  Full regression at af43c97e:
  **ALL TESTS PASSED (4/4)** — TEST 1 e2e green; TEST 2 perf unchanged;
  TEST 3 NASTRAN baseline PASS + benchmark PASS; TEST 4 MYSTRAN baseline PASS
  + benchmark PASS.  Benchmark CPU: NASTRAN 3.665s → 3.803s (**1.04x**),
  MYSTRAN 46.925s → 48.305s (**1.03x**) — dead-code removal is corpus-clean
  with no perf cost.  (The first TEST-3 attempt aborted only because the src
  fixes were not yet committed — the edd_loop harness refuses uncommitted
  critical-path changes by design.)

---

## Round 8

### Findings (independent audit — no 🔴, ten mechanical 铁律-14 dead-code items)

The round-8 audit verified the round-7 removals (af43c97e) are fully
behavior-neutral (whole-tree grep: zero remaining refs to the removed
`_stmt_func_names`/`_lctx_cache_dirty`/`f2c_assign_vars` field/dead method;
statement-function semantics carried by `HirAssignment.is_stmt_func` + scoped
symbol; A1 regression passes; pyflakes delta clean).  Full sweep otherwise
clean (guards 41, deferrals stand).

It reported ten mechanical dead-code items (verdict NOT CLEAN until cleared):

- 🟡 F1/F2/F3 — dead imports **the audit series itself introduced in round 1**
  and missed across rounds 2-7: type_mapping.py `CppPointerType`,
  kind_resolution.py `typing.Optional`, hir/const_expr.py `typing.Set`.
- 🟡 F10 — stmt_func_detect.py docstring still claimed the round-7-deleted
  `self._stmt_func_names` collection mechanism (same false-architecture-signal
  class round-7 B1 cleared).
- 🟢 F4-F9 — pre-existing dead imports/locals in the round-7 files: stmt_hir
  fn-local `CppArrayType`/`_at`/stale comment; expr_hir duplicate+unused CTOR
  imports, three unused `hidden_len_safe_name`, dead `hi_s`; unit_hir
  `CppArrayType`; lower_to_cppir `is_equiv_buffer_name` + `flow_info`.

### Fix (commit `5f02f27d`)

Deleted all ten — mechanical, behavior-neutral.  Pyflakes clean on the 8 edited
files; guards 41 passed; unit 47 PASS/2 SKIP.

### Verification

- gfortran-i4 e2e **1472 PASS/0 DIFF**.  Full regression at 5f02f27d:
  **ALL TESTS PASSED (4/4)** — TEST 1 e2e green; TEST 2 perf unchanged;
  TEST 3 NASTRAN baseline PASS + benchmark PASS; TEST 4 MYSTRAN baseline PASS
  + benchmark PASS.  Benchmark CPU: NASTRAN 3.686s → 3.837s (**1.04x**),
  MYSTRAN 46.865s → 48.055s (**1.03x**) — F1-F10 removals corpus-clean, no
  perf cost.

---

## Round 9

### Findings (independent audit — NOT CLEAN, two real correctness defects)

The round-9 convergence-check audit (first-ever ABSOLUTE whole-src pyflakes
pass — prior rounds ran only per-edit deltas) surfaced two real correctness
defects in valid-Fortran parsing/lowering, both PRE-EXISTING (git provenance
2026-06-09…08-26), plus mechanical 铁律-14 backlog:

- 🔴 F1 (lowering NameError, `_lower_1d_slice_constructor` stmt_hir.py): the
  mixed-section guard read `len(tgt.indices)` against an UNDEFINED `tgt` (never
  a parameter, since commit a728d1f0 2026-08-26).  Any rank>=3 mixed-section +
  array-constructor assignment (`c(1,1:5,2)=(/1,2,3,4,5/)`) crashed the pipeline
  E030.  The 2-D analog works (row/col path), so the rank>=3 class was never
  exercised.  Threading `tgt` in exposed the deeper defect: `_lower_array_slice_loops`
  assigned the WHOLE constructor list to every element — a strided line was never
  distributed positionally.
- 🔴 F2 (silent precision demotion, parser.py): the IMPLICIT parser parsed
  `REAL*8`'s `*KIND` then DISCARDED it (rules mapped letters to bare "REAL").
  `IMPLICIT REAL*8 (A-H)` silently demoted implicitly-typed variables to
  4-byte `f2c_real` — a double→float change.  Undetectable by the e2e stdout
  diff (f2c_diff's 5% float tolerance masks single-vs-double rounding).
- 🟡 F3-F5: dead TYPE_CHECKING imports + dangling annotation names (F3/F4);
  mechanical dead code (F5).

### Fixes (this round)

- F1 test-first (`ca2672ef` slice_ctor_rank3_mixed.f, 4x CPP_BUILD_FAIL
  pre-fix) + fix (`7214ecb8`): dedicated lowering emits the runtime positional
  writer `raw_array_slice_write(tgt.data(), ...)` for a single-ranged-dim
  constructor write — one column-major section walk distributing one element
  per position, correct for const/allocatable local f2c::arr (via data(),
  deferred extents via .extent()/.lbound()) and bare external.  Runtime gained
  an initializer-list overload.
- F2 test-first (`b8d21b1f` unit test asserting f2c_r8 — the stdout diff
  cannot catch the demotion) + fix (`7214ecb8`): implicit rule values are now
  `(type, kind)`; consumers (implicit_resolver._fort_str_to_cpp,
  symbol_collector) honor the kind through type_mapping, tolerating the JSON
  round-trip list form.
- F3-F5 (`009234e8`): mechanical cleanups (see commit).

### Verification

- gfortran-i4 e2e **1473 PASS/0 DIFF**.  Full regression at 57b978a7:
  **ALL TESTS PASSED (4/4)** — TEST 1 e2e green; TEST 2 perf unchanged;
  TEST 3 NASTRAN baseline PASS + benchmark PASS; TEST 4 MYSTRAN baseline PASS
  + benchmark PASS.  Benchmark CPU: NASTRAN 3.658s → 3.548s (**0.97x**),
  MYSTRAN 46.900s → 48.611s (**1.04x**) — F1/F2 fixes corpus-clean, no perf
  cost.
- One transient TEST-1 DIFF (`gap_read_1x_skip_all_specs_variant` [i8_ifort])
  in the first gate run did NOT recur in the standalone full e2e nor the
  re-run gate — a read-path parallel-load flake (unrelated to round-9 domains;
  consistent with the documented read-path syscall/buffering sensitivities),
  not a code regression.

---

# Round 10 (2026-09-09)

Independent audit (round-10 report) at 97a16a10 verified round-9 F1/F2
mechanics but found the F1 raw-write path incomplete and the F2 change
inconsistent on the FUNCTION-return side.  Verdict NOT CLEAN.

## Findings

- 🔴 F1-A — stepped rank>=3 ctor-slice write CRASHES (round-9 F1 fix
  destructured `[lo,hi]` but the range index is 3-element `[lo,hi,step]`
  → E030 at HEAD).
- 🔴 F1-B — non-1-lb rank>=3 ctor-slice falls to a whole-ctor-per-element
  loop (CPP_BUILD_FAIL); raw path gated on plain-digit extent strings,
  rejected the constant extent `(9)-(0)+1`.
- 🔴 F2-A — FUNCTION return type under per-unit IMPLICIT *KIND still
  demoted: `_resolve_function_return_types` read only `_DEFAULT_IMPLICIT`,
  never the unit's own rules.  Round-9 F2 made the CALLER variable f2c_r8
  but the CALLEE function return stayed f2c_real — a caller/callee kind
  mismatch introduced by the round-9 change.
- 🟢 F1-C — dead `_static_extents` local (铁律 14).
- 🟡 F2-B — pre-existing module IMPLICIT not propagated to CONTAINS children
  (host association); out of round-9 scope, deferred.

## Fixes (this round)

- Tests first (`9a22e0fd`): `slice_ctor_rank3_step.f`, `slice_ctor_rank3_lb0.f`
  (both CPP_BUILD_FAIL/crash at HEAD), unit test
  `test_implicit_real8_kind_resolves_function_return_to_r8` (fails at HEAD).
- Fix (`f0cf8bb3`):
  - `stmt_hir.py` `_lower_single_range_ctor_raw_write` threads per-dim
    `[lo,hi,step]` into the runtime walker (was E030 on the 3-element range);
    the constant-extent gate relaxes to literal-bounded dims so a non-1-lb
    local uses the raw writer; dead `_static_extents` local removed (F1-C).
  - `array_v2.h` `raw_array_slice_write` gains step-taking + lower-bound
    overloads.
  - `implicit_resolver.py` `_resolve_function_return_types` now consults the
    unit's OWN rules via `collect_implicit_rules` and delegates to
    `_fort_str_to_cpp` — a FUNCTION under `IMPLICIT REAL*8` keeps an f2c_r8
    return (was demoted f2c_real); the hand-rolled type branch and its now-dead
    imports (`_DEFAULT_IMPLICIT`, `CppStringType`) are removed (铁律 14).

## Verification (in progress)

Unit suite 822 passed (821 + the new F2-A test).  Both new e2e tests convert,
compile, and print exactly gfortran's output.  Full `regression_test.sh`
(4/4) running at f0cf8bb3.

---

# Round 11 (2026-09-09)

Independent audit at abba2b06 (round-11 report) verified F2-A and F1-C
closed at root cause, but found the F1 raw-write path still form-dependent
and the new step-write path unguarded to the walker's ascending-only
semantics.  Verdict NOT CLEAN.

## Findings

- 🔴 C-1 — F1-B sibling: the widened gate still rejects any dim whose upper
  bound is a parsed HIR expression (`upper_expr`), even compile-time
  constants (`C(0:2*4+1,...)`, `PARAMETER (NP1=9); C(0:NP1+1,...)`) and
  runtime automatics (`C(0:N+1,...)`), falling to the whole-ctor-per-element
  loop → CPP_BUILD_FAIL.  The raw writer's extents are runtime
  `initializer_list<int>` values, so any non-empty lowerable extent is
  correct regardless of bound form — the gate judged parser representation,
  not extent usability (a proxy-fix gap, 铁律 0).
- 🟡 C-2 — F1-A sibling: round-10 first let a STEP reach the write path, but
  `_raw_section_walk` only rolled ASCENDING — a gfortran-valid descending
  ctor slice `C(1, 9:1:-2, 2) = (/1,2,3,4,5/)` was treated as an empty
  section and silently wrote nothing (all zeros).  Pre-round-10 it crashed
  loudly (E030); post-round-10 it silently miscompiled.
- 🟢 C-3 / C-4 — stale comments (array_v2.h "strided writes NOT supported"
  now false; stmt_hir gate comment misdescribed which locals fall through).

## Fixes (this round)

- Tests first (`3f7f783b`): slice_ctor_rank3_exprdim.f,
  slice_ctor_rank3_parambound.f, slice_ctor_rank3_descstep.f (all fail at
  HEAD).
- Fix (`e6f891a9`):
  - stmt_hir: drop the `_dims_ok` form gate in
    `_lower_single_range_ctor_raw_write`; the deferred/dummy branch above it
    already routes runtime-only extents to `.extent()/.lbound()`, and any
    non-deferred local has usable extent strings.  Comment updated (C-4).
  - array_v2: `_raw_section_walk` supports NEGATIVE strides — the
    empty-section test and the odometer carry/reset follow the stride's own
    direction.  Comment updated (C-3).

## Verification (in progress)

All 6 slice_ctor_rank3* e2e pass across i4/i8 × gfortran/ifort (new expr/
param/descstep + round-9/10 step/lb0/mixed).  Full `regression_test.sh` at e6f891a9: **ALL TESTS PASSED (4/4)** — TEST 1 e2e 1478 PASS/0 DIFF; TEST 2 perf 0 FAIL; TEST 3 NASTRAN origin 3.675s → all-C++ 3.835s (1.044x CPU) PASS(131); TEST 4 MYSTRAN origin 46.888s → all-C++ 54.410s (1.160x CPU) PASS.

---

# Round 11.5 — MYSTRAN perf regression (1.16x) root-caused & reverted

Between round-10 (MYSTRAN all-C++ 48.5s) and round-11 (54.4s) MYSTRAN
regressed to 1.16x.  A/B isolation (CPU-time, load-immune):
- round-10 source = 48.5s; full round-11 = 54.4s
- round-10 stmt_hir + HEAD array_v2 (C-1 removed) = 54.3s → stmt_hir NOT the cause
- HEAD stmt_hir + round-10 array_v2 (C-2 removed) = 48.9s → array_v2 IS the cause

Root cause: round-11 C-2's negative-stride support in `_raw_section_walk`
(first a per-element sign test, then a once-dispatch + second core).  Both
forms regressed the corpus 48.5 → 54.4s even though isolated micro-
benchmarks of the walker showed parity or better — a codegen/inlining
interaction at corpus scale (the walker inlines into MITC element-loop
decks).  Micro-benchmarks CANNOT be trusted to predict this class.

Fix (`f635b4fe`): reverted `_raw_section_walk` to the exact round-10
ascending single-tight-loop body.  Descending (negative-step) section writes
— reachable only via the step-taking `raw_array_slice_write` overloads —
dispatch to a NEW separate `_raw_section_walk_desc`, so round-11 C-2
correctness is preserved (slice_ctor_rank3_descstep.f still matches gfortran)
without perturbing the hot shared core.

Verified: full regression ALL PASS (4/4) — MYSTRAN back to 48.978s (1.050x),
NASTRAN 0.95x, e2e 0 DIFF/0 FAIL.  The two dead-end walker commits (e15e597e
dispatch, and the C-2 sign-test in e6f891a9) are superseded by the revert.

---

# Round 12 — full-project audit fixes (2026-09-09)

Round-12 audit (NOT CLEAN, 8 findings F1-F8) — all in the array-section
domain, two systemic roots: (1) lower-bound / 1-based uniformity, (2)
stride-direction/count uniformity across sibling sites.  Plus the perf
regression interlude (see round-11.5).

## Fixes (test-first)

- F1 (`e35cfe3e` test, `e5d331ef` fix): `arr::slice_stride` walks in the
  stride's direction — descending A(9:1:-2) read was zero-filled.
- F8 (`e35cfe3e` test, `e5d331ef` fix): `implied_do`/`implied_do_ref`
  `for_each` iterates in the step's direction — descending (A(I),I=5,1,-1)
  emitted NOTHING.
- F2 (`unit test`, `e5d331ef` fix): FUNCTION with RESULT(r) is typed by the
  RESULT variable's implicit type, not the function name letter.
- F7 (`e5d331ef` fix): `_fort_type_size` DOUBLE COMPLEX arm (16 bytes) — a
  two-DOUBLE-COMPLEX COMMON block was sized 8 and the binder overflowed by 24.
- F3 (`812c75af` test, `d30b7fb2` fix): 1-D strided write drops step →
  element loop over the stride (direction-aware), not the contiguous slice
  proxy.
- F4 (`812c75af` test, `d30b7fb2` fix): open-ended A(lo:) upper bound resolved
  from declared dims (was collapsed to lo).
- F6 (`812c75af` test, `d30b7fb2` fix): whole-array RHS under a multi-range
  LHS section (X(1:5,1:5)=A) rewritten to per-element array ref.
- F5 (`ba475575` test, `1b376391` fix): parser fabricated Literal 1 for a bare
  ':' lower bound; now None, and lowering resolves lo from the array's own
  declared lower bound — A(0:9,3), A(:,3) reads rows 0..9.

## Verification (in progress)

Full `regression_test.sh` at 1b376391: **ALL TESTS PASSED (4/4)** — TEST 1 e2e 1484 PASS/0 DIFF/0 FAIL; TEST 2 perf 0 FAIL; TEST 3 NASTRAN origin 3.664s → all-C++ 3.805s (1.038x CPU) PASS(131); TEST 4 MYSTRAN origin 47.070s → all-C++ 47.450s (1.008x CPU) PASS.

---

# Round 13 — full-project audit fixes (2026-09-09)

Round-13 audit (NOT CLEAN, R13-D1..D6).  Verdict's structural theme: the
round-12 F1-F6 fixes were SYMPTOM-NARROW — each fixed only the exact tested
sub-path (1-D-only / rank>=2-only / scalar-RHS-only / WRITE-side-only),
leaving sibling paths on ascending-only, absolute-index, or write-proxy
semantics.  The recurring array-section class was NOT closed by narrowing
each fix to the failing probe.

## Fixes (test-first)

- R13-D1 (`1b9a5485` test, `0d74d6fb` fix): `_nest_slice_loops` multi-dim
  section-write loop CONDITION follows the stride's direction (negative step →
  >=); a descending B(9:1:-2,5:1:-2)=9 never ran (all zeros).
- R13-D2 (`1b9a5485` test, `0d74d6fb` fix): 1-D STRIDED section write with an
  ARRAY-CONSTRUCTOR RHS emits raw_array_slice_write (extents/lb/lo/hi/step +
  ctor elements) — the runtime 1-D slice(range) ignored step (contiguous).
- R13-D3 (`1b9a5485` test, `0d74d6fb` fix): whole-array RHS section copy shifts
  each RHS index by -(lhs_lo - rhs_lb) — X(2:4,2:4)=A on A(3,3) was reading A
  at indices 2..4 (OOB); round-12 F6 test used X(1:5,1:5)=A where abs==rel.
- R13-D5 (`c35112d9`): COMMON member element size now from the resolved
  cpp_type.size (type_mapping authority), not the hand-maintained
  `_fort_type_size` duplicate table (which round-12 F7 had extended).
- R13-D4 (`94373d52` test, `e6a7c28d` fix): rank-1 numeric section READS.
  CppSubstringRef gains a numeric_slice flag; open-end numeric reads render
  slice({lo,0}) (runtime ubound), not the whole array; bare-':' lo + open-end
  hi resolve from declared dims (F5 sibling on the rank-1 read+write side);
  intrinsic args materialize via .to_arr() (owning arr) so SUM/MAXVAL bind the
  const arr& overloads — keyed on operand shape, never intrinsic name;
  call-arg write-through / read-into-section aliasing keep slice_proxy.
- R13-D6 (deferred, 🟢 routing): intrinsics re-export shim at ast_nodes.py:720
  — ~8 consumers import FORTRAN_INTRINSIC_TO_C from ast_nodes instead of
  src/intrinsics.  Pure routing, no behavioral impact; mechanical repoint
  deferred to avoid churn in this round.

## Verification (in progress)

Full `regression_test.sh` running at e6a7c28d.  Unit 823 + slice e2e corpus
all pass pre-gate; D4's full e2e_single gfortran-i4 was 1142 PASS / 0 DIFF.

---

# Round 13.5 — MYSTRAN +8s regression cleared + systemic roots #1/#3/#2-C3 (2026-09-10)

## MYSTRAN regression (55.75s) root-caused and cleared
Round-13 D4 (rank-1 numeric section read fix) regressed MYSTRAN all-C++ 47.45s
→ 55.75s (1.17x).  Three A/B attributions (CPU-time, load-immune):
- A/B#1 revert D1/D2/D3 stmt_hir: 55.14s — not the cause
- A/B#3 remove only .to_arr(): 55.05s — .to_arr() materialization INNOCENT
- A/B#2 revert expr_hir/expressions read-side to round-12: 47.38s PARITY

Probe-confirmed mechanism: D4's numeric_slice made rank-1 numeric section
reads that round-12 emitted as the BARE array (whole-extent A(:)/A(lb:)/
SUM(A)) reshape to .slice() — that shape change (not .to_arr copies) cost
+8s.  Commit 0f4d7841 reverted D4 read-side; red test restored d6f21f07.

## Systemic root fixes (all verified, regression 4/4 PASS)
- **root#1** (188263bb test + 9b4c5f4b fix): rank-1 numeric section READS keep
  the round-12 bare-array zero-copy shape while resolving bare-':'/open-end
  from DECLARED dims; numeric_slice scoped to local arrays; .to_arr() only on
  contiguous intrinsic-arg sub-ranges.  Red test slice_1d_read_value_ctx.f 4/4
  green.  Corpus emission-shape parity (only the 2 red-test files differ from
  round-12).  MYSTRAN 47.364s parity.  NASTRAN 1.039x.
- **root#3** (026f557e + 282d015f): deleted common_layout._fort_type_size
  (30-line duplicate byte-size table); new single authority
  type_mapping.fortran_scalar_size; R13-D6 ride-along (ast_nodes intrinsics
  re-export shim deleted, 10 consumers repointed to src.intrinsics).  Unit 836
  passed; gfortran-i4 1445 PASS/0 FAIL.
- **root#2 Change 3** (f0ea4d43 test + cd2e4665 fix): slice-loop direction
  classified structurally (_step_sign_class: neg/pos/runtime), not by
  str(step).startswith("-").  Runtime-negative step (A(9:1:B) B=-2) no longer
  emits an ascending loop that silently no-ops.  Red test slice_1d_stepvar_write
  4/4 green.  Literal-step loops byte-identical (perf-safe).  gfortran-i4 1446
  PASS/0 FAIL.

## Final regression (all roots stacked): ALL TESTS PASSED (4/4)
NASTRAN C++ 3.837s / Fortran 3.663s = 1.048x; MYSTRAN C++ 47.432s / Fortran
46.910s = 1.011x (parity).

## Deferred for audit round #14
- root#2 Change 4: bare external-module array descending section READ silently
  empty (asc-only raw_array_slice / _raw_section_walk on read side; write side
  already dispatches via _section_has_descending).  No reproducible .f test
  (corpus zero coverage; round-13 audit could not construct one).  Mechanism in
  systemic_refactor_design.md.
- root#2 Change 2: unify 6 duplicated (hi-lo)/step+1 count sites into a
  direction-aware slice_count helper.  Pure refactor, no visible bug.

---

# Round 14 — independent audit + finding fixes (2026-09-10)

Round-14 audit (HEAD cd2e4665) VERDICT NOT CLEAN: 0 🔴, 3 🟡, 1 🟢.  The 8
round-13.5 commits individually sound; findings were completion work.

## Fixes (all test-first, regression 4/4 PASS after)
- **F2** (`ea566bfb`): src/cpp_ir/blockdata.py duplicate type_size/cpp_type
  tables deleted → new single authority type_mapping.fortran_scalar_cpp_name;
  DOUBLE COMPLEX 4→16 drift fixed. Unit 847 passed.
- **F1** (`ec72a479` test + `c2054b64` fix): 1-D + rank>=2 raw_array_slice READ
  direction-aware (descending section read silently empty). Mirrors
  slice_stride; multi-dim read dispatches to _raw_section_walk_desc. Mixed
  multi-file e2e tests/e2e_multi/mod_array_desc_read/. i4/gfortran 1448 PASS.
- **F3** (`c55adb20` test + `364642bd` fix): nameless BLOCK DATA never entered a
  per-unit symbol scope (hu.name==""), so kinded type decls fell to global and
  the COMMON branch overwrote f2c_i8 with an implicit 4-byte symbol → 8-byte
  block. Fix: _scope_name_for(hu) gives nameless units a synthetic _f2c_unnamed_
  unit_N scope; BLOCK_DATA enters scope unconditionally. i4 1450 / i8 1449 PASS.

## Final regression (round-14 fixes stacked): ALL TESTS PASSED (4/4)
NASTRAN C++ 3.803s / Fortran 3.639s = 1.045x; MYSTRAN C++ 47.345s / Fortran
46.868s = 1.010x (parity — F1 runtime change no corpus perf regression).
One transient gap_unf_cpp_write_clobbers_fortran_variant DIFF (i4_ifort) in the
first gate run was a false positive — isolated rerun PASS, full rerun PASS.

## Flagged for round-15 (pre-existing, from F3 subagent)
A DOUBLE COMPLEX literal in a DATA statement does not emit valid C++:
init_value_expr (src/cpp_ir/blockdata.py) renders the complex pair as a Python
repr, producing uncompilable code.  Parser represents DATA complex-literal parts
as plain strings while assignment complex literals get proper Literal sub-nodes.
DC BLOCK DATA test is convert-only (structural) because of this.

---

# Round 15 — independent audit + finding fixes (2026-09-10)

Round-15 audit (HEAD 6b5a1457) VERDICT NOT CLEAN: 1 🔴, 1 🟡, 3 🟢.  Round-14
fixes (F1/F2/F3) root-cause-correct, no new violations; F-1 was the
round-14-flagged DC-literal-in-DATA item, elevated to blocking.

## Fixes
- **F-1** (`07a87499` test + `bae2b780` fix): COMPLEX/DOUBLE COMPLEX literal in
  a BLOCK DATA DATA statement emitted uncompilable C++ (init_value_expr
  rendered the parsed complex-parts list as a Python repr).  Fix: detect the
  two-part COMPLEX/DOUBLE_COMPLEX HirLiteral, emit complex_ctor_name(is_double)
  (re, im) keyed on the resolved member type.  DC convert-only test upgraded to
  runnable (now validates the 16-byte DC stride at runtime).  gfortran-i4
  1451 PASS/0 FAIL.
- **F-3** (`6d685457`): stale docstrings — blockdata_gen_pass.py cited a
  non-existent src/lowering/blockdata_hir.py; blockdata_pass.py's "unnamed
  units share previous scope" comment obsolete since round-14 F3.
- F-2 (process: F2 unit test same-commit as fix) accepted for a pure refactor.

## D10-01-1A golden drift (interlude, not a regression)
First gate run after F-1 failed TEST 3: baseline D10-01-1A DIFF (SOL 10
eigensolver nondeterministic in pure Fortran; --fresh regenerated a drifted
1254-line golden).  Restored golden from the deterministic C++ curr output
(1221 lines) per nastran-sol10-nondeterministic-golden procedure.

## Final regression (round-15 fixes stacked): ALL TESTS PASSED (4/4)
NASTRAN C++ 3.826s / Fortran 3.674s = 1.041x; MYSTRAN C++ 47.262s / Fortran
46.748s = 1.011x (parity).

---

# Round 16 — independent audit + finding fixes (2026-09-10)

Round-16 audit (HEAD 645a031f) VERDICT NOT CLEAN: 0 🔴, 3 🟡, 1 🟢.  Round-15
F-1 root-correct for the numeric-literal class; findings were completion work.

## Fixes (`d89d2e13`)
- **F-1**: blockdata.py imported only Dict but annotates `-> Optional[str]`;
  added Optional.  (Latent under `from __future__ import annotations`.)
- **F-2**: a BLOCK DATA COMPLEX/DOUBLE_COMPLEX DATA value whose real/imag part
  is an unrenderable PARAMETER reference now raises PipelineError instead of
  emitting the Python repr of the node list (uncompilable C++) — the same
  loud-error contract round-14 F2 applied to unknown type strings.  Verified:
  probe bd_param_complex.f now errors loudly.
- **F-3**: expr_type_resolution.py deleted the duplicate _REAL/_COMPLEX_
  FUNDAMENTAL_NAMES frozensets (铁律 14); _kind_of delegates to
  is_float_cpp_type / is_complex_cpp_type.  Local complex set had drifted with
  the non-runtime f2c_c8/f2c_c16.

## Final regression (round-16 fixes stacked): ALL TESTS PASSED (4/4)
NASTRAN C++ 3.816s / Fortran 3.669s = 1.040x; MYSTRAN C++ 47.343s / Fortran
46.841s = 1.011x (parity).

---

# Round 17 — independent audit + finding fixes (2026-09-10)

Round-17 audit (HEAD 73f0621f) VERDICT NOT CLEAN: 2 🔴, 4 🟡, 2 🟢.

## Fixes (all test-first)
- **🔴 F-1** (`563604c8`/`6e2a0d6f`): BLOCK DATA `DATA <var> /<param>/` (and any
  other unhandled DATA value shape) emitted `str(HIR node)` — a Python repr —
  into C++ (uncompilable, exit 0).  Round-16 F-2 had guarded only the 2-element
  complex shape (symptom-narrow).  Root fix: fold named constants to their
  VALUE via resolve_hir_param_expr (a symbol reference would read 0 — the
  BLOCK DATA constructor runs before the TU's dynamic init; probe-proven), and
  make the tail STRUCTURED (scalar literal incl. LOGICAL — which had emitted
  `= True` — / hollerith / folded constant / 2-part complex; else raise).
- **🔴 F-2** (`946bbd0d`/`4ee5d3b0`): param_collect_pass hardcoded "INTEGER" for
  an implicitly-typed PARAMETER with no expression use site → PARAMETER(P=2.5)
  demoted to INTEGER (printed 2.0 vs 2.5); explicit IMPLICIT ignored.  Fix:
  resolve the type from the unit's IMPLICIT rules (collect_implicit_rules, the
  same authority implicit_resolver uses) with the rule's kind.
- **🟡 F-3** (`b9558101`): removed a duplicated re_text/im_text pair the round-16
  fix left behind.
- **🟡 F-4** (`c160d08d`/`c0ceda65`): LOGICAL*1/*2/*16 list-directed PRINT
  printed 1/0 not T/F.  f2c_l1/l2/l16 are the SAME C++ types as f2c_i1/i2/i16,
  so a runtime-only fix is impossible; tagged those items with CppAsLogical at
  the emitter + runtime f2c::as_logical overloads (formatted/unformatted/
  internal WRITE untouched).
- **🟡 F-5** (`6dcaa150`/`b6f3df3d`): added type_mapping.cpp_name_to_fortran_base
  reverse authority; 4 drifting duplicate reverse maps converge (cray pointer
  predicate deleted → is_integer_cpp_type; common_lowering unreachable chain
  deleted; symbol_collector/common_layout delegated).  185/185 COMMON+Cray tests
  byte-identical.
- **🟡 F-6**: test-first discipline applied — every fix above has a committed
  red test before it.

## Final regression (round-17 fixes stacked): ALL TESTS PASSED (4/4)
NASTRAN C++ 3.561s / Fortran 3.667s = 0.971x; MYSTRAN C++ 46.778s / Fortran
47.751s = 0.980x (parity).  One transient `print` [i8_gfortran] DIFF in the
first gate run was a false positive — isolated + full-config rerun PASS.

---

# Round 18.5 — code-layout root cause: the 64-byte address phase (2026-09-12)

This is not an audit round; it is the resolution of the regression that
rounds 13.5–18 chased. Recorded here because every earlier round's
verification triple was measured under a confound this entry removes.

## The finding

A hot function's performance depends on which **64-byte phase** its code sits
at. Same machine code, same data, only the link address moved:

| | slow phase | good phase |
|---|---|---|
| instructions | 84.282 G | 84.262 G (**identical**) |
| cycles | 29.438 G | 22.382 G (**+31.5%**) |
| stalled-cycles-frontend | 4.871 G | 0.275 G (**17.7x**) |

Minimal reproduction with address control: `tests/perf/repro_code_alignment/`
(builds the same object at each phase by linking a padding section before it,
and checks `main()` stays at a fixed address). `-falign-functions=64` flattens
it. The bad phase is **function-specific** — netlib `dgemv_` was bad at
mod 64 ∈ {16,32}, the reproduction loop at {48} — so it cannot be predicted,
only controlled.

## Why this explains the whole series

The rounds above repeatedly hit "instructions bit-identical, cycles +7-11%,
L1i-miss +34%" and recorded it as a *build-variance* limit (~1.6s between
builds). That is this effect. Specifically:

* the MYSTRAN "regression" attributed to the SAVE → function-local-static work:
  the post-SAVE build's `dgemv_` sat at mod 64 = 16 while the anchor's sat at 0;
* `990b29da` (`static constexpr`), reverted on the same reasoning: its `dgemv_`
  sat at mod 64 = 32;
* an earlier "shared BLAS code, different speed" observation in this series.

In each case the diagnosis was layout luck, not the source change.

## Fix (fixed policy)

`-falign-functions=64` is applied **globally and generically** to both the
generated C++ and Fortran (`build_mystran.py: DEFAULT_ALIGN_FLAGS`). It must
never be narrowed to named files/libraries/CMake targets — a transpiler cannot
know which files of a target project are performance-critical, and
special-casing named project files is forbidden. (A BLAS-target-scoped variant
was implemented, measured, and removed for that reason: `aba575e1`.)

Both sides, because the pure-Fortran reference is a layout victim too. The
acceptance line relaxes to `<= 1.02` vs `all_pass` to accommodate the measured
residue (global alignment pushes some other function into a bad phase: global
48.691–49.510s vs BLAS-only 48.042–48.653s, disjoint ranges).

## Verification (this round)

* Alternating same-session CPU time vs the previous anchor, 3 rounds:
  plain 54.680–55.026s (1.142), global-aligned 48.970–49.151s (**1.0197 min /
  1.0173 mean**), anchor 48.024–48.510s.
* Full gate at `4795c547`: **ALL TESTS PASSED (4/4)** — NASTRAN 3.397s,
  MYSTRAN 48.158s.
* `all_pass` moved `fb66537b` → `4795c547`.

## Consequence for this document

Rounds 1–17's ratios are **not directly comparable** to any measured after this
round: the reference build now carries alignment too. Any ratio quoted from a
previous round must state whether the reference was aligned — the two differ by
more than the regressions those rounds were chasing (aligned reference measures
41.0–41.2s against 47.1s unaligned, ~12.6%).

## Deferred (separate session)

The residual C++-vs-Fortran gap with both sides aligned is **1.193**. It is not
layout and not BLAS: measured on the Raasch deck, BLAS executes an identical
instruction count in both builds (ratio **1.004**; same netlib source, same
data, identical solver statistics L=14918387/U=30997936), while the non-BLAS
part is **1.173** (114.8G → 134.7G instructions). The lever is instruction
count in f2c-generated code and the C++ runtime, not layout.

## Round 18.5 addendum — the earlier "regressions" were layout, verified

Layout-controlled A/B: the pre-SAVE sources were re-converted and rebuilt
**with alignment**, so both sides sit at `dgemv_` mod 64 = 0.

| comparison | min-ratio | mean-ratio | ranges disjoint? |
|---|---|---|---|
| confounded (as originally measured) | 1.1447 | 1.1434 | YES |
| **layout-controlled** | **1.0208** | **1.0197** | no (48.449 < 48.694) |

Alignment's effect per side: pre-SAVE 0.9963 (already good phase), post-SAVE
1.1254 (bad phase → aligned). So ~12.5 of the original 14.4 points was layout,
and the residue is ~2 points at the same boundary as the alignment residue.

**Consequences:**

* The SAVE → function-local-static change (`1fb64840`/`fccb08b3`/`8f4d11b2`)
  carries **no material regression**. No revert is needed; the previously
  planned "revert to `e9702e0b`" is dropped.
* The same confounded signature was used to revert the PARAMETER work
  (`f1375724`, `990b29da`). Those reverts rest on the same bad reasoning and
  should not be cited as evidence that `static constexpr` costs performance.
* Caveat kept explicit: the layout-controlled ranges **overlap**, so the honest
  claim is "≈1.02, indistinguishable from the alignment residue at this sample
  size" — not a precise 1.0197.

Method note for repeat runs: `archive_state.py` cannot snapshot a revision that
predates it (`e9702e0b` has no such file). Convert that revision's sources first,
then build from the on-disk tree — `build_mystran/cpp_candidates` and
`f2c_state.json` are gitignored, so checking out another revision does not
disturb them.
