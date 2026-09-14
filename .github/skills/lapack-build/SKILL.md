---
name: lapack-build
description: 'Build Reference-LAPACK from source — pure Fortran or mixed Fortran/C++ via f2c_state.json (cpp_candidates overlay for PASS/WIP stems). A deepf2c benchmark corpus. Trigger words: lapack build, 构建 LAPACK, build_lapack.'
argument-hint: '[--f2c-state PATH] [--clean] [-j N] — Build LAPACK (pure Fortran or mixed)'
user-invocable: true
---

# LAPACK Build Skill

Builds Reference-LAPACK from source — pure Fortran or mixed Fortran/C++.
Third deepf2c benchmark corpus alongside MYSTRAN and NASTRAN-95.

## Why this corpus

MYSTRAN embeds Reference-LAPACK/BLAS as a **third-party submodule** and compiles
it with `gfortran` directly — those translation units are never handed to
deepf2c. Verified: `f2c_mystran.json` lists 35 `source_dirs`, none of them
lapack/BLAS; `build_mystran/cpp_candidates/` holds 39 stems, none of them BLAS
(the only LAPACK-ish entry is MYSTRAN's own `MYSTRAN_LAPACK_EXT` module).

So this corpus adds coverage the other two lack: the dense linear-algebra core
(BLAS level 1/2/3, all four precisions, complex arithmetic, the blocked /
eigen / SVD families) — code the existing corpora only ever *link against*,
never *translate*.

## Usage

```bash
# Pure Fortran (the reference/origin side)
python3 .github/skills/lapack-build/scripts/build_lapack.py

# Mixed Fortran/C++ driven by the EDD state table
python3 .github/skills/lapack-build/scripts/build_lapack.py \
  --f2c-state f2c_lapack.json

# Clean rebuild
python3 .github/skills/lapack-build/scripts/build_lapack.py --clean -j 16
```

## Dependencies

- CMake (≥ 3.18), Ninja, gfortran, g++ — no external libraries
  (`BUILD_TESTING=ON`, bundled reference BLAS, `LAPACKE=OFF`, `CBLAS=OFF`)

## File Locations

| Component | Path |
|-----------|------|
| Source | `benchmarks/lapack/` (LAPACK 3.12, 6776 files) — gitignored, like the other corpora |
| Build output | `build_lapack/` |
| Libraries | `build_lapack/lib/liblapack.a`, `libblas.a`, `libtmglib.a` |
| Test drivers | `build_lapack/bin/` (62 executables: `xeigtst*`, `xlintst*`, `xblat*`) |
| Mixed build overlay | `build_lapack/src_overlay/` |
| cpp_candidates | `build_lapack/cpp_candidates/` |

## Build Flow

### Pure Fortran
1. CMake configure (`BUILD_TESTING=ON`, static libs) + Ninja
2. `lib/liblapack.a`, `lib/libblas.a`, and the full test-driver set in `bin/`
3. Measured: ~93s with `-j 8`

### Mixed F/C++
1. Copy `benchmarks/lapack/` → `build_lapack/src_overlay/`
2. For every stem marked `PASS`/`WIP` in the state table, replace its Fortran
   source in the overlay with the deepf2c-generated `.cpp`
3. `SRC/CMakeLists.txt` names its sources explicitly (`ALLAUX`, `SLASRC`,
   `DLASRC`, `ZLASRC`, …), so the replaced `.f` entries are filtered out of
   those lists and the generated `.cpp` are globbed back in as `f2c_generated`
4. CMake + Ninja over the overlay

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore`
覆盖的目录（如 `build_lapack/`、`benchmarks/`、`/tmp` 等）；严禁写入任何未被
`.gitignore` 覆盖的目录。
