# Audit Series — 2026-09-08 (Round 1 + Round 2)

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
