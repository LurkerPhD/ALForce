---
name: convert
description: 'Generic Fortran→C++ preparation. Accepts a project JSON config, scans sources, generates f2c_state.json, runs alforce pipeline. Trigger words: convert fortran, f2c, pipeline, scan.'
argument-hint: '--project PATH [--init] [--resume] [--force] [--target STEM]'
user-invocable: true
---

# convert — Generic Fortran→C++ Preparation

> Accepts a project JSON config file (run from the repo root). Everything else is derived from it and its `protocol`.

1. Reads `--project` JSON (e.g. `configs/f2c_nastran95.json`), resolving relative paths against the repo root for `configs/*.json` (or the config JSON's directory otherwise)
2. Reads the corpus build `protocol` (captured via [`onboard-project`](../../../ALCorpora/skills/onboard-project/SKILL.md))
3. Generates `f2c_state.json` (in resolved `target_dir` / project directory)
4. Runs `run_pipeline.py` → `.cpp/.h` in `cpp_candidates/`

## Project Config Format

```json
{
    "name": "nastran95",
    "protocol": "/path/to/build_nastran/protocol_fortran.json",
    "target_dir": "build_nastran",
    "include_dirs": [],
    "fc": "gfortran",
    "pipeline_args": []
}
```

A missing `protocol` exits with error (`convert_project.py:130`). Relative `target_dir`, `protocol`, and `include_dirs` resolve against the repo root when the config resides under `configs/` (matching `scripts_v2/edd/config.py`), otherwise against the config JSON's directory.

## Usage (from repo root)

```bash
# Fresh scan + convert
python3 .github/skills/convert/scripts/convert_project.py \
    --project configs/f2c_nastran95.json --init

# Merge + re-convert
python3 .github/skills/convert/scripts/convert_project.py \
    --project configs/f2c_nastran95.json --resume --force
```

| Flag | Default | Description |
|------|---------|-------------|
| `--project PATH` | *(required)* | Path to project JSON config |
| `--init` | off | Generate fresh `f2c_state.json` |
| `--resume` | off | Merge with existing state |
| `--no-state` | off | Skip state generation |
| `--force` | off | Re-run pipeline |
| `--target STEM` | all | Specific `subdir/stem` |

## Output (all in config JSON's directory)

```
<project_dir>/
├── f2c_state.json
├── cpp_candidates/
│   ├── <subdir>/*.cpp, *.h
│   ├── common_blocks.{h,cpp}
│   └── _pipeline_done
├── pipeline.log
└── f2c_log/
```

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`edd-loop`](../edd-loop/SKILL.md) | 1-by-1 incremental replacement |
| [`onboard-project`](../../../ALCorpora/skills/onboard-project/SKILL.md) | 语料的私有协议 — 构建的唯一描述 |

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
