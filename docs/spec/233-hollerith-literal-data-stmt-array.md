# `hollerith_literal` — DATA statement with HOLLERITH literal for array variable

测试用例 `test/hollerith_literal.f` 在 **C++编译失败** 列表中，但实际编译和运行均正确，仅因 `PROGRESS.md` 分类错误被标为失败。且在修复过程中发现一处 **DATA 语句数组变量多值初始化** 的代码生成缺陷。

## 问题描述

Fortran 代码将 HOLLERITH 常量作为 CHARACTER 数组 `b(2)` 的 DATA 初始化值：

```fortran
character*4 a, b(2)
data a  /4HABCD/, b/4H1235, 4Habcd/
```

`b` 应当接收两个值：`4H1235` 和 `4Habcd`。但 `_build_data_map()` 等三处 DataStmt 扫描逻辑在处理多目标 + 多值场景时，采用**一对一映射**，导致目标数（2）少于值数（3）时多余的值被丢弃。

## 根因分析

生成器中有四处独立的 `DataStmt → data_map` 构建逻辑：

1. `CppGenerator._build_data_map()` — 文件级 data_map
2. `_emit_program()` — PROGRAM 内部 data_map
3. `_emit_contained_subprogram_as_lambda()` — 内含子程序 data_map
4. `_emit_subroutine()` — SUBROUTINE 内部 data_map

每处逻辑均包含以下有缺陷的代码模式：

```python
for i, tgt in enumerate(targets):
    ...
    if i < len(values):
        v = values[i]  # 只取第 i 个值
```

当 `len(targets) < len(values)` 时，多出的值被丢弃。对于 `b(2)`，只收到 `4H1235`，`4habcd` 丢失，导致生成的 C++ 中 `b[2]` 被初始化为 `{"1235", "1235"}`。

## 修复方案

在四处 `else` 分支（多目标分支）中，将循环变量从 `i`（同时作为 target 下标和 value 下标）改为独立的 `val_idx`，并在一对一映射完成后，将剩余值追加到最后一个 target 的 value list 中：

```python
val_idx = 0
for i, tgt in enumerate(targets):
    ...
    if val_idx < len(values):
        v = values[val_idx]
        val_idx += 1
        ...
    if vals:
        data_map[tgt_name.lower()] = vals

# 剩余值追加到最后一个 target
while val_idx < len(values) and targets:
    last_tgt_name = targets[-1].get("name", "").lower()
    ...
```

同时在 `_emit_data()` 方法的简单 Identifier 路径中也做了相同修复，防止 future 场景下出现 `_emit_data` 被直接调用时同样的问题。

## 涉及文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 修复 `_build_data_map()`、`_emit_program()`、`_emit_contained_subprogram_as_lambda()`、`_emit_subroutine()` 中的 DataStmt 多值映射逻辑；修复 `_emit_data()` 中简单 Identifier 路径的多值分配 |

## 影响范围

- ✅ `hollerith_literal` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
- 其他涉及 DATA 数组初始化的测试不受影响（原本只有一对一映射或多值单人场景）

## 状态

| 测试 | 状态 |
|------|------|
| `hollerith_literal` | ❌ C++编译失败 → ✅ PASS |
