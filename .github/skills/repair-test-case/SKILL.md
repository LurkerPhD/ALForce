---
name: repair-test-case
description: Repair test-infrastructure defects (CMake wiring, module build order, harness config) on need_help TDD entries without altering Fortran semantics or src/.
---

# Repair Test Case (Test-Infra Only)

- Modify ONLY test-infrastructure files for the target entry (never `src/`, `scripts_v2/`, `tests/blacklist.json`, or `.alforce/state.db`).
- Never weaken assertions, alter Fortran test semantics, or modify `f2c_convert.txt` to make a failing case pass.
- Compare against sibling `tests/e2e_multi/` cases to fix CMake/module dependency wiring.
- Verify the repaired case passes all 4 Fortran reference configs and still FAILS on C++ (`python3 scripts_v2/test.py run --no-sync <entry_id>`).
