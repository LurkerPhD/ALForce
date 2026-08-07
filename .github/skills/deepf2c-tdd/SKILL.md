---
name: deepf2c-tdd
description: 'Inner loop: iterative TDD cycle for deepf2c itself. Picks failing test cases from tests/, invokes agent (profile from config.json["agent"]) to fix src/, runs full regression. Trigger words: deepf2c tdd, inner loop, fix deepf2c, tdd_loop.py, regression test.'
argument-hint: '[--agent PROFILE] — Iterative TDD repair loop for deepf2c'
user-invocable: true
---

# deepf2c-tdd — Inner Loop: Iterative TDD Repair

> **🔧 This is the only skill authorized to modify `src/`.** Every change must
> be driven by a committed failing test case in `tests/`. No speculative fixes,
> no "while we're here" refactors.

> Improve deepf2c by fixing one failing test case at a time. Each iteration: run
> regression → pick first failure → invoke agent → verify → advance.

## When to Use

- deepf2c has failing tests in `tests/` (DIFF, BUILD_FAIL, or F2C_FAIL)
- You need to fix a deepf2c bug identified by a minimal test case
- After extracting a gap via `f2c-error-to-test`, you need to make it pass

## Workflow

Standard procedure:

```bash
# 1. Generate todo.md from latest build logs
python3 run.py --update-only

# 2. Let tdd_loop.py drive the full TDD cycle
python3 tdd_loop.py --agent opencode1   # optional: select agent profile
```

`tdd_loop.py` handles the rest internally:

1. Read `todo.md` → pick first FAIL/DIFF
2. Call agent (profile from `config.json["agent"]`, or `--agent`) to fix `src/`
3. Full regression via `python3 run.py` (all 4 configs) — must show 0 FAIL, 0 DIFF
4. Commit fix via the [`commit-fix`](../commit-fix/SKILL.md) skill (English message)
5. Repeat until all tests PASS

The agent backend is a profile in `config.json["agent"]`; `--agent` selects it.

If the agent fails to fix a test case after one iteration (the test still
appears in `todo.md`), `tdd_loop.py` will pick it up again on the next pass.
Manual inspection may be needed for complex cases.

## Tools
```

| Tool | Role |
|------|------|
| `tdd_loop.py` | Automated TDD loop: run tests, pick failure, call agent, repeat |
| `agent_runner.py` | Unified interface for profiles defined in `config.json["agent"]` |
| `run.py` | CMake-based regression: build Fortran, convert, build C++, compare |
| `run_pipeline.py` | Run deepf2c pipeline stages individually |
| [`commit-fix`](../commit-fix/SKILL.md) | Commits a passed fix via the agent (English message, staged paths only) |

## Prompt Template

The `prompt.tdd` key in `config.json` encodes the inner loop instructions sent to the
agent on each iteration. Currently:

1. Fix deepf2c `src/` to make the test PASS
2. Full regression — `run.py` and `run.py -i8`, 0 FAIL, 0 DIFF
3. Update `todo.md`
4. Commit with English message via the [`commit-fix`](../commit-fix/SKILL.md) skill
   (`prompt.commit_fix` in `config.json`)

## Bridge to Outer Loop (Three-Skill Handoff)

**deepf2c-tdd only modifies `src/` and only accepts input from `tests/`.**

This skill is the **third** step in a three-skill pipeline:

```
edd-loop  →  edd-error-to-test  →  deepf2c-tdd  →  edd-loop (verify)
encounters     isolates test      fixes src/       rebuilds + benchmarks
   FAIL          commits it        regresses        promotes on PASS
```

**Entry criteria:** a failing test case must already be committed under `tests/`
before this skill engages. The test was produced by `f2c-error-to-test` from an
outer-loop failure. Do not accept problems directly from edd loop.

**Exit criteria:** full regression (`run.py` + `run.py -i8`) shows 0 FAIL 0 DIFF,
and the fix is committed. Then return control to `edd-loop` for verification.

**Scope:** if a fix requires changes outside `src/` (e.g., documentation),
those must be committed separately from the src/ fix.

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`f2c-error-to-test`](../f2c-error-to-test/SKILL.md) | Bridge: reduce outer-loop failures to minimal test cases |
| [`edd-loop`](../edd-loop/SKILL.md) | Outer loop: 1-by-1 incremental replacement for real projects |
| [`convert`](../convert/SKILL.md) | Bulk f2c conversion pipeline |
