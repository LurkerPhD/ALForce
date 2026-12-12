---
name: convert
description: 'Generic Fortran→C++ preparation. Accepts a project JSON config, scans sources, generates f2c_state.json, runs alforce pipeline. Trigger words: convert fortran, f2c, pipeline, scan.'
argument-hint: '--project PATH [--init] [--resume] [--force] [--target STEM]'
user-invocable: true
---

# convert — Generic Fortran→C++ Preparation

> Accepts a project JSON config file. Everything else is derived from it.

1. Reads `--project` JSON (e.g. `f2c_nastran95.json`)
2. Scans all Fortran sources under `source_dirs`
3. Generates `f2c_state.json` (in the same dir as the config)
4. Runs `run_pipeline.py` → `.cpp/.h` in `cpp_candidates/`

## Project Config Format

```json
{
    "source_dirs": ["path/to/source/mis", "path/to/source/mds"],
    "include_dirs": ["path/to/source/mis", "path/to/source/mds"],
    "fc": "gfortran",
    "pipeline_args": []
}
```

Relative paths are resolved against the config JSON's directory.

## Usage

```bash
# Fresh scan + convert
python3 convert/scripts/convert_project.py \
    --project build_nastran/nastran_cpp/f2c_nastran95.json --init

# Merge + re-convert
python3 convert/scripts/convert_project.py \
    --project build_nastran/nastran_cpp/f2c_nastran95.json --resume --force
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
| [`onboard-corpus`](../onboard-corpus/SKILL.md) | 语料的私有协议 — 构建的唯一描述 |

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
