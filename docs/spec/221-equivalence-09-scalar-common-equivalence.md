# 修复：标量 COMMON 变量的 EQUIVALENCE 别名生成数组下标

## 概述

修复 `test/equivalence_09.f` 中 `COMMON /scr/ nc` 经 `EQUIVALENCE (nc, nce)` 后 C++ 编译失败的问题。根本原因是代码生成器将 COMMON 标量变量 `nc` 视为数组，生成了 `nc[(1 - 1) - 0]` 这样的数组下标表达式。

## 测试内容

`equivalence_09.f` 测试以下场景：

- **COMMON + SAVE 混合 EQUIVALENCE**：`COMMON /scr/ nc`、`SAVE ns`、`EQUIVALENCE (nc, nce), (ns, nse), (nl, nle)`
- `nc` 是 COMMON 块中的标量变量，`ns` 是 SAVE'd 标量变量，`nl` 是普通局部标量变量
- 三者的等价别名 `nce`、`nse`、`nle` 分别访问同一存储

预期输出（ifort -i8 -r8）：
```
                    56                    34                    12
                    34                    12                    56
```

## 问题分析

### 根因

`_collect_equivalence_info` 对 COMMON 变量的处理逻辑中，当等价组中的变量没有显式下标时，默认将基变量的下标设为 `[1]`。这在基变量是数组时是正确的（指向第一个元素），但当基变量是标量时，`[1]` 被误解为数组下标。

在 `_emit_equivalence_refs` 中：
1. `base_name in common_names` → True（`nc` 在 COMMON 中）
2. `alias_dims` 为空 → 进入 `else` 分支
3. 该分支假设 COMMON 基变量是数组元素，生成 `nc[(1 - 1) - 0]`
4. 但 `nc` 是标量引用 `f2c_integer&`，不支持数组下标，导致 C++ 编译错误

### 影响范围

所有标量 COMMON 变量参与 EQUIVALENCE 的场景均受影响。

## 修改策略

在 `_emit_equivalence_refs` 的 `base_name in common_names` 且无下标/维度的处理分支中，增加对基变量是否为标量的判断：如果 `base_dims` 为空，则基变量是 COMMON 标量，直接以引用方式赋值，不使用数组下标。

### 修改细节

| 位置 | 说明 |
|------|------|
| `generator.py` `_emit_equivalence_refs` `base_name in common_names` → `else` 分支 | 增加 `if not base_dims:` 判断：当无维度信息时，发射简单引用 `{c_type}& {name} = {base};` 而非数组元素引用 |

## 生成的 C++ 代码

```cpp
// EQUIVALENCE aliases
f2c_integer& nce = nc;  // ← 修复前：nc[(1 - 1) - 0]
f2c_integer& nle = *reinterpret_cast<f2c_integer*>(&nl);
f2c_integer& nse = *reinterpret_cast<f2c_integer*>(&ns);
```

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | `_emit_equivalence_refs` 中处理 COMMON 标量等价时增加 `base_dims` 判断，标量直接引用而非数组下标 |
| `docs/spec/221-equivalence-09-scalar-common-equivalence.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | equivalence_09 从 `❌ C++编译失败` 移至 `✅ 已完成`；统计数据更新 |

## 影响范围

- 直接修复：equivalence_09 通过测试
- 不影响：数组 COMMON 变量的 EQUIVALENCE（行为不变）、局部标量 EQUIVALENCE（`reinterpret_cast` 路径不变）

## 状态

- [x] equivalence_09 PASS
