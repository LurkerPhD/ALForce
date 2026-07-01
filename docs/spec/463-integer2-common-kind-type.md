# INTEGER*2 在 COMMON 块中类型映射修复

## 问题描述

当 Fortran 代码在 COMMON 块中使用 `INTEGER*2` 类型声明时，DeepF2C 生成的 C++ 代码将该类型统一映射为 `f2c_integer`（在 `--int8` 模式下为 int64_t，8 字节），而非正确的 `f2c_i2`（int16_t，2 字节）。这导致：

1. COMMON 块中的内存布局与 Fortran 编译器不兼容（大小错误）
2. 混合语言场景（C++ 子程序 + Fortran 主程序）通过 COMMON 块共享数据时，数据读取错误

## 错误表现

NASTRAN-95 的 `mds/close.f` 包含 `INTEGER*2 IUNIT(220)` 在 COMMON `/DSUNIT/` 块中。
当该文件转换为 C++ 后，NASTRAN 基准测试有 11 个 case 失败（BENCHMARK_FAIL），表现为：
- `I/O SUBSYSTEM ERROR NUMBER 5`
- `FILE IS ALREADY OPENED-FILE KELM UNIT= 24`

这是因 COMMON 块数据错乱导致文件关闭状态追踪异常。

## 根因分析

`generator.py` 的 `_emit_common_refs()` 方法在确定 C++ 类型时，仅使用 `self._c_type(vt_name)` 将 Fortran 类型名（如 `"INTEGER"`）映射为 C++ 类型（如 `"f2c_integer"`），完全忽略了 `kind` 参数（=2 表示 `INTEGER*2`）。

虽然 `_fortran_type_size()` 已正确处理 kind 来计算偏移量，但变量声明时的 C++ 类型不匹配，导致：
- `f2c::arr<f2c_integer>` 以 8 字节/元素访问 20 字节的 COMMON 缓冲区
- 越界读写后续 COMMON 块数据

## 修复方案

在 `_emit_common_refs()` 的两个分支中（数组变量和标量变量），在 `self._c_type(vt_name)` 之后，增加 kind 感知的类型修正：

```python
if kind:
    _kind_type = {
        ("INTEGER", 1): "f2c_i1", ("INTEGER", 2): "f2c_i2",
        ("INTEGER", 4): "f2c_i4", ("INTEGER", 8): "f2c_i8",
        ("REAL", 4): "f2c_r4", ("REAL", 8): "f2c_r8",
        ("REAL", 16): "f2c_r16",
        ("LOGICAL", 1): "f2c_l1", ("LOGICAL", 2): "f2c_l2",
        ("LOGICAL", 4): "f2c_logical", ("LOGICAL", 8): "f2c_l8",
    }
    c_type = _kind_type.get((vt_name, kind), c_type)
```

## 涉及文件

- `src/codegen/generator.py` — `_emit_common_refs()` 中两处 `c_type = self._c_type(vt_name)` 后增加 kind 映射
- `tests/multi_int2_common/` — 新增多文件测试：INTEGER*2 COMMON 块在混合 C++/Fortran 场景下的正确性验证
