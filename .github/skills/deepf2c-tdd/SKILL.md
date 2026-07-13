---
name: deepf2c-tdd
description: 'Inner loop: iterative TDD cycle for deepf2c itself. Picks failing test cases from tests/, invokes agent (copilot/codex) to fix src/, runs full regression. Trigger words: deepf2c tdd, inner loop, fix deepf2c, tdd_loop.py, regression test.'
argument-hint: '[--agent codex|codex] [--wait N] — Iterative TDD repair loop for deepf2c'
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
- After extracting a gap via `extract-f2c-gap`, you need to make it pass

## Workflow

Standard procedure, exactly two commands:

```bash
# 1. Confirm the new gap test fails (optional but recommended)
python3 run.py --filter <test_name>

# 2. Let tdd_loop.py drive the full TDD cycle
python3 tdd_loop.py --update --agent codex
```

`tdd_loop.py --update` handles the rest internally:

1. Run full regression → parse logs → generate `todo.md`
2. Pick first FAIL/DIFF from `todo.md`
3. Call agent to fix `src/`
4. Full regression (`run.py` + `run.py -i8`) — must show 0 FAIL, 0 DIFF
5. Commit fix
6. Repeat until all tests PASS

The `--update` flag ensures `todo.md` is regenerated from the latest build logs
at the start of each iteration. The `--agent` flag selects the backend.

If the agent fails to fix a test case after one iteration (the test still
appears in `todo.md`), `tdd_loop.py` will pick it up again on the next pass.
Manual inspection may be needed for complex cases.

## Tools
```

| Tool | Role |
|------|------|
| `tdd_loop.py` | Automated TDD loop: run tests, pick failure, call agent, repeat |
| `agent_runner.py` | Unified interface for copilot and codex backends |
| `run.py` | CMake-based regression: build Fortran, convert, build C++, compare |
| `run_pipeline.py` | Run deepf2c pipeline stages individually |

## Prompt Template

The `tests` key in `prompt.json` encodes the inner loop instructions sent to the
agent on each iteration. Currently:

1. Fix deepf2c `src/` to make the test PASS
2. Full regression — `run.py` and `run.py -i8`, 0 FAIL, 0 DIFF
3. Update `todo.md`
4. Commit with English message

## Bridge to Outer Loop (Three-Skill Handoff)

**deepf2c-tdd only modifies `src/` and only accepts input from `tests/`.**

This skill is the **third** step in a three-skill pipeline:

```
prod-loop  →  extract-prod-gap  →  deepf2c-tdd  →  prod-loop (verify)
encounters     isolates test      fixes src/       rebuilds + benchmarks
   FAIL          commits it        regresses        promotes on PASS
```

**Entry criteria:** a failing test case must already be committed under `tests/`
before this skill engages. The test was produced by `extract-f2c-gap` from an
outer-loop failure. Do not accept problems directly from prod loop.

**Exit criteria:** full regression (`run.py` + `run.py -i8`) shows 0 FAIL 0 DIFF,
and the fix is committed. Then return control to `prod-loop` for verification.

**Scope:** if a fix requires changes outside `src/` (e.g., documentation),
those must be committed separately from the src/ fix.

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`extract-f2c-gap`](../extract-f2c-gap/SKILL.md) | Bridge: reduce outer-loop failures to minimal test cases |
| [`prod-loop`](../prod-loop/SKILL.md) | Outer loop: 1-by-1 incremental replacement for real projects |
| [`convert`](../convert/SKILL.md) | Bulk f2c conversion pipeline |
