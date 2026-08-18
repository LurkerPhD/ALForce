# Code Review Handoff — audit-remediation series (2026-08-18)

This document hands off the audit-remediation work for an **independent
reviewer** (not the session that produced the changes).  The review scope is
the 15 commits between `688c089f` (audit baseline fix) and `HEAD`
(`b947615a`).  Every commit is individually verified: `python3
scripts_v2/test.py run` (no args) is all-PASS after each, and the final state
is **1139 PASS / 0 FAIL / 0 DIFF** (EXIT=0), unit tests 786 passed,
`check_pass_metadata.py` PASS, determinism PASS (seeds 0/1/2).

## How to review

```
git log --oneline 688c089f..HEAD
git show <commit>          # per-commit diff
python3 scripts_v2/test.py run          # full regression (≈25 min)
python3 -m pytest tests/unit -q -p no:cacheprovider --no-cov
python3 scripts_v2/util/check_pass_metadata.py
python3 scripts_v2/util/check_determinism.py --single tests/e2e_single/2int.f
```

## Commit-by-commit review focus

| # | Commit | Theme | What an independent reviewer should scrutinise |
|---|--------|-------|-----------------------------------------------|
| 1 | `1e5080a5` | gap: `CHARACTER*(N)` star-length symbol | Test-only; reproduces the §10.1 bug (Fortran prints LEN=5, deepf2c printed 0). |
| 2 | `863b2997` | P1 batch: star-length fix, render-text regex removal, module_use degradation warnings, blockdata sink, dup merges, ALLOCATED/descriptor tests | `_parse_star_length` return type changed from `int` to `(length, length_name, length_inquiry)` — check ALL callers updated. `_parse_var_length`/`_parse_common_var_char_len` set `decl.length_name` on unresolved symbols. `_collect_stmt_var_names` dataclass walk — verify it does not miss nested CppIR nodes. |
| 3 | `4f1d627b` | docs pass-count 41 | Pure docs. |
| 4 | `67fc30d1` | `is_descriptor_view`/`is_bare_array_view` predicates | Byte-identical generated code was verified via worktree diff; verify the 8 consumption sites still preserve the assumed-shape-dummy ABI semantics (`unit_hir.py:70` hidden dim params unchanged). |
| 5 | `eaf26bea` | H007 name-resolution gate | `_lookup_in_hosts` restores the current unit (a restore bug cleared it — fixed in `b947615a`). Check H007 acceptance set. |
| 6 | `63f361d2` | `--dump-ir` full IR snapshots | `_hir_unit_to_dict`/`_dataclass_to_dict` serialization — check no lossy fallbacks. |
| 7 | `af289a0a` | obs cleanups + docs (3.10/3.14/3.9) | Behavioural: `traceback.print_exc()` removed (errors still fail the pass via E030); `_pair_data_sequential` single-eval; float literal `lit_type="REAL"`. |
| 8 | `9dc949ad` | gap: multi-target DEALLOCATE | Test-only; verified DIFF on parent, PASS after fix. |
| 9 | `fd6216c7` | DEALLOCATE loop, loud expr fallback, parser dims/len dedup, `src/kind_defaults.py` | `_lower_hir_deallocate` now loops all names — check the external-ref branch per name. `_lower_expr_impl` raises `PipelineError` on unknown HirExpr — verify all 10 subclasses are dispatched. |
| 10 | `9fb1dbd1` | **ExprTypeResolutionPass + H008 gate** | **Primary focus.** 525-line new pass. Review: (a) the 7-class semantic-type table (literal/variable/arrayref/binary/call/member/substring) against lowering's emission-form decisions; (b) `_promote` rank rules (complex>real>integer, same-rank wider kind) vs Fortran F2018 10.1.5; (c) H008 exemption set (intrinsic calls, empty array constructors, their cascades) — is the cascade too broad? |
| 11 | `f5b9e732` | lowering reads semantic field | `_hir_expr_cpp_type` re-reads `expr.cpp_type` + context filters (COMMON/pointee/array) — check the filters preserved byte-identical wrap-around decisions. |
| 12 | `f525c58c` | no defensive getattr on expr types | Only hollerith fallback remains — intentional (channel writes after gate). |
| 13 | `2602e7c7` | `HirCallArg` ABI annotation preservation in slice rewrite; `parse_save` dataclass | `_make_range_replacer` rebuilds `HirCallArg` with arg_abi/char_len preserved — verify nested range replacement still recurses. |
| 14 | `a48760f1` | parser variable_list dedup | `_parse_variable_list(common=True)` routes to the blockname-aware initializer — check COMMON layout byte-identical (regression passed). |
| 15 | `b947615a` | **HIR gate full-corpus completeness + production hardening** | **Primary focus.** 66 real false positives fixed across: PARAMETER names (registered after gate, inferred from declaration), CONTAINS host-association chain (symbol scope + host's external_module_use), USE-imported external-module vars/structs (`external_module_use`/`external_struct_defs`), statement-func implicit fallback, numeric-token names (DATA counts), struct-constructor calls, member-chain slices (`o%items(...)`), keyword=value lefts, unary `+`. `step6_transpile` now FAILs the convert step on H007/H008 instead of absorbing them under `fail_fast=False`. Verify: (a) `_symbol_type` multi-level fallback order (unit→global→host→external→PARAMETER→intrinsic→numeric); (b) the external-PARAMETER `f2c_real` default branch is unreachable when `cpp_type` is always present (verified: `zero` carries `f2c_r8`); (c) the step6 hardening does not over-block legitimate partial conversion. |

## Verification evidence (reproduce on HEAD)

```
$ python3 scripts_v2/test.py run
  1139 PASS / 0 FAIL / 0 DIFF  (EXIT=0)   # 4 compilers × i4/i8, 1168 stems
$ python3 -m pytest tests/unit -q -p no:cacheprovider --no-cov
  786 passed
$ python3 scripts_v2/util/check_pass_metadata.py
  PASS: produces declarations consistent with ctx writes in all 43 pass files
$ python3 scripts_v2/util/check_determinism.py --single tests/e2e_single/2int.f
  PASS: output identical across seeds (0, 1, 2)
```

New tests added by this series: `gap_char_star_len_symbol.f`,
`gap_multi_deallocate.f` (e2e), `test_expr_type_resolution.py`,
`test_fortran_descriptor.py`, `test_kind_defaults.py`, and 5 gate edge-case
tests in `test_hir_validation.py` (PARAMETER, keyword args, numeric tokens,
host association, intrinsic-module constants).

## Remaining open items (deliberately not code-fixed, with reasons)

- `call_abi_classifier.py:97` `collect_hir_var_names` sidecar — not a Rule-8
  violation (excludes call-arg positions; semantically distinct from
  `used_as_variable`); maintain as observation.
- `parse_namelist` reuses `Declaration.common_name`; `parse_equivalence`
  returns a bare dict — style/semantic-coupling items where the change-chain
  (HIR field or new AST class) risk outweighs value; maintain.
- ENTRY collection dual path (`_scan_entry_points` primary +
  `_collect_parser_entries` fallback) — intentional two-source design.
- KB/H infrastructure items: untyped-def assertion hardening,
  diagnostics-with-locations completeness, torture-matrix CI, return
  annotations (100 functions), H6 long functions — no failing test backs
  them; tracked in `AUDIT_REPORT.md`.
