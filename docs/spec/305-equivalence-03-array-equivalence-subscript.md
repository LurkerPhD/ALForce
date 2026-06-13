# 修复：带下标的数组 EQUIVALENCE 兼容性

## 概述

`test/equivalence_03.f` 测试一维数组与二维数组通过带下标的 `EQUIVALENCE(nums1(1), nums2(1,1))` 共享存储的场景。该案例无需修改代码即可 PASS，说明现有 EQUIVALENCE 别名机制已正确处理带下标数组引用（从元素 1 起始的等价关系）。

## 测试内容

`equivalence_03.f` 测试以下场景：

- **带下标的数组 EQUIVALENCE**：`EQUIVALENCE(nums1(1), nums2(1,1))` — 一维数组 `nums1(6)` 与二维数组 `nums2(2,3)` 通过带下标的方式等价
- **通过一维写、二维读**：通过 `nums1` 写入 6 个值，然后通过 `nums2` 输出（列优先顺序）
- **通过二维写、一维读**：通过 `nums2(i,j)` 按列优先写入新值，然后通过 `nums1` 输出（线性顺序）

输出与 `equivalence_02` 完全一致。

## 问题分析

### 根因

本测试已能正确转换并运行，无需额外修改。原因与 `equivalence_02` 相同：

1. **EQUIVALENCE 别名生成正确**：`_handle_equivalence` 已正确解析带下标的数组元素等价关系，生成 `f2c_integer* nums2 = nums1;` 指针别名
2. **起始下标为 1**：`nums1(1)` 和 `nums2(1,1)` 分别指向各自数组的首元素，与无下标时的等价效果完全一致
3. **列优先索引正确**：二维数组访问使用正确列优先偏移公式
4. **线性 I/O 访问正确**：数组 I/O 展开为 `ido` lambda 线性访问

### 与 equivalence_02 的差异

| 特性 | equivalence_02 | equivalence_03 |
|------|---------------|---------------|
| EQUIVALENCE 语法 | `EQUIVALENCE(nums1, nums2)` | `EQUIVALENCE(nums1(1), nums2(1,1))` |
| 语义 | 完整数组等价 | 从首元素开始的数组等价 |
| 效果 | 完全相同（起始偏移为 0） | 完全相同（起始偏移为 0） |

### 涉及机制

- EQUIVALENCE 带下标引用解析（parser 中的等价表达式处理）
- EQUIVALENCE 别名生成（`_handle_equivalence` in `generator.py`）
- 列优先索引公式（codegen 中的维度发射）
- 数组 I/O 展开（`ido` lambda）

## 变更文件

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `docs/spec/305-equivalence-03-array-equivalence-subscript.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | equivalence_03 从 `[ ]` 移至 `[x]`；统计数据更新 |

## 状态

- [x] equivalence_03 PASS（无需代码修改，已在 equivalence_02 修复中涵盖）
