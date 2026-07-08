---
name: deepf2c-tdd
description: 'Inner loop: iterative TDD cycle for deepf2c itself. Picks failing test cases from tests/, invokes agent (copilot/codex) to fix src/, runs full regression. Trigger words: deepf2c tdd, inner loop, fix deepf2c, loop.py, regression test.'
argument-hint: '[--agent copilot|codex] [--wait N] — Iterative TDD repair loop for deepf2c'
user-invocable: true
---

# deepf2c-tdd — Inner Loop: Iterative TDD Repair

> Improve deepf2c by fixing one failing test case at a time. Each iteration: run
> regression → pick first failure → invoke agent → verify → advance.

## When to Use

- deepf2c has failing tests in `tests/` (DIFF, BUILD_FAIL, or F2C_FAIL)
- You need to fix a deepf2c bug identified by a minimal test case
- After extracting a gap via `extract-f2c-gap`, you need to make it pass

## Workflow

```
run.py regression ──→ all pass? ──→ done 🎉
       │ no
       ▼
pick first FAIL/DIFF from tests/
       │
       ▼
agent (copilot/codex) fixes src/
       │
       ▼
full regression (run.py + run.py -i8)
       │
       ▼
commit fix ──→ back to top
```

## Usage

```bash
# Manual iteration (one fix at a time)
python3 run.py --filter <test_name>   # reproduce the failure
# fix src/ manually or via agent
python3 run.py                        # full regression
GIT_COMMIT="fix: ..." git add src/ && git commit -m "$GIT_COMMIT"

# Automated loop (driven by todo.md)
python3 loop.py --agent copilot
python3 loop.py --agent codex
python3 loop.py --agent copilot --update   # regenerate todo.md each iteration
```

| Tool | Role |
|------|------|
| `loop.py` | Automated TDD loop: run tests, pick failure, call agent, repeat |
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

## Bridge to Outer Loop

**deepf2c-tdd only accepts input from `tests/`.** When a failure surfaces in
the outer loop (siege on NASTRAN-95), it must first be reduced to a minimal
test case by `extract-f2c-gap` and committed under `tests/`. Only then does
this skill engage.

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`extract-f2c-gap`](../extract-f2c-gap/SKILL.md) | Bridge: reduce outer-loop failures to minimal test cases |
| [`f2c-siege`](../f2c-siege/SKILL.md) | Outer loop: 1-by-1 incremental replacement for real projects |
| [`convert`](../convert/SKILL.md) | Bulk f2c conversion pipeline |
