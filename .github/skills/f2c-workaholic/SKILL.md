---
name: f2c-workaholic
description: 'Multi-action Fortran→C++ pipeline. --action f2c (scan+convert) or --action siege (1-by-1 incremental replacement). Trigger words: f2c-workaholic, siege, incremental conversion.'
argument-hint: '--config PATH --action f2c|siege [--init] [--resume] [--copilot] [--incremental]'
user-invocable: true
---

# f2c-workaholic — Multi-Action Pipeline

> Two actions, one config.

## Actions

| Action | What it does |
|--------|-------------|
| `f2c` | Scan → `f2c_state.json` → pipeline → `cpp_candidates/` |
| `siege` | 1-by-1: pick TODO→WIP, build in `curr/`, benchmark, promote `curr`→`latest` on PASS |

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
# Phase 1: convert all
pypy3 workaholic.py -c f2c_nastran95.json -a f2c --init

# Phase 2: 1-by-1 siege
pypy3 workaholic.py -c f2c_nastran95.json -a siege --resume --incremental

# With copilot auto-fix
pypy3 workaholic.py -c f2c_nastran95.json -a siege --resume --copilot -k
```

| Flag | Action | Description |
|------|--------|-------------|
| `-c`, `--config PATH` | both | Project JSON config |
| `-a`, `--action` | both | `f2c` or `siege` (default) |
| `--init` | f2c | Fresh f2c_state.json |
| `--force` | f2c | Re-run pipeline |
| `-r`, `--resume` | siege | Resume from state |
| `--retry` | siege | Resume + reset non-PASS→TODO |
| `-i`, `--incremental` | siege | Preserve .o for unchanged files |
| `--copilot` | siege | Auto-fix on failure |
| `-k`, `--keep-going` | siege | Continue after failures |
| `-j`, `--jobs N` | both | Parallelism |
| `-m`, `--mode` | both | `debug` / `release` |

## Siege Layout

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
