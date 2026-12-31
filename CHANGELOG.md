# Changelog

All notable changes to ALForce are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.3.1] - 2026-12-31

### Fixed
- Placed main `PROGRAM` trivially-destructible inline `farrs` (`f2c::own`) arrays in `static` `.bss` storage per F2018 §8.5.16(4) implicit `SAVE`, preserving zero-initialization without redundant runtime `= {}` and fixing `test_param_text_fold.py` in CI (`212adea13`).

### Changed
- Updated `AGENTS.md` Rule 4 to reflect the retired global `-fno-strict-aliasing` default and protect `-falign-functions=64`, localized aliasing guards, and upstream `keep` whitelists.

## [0.3.0] - 2026-12-31

### Added
- Localized C1–C5 strict-aliasing protection (`common_ref`, `alias_view`, `farrs_view`, `alias_load`/`alias_store`, `F2C_MAY_ALIAS` on `SEQUENCE` derived types and `class_desc`/`poly_array`, and `raw_memcpy` header loads on assumed-rank/`TYPE(*)` descriptors), allowing ALForce to retire its injected global `-fno-strict-aliasing` default while continuing to honor upstream user flags.
- Contiguous `ALLOCATABLE` descriptor mirror (`f2c::array<T, Rank, f2c::alloc>` / `fortran_array_alloc`), layout-identical to `f2c::abi` with compile-time dim-0 unit-stride fast paths (`slice_span_1d`, `Contiguous=true` `section_view_1d`, direct contiguous copies).
- High-throughput runtime and lowering performance optimizations (P1–P3 Waves 1–4) preserving natural Fortran-like C++ readability:
  - Direct strided/contiguous `slice_view` assignment, lazy rvalue `_ew_own` expression fusion, zero-copy rvalue `reshape`, compact unrolled `for_each_1d`, single-pass IEEE-safe `norm2`, small 2D/3D/6×6 `matmul`/`transpose`, SBO `section_arg`, and 1-byte `fstring` fast paths.
  - Lowering improvements: stack-inline `f2c::own` up to 128 elements (honoring `--finit-local-zero` and F2018 §8.5.16 main-`PROGRAM` implicit `SAVE`), direct local array-function `result_slot`, hoisted inquiry `DO` bounds (`size`/`lbound`/`ubound`), `static` internal linkage for non-escaping `PRIVATE` module procedures, ordered sibling `CONTAINS` callers, and 64KB stdio buffers / O(1) formatted `BACKSPACE` offset cache.
- Measured paired-benchmark speedups across all 12 compute corpora (1,770/1,770 PASS under default `-fstrict-aliasing`, `OMP_NUM_THREADS=1`): `nastran` 0.55×, `mystran` 0.82×, `jsonfortran` 0.97× (from 21.56×), `lapack` 1.00×, `njoy2016` 1.01× (from 1.32×), `dftd4` 1.06× (from 2.06×), `fftpack` 1.09× (from 2.69×), `wannier90` 1.10× (from 2.12×), `bspline_fortran` 1.14× (from 3.74×), `tblite` 1.17× (from 3.55×), `dftbplus` 1.22× (from 2.11×), `openfast` 1.28× CPU / 1.09× wall (from 1.98×).

### Fixed
- Eliminated `-O0` optimization leakage onto derived C++ commands in `scripts_v2/edd/generic_builder.py` (with mechanical `ProtocolError` guard across all 24 corpus configs) and glibc `_FORTIFY_SOURCE=3` `SIGABRT` on cross-TU extended `COMMON` open-core blocks via `f2c::detail::raw_memcpy`/`raw_memmove`/`raw_memset`/`raw_fread`.
- Fixed `SEQUENCE` keyword parsing in `unit_kernel.py`, `common_ref<T>` unwrapping in `namelist.h` / `loc()` / `sprintf` / unformatted implied-DO / `arr::operator=` / heterogeneous `ENTRY` result aliases, `vector_subscript_proxy` forwarding, `fstring<N>` empty-mask `MAXVAL` zero-initialization, `fortran_array_alloc` `size()`, and `farrs` 4D/5D section indexing.

## [0.2.0] - 2026-12-30

### Added
- Full pure-C++ transpilation, build, and runtime verification of OpenFAST (`032-openfast`: 292/292 Fortran files, 158/158 CTest cases passing at 1.98x vs native Fortran).
- Orthogonal `SlotState` + `SlotHandles` call-slot lowering architecture split into 5 focused modules (`_call_slot.py`, `_call_slot_state.py`, `_call_slot_optional.py`, `_call_slot_adapt.py`, `_call_slot_abi.py`) reusing `hir/semantic_plans.py` authorities, plus W2-M1/M2/M3 deterministic orthogonal test matrices.
- 5-method orthogonal `UnitInfo` I/O state machine (`can_use_formatted_fast_append`, `invalidate_position_cache`, `flush_pending_output`, `finalize_open_record`, `reset_on_reposition` / `reset_connection_state`) and isolated mixed-build ABI bridge header `runtime/detail/fortran_io_bridge.h` with recursive `runtime/**/*.h` wheel packaging and cache invalidation.
- F2018-compliant `f2c::fortran_common_type_t<A, B>` numeric promotion trait (fixing C++ `std::common_type` `int8+int16` promotion mismatch) and unified `array_traits<T>` binary/scalar/logical/comparison operators across `section_view_1d`, `fortran_array`, `slice_view`, `part_ref_view`, and `ptr_array`.
- Static runtime ABI & I/O state hygiene gate (`scripts_v2/util/check_runtime_abi_hygiene.py`), staged-snapshot `pre-commit` runtime checks, and CI execution of all 80 `tests/runtime/*.cpp` probes under both `g++` and `clang++` (`-Werror`).
- Layered L0–L3 Mermaid architecture diagrams across `docs/`.

### Fixed
- Fast-path formatted `WRITE(..., IOSTAT=ios)` skipping `IOSTAT=0` assignment on consecutive successful writes, plus non-advancing `READ`/`WRITE`, `ENDFILE`, `REWIND`, `BACKSPACE`, `INQUIRE(SIZE=)`, and `CLOSE` state transitions.
- 6 call-slot lowering bugs: optional pointer/allocatable array temporary lifetime & char scope, optional allocatable scalar forwarded to `VALUE`, optional scalar forwarded to assumed-rank `x(..)`, unallocated allocatable passed to `OPTIONAL CLASS(*)`, redundant double-copy of parenthesized arrays, and short allocatable character pad-temp descriptor mismatch.
- Removed 528B private `F2cGfcStParameterDt` / `_priv_pad` layout and dead `_ifort_inquire_*` helpers from `unit_manager.h`, 17 legacy `f2c::index` overloads (trailing-blank needle and `BACK=.TRUE.` bugs) from `fortran_string.h`, and `std::decay_t` literal array decay in `char_scalar_traits`.
- Unified intrinsic module entity registries (`intrinsics.py`) and `gfortran_mod.py` generic extension handling, unified `NameExportPlanPass` static global authority (`local_mod_param_array`, submodules, OpenMP), preserved non-1 lower bounds in derived array scalar-fill fallback (`_emit_header.py`), and aligned bare/IFPORT `FSTAT`/`GETCWD` return kinds across `-i4`/`-i8`.
- Bisect duplicate clean-layer retesting and CTest process-group fail-fast termination in `ALCorpora` and `scripts_v2/`.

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
