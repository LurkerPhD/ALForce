# EQUIVALENCE 别名指针偏移量修正

## 问题描述

`test/common_equivalence_3.f` 中 EQUIVALENCE 语句 `EQUIVALENCE(nums1(2), nums2(3), nums3(4))` 的 C++ 生成的别名指针偏移量不正确。

### Fortran 代码行为

```fortran
common /scr/ nums3
dimension nums1(5), nums2(3), nums3(4)
equivalence(nums1(2), nums2(3), nums3(4))
```

nums3 是 COMMON 块中的基础数组。通过 EQUIVALENCE 建立映射关系：
- nums1(2) = nums3(4) → nums1 起始于 `nums3[3] - (2-1) = nums3[2]` (0-based)
- nums2(3) = nums3(4) → nums2 起始于 `nums3[3] - (3-1) = nums3[1]` (0-based)

### 错误现象

所有的别名变量都指向了同一个基地址 `&nums3[(4-1)]`（即 nums3(4) 的位置），忽略了别名变量自身的索引偏移。

生成的错误 C++ 代码：
```cpp
f2c_integer* nums1 = &nums3[(4 - 1)];  // 错误
f2c_integer* nums2 = &nums3[(4 - 1)];  // 错误
```

## 修复方法

### 修改 1: `_collect_equivalence_info()` — 存储别名变量的索引

将 `equiv_map` 的存储结构从 `(base_name, base_indices)` 扩展为 `(base_name, base_indices, alias_indices)`，保留别名变量自身的索引信息。

### 修改 2: `_emit_equivalence_refs()` — 计算正确的偏移量

在生成下标表达式时，从基础数组索引中减去别名变量的索引偏移：

```python
alias_ofs = f"({alias_indices[i]} - 1)" if i < len(alias_indices) else "0"
sub_strs.append(f"({idx} - {lb}) - {alias_ofs}")
```

### 修改 3: `generate_program/subroutine/function` — 解包更新

更新 `for aname, (bname, bindices)` 为 `for aname, (bname, bindices, _)`。

## 修改文件

- `deepf2c/codegen/generator.py`
  - `_collect_equivalence_info()`: 存储别名索引
  - `_emit_equivalence_refs()`: 使用别名索引修正偏移
  - `generate_program()`, `generate_subroutine()`, `generate_function()`: 解包更新

## 影响

- 修复了 COMMON-based EQUIVALENCE 中别名变量指向偏移位置的问题
- 不影响 full-array alias（len(indices)==1 且 indices[0]=="1"）情况
- PASS: common_equivalence_3
