---
name: repair-test-case
description: 'Repair a broken gap test case that made the TDD fixer report need_help (broken test-infra / CMake wiring, not a src/ semantic gap). Fixes only the test infra, verifies the 4-config Fortran baseline and that the test still FAILs for the intended reason, and commits ONLY the repaired test file(s). Trigger words: need_help, 补修案例, 案例坏了, 测试案例修补, 补修测试, repair test case, repair gap test.'
argument-hint: '<entry_id> — broken test entry id (e.g. gap_xxx)'
user-invocable: true
---

# repair-test-case — Repair a Broken Gap Test Case

> Invoked when the TDD fixer reported `conclusion=need_help` because the
> committed test case itself has a **test-infra defect** (CMake wiring, target
> naming, missing `Fortran_MODULE_DIRECTORY`, etc.) so no `src/` edit can make
> it pass.

For standalone/manual invocation outside Temporal TDD orchestration (checking
status queues and manual reopening), see [`MANUAL.md`](MANUAL.md).

## Inputs (automated `u_tdd_repair_test` handoff)

- `entry_id` — failing test entry ID (passed in the prompt)
- Reported `root_cause` in the prompt + `tdd_log/<entry_id>_report.json` (plus
  the newest `tdd_log/tdd_*_<entry_id>.log`)

## Automated Handoff Procedure

1. **Inspect** — read the prompt's `root_cause`, `tdd_log/<entry_id>_report.json`,
   and the newest `tdd_log/tdd_*_<entry_id>.log` to confirm the defect is
   **test infrastructure**, not an alforce semantic gap. Compare the test's
   `CMakeLists.txt` against sibling tests in `tests/e2e_multi/`.
2. **Repair** — fix ONLY test-infra files (typically `tests/**/CMakeLists.txt`).
   - **Never touch `src/`**.
   - **Never weaken the test**: do NOT alter `add_test` / `set_tests_properties`
     oracles, Fortran sources, `f2c_convert.txt`, or expected output.
3. **Verify** (both required before committing):
   - The Fortran reference builds and passes cleanly on all 4 configs
     (`gfortran`/`ifort` × `i4`/`i8`, empty stderr).
   - Run ONLY the repaired case with `--no-sync` and confirm it **still FAILs on current `src/`
     for the intended reason** (`F2C_FAIL` / C++ `BUILD_FAIL` / output `DIFF`) without mutating the todo queue:
     ```bash
     python3 scripts_v2/test.py run --no-sync <entry_id>
     ```
     If the repaired test unexpectedly PASSes, STOP and report (do NOT commit a
     weakened test).
4. **Commit** — commit ONLY the repaired test file(s) with explicit pathspec (never disturbing unrelated staged changes):
   ```bash
   git add -- <repaired test paths>
   git commit --only -m "test: <entry_id> — test-infra fix" -- <repaired test paths>
   ```
   - English commit message only (subject and body).
   - Include NO `src/` files and NO `.mod` build artifacts.
   - **Never unstage or include someone else's staged changes**.
5. **Orchestration boundary** — when running inside automated `TddWorkflow`,
   **do NOT modify the todo table or `.alforce/state.db`**, and do NOT invoke
   `tdd_loop.py --reopen`; orchestration owns queue transitions and cleans up
   the consumed report automatically.
6. **Report** — summarize diagnosis, exact test-infra files changed,
   verification output (`test.py run <entry_id>`), and commit SHA.
