---
name: mystran-build
description: 'Build MYSTRAN from source — pure Fortran or mixed Fortran/C++ via f2c_state.json (cpp_candidates overlay for PASS/WIP stems). Trigger words: mystran build, 构建 MYSTRAN, build_mystran.'
argument-hint: '[--f2c-state PATH] [--clean] — Build MYSTRAN (pure Fortran or mixed)'
user-invocable: true
---

# MYSTRAN Build Skill

Builds MYSTRAN from source — pure Fortran or mixed Fortran/C++.

## Usage

```bash
# Pure Fortran
pypy3 .github/skills/mystran-build/scripts/build_mystran.py

# Mixed Fortran/C++
pypy3 .github/skills/mystran-build/scripts/build_mystran.py --f2c-state path/to/f2c_state.json

# Clean build
pypy3 .github/skills/mystran-build/scripts/build_mystran.py --clean
```

## Dependencies

- CMake (≥ 3.18)
- Ninja build system
- gfortran, gcc, g++
- SuperLU (bundled submodule)
- Embedded Reference-LAPACK (bundled submodule)

## File Locations

| Component | Path |
|-----------|------|
| Source | `benchmarks/MYSTRAN/Source/` (1956 Fortran files) |
| Submodules | `benchmarks/MYSTRAN/submodules/` |
| Build output | `build_mystran/bin/mystran` |
| Mixed build overlay | `build_mystran/src_overlay/` |
| cpp_candidates | `build_mystran/cpp_candidates/` |

## Build Flow

### Pure Fortran
1. CMake configure with EMBEDDED BLAS/LAPACK
2. Ninja build
3. Binary at `build_dir/Binaries/mystran` → copied to `build_dir/bin/mystran`

### Mixed F/C++
1. Copy all sources to `src_overlay/`
2. Replace `.f` files with `.cpp` from `cpp_candidates/` for PASS/WIP stems
3. Modify CMakeLists.txt to enable CXX language
4. CMake + Ninja build
5. Binary at `bin/mystran`

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
