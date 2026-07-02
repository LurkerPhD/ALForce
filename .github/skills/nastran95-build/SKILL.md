---
name: nastran95-build
description: 'Build NASTRAN-95 from source — pure Fortran or mixed Fortran/C++ based on f2c_state.json. Produces nastran/chkfil/ff/nastplot executables. Trigger words: build nastran, nastran95, fort build, cpp build, nastran cpp, compile NASTRAN-95.'
argument-hint: '[--build-dir PATH] [--jobs N] [--clean] [--mode MODE] [--f2c-state PATH] [--incremental] — Build NASTRAN-95'
user-invocable: true
---

# NASTRAN-95 Build — Unified Build Script

> Build the NASTRAN-95 finite element analysis program from source,
> completely out-of-source. Supports both pure Fortran and mixed
> Fortran/C++ builds driven by a state file.

## When to Use

- **Pure Fortran build** — no `--f2c-state`: builds exactly like `nastran95-build-fort`
- **Mixed Fortran/C++ build** — with `--f2c-state`: reads state JSON, builds `.cpp` for PASS+WIP stems, `.f` for all others
- This skill does **only compilation** — no pipeline, no benchmark, no state management

## Usage

```bash
# Pure Fortran build (like nastran95-build-fort)
pypy3 .github/skills/nastran95-build/scripts/build_nastran95.py

# Mixed Fortran/C++ build driven by state file
pypy3 .github/skills/nastran95-build/scripts/build_nastran95.py --f2c-state path/to/f2c_state.json

# Incremental build (only recompile WIP .o files)
pypy3 .github/skills/nastran95-build/scripts/build_nastran95.py --f2c-state state.json --incremental

# Clean + build
pypy3 .github/skills/nastran95-build/scripts/build_nastran95.py --clean

# Release mode
pypy3 .github/skills/nastran95-build/scripts/build_nastran95.py --mode release
```

| Flag | Default | Description |
|------|---------|-------------|
| `--build-dir PATH` | `build_nastran/nastran_cpp/` | Output directory for build artifacts |
| `-j`, `--jobs N` | CPU count | Parallel compilation jobs |
| `--clean` | off | Remove build directory before building |
| `--mode {debug,release}` | `debug` | Build mode: `-O0 -g` or `-O2` |
| `--f2c-state PATH` | none | Path to `f2c_state.json` (mixed mode); absent = pure Fortran |
| `--incremental` | off | Only recompile WIP .o files (requires `--f2c-state`) |

## Build Layout

When `--f2c-state` is provided (mixed mode):

```
build_dir/
├── Makefile              # Root: libfcom.so (COMMON blocks)
├── common_blocks.{h,cpp} # Shared COMMON block storage
├── runtime/common.h      # Precompiled header source
├── runtime/common.h.gch  # Precompiled header (Eigen/Dense)
├── bin/
│   ├── nastran           # Main executable
│   ├── chkfil / ff / nastplot
│   └── libfcom.so
├── mis/                  # MIS library → libnastran.a
├── bd/                   # Block Data objects
├── mds/                  # Main driver executables
├── cpp_candidates/             # Converted .cpp/.h source
├── f2c_state.json        # State file (input, not modified)
└── f2c_log/              # Build logs
```

Without `--f2c-state` (pure Fortran mode):

```
build_dir/
├── mis/                  # MIS library → libnastran.a
├── bd/                   # Block Data objects
├── mds/                  # Main driver executables
└── .build_tag            # Binary hash + timestamp
```

## f2c_state.json Format

```json
{
  "stem_status": {
    "mis/a42a8.f": "PASS",
    "mis/adri.f": "WIP",
    "mis/sdr1a.f": "TODO",
    "mis/xxsply.f": "BUILD_FAIL"
  },
  "updated": "2025-01-15 10:30:00"
}
```

- **PASS** / **WIP**: file is built from `.cpp` (copied from `cpp_candidates/`)
- **TODO** / **BUILD_FAIL** / any other: file is built from original `.f`
- Status values are case-sensitive

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`f2c-workaholic`](../f2c-workaholic/SKILL.md) | State machine + pipeline + benchmark loop |
| [`nastran95-benchmark`](../nastran95-benchmark/SKILL.md) | Verification benchmark runner |
| [`nastran95-build-fort`](../nastran95-build-fort/SKILL.md) | Original Fortran-only build (kept for comparison) |
| [`nastran95-build-cpp`](../nastran95-build-cpp/SKILL.md) | Original C++ conversion build (kept for comparison) |
