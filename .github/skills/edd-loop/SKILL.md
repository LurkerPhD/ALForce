---
name: edd-loop
description: 'Outer loop: 1-by-1 incremental Fortran→C++ replacement on a real project. Production-driven development — calls alforce externally via convert, builds mixed Fortran/C++, runs benchmark, promotes on PASS. Trigger words: edd-loop, edd loop, incremental replacement, outer loop, edd_loop.'
argument-hint: '<resume|reset|retry|allcpp|stop> -c CONFIG [--fix] [--agent PROFILE] [-i] [--keep-going] [-m debug|release] [--runtime-mode bisect|stem]'
user-invocable: true
---

# edd-loop — Outer Loop: Production-Driven Incremental Replacement

> **🚫 Never modify `src/`.** This skill is only authorized to add test cases
> (single `.f` files or multi-file directories) under `tests/`. Any alforce
> source fix must be delegated to `alforce-tdd` via the bridge below.
>
> Allowed write operations:
> - `tests/` — adding isolated test cases
> - Project config (JSON) — edd loop setup
> - `f2c_state.json` — **read-only exported view** from `<repo>/.alforce/state.db` (managed by `edd_loop.py` / `alforce_cli.py` only; never edit directly)

> One-by-one incremental Fortran→C++ replacement on a real production project
> (e.g. NASTRAN-95). Each stem is converted, built, and benchmarked
> before advancing. The edd loop is driven by `edd_loop.py`.

## When to Use

- You have a real Fortran project that has been through `convert` (initial bulk f2c)
- You want to incrementally replace Fortran files with C++ translations
- Each replacement is verified by the full benchmark suite before accepting

## Prerequisites

The target project must have been through initial conversion via `convert`:

```bash
python3 .github/skills/convert/scripts/convert_project.py \
    --project configs/f2c_nastran95.json --init
```

## Config JSON (e.g. `configs/f2c_nastran95.json`, `configs/f2c_tblite.json`)

Every corpus config is protocol-driven (`protocol` captured by [`onboard-project`](../../../ALCorpora/skills/onboard-project/SKILL.md)):

```json
{
    "name": "nastran95",
    "protocol": "/path/to/build_nastran/protocol_fortran.json",
    "target_dir": "build_nastran",
    "fc": "gfortran",
    "mode_flags": {
        "debug": ["-O0", "-g"],
        "release": ["-O2"]
    }
}
```

## Usage

```bash
# Start or resume edd loop (via unified CLI; always use default --agent claude unless instructed otherwise)
python3 scripts_v2/alforce_cli.py run edd -c configs/f2c_nastran95.json --action resume --fix --agent claude --keep-going

# Or direct edd_loop.py positional action (scripts_v2/edd_loop.py:142-185)
python3 scripts_v2/edd_loop.py resume -c configs/f2c_nastran95.json --fix --agent claude --keep-going

# Graceful stop at next unit boundary (Temporal signal, exit 76)
python3 scripts_v2/edd_loop.py stop -c configs/f2c_nastran95.json

# Watch live status
python3 scripts_v2/alforce_cli.py watch
```

| Flag / Action | Description |
|---|---|
| `resume\|reset\|retry\|allcpp\|stop` | Positional action (required): resume from `state.db`, reset stems to TODO, retry non-PASS, all-C++ baseline check, or send stop signal |
| `-c`, `--config PATH` | Project JSON config (default: `f2c_nastran95.json`; pass `configs/f2c_<name>.json` from repo root) |
| `-i`, `--incremental` | Preserve `.o` files for unchanged stems |
| `--fix` | Auto-fix single-stem failures (`et_agent` → verify → `tdd_loop` → reconvert) |
| `--agent` | Agent profile from `configs/config.json["agent"]` (`claude`, `agy`, `codex`; default: `claude`) |
| `--keep-going` | Continue after stem failures |
| `-m`, `--mode` | Build mode: `debug` or `release` |
| `--runtime-mode` | Phase 3 runtime verification strategy: `bisect` (default) or `stem` |

## Prod Loop Layout

```
target_dir/
├── f2c_state.json
├── curr/                 # Current build
├── latest/               # Last known-good (curr renamed on PASS)
├── cpp_candidates/
└── f2c_log/
```

## Strategy

Default: first `TODO`→`WIP`, build+bench, →`PASS` or `XXX_FAIL`, advance.
Extensible via `_strategy_next_key()`.

## Three-Skill Handoff (Prod → Extract → TDD)

When edd loop encounters a stem that alforce cannot convert correctly,
**do not touch `src/` under any circumstances.** The fix follows a strict
three-skill pipeline:

```
edd-loop                    # encounters FAIL/DIFF
  │
  ▼
f2c-error-to-test            # 1. isolate minimal test case under tests/
  │                          # 2. script commits it (et_commit) — agent leaves it UNTRACKED
  ▼
alforce-tdd                  # 3. fix src/ driven by the new test case
  │                          # 4. 4-config full regression (scripts_v2/test.py run)
  ▼
edd-loop (resume)           # 5. rebuild + benchmark {key}
                             # 6. PASS → advance; FAIL → revisit
```

The `configs/config.json` `prompt.error_to_test` and `prompt.error_to_test_baseline` templates encode this handoff. When `--fix` is
active and a stem fails, the agent is prompted to:

1. Investigate (no `src/` changes)
2. Call `f2c-error-to-test` to produce a minimal test case
3. **Leave the test case untracked under `tests/` and STOP** — the script
   (`et_collect_tests` → `et_commit`) verifies and commits it with a `gap:`
   message and the `{user}/{agent}` author.  **The agent must NOT run any git
   write command itself**: `et_collect_tests` only collects untracked files,
   so an agent-committed test is invisible and the loop retries forever
   (observed: SURFACE_FIT extraction loop).
4. Switch context to `alforce-tdd` to fix `src/`
5. Return to edd loop verification on the next iteration

**Key rules:**
- A single `--fix` invocation must never mix test-case creation and `src/`
  modification in the same commit
- Any legal test case alforce fails on is independently valuable — the script
  commits it without worrying whether it fully reproduces the original problem
- The edd loop will re-verify the original stem on the next iteration


## Related Skills

| Skill | Purpose |
|-------|---------|
| [`convert`](../convert/SKILL.md) | Initial bulk f2c conversion (prerequisite) |
| [`alforce-tdd`](../alforce-tdd/SKILL.md) | Inner loop: fix alforce via TDD |
| [`f2c-error-to-test`](../f2c-error-to-test/SKILL.md) | Bridge: reduce failures to minimal test cases |
| [`onboard-project`](../../../ALCorpora/skills/onboard-project/SKILL.md) | 语料的私有协议与验收计划（构建协议 + `verification_plan.json`） |

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
