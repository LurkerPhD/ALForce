# common_equivalence_4: 多重 EQUIVALENCE 别名偏移量修正

## 问题描述

`test/common_equivalence_4.f` 中通过两条 EQUIVALENCE 语句将三个数组（nums1、nums2、nums3）关联到 COMMON 块数组 nums1 的不同偏移位置：

```fortran
common /scr/ nums1
dimension nums1(6), nums2(3), nums3(5)
equivalence(nums1(3), nums2(2))
equivalence(nums1(6), nums3(4))
```

EQUIVALENCE 建立的关系：
- nums2(2) = nums1(3) → nums2 起始于 `num1[3-1] - (2-1) = nums1[1]` (0-based)
- nums3(4) = nums1(6) → nums3 起始于 `nums1[6-1] - (4-1) = nums1[2]` (0-based)

即 nums2(1:3) = nums1(2:4), nums3(1:5) = nums1(3:7)。

原来的 `_collect_equivalence_info` 和 `_emit_equivalence_refs` 在 `100-equivalence-alias-offset.md` 中已实现正确的偏移量计算公式 `(base_idx - lb) - (alias_idx - 1)`。

## 修复情况

本算例在 `100-equivalence-alias-offset.md` 的修复后按相同逻辑正确生成别名指针：

```cpp
f2c_integer* nums2 = &nums1[(3 - 1) - (2 - 1)];  // &nums1[1]
f2c_integer* nums3 = &nums1[(6 - 1) - (4 - 1)];  // &nums1[2]
```

本算例验证了**多条独立 EQUIVALENCE** 语句作用于同一 COMMON 块数组的正确性，且涉及别名数组间有部分重叠（nums2 和 nums3 共享 nums1[3:4]）。

## 影响

- 原状态: 输出不一致 (DIFF) → PASS
- 依赖已有的 `_collect_equivalence_info` / `_emit_equivalence_refs` 实现
- 无新增代码修改
