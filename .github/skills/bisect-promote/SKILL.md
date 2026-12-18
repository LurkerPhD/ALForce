---
name: bisect-promote
description: 'Promote find_bad_apples bisect results (clean/suspect/bad) into f2c_state.json, overwriting it. clean→PASS, bad→F2C_FAIL, suspect→TODO. Trigger words: bisect promote, promote bisect, promote bad apples, 提升 bisect 结果, 覆盖 f2c_state, 生成 f2c_state.'
argument-hint: '[--ckpt PATH] [--state PATH] [--bad-state STATE] — promote bisect results to f2c_state.json'
user-invocable: true
---

# Bisect Promote — bisect_ckpt.json → f2c_state.json

> After a `find_bad_apples.py` bisect, promote its verified results into
> the project state file — **overwriting** the previous `f2c_state.json`.

## When to Use

- A `find_bad_apples.py` run has finished (or reached a good checkpoint)
  and you want the mixed build to follow the bisect verdicts.
- You want to quarantine the known bad apples (keep them on `.f`) and mark
  the rest as PASS / TODO in one step.
- ⚠️ **Overwrite, not merge**: the previous `stem_status` is discarded.

## Usage

```bash
# Default: build_nastran/bisect_ckpt.json -> build_nastran/f2c_state.json
python3 .github/skills/bisect-promote/scripts/bisect_promote.py

# Custom paths
python3 .github/skills/bisect-promote/scripts/bisect_promote.py \
    --ckpt build_nastran/bisect_ckpt.json \
    --state build_nastran/f2c_state.json

# Choose a different state for the bad apples
python3 .github/skills/bisect-promote/scripts/bisect_promote.py --bad-state BUILD_FAIL
```

## Flags

| Flag | Default | Description |
|------|---------|-------------|
| `--ckpt PATH` | `build_nastran/bisect_ckpt.json` | Bisect checkpoint to read |
| `--state PATH` | `build_nastran/f2c_state.json` | Target state file (overwritten) |
| `--bad-state STATE` | `F2C_FAIL` | State assigned to bad apples |

## Mapping

| bisect set | f2c_state | Meaning |
|-----------|-----------|---------|
| `clean` | `PASS` (or `TODO` if demoted) | verified — build + benchmark clean; a MODULE producer with any non-PASS consumer is automatically demoted back to `TODO` (`bisect_promote.py:104-130`) |
| `bad` | `F2C_FAIL` (default) | known failing stem — keep off `.cpp` |
| `suspect` | `TODO` | not yet isolated |

## Safety & Output Boundary

- Aborts on overlapping sets (would silently lose stems).
- Aborts if the checkpoint is missing or lacks `clean`/`suspect`/`bad`.
- Writes ONLY the target `f2c_state.json` file (does not mutate `.alforce/state.db` directly; orchestration/Store sync is handled separately).
- Reports summary counts before/after MODULE dependency demotion (`PASS` / `bad` / `suspect` / `demoted`).

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
