# 修复：数组 EQUIVALENCE 的线性访问兼容性

## 概述

`test/equivalence_02.f` 测试一维数组与二维数组通过 EQUIVALENCE 共享存储的场景。该案例无需修改代码即可 PASS，说明现有 EQUIVALENCE 别名机制已正确处理数组间线性内存映射。

## 测试内容

`equivalence_02.f` 测试以下场景：

- **数组 EQUIVALENCE**：一维数组 `nums1(6)` 与二维数组 `nums2(2,3)` 通过 `EQUIVALENCE(nums1, nums2)` 共享同一存储
- **通过一维写、二维读**：通过 `nums1` 写入 6 个值，然后通过 `nums2` 输出（列优先顺序）
- **通过二维写、一维读**：通过 `nums2(i,j)` 按列优先写入新值，然后通过 `nums1` 输出（线性顺序）

预期输出（ifort -i8 -r8）：
```
                    11                    12                    13
                    14                    15                    16
                   101                   201                   102
                   202                   103                   203
```

## 问题分析

### 根因

本测试已能正确转换并运行，无需额外修改。原因：

1. **EQUIVALENCE 别名生成正确**：`_handle_equivalence` 已正确解析一维数组与二维数组间的映射，生成 `f2c_integer* nums2 = nums1;` 指针别名
2. **列优先索引正确**：二维数组访问 `nums2(i,j)` 使用正确列优先偏移公式 `((i-1)) + ((j-1)) * dim1`，与 Fortran 内存布局一致
3. **线性 I/O 访问正确**：`WRITE(6, *) nums2` 被识别为二维数组并展开为 `ido(1, total_elements, ...)` 线性访问，输出的元素顺序与 Fortran 列优先展开的顺序一致
4. **EQUIVALENCE 变量声明顺序已修复**：`equivalence_01` 修复的基变量声明顺序问题（spec 217）确保别名变量在隐式声明之后发射

### 涉及机制

- EQUIVALENCE 别名生成（`_handle_equivalence` in `generator.py`）
- 列优先索引公式（codegen 中的维度发射）
- 数组 I/O 展开（`ido` lambda）

## 变更文件

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `docs/spec/304-equivalence-02-array-equivalence-linear-access.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | equivalence_02 从 `⚠ 输出不一致` 移至 `✅ 已完成`；统计数据更新 |

## 状态

- [x] equivalence_02 PASS（无需代码修改）
