---
name: nastran95-build-fort
description: 'Build the NASTRAN-95 Fortran benchmark suite from source. Out-of-source build using gfortran + GNU Make, producing nastran/chkfil/ff/nastplot executables. Trigger words: build nastran, nastran95, fort build, compile NASTRAN-95, gfortran build.'
argument-hint: '[--build-dir PATH] [--jobs N] [--clean] — Build NASTRAN-95 from source'
user-invocable: true
---

# NASTRAN-95 Build Fort — Out-of-Source Build Script

> Build the NASTRAN-95 finite element analysis program from Fortran source,
> completely out-of-source, leaving the source tree untouched.

## When to Use

- Need to **build NASTRAN-95 executables** (`nastran`, `chkfil`, `ff`, `nastplot`) from Fortran source
- **Rebuild** after modifying Fortran source files under `benchmarks/NASTRAN-95/source/`
- Need a **clean build** (remove all artifacts and rebuild from scratch)
- Setting up the NASTRAN-95 benchmark for the first time
- **CI/CD** or automation workflows requiring reproducible builds

## Usage

```bash
pypy3 .github/skills/nastran95-build-fort/scripts/build_nastran95_fort.py           # build
pypy3 .github/skills/nastran95-build-fort/scripts/build_nastran95_fort.py --clean   # clean + build
pypy3 .github/skills/nastran95-build-fort/scripts/build_nastran95_fort.py -j8       # 8 parallel jobs
```

| Flag | Default | Description |
|------|---------|-------------|
| `--build-dir PATH` | `build_nastran/nastran_fort/` | Output directory for build artifacts |
| `-j`, `--jobs N` | CPU count | Parallel compilation jobs |
| `--clean` | off | Remove build directory before building |

## Architecture

The build script implements a 3-stage out-of-source build:

| Stage | Directory | Description |
|-------|-----------|-------------|
| **MIS Library** | `<build>/mis/` | ~1,675 `.f` files → `libnastran.a` |
| **BD Objects** | `<build>/bd/` | Block Data files (.f) compiled with explicit source paths |
| **MDS Executables** | `<build>/mds/` | Main programs linked against MIS library + BD objects |

### Source Tree Layout

```
benchmarks/NASTRAN-95/
├── source/
│   ├── mis/          # ~1,675 solver library .f files
│   ├── mds/          # ~180 main driver .f files
│   └── bd/           # ~30 preprocessor/tools .f files
├── bin/
│   └── nastran.nml   # NASTRAN config (used by benchmark)
├── inp/              # Test input files
├── demoout/          # Reference output files (SUN Solaris 1995)
└── verification/     # Benchmark test cases
```

### Build Tag System

A `.build_tag` file is written to the build root after successful compilation,
containing:

- **SHA-256 hash** of the `mds/nastran` binary (primary change detection)
- **Human-readable timestamp** of the build time

On subsequent builds, the hash is compared. If unchanged, the tag is NOT
updated — avoiding unnecessary test re-runs downstream.

## Requirements

- **gfortran** (GNU Fortran compiler)
- **GNU Make**
- **Python 3.8+** (for the build orchestration script)
- **ar** (for static library creation)

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`nastran95-benchmark`](../nastran95-benchmark/SKILL.md) | Run verification tests on the built binary |
| [`nastran95-build-cpp`](../nastran95-build-cpp/SKILL.md) | Incremental Fortran→C++ conversion (depends on Fortran reference build) |
| [`nastran95-test`](../nastran95-test/SKILL.md) | Lightweight test runner (uses demoout/ baselines) |
