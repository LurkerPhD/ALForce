---
name: nastran95-build-cpp
description: 'Incremental Fortran-to-C++ conversion of the NASTRAN-95 benchmark suite. Converts all .f files via deepf2c pipeline, then per-file build+benchmark verification with automatic fallback to Fortran on failure. Trigger words: cpp build, c++ conversion, nastran cpp, build nastran cpp, convert nastran.'
argument-hint: '[--clean] [--jobs N] [--resume] [--dry-run] — Convert NASTRAN-95 to C++ incrementally'
user-invocable: true
---

# NASTRAN-95 C++ Conversion Build

> Incrementally convert NASTRAN-95 Fortran source to C++ using the deepf2c
> pipeline. Each file is converted, built as part of the full NASTRAN
> executable, and verified against benchmarks — with automatic fallback
> to native Fortran if the C++ version fails to compile or produces
> incorrect output.

## When to Use

| Scenario | Command |
|----------|---------|
| Full fresh conversion | `pypy3 scripts/build_nastran95_cpp.py` |
| Clean start (remove all artifacts) | `pypy3 scripts/build_nastran95_cpp.py --clean` |
| Resume from last progress | `pypy3 scripts/build_nastran95_cpp.py --resume` |
| Preview without actually building | `pypy3 scripts/build_nastran95_cpp.py --dry-run` |
| Parallel build | `pypy3 scripts/build_nastran95_cpp.py --jobs 8` |

## Prerequisites

- **Fortran reference build** — baseline binaries must already exist (see [`nastran95-build-fort`](../nastran95-build-fort/SKILL.md))
- **DeepF2C pipeline** — `run_pipeline.py` at project root
- **`loop_nastran.py`** — Per-file debug orchestrator (at project root)

## Architecture

The script implements a 3-phase workflow:

### Phase 1: Scan

Scans all `.f` files under `benchmarks/NASTRAN-95/source/{mis,mds,bd}/`
(approximately 1,845 files).

### Phase 2: Convert

Runs the deepf2c pipeline on ALL files in one batch. Files that can't be
parsed (e.g., DEC STRUCTURE/RECORD syntax) receive fallback `.h` stubs
with ABI-compatible signatures so converted C++ can still call them.

### Phase 3: Incremental Verification

For each successfully-converted file:
1. Build the full NASTRAN executable with the C++ version of this file
2. Run the verification benchmark suite (all 132 test cases)
3. **PASS** → keep the C++ file permanently
4. **FAIL** → revert to the original Fortran `.f`, log the failure reason

Fallback logs are written to `build_nastran/nastran_cpp/f2c_log/`:
- `pipeline_failed.txt` — files that failed deepf2c conversion
- `compile_failed_*.txt` — files that failed C++ compilation
- `benchmark_failed_*.txt` — files that produced incorrect results

## Build Layout

```
build_nastran/nastran_cpp/
├── build/                    # CMake build directory
├── cpp_exe/                  # C++ executables
├── fort_exe/                 # Fortran reference executables
├── gen/<name>/{name}.cpp,.h  # Generated C++ from pipeline
├── cpp_candidates/                 # Temporary working files
│   ├── mis/<name>.cpp         # Converted .cpp (pending verification)
│   ├── mds/<name>.cpp
│   └── bd/<name>.cpp
├── f2c_log/                  # Fallback & failure logs
└── loop_state.json           # Per-file debug state (for loop_nastran.py)
```

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`nastran95-build-fort`](../nastran95-build-fort/SKILL.md) | Build Fortran-only NASTRAN (prerequisite) |
| [`nastran95-benchmark`](../nastran95-benchmark/SKILL.md) | Run verification tests (used by Phase 3) |
| [`nastran-debug`](../nastran-debug/SKILL.md) | Debug individual conversion failures |
| [`collect-fail-targets`](../collect-fail-targets/SKILL.md) | Collect and categorize failure targets |

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| "build_script not found" | Ensure `scripts/build_nastran95_cpp.py` is present and executable |
| "pipeline failed for all files" | Check deepf2c is installed; run `pypy3 run_pipeline.py --help` to verify |
| "benchmark all FAIL" | Fortran reference build may be stale; rebuild with `nastran95-build-fort` |
| "CMake configure failed" | Check gfortran and CMake 3.14+ are available |
| Out of disk space | `build_nastran/` can grow large; run with `--clean` to reset |
