---
name: bisect-seed
description: 'Seed a bisect checkpoint JSON from f2c_state.json stems. PASS becomes clean, TODO/WIP/unknown states become suspect, and known failures become bad so find_bad_apples.py --resume starts bisecting suspect. Trigger words: bisect seed, seed bisect, seed checkpoint, 播种 bisect, 从状态生成 checkpoint, f2c_state 转 bisect_ckpt.'
argument-hint: '[--state PATH] [--ckpt PATH] — seed bisect_ckpt.json from f2c_state.json'
user-invocable: true
---

# Bisect Seed — f2c_state.json → bisect_ckpt.json

> The reverse of `bisect-promote`: carry the state file's verdicts into a
> `bisect_ckpt.json` that `find_bad_apples.py --resume` can consume.

## When to Use

- You want `find_bad_apples.py` to keep working on the stems the state
  file has not finished (`TODO`/`WIP`) while treating verified `PASS` stems
  as already clean and known failures as already bad — without re-running
  `find_bad_apples.py` from scratch or re-selecting a population.
- You want to snapshot the state's verdicts into a resumable checkpoint.

## Usage

```bash
# Default: build_nastran/f2c_state.json -> build_nastran/bisect_ckpt.json
python3 .github/skills/bisect-seed/scripts/bisect_seed.py

# Custom paths
python3 .github/skills/bisect-seed/scripts/bisect_seed.py \
    --state build_nastran/f2c_state.json \
    --ckpt build_nastran/bisect_ckpt.json
```

Then start the bisect from the seeded checkpoint:

```bash
python3 scripts_v2/find_bad_apples.py --resume
```

## Flags

| Flag | Default | Description |
|------|---------|-------------|
| `--state PATH` | `build_nastran/f2c_state.json` | Source state file (read-only) |
| `--ckpt PATH` | `build_nastran/bisect_ckpt.json` | Checkpoint to write |

## Mapping

Full, lossless mapping of every state-file stem:

| f2c_state | bisect set | Meaning |
|-----------|-----------|---------|
| `PASS` | `clean` | verified — exempt from bisect |
| `TODO` / `WIP` / any unknown state | `suspect` | unfinished or unrecognized — the population to bisect |
| `BUILD_FAIL` / `DIFF` / `TIMEOUT` / `SLOW` / `CRASHED` / `F2C_FAIL` | `bad` | known failing — keep off `.cpp` |

`pending` is empty and `log_seq` is `0` — this writes `bisect_ckpt.json` only (file layer). Note that orchestrated `BisectWorkflow` prefers existing `bisect_state` rows in `.alforce/state.db` and only reads legacy `bisect_ckpt.json` when no DB row exists (`scripts_v2/orch/bisect_activities.py:531`).

## Safety

- Aborts if the state file is missing, has no `stem_status`, or has no
  stems at all.
- Never modifies `f2c_state.json` — it is read-only here. (`f2c_state.json`
  is still owned exclusively by `edd_loop.py`.)

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
