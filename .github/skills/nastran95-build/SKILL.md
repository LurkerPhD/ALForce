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

## 混合构建跨语言 unit I/O（生产算例注意）

NASTRAN 混合构建的**真实 I/O 结构**（`nastran.f90` L211-219）：

```
open(3, file=lognm)      → gfortran runtime
open(5, file=inpnm)      → 输入文件（.inp），main 用 Fortran 打开
open(6, file=outnm)      → 输出文件，C++ stdout 同步接管
```

- **unit→fd 是顺序分配**（`OPEN(3)→fd3, OPEN(5)→fd4, OPEN(6)→fd5`），
  不是按 unit 编号映射 —— 任何"检查 fd N"的猜测法都不可靠（即使 unit 6 的
  fd6 检查在 NASTRAN 上"恰好"成立）。
- 被转换的 C++ 子程序 `READ(5,...)` 经 `UnitManager`（预连接 unit 5=stdin），
  必须由 runtime 的 `_sync_fortran_stdin()` 从 gfortran runtime 查询
  （`_gfortran_st_inquire`，weak 符号桥）并接管文件。
- **ifort 混合构建无 unit 5 同步正道**（libifcore 无查询导出）——生产混合
  构建固定用 gfortran（`build_nastran_manual.sh`）。
- 判定混合构建 DIFF 前先确认测试 cache 未损坏（`runner.py` 用错误 cwd 生成的
  "Cannot open file" cache 会造成假 DIFF）。
- 详见知识库 `fortran-standard/04-混合构建跨语言unit-IO同步.md`。

## 新权威资料必须更新到知识库

构建/修复 NASTRAN 过程中获得的**新权威资料**（经实证/官方文档确认的 ABI、
编译器行为、构建规律）必须回写知识库（RAG `刀盾`），通过上传 API 写入
（知识库文件系统只读）：

```bash
curl -s -X POST http://127.0.0.1:8000/api/upload \
  -F "kb=刀盾" -F "files=@<doc>.md;filename=<分类>/<doc>.md"
```

判断标准：可在未来算例中复用的确定性事实（如 unit→fd 分配规律、weak 符号
桥模式、ifort 平台边界）。临时 hack、未实证猜测不写入。写入后验证
`search_kb("刀盾", "<关键词>")` 可检索。

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`edd-loop`](../edd-loop/SKILL.md) | State machine + pipeline + benchmark loop |
| [`nastran95-benchmark`](../nastran95-benchmark/SKILL.md) | Verification benchmark runner |
| [`nastran95-build-fort`](../nastran95-build-fort/SKILL.md) | Original Fortran-only build (kept for comparison) |
| [`nastran95-build-cpp`](../nastran95-build-cpp/SKILL.md) | Original C++ conversion build (kept for comparison) |

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
