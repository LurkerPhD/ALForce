---
name: edd-loop
description: 'Outer loop: 1-by-1 incremental Fortran→C++ replacement on a real project. Production-driven development — calls deepf2c externally via convert, builds mixed Fortran/C++, runs benchmark, promotes on PASS. Trigger words: edd-loop, edd loop, incremental replacement, outer loop, edd_loop.'
argument-hint: '--config PATH [--resume] [--fix AGENT] [--incremental] [--keep-going] — EDD loop: 1-by-1 incremental replacement'
user-invocable: true
---

# edd-loop — Outer Loop: Production-Driven Incremental Replacement

> **🚫 Never modify `src/`.** This skill is only authorized to add test cases
> (single `.f` files or multi-file directories) under `tests/`. Any deepf2c
> source fix must be delegated to `deepf2c-tdd` via the bridge below.
>
> Allowed write operations:
> - `tests/` — adding isolated test cases
> - Project config (JSON) — edd loop setup
> - `f2c_state.json` — edd loop state (managed by edd_loop.py only)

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
pypy3 .github/skills/convert/scripts/convert_project.py \
    --project <target>/f2c_nastran95.json --init
```

## Config JSON (`f2c_nastran95.json`)

```json
{
    "target_dir": "/path/to/build_nastran",
    "source_dirs": ["path/to/source/mis", ...],
    "include_dirs": [...],
    "fc": "gfortran",
    "pipeline_args": []
}
```

## Usage

```bash
# Start or resume edd loop
pypy3 scripts_v2/edd_loop.py -c f2c_nastran95.json -a edd --resume --incremental

# With auto-fix
pypy3 scripts_v2/edd_loop.py -c f2c_nastran95.json -a edd --resume --fix -k
```

| Flag | Description |
|------|-------------|
| `-c`, `--config PATH` | Project JSON config (required) |
| `-r`, `--resume` | Resume from saved `f2c_state.json` |
| `--retry` | Resume + reset non-PASS stems to TODO |
| `-i`, `--incremental` | Preserve `.o` files for unchanged stems |
| `--fix` | Auto-fix failures via agent (profile from `config.json["agent"]`) |
| `--agent` | Agent profile name from `config.json["agent"]` (default: first) |
| `-k`, `--keep-going` | Continue after build/benchmark failures |
| `-j`, `--jobs N` | Parallel build jobs |
| `-m`, `--mode` | Build mode: `debug` or `release` |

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

When edd loop encounters a stem that deepf2c cannot convert correctly,
**do not touch `src/` under any circumstances.** The fix follows a strict
three-skill pipeline:

```
edd-loop                    # encounters FAIL/DIFF
  │
  ▼
f2c-error-to-test            # 1. isolate minimal test case under tests/
  │                          # 2. script commits it (et_commit) — agent leaves it UNTRACKED
  ▼
deepf2c-tdd                  # 3. fix src/ driven by the new test case
  │                          # 4. full regression (run.py + run.py -i8)
  ▼
edd-loop (resume)           # 5. rebuild + benchmark {key}
                             # 6. PASS → advance; FAIL → revisit
```

The `config.json` `nastran` template encodes this handoff. When `--fix` is
active and a stem fails, the agent is prompted to:

1. Investigate (no `src/` changes)
2. Call `f2c-error-to-test` to produce a minimal test case
3. **Leave the test case untracked under `tests/` and STOP** — the script
   (`et_collect_tests` → `et_commit`) verifies and commits it with a `gap:`
   message and the `{user}/{agent}` author.  **The agent must NOT run any git
   write command itself**: `et_collect_tests` only collects untracked files,
   so an agent-committed test is invisible and the loop retries forever
   (observed: SURFACE_FIT extraction loop).
4. Switch context to `deepf2c-tdd` to fix `src/`
5. Return to edd loop verification on the next iteration

**Key rules:**
- A single `--fix` invocation must never mix test-case creation and `src/`
  modification in the same commit
- Any legal test case deepf2c fails on is independently valuable — the script
  commits it without worrying whether it fully reproduces the original problem
- The edd loop will re-verify the original stem on the next iteration


## Related Skills

| Skill | Purpose |
|-------|---------|
| [`convert`](../convert/SKILL.md) | Initial bulk f2c conversion (prerequisite) |
| [`deepf2c-tdd`](../deepf2c-tdd/SKILL.md) | Inner loop: fix deepf2c via TDD |
| [`f2c-error-to-test`](../f2c-error-to-test/SKILL.md) | Bridge: reduce failures to minimal test cases |
| [`nastran95-build`](../nastran95-build/SKILL.md) | Build NASTRAN from f2c_state.json |
| [`nastran95-benchmark`](../nastran95-benchmark/SKILL.md) | Benchmark verification |

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
