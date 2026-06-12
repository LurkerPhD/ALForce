# 修复：简单标量 EQUIVALENCE 的变量声明顺序问题

## 概述

修复 `test/equivalence_01.f` 中 `EQUIVALENCE(num1, num2)` 导致 C++ 编译错误的问题。错误原因是 EQUIVALENCE 别名引用语句被放置在变量声明之前，引用了尚未声明的变量。

## 测试内容

`equivalence_01.f` 测试以下场景：

- **简单标量 EQUIVALENCE**：两个隐式声明的整数变量 `num1` 和 `num2` 通过 `EQUIVALENCE` 共享同一存储位置
- **通过别名读写**：先写 `num1` 再读 `num2`，再写 `num2` 再读 `num1`，验证双向别名正确

预期输出（ifort -i8 -r8）：
```
 12
 34
```

## 问题分析

### 根因

`generator.py` 中三个代码生成方法（`_emit_program`、`_emit_subroutine`、`_emit_function`、以及 `_emit_unit` 中的内联函数）在发射 `EQUIVALENCE` 别名引用时，其位置处于显式声明之后但在**隐式变量声明之前**。

对于 `equivalence_01.f`，`num1` 和 `num2` 均无显式类型声明，属于隐式类型变量。代码生成流程：
1. 发射显式声明（无内容，因为没有 Declaration 语句）
2. 发射 EQUIVALENCE 别名：`f2c_integer& num2 = *reinterpret_cast<f2c_integer*>(&num1);` ← 此时 `num1` 未声明
3. 发射隐式变量声明：`f2c_integer num1 = {0};`
4. 发射语句体：`num1 = 12;`

步骤 2 引用了尚未声明的 `num1`，导致 C++ 编译错误 `'num1' was not declared in this scope`。

### 影响范围

所有包含 EQUIVALENCE 且基变量为隐式类型（无显式 DECLARATION）的场景均受影响，包括：
- PROGRAM 中的 EQUIVALENCE
- SUBROUTINE 中的 EQUIVALENCE
- FUNCTION 中的 EQUIVALENCE
- 内联函数（`_emit_unit`）中的 EQUIVALENCE

## 修改策略

在 `_emit_program`、`_emit_function`、`_emit_unit` 内联函数中：将 `_emit_equivalence_refs()` 调用移至隐式变量声明块之后。

在 `_emit_subroutine` 中：由于子程序采用内联声明策略（变量在首次使用时现场声明），采用在 EQUIVALENCE 别名之前预声明基变量的方式。

### 修改明细

| 位置 | 方法 | 说明 |
|------|------|------|
| `_emit_program` | 移动 | 将 `_emit_equivalence_refs` 从行 3152 移至隐式变量声明块（`// Local variables`）之后 |
| `_emit_function` | 移动 | 将 `_emit_equivalence_refs` 从行 4080 移至 ASSIGN 变量声明块之后 |
| `_emit_unit` 内联函数 | 移动 | 将 `_emit_equivalence_refs` 从行 4690 移至隐式变量声明块之后 |
| `_emit_subroutine` | 预声明 | 在 `_emit_equivalence_refs` 之前插入隐式基变量的预声明代码 |

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | 4 处 EQUIVALENCE 别名发射位置修复，确保基变量在别名引用前已声明 |
| `docs/spec/217-equivalence-01-simple-scalar-equivalence-ordering.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | equivalence_01 从 `❌ C++编译失败` 移至 `✅ 已完成`；统计数据更新 |

## 影响范围

- 直接修复：equivalence_01 通过测试
- 间接影响：所有含 EQUIVALENCE 且基变量为隐式类型的 Fortran 代码（PROGRAM/SUBROUTINE/FUNCTION）
- 不影响：已有显式声明的 EQUIVALENCE（基变量已在显式声明阶段正确发射）

## 状态

- [x] equivalence_01 PASS
