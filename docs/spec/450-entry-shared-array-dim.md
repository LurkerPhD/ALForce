# 450: ENTRY 共享父程序 DIMENSION-only 数组变量

## 问题描述

`array_across_entry.f` 测试案例 C++ 编译失败。父程序 `BASGLB` 中通过 DIMENSION 语句声明了 `TL(3,3)` 数组，ENTRY `FDCSTM` 共享此数组。生成的 C++ 代码中，`fdcstm` 函数将 `TL` 错误地声明为标量 `f2c_real tl = {0};` 而非数组 `f2c::arr<f2c_real, 2> tl(3, 3);`，导致 `tl(3, 3)` 调用编译错误。

```fortran
SUBROUTINE BASGLB 
      DIMENSION TL(3,3)    ! DIMENSION-only: 无显式类型声明
      ENTRY FDCSTM
      TL(3,3) = 1.0        ! 在 ENTRY 中共享数组变量
      END
```

## 根因分析

DIMENSION-only 声明在 AST 中 `var_type` 为 `""`（空字符串）。在 `_emit_subroutine_entry()` 的两个路径（无参数路径 6498 行、有参数路径 6745 行）中，收集父程序局部变量声明时都会跳过 `var_type == ""` 的声明：

```python
if vt in ("COMMON", "PARAMETER", ""):  # "" 不应被跳过
    continue
```

这导致 DIMENSION-only 数组声明不会被添加到 ENTRY 函数的局部变量列表中，回退到隐式变量检测，生成标量声明。

## 修复方案

从 skip 列表中移除 `""`，使 DIMENSION-only 声明（含维度信息）能被正确传递给 ENTRY 函数。

### 文件变更

- `src/codegen/generator.py` — 第 6498、6745 行：将 `("COMMON", "PARAMETER", "")` 改为 `("COMMON", "PARAMETER")`，允许空 `var_type` 的 DIMENSION 声明被 ENTRY 函数继承。

## 测试

- `pypy3 run.py array_across_entry --int8` → PASS
- `pypy3 run.py array_across_entry` (i4) → PASS
- 全量回归 `pypy3 run.py --int8` → 715 PASS, 0 DIFF, 0 FAIL
- 全量回归 `pypy3 run.py` (i4) → 715 PASS, 0 DIFF, 0 FAIL
