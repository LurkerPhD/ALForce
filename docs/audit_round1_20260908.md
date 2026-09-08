# Audit Round 1 — 2026-09-08

Independent audit of the refactor branch (base = master dd13bf58) following
`.github/skills/code-review/SKILL.md` (铁律) with two priority focus areas:
**A. 唯一真源 / single source of truth** and **B. 修复针对症状而不是根因 /
symptom patches instead of root-cause fixes**.

## Method

A read-only independent subagent swept `src/` against the SKILL iron rules and
AGENTS Rule #8, verifying each finding with real usage/caller evidence and
writing incrementally to a report file (the subagent channel was crash-prone,
so incremental durable writing was essential). Guard/unit tests run: 35 passed
(arch guards, type-name-judgment guards, pass-dependencies, layer-imports).

## Findings

### Confirmed & FIXED

| # | 严重度 | Rule | Location | Fix |
|---|--------|------|----------|-----|
| — | 🔴 | 铁律14 | `src/type_mapping.py:538` `_cpp_type_to_name` | Dead, stale partial duplicate of `abi/types.py::type_to_string` (zero callers, already drifted: missing `omit_rank`, raises on `CppReferenceType`/`CppTemplateType`). **Deleted.** |
| 7 | 🟡 | 铁律14/H5 | `_try_int`/`_INT_RE` in cpp_ir/transform, lowering/stmt_hir, lowering/equiv_hir, passes/lower_to_cppir | 4 byte-identical copies → single `src/pipeline_utils.try_int`. Consumers import it. |
| 2 | 🟡 | 铁律6b/14 | char_to_hollerith, hollerith_resolve_pass `name.startswith("f2c_i"/"f2c_r")` | Added structured `is_float_cpp_type`/`_FLOAT_FUNDAMENTAL_NAMES` in cpp_types; passes now use structured predicates. |
| 3 | 🟢 | 铁律6 | `expr_hir.py` `step.render() != "1"` | Added `is_one_literal` structured predicate. |
| 5 | 🔴 | 铁律8 | `expr_hir.py:2315` function-internal `from src.passes.kind_resolution import _eval_kind_constant` | Relocated evaluator to `src/hir/const_expr.py` (neutral authority). HARDENED `test_layer_imports._get_imports` to descend into function/class/try bodies. |
| 4 | 🟢 | 铁律14 | `infrastructure.py` `common_blocks`, `_purged` ctx fields | Both dead (no consumers). Deleted; purge test rewritten to assert real data-flow discard. |

### Deferred (evidence-based, no failing test exists)

| # | 严重度 | Rule | Location | Why deferred |
|---|--------|------|----------|--------------|
| 1 | 🟡 | 铁律15/Rule8 | `implicit_resolver.py` per-unit `unit_external` re-scan | Traced load-bearing: a bare `EXTERNAL foo` has NO unit-scope symbol (symbol_collector only mints global `is_external`); global `is_procedure()` aggregates all units and cannot answer the per-unit "external in THIS unit" question. A safe fix requires symbol_collector to mint unit-scope EXTERNAL symbols + a dedicated failing test (none exists; current behavior is correct across the external_arg / gap_xfldef corpus). |
| 6 | 🟡 | 铁律8 | passes build CppIR (common_lowering, blockdata_gen, etc.) | Known-unclosed refactoring item `refactoring_status.md` P1-1, pre-existing, not a new regression. Large scope; requires its own test-driven cycle. |

### Not-a-finding (verified)

- `hir_utils.collect_hir_var_names` / `collect_func_calls` feed unit-scope symbol
  annotation + call-ABI classification — the sanctioned Rule-8 path (prior
  review concurred).
- `fortran_fmt_to_cpp` (lowering) vs runtime scanf/printf parsing are different
  layers, not a duplicate.
- `expr_hir._elem_is_numeric` uses `startswith("f2c_*")` — related 铁律 6b shape
  but a BROADER semantic (numeric+complex+logical exclusion of char for Eigen
  storage); needs a dedicated `is_numeric_fundamental_cpp_type` + test. Candidate
  for round 2.

## Verification

- Unit: `python3 -m pytest tests/unit` → **819 passed**
- gfortran e2e: `python3 scripts_v2/test.py run --fc gfortran` → **1423 PASS /
  0 FAIL / 0 DIFF**
- Full `regression_test.sh` (TEST 1 e2e 4-config + TEST 2 perf + TEST 3 NASTRAN
  + TEST 4 MYSTRAN): run in progress at time of writing.
