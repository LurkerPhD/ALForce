# EQUIVALENCE-DATA Merge Through Bridge Variables

## 问题描述

当多个局部数组通过一个公共桥接变量（bridge variable）进行 EQUIVALENCE 时，
生成器只保留了第一个 EQUIVALENCE 映射关系，导致：

- 基数组被扩展（如 M1(5) → M1(10)）以容纳桥接变量（如 MCONST(10)）
- 但只有基数组自身的 DATA 被用于初始化
- 通过桥接变量关联的其他数组（如 M2(5)）的 DATA 没有被合并到扩展区域

结果：通过桥接变量访问 DATA 值会读到 0（未初始化区域），导致运行时错误。

## 复现

```fortran
      INTEGER M1(5), M2(5), MCONST(10)
      EQUIVALENCE (M1(1), MCONST(1)), (M2(1), MCONST(6))
      DATA M1 / 1, 2, 3, 4, 5 /
      DATA M2 / 6, 7, 8, 9, 10 /
      WRITE(*,*) MCONST(1), MCONST(5), MCONST(6), MCONST(10)
```

Fortran 输出：`1 5 6 10`，C++ 输出：`1 5 0 0`（修复前）。

## 根因

在生成器 `src/codegen/generator.py` 中：

1. `_collect_equivalence_info()` 在第 3217 行丢弃了非 COMMON 的多重映射
2. `_expand_equiv_storage()` 只根据单个映射扩展数组维度
3. 没有后续步骤将其他数组的 DATA 值合并到扩展后的基数组中

## 修复

### 修改的文件

- `src/codegen/generator.py`

### 修改内容

1. **`_collect_equivalence_info()`**: 保存原始 EQUIVALENCE 组信息到
   `self._equiv_raw_groups`，包含每个组中变量的名字和索引。

2. **新增 `_merge_equiv_data_values()`**: 在 `_expand_equiv_storage()` 之后调用，
   扫描原始 EQUIVALENCE 组，找到通过桥接变量关联的数组对，计算偏移量，
   并将 DATA 值合并到扩展后的基数组的 data_map 条目中。

3. **调用点**: 在 `_emit_program()` 和 `_emit_subroutine_entry()` 的 
   `_expand_equiv_storage()` 之后添加调用。

### 算法

- 为每个 EQUIVALENCE 组的变量记录 `(name, indices)` 对
- 找出出现在多个组中的桥接变量（如 MCONST）
- 通过桥接变量计算其他变量相对于基数组的偏移量：
  - 基数组在桥接中的偏移 = bridge_idx - base_idx
  - 其他变量在桥接中的偏移 = bridge_idx - var_idx
  - 相对偏移 = var_offset_in_bridge - base_offset_in_bridge
- 在正确偏移处合并 DATA 值（不覆盖基数组自身的 DATA）

## 测试

- `tests/equiv_data_merge.f`: 最小复现案例
- 全量回归：i8 模式 735 PASS, 0 FAIL; i4 模式 702 PASS, 33 DIFF(预存), 0 FAIL
