# fix: include — INCLUDE directive resolution in preprocessor

## 问题描述

`test/include.f` 包含 `include "include_test.prm"` 语句，但 INCLUDE 文件未在预处理阶段解析展开。生成的 C++ 代码中变量 `a` 被初始化为 0，而未赋值 12345，导致输出不一致。

原 Fortran 源码：

```fortran
        program main
            include "include_test.prm"
            print*, a
        end program
```

INCLUDE 文件 `test/include/include_test.prm` 内容：

```fortran
      a = 12345
```

转换问题：预处理阶段仅记录 INCLUDE 行但不解析展开，代码生成器将 `include` 视为普通 Identifier 节点忽略，导致 `a = 12345` 赋值语句缺失。

## 修改方案

在 `step2_preproc.py` 预处理阶段实现 INCLUDE 指令的解析和展开：

1. **`_resolve_include_line(line, source_dir, include_dirs)`** — 解析 INCLUDE 行，提取引号内文件名，在源文件目录和指定的 include 目录中搜索
2. **`_inline_includes(text, filepath, include_dirs)`** — 扫描预处理文本中的所有 INCLUDE 行，将其替换为对应文件内容
3. 扩展 Include 目录路径传递机制：`run.py` → `run_pipeline.py` → `pipeline.py` → `step2_preproc.py`，传递 `test/` 和 `test/include/` 两个目录

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/steps/step2_preproc.py` | 新增 `_resolve_include_line()` 和 `_inline_includes()` 函数；修改 `preprocess_file()` 调用 include 展开；添加 `--include-dir` 命令行参数 |
| `deepf2c/pipeline.py` | 添加 `--include-dir` CLI 参数；`run_step()` 对 preproc 步骤传递 include_dirs |
| `run.py` | `_build_cmd()` 添加 `--include-dir test/` 和 `--include-dir test/include/` |

## 测试结果

```
$ python3 run.py include --real8 --int8 --clean

DeepF2C Test Runner
Tests: 1
Pipeline: run_pipeline.py  |  FC: ifort  |  CC: g++
Mode: diff

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] include ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_include_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS include

  ───────────────────────────────────────────────────────────────────────────────
                               Test Results Summary                            
  ───────────────────────────────────────────────────────────────────────────────
  Phase                Total    PASS    DIFF    FAIL    SKIP     Time
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  1 Configure              1       1       0       0       0     3.0s
  3 Convert                1       1       0       0       0     0.3s
  4 C++ Build              1       1       0       0       0     1.1s
  5 Compare                1       1       0       0       0     0.0s
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  Overall                  1       1       0       0       0     4.5s
  ───────────────────────────────────────────────────────────────────────────────
```

**PASS** — include 测试通过
