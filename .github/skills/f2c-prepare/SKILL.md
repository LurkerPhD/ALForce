---
name: f2c-prepare
description: 'Scan a Fortran source tree, generate f2c_state.json, and run deepf2c pipeline to produce .cpp/.h files. Generic — not NASTRAN-specific. Trigger words: f2c prepare, scan fortran, pipeline, f2c batch, init state, create f2c_state.'
argument-hint: '[--build-dir PATH] [--jobs N] [--init] [--resume] [--force] [--target STEM] — Scan sources, init state, convert .f → .cpp'
user-invocable: true
---

# f2c-prepare — Fortran Source Discovery & Pipeline

> 1. Scans a Fortran source tree and generates `f2c_state.json`
> 2. Runs `run_pipeline.py` on all source files, produces `.cpp/.h`

This skill does **scan + conversion** — no build, no benchmark, no state machine loop.

## When to Use

- **First conversion** — scan sources, generate state, run pipeline (all in one step)
- **Re-scan** — update `f2c_state.json` after adding/removing source files
- **Re-conversion** — after deepf2c changes, regenerate `.cpp/.h` for all files
- **Standalone** — generate `.cpp/.h` without building

## Usage

```bash
# Full scan + convert (fresh f2c_state.json, all stems → TODO)
pypy3 .github/skills/nastran95-convert/scripts/convert_nastran95.py --init

# Merge with existing state (keep PASS, add new stems as TODO)
pypy3 .github/skills/nastran95-convert/scripts/convert_nastran95.py --resume

# Force re-conversion (ignore existing f2c_temp/)
pypy3 .github/skills/nastran95-convert/scripts/convert_nastran95.py --force

# Specific targets only
pypy3 .github/skills/nastran95-convert/scripts/convert_nastran95.py --target mis/adri
```

| Flag | Default | Description |
|------|---------|-------------|
| `--build-dir PATH` | `build_nastran/nastran_cpp/` | Where `f2c_temp/` and `f2c_state.json` live |
| `-j`, `--jobs N` | 1 | Parallelism passed to pipeline |
| `--init` | off | Generate fresh `f2c_state.json` (all stems → TODO) |
| `--resume` | off | Merge with existing state (preserve PASS/WIP) |
| `--no-state` | off | Skip state generation (convert only) |
| `--force` | off | Re-run pipeline even if `_pipeline_done` sentinel exists |
| `--target STEM` | all | Specific `subdir/stem` to convert (repeatable) |
| `--timeout N` | 1800 | Pipeline timeout in seconds |

## Output

```
build_dir/
├── f2c_state.json          # {"stem_status": {"mis/adri.f": "TODO", ...}, ...}
├── f2c_temp/               # Pipeline output
│   ├── mis/*.cpp, *.h
│   ├── mds/*.cpp, *.h
│   ├── bd/*.cpp, *.h
│   ├── common_blocks.{h,cpp}
│   └── _pipeline_done      # Sentinel
├── pipeline.log            # Full pipeline stdout/stderr
└── f2c_log/
    ├── pipeline_failed.txt  # Files with [FAIL] markers
    └── fallback_files.txt   # Files without .cpp output
```

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`f2c-workaholic`](../f2c-workaholic/SKILL.md) | State machine + build + benchmark loop (calls this skill) |
| [`nastran95-build`](../nastran95-build/SKILL.md) | Compile from state |
| [`nastran95-benchmark`](../nastran95-benchmark/SKILL.md) | Verification tests |
| [`nastran95-build-cpp`](../nastran95-build-cpp/SKILL.md) | Original monolithic script (kept for comparison) |
