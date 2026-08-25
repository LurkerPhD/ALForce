---
name: repair-test-case
description: 'Repair a broken gap test case that made the TDD fixer report need_help. Trigger: an entry in todo_v2.yml sits in skip because tdd_log/<entry>_report.json has conclusion=need_help — the committed test itself cannot build/run (build-config / test-infra defect). Fixes only the test infra (e.g. CMakeLists.txt wiring), verifies the test still FAILs for the intended reason, commits the repair separately, and reopens the entry for TDD. Trigger words: need_help, 补修案例, 案例坏了, 测试案例修补, 补修测试, repair test case, repair gap test.'
argument-hint: 'entry_id — the skip entry id from todo_v2.yml (e.g. gap_xxx)'
user-invocable: true
---

# repair-test-case — Repair a Broken Gap Test Case

> Triggered ONLY by a `need_help` conclusion: the TDD fixer declared the
> committed test case itself is broken (build config / infra), so no `src/`
> fix can make it pass. The TDD loop moved the entry to `skip` and stopped.
> This skill repairs the **test**, then reopens the entry so TDD retries the
> real fix.

## When to Use

- `todo_v2.yml` has a `skip:` entry whose report
  `tdd_log/<entry_id>_report.json` carries `"conclusion": "need_help"`.
- The TDD loop stopped with a message like
  `conclusion=need_help — <id> moved to skip (human review)`.

The fixer's `root_cause` explains why: usually the test cannot build under
`test.py` for an infra reason (e.g. CMakeLists wiring — a module compiled by
two targets without `Fortran_MODULE_DIRECTORY`, missing link/include lines,
wrong target composition).

## Inputs

| Input | Meaning |
|-------|---------|
| `entry_id` | The skip entry id from `todo_v2.yml`, e.g. `gap_xxx` |

## Procedure

1. **Locate** — read `todo_v2.yml` (`skip:` section) for the entry; read its
   report `tdd_log/<entry_id>_report.json` (the `root_cause` field) and the
   newest `tdd_log/tdd_*_<entry_id>.log` to understand why the fixer hit
   `need_help`.
2. **Diagnose** — confirm the defect is **test infra**, not a deepf2c
   semantic gap. Compare the test's `CMakeLists.txt` with sibling tests in
   `tests/e2e_multi/` for the standard pattern (module dirs, target
   composition, include/link lines, `deepf2c_add_convert` wiring).
3. **Repair** — fix only the test-infra file(s), typically
   `tests/**/CMakeLists.txt`. Never weaken the test: do NOT touch
   `add_test` / `set_tests_properties` semantics, sources, `f2c_convert.txt`,
   or any expected output — those define the reproduction intent and are
   immutable here.
4. **Verify** — must hold before reopening:
   - The Fortran reference builds and runs on all 4 configs
     (gfortran/ifort × i4/i8).
   - The test **still FAILs on the current `src/` for the intended reason**
     (conversion / C++ build / output DIFF). A repaired test that PASSes
     means the gap is already closed or the repair weakened the test — STOP
     and report to the user instead of reopening.
   - Run the single test, not the full suite:
     `python3 scripts_v2/test.py run <entry_id>`
5. **Commit** — stage ONLY the repaired test file(s) and commit separately
   (one commit, one layer; no `src/` files in this commit):
   - `git add -- <repaired test paths>`
   - `git commit -m "test: <entry_id> — test-infra fix"`
   - Commit message MUST be in English (repo hard rule).
6. **Reopen** — `python3 scripts_v2/tdd_loop.py --reopen <entry_id>` so the
   next TDD run re-dispatches the entry with the working test.
7. **Report** — summarize the diagnosis, the exact infra change, the
   verification output, the commit, and the reopen status.

## Example

```bash
# entry gap_select_case_call_missing_include is skip; report says need_help
# root_cause: gap_outa_interface.f90 compiled by two targets without
# Fortran_MODULE_DIRECTORY → ninja "multiple rules generate", test.py gate
# cannot build it.
python3 scripts_v2/test.py run gap_select_case_call_missing_include  # BUILD_FAIL (infra)
# fix the wiring in tests/e2e_multi/.../CMakeLists.txt (module dir, ...)
python3 scripts_v2/test.py run gap_select_case_call_missing_include  # FAILs for the real gap
git add tests/e2e_multi/gap_select_case_call_missing_include/CMakeLists.txt
git commit -m "test: gap_select_case_call_missing_include — test-infra fix"
python3 scripts_v2/tdd_loop.py --reopen gap_select_case_call_missing_include
```

## Constraints

- **Repair, never weaken** — the verification oracle (`add_test` /
  `set_tests_properties` / compared outputs) is the reproduction intent and
  must not change. Only build wiring.
- **Still-failing gate** — a repaired test that now PASSes is a red flag
  (gap already closed or repair weakened it); report to the user, do not
  reopen.
- **Separate commit** — only the repaired test files; never mix `src/`.
- **English commit message** only.
- **Do not run `git push`.**
- **Temp files** only under `.gitignore`-covered dirs (e.g. `/tmp/opencode`,
  `build_*/`); never under a directory `.gitignore` does not cover.
- **No `.mod` artifacts** — `.mod` files are Fortran compiler artifacts;
  confirm `git status` shows none under the staged paths.
