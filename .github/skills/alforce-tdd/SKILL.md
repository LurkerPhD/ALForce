---
name: alforce-tdd
description: 'Inner loop: iterative TDD cycle for alforce itself. Picks open test cases from .alforce/state.db, invokes agent (configs/config.json) to fix src/, runs full 4-config regression, and commits verified src/ fixes via orchestration. Trigger words: alforce tdd, inner loop, fix alforce, tdd_loop.py, regression test.'
argument-hint: '[--entry ENTRY_ID] — Iterative TDD repair loop for alforce'
user-invocable: true
---

# alforce-tdd — Inner Loop: Iterative TDD Repair

> **🔧 This is the only layer authorized to modify `src/`.** Every change must
> be driven by a committed failing test case in `tests/`. No speculative fixes,
> no "while we're here" refactors.

## When to Use

- alforce has failing tests in `tests/` (`open` entries in `.alforce/state.db`)
- You need to drive or inspect a fix for a minimal gap test case under `tests/`

## Automated Workflow & Delivery Contract

Run via Temporal orchestration (agent selected by `agent_roles` in `configs/config.json` or `configs/default_config.json`):

```bash
# Preferred unified CLI entry (starts TddWorkflow on Temporal)
python3 scripts_v2/alforce_cli.py run tdd

# Single open entry
python3 scripts_v2/alforce_cli.py run tdd --entry <entry_id>

# Legacy wrapper forwarding to the same Temporal TddWorkflow
python3 scripts_v2/tdd_loop.py
```

Configured agent profiles and `agent_roles` bindings live in [`configs/default_config.json`](../../../configs/default_config.json) (gitignored local override: `configs/config.json`) (`claude`, `agy`, `codex`).

When an automated `tdd_agent_fix` task runs (`prompt.tdd` in `configs/config.json`):

1. Inspect the failing entry (`python3 scripts_v2/test.py run --no-sync <entry_id>`) and `src/alforce/` root cause (pass `--no-sync` so diagnostic runs do not mutate the queue).
2. Modify ONLY `src/` (never edit/weaken `tests/`, never create new test files, never run `git commit`, never run `test.py run` without `--no-sync`, and never modify `.alforce/state.db`).
3. Write the report contract `tdd_log/<entry_id>_report.json` (`schema_version`, `id`, `conclusion: fixed|not_fixed|need_help`, `root_cause`, `files_changed` listing only modified `src/...` paths, `verification`) and stop.
4. Orchestration (`u_tdd_targeted_verify` → `u_tdd_full_regression` via `scripts_v2/test.py run` across all 4 configs → `u_tdd_commit_src`) handles regression gating and `git commit --only` (`ALForce-Unit:` trailer).

If regression fails or another test breaks, `TddWorkflow` keeps the entry `open` for retry (up to `max_iterations`). If `conclusion == "need_help"` (test-infra defect), `TddWorkflow` dispatches [`repair-test-case`](../repair-test-case/SKILL.md).

## Bridge to Outer Loop (Three-Skill Handoff)

```
edd-loop  →  edd-error-to-test  →  alforce-tdd  →  edd-loop (resume)
encounters     leaves untracked     scripts verify   rebuilds + verifies
FAIL/DIFF      gap_* -> script      & commit src/    reconverted stem
```

- **Entry criteria:** a failing test case is committed under `tests/` and registered as `open` in `.alforce/state.db`.
- **Exit criteria:** 4-config full regression (`python3 scripts_v2/test.py run`) passes with 0 FAIL / 0 DIFF and `Todo: open == 0 && pending == 0`.

## Reference Notes (outside automated TDD `src/` edits)

Automated TDD agents are restricted to `src/` and `tdd_log/<id>_report.json` only. During separate manual maintenance or documentation updates:

- **KB (`刀盾`) upload API** (only when authorized to record verified compiler/ABI facts): write markdown under `/home/lurker/rag/kb/刀盾/<分类>/` via `POST http://127.0.0.1:8000/api/upload` (`search_kb("刀盾", "<关键词>")` to verify), and update `ALCorpora/skills/onboard-project/` if corpus-specific.
- **Cross-language unit I/O note (NASTRAN mixed build)**: Fortran `OPEN(UNIT=5, FILE=...)` is hidden from C++ `UnitManager` stdin preconnect; on gfortran, weak symbol bridge `_gfortran_st_inquire` inspects `OPENED+NAME` to adopt the unit; fd-number probing / `/proc/self/fd` scanning / ifort private keytable reverse-engineering are not portable (see KB `fortran-standard/04-混合构建跨语言unit-IO同步.md`).

## Related Skills

| Skill | Purpose |
|---|---|
| [`f2c-error-to-test`](../f2c-error-to-test/SKILL.md) | Reduce standalone failures to minimal test cases |
| [`repair-test-case`](../repair-test-case/SKILL.md) | Repair broken test infra on `need_help` |
| [`edd-loop`](../edd-loop/SKILL.md) | Outer loop: corpus incremental replacement |
| [`convert`](../convert/SKILL.md) | Bulk f2c conversion pipeline |
