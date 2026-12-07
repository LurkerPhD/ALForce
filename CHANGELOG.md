# Changelog

All notable changes to ALForce are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.1.1] - 2026-12-07

### Added
- `alf2c` CLI console alias alongside `alforce`.
- Copy-pasteable `g++` compile hints (with automatic `-DF2C_NO_BLAS` / `-fopenmp` detection) and `--emit-cmake` to generate standalone `CMakeLists.txt`.
- `--copy-runtime` option and automatic copying of `runtime/*.h` into `<output-dir>/runtime/` when installed as a wheel.
- Grouped `--help` option sections and PyPI Quick Start documentation in `README.md` / `README.zh-CN.md`.

### Fixed
- Input-fingerprint cache invalidation (`.f2c_fingerprint.json`) so edited sources, new inputs, changed flags, or deleted outputs re-transpile automatically without `--force`.

## [0.1.0] - 2026-12-07

### Added
- PEP 621 packaging metadata in `pyproject.toml` with `alforce` console entry point (`src.pipeline:cli_main`) and `--version` / `-V` CLI flag.
- Bounded JSON + zlib serialization format (`F2CMOD_VERSION = 3`, 128 MiB decompression cap) for `.f2cmod` module artifacts, replacing `pickle`.
- System OpenBLAS auto-detection in CMake with automatic `-DF2C_NO_BLAS` fallback when OpenBLAS is unavailable.
- Expanded CI workflow (`.github/workflows/ci.yml`) with recursive submodule checkout, pinned tool versions, `scripts_v2/tests/`, `vulture`, `bandit`, `import-linter`, and `g++`/`clang++` runtime header checks.

### Fixed
- CLI `--status` and `--clean` crashes when `--work-dir` was omitted, and `cmd_clean` ignoring `--output-dir`.
- `clang++` C++17 two-phase lookup errors in `src/runtime/fortran_descriptor.h` and `src/runtime/array_intrinsics_v2.h`.
- Thread-safety data race on `proc_pool` / `proc_pool_mark` in `src/runtime/abi_mangle.h` (now `thread_local`) and duplicate/conflicting ABI macro guards.
- Silent zero-exit masking in `scripts_v2/flow/run.py` on CMake configure or unattributed Ninja build failures.
- `strip_source_program_for_f2cmod` preserving physical source events across fixed-form multi-line continuations.

### Removed
- Vendored 41.8 MB `3rd/openblas/` shared library binaries from repository tracking and git history.
- Unused `src/runtime/common_manager.h` and root `fix_log.md`.
