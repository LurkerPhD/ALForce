# COMMON EQUIVALENCE 支持 — 数组↔COMMON数组元素偏置换一

## 问题描述

`common_equivalence_2.f` 将局部数组 `nl(3)` 等价到 COMMON 数组元素 `nc(2)`：
```fortran
common /scr/ nc(2)
dimension nl(3)
equivalence (nc(2), nl(1))
```

生成的 C++ 将 `nc` 作为 `common_arr` 引用、`nl` 作为独立的局部数组，两者无内存共享关系。Fortran 语义中 `nc(2)` 和 `nl(1)` 共享同一内存位置，`nl` 实际延伸了 `scr` COMMON 块的存储范围。

## 根因分析

### `_collect_equivalence_info` 过滤条件过严

方法中查找 COMMON 数组元素后，只将 `not indices`（无下标）的非 COMMON 变量加入映射。当等价双方都有下标时（如 `nc(2)` 和 `nl(1)`），`nl` 被过滤掉，等价关系完全丢失。

### `_emit_equivalence_refs` 缺少数组偏置分支

仅支持两种情形：
1. 全数组别名（首元素等价格式 `indices[0] == "1"`）→ 同类型 `common_arr` 引用
2. 标量引用 → 单个元素的引用

缺少**数组指针别名**分支：当数组等价到 COMMON 数组的中间元素时，应生成指向 COMMON 存储的指针。

### COMMON 块容量未考虑等价扩展

`_build_common_block_info` 仅根据 COMMON 声明计算容量（2 个整数 = 16 字节），未考虑等价别名可能延伸存储的需求（nl 需 3 个整数，从 nc 偏移 1 个元素 → 共需 4 个整数 = 32 字节）。

## 修改方案

### 1. `_collect_equivalence_info` — 放宽过滤条件

将 `if not indices and vname != array_var and vname not in common_names` 改为 `if vname != array_var and vname not in common_names`。

允许有下标的非 COMMON 变量（如 `nl` 带有 `indices=[1]`）也被加入等价映射。

### 2. `_emit_equivalence_refs` — 新增数组偏置别名分支

在 COMMON 分支中，`alias_dims` 为真且 `indices[0] != "1"` 时：
- 计算下标偏移（Fortran 1-based → C 0-based）
- 生成 `type* alias = &base[subscript];`
- 将 `_local_var_types` 设为指针类型，确保写操作等后续处理正确

### 3. 扩展 COMMON 块容量

在 `_emit_program`（及对应的 `_emit_subroutine`/`_emit_function`）的"确保 base 变量有足够存储"循环中，对 `bname in common_names` 的情形：

1. 查找 `bname` 所属的 COMMON 块名
2. 计算别名所需的总元素数：`(bindices[0] - 1) + alias_size`
3. 若超出当前 COMMON 块容量，更新 `_common_block_info[cname]['total_size']`

## 影响

### 已修复
- `common_equivalence_2` — 输出不一致 → PASS

### 仍存在问题（数组↔数组等价偏置换零）
- `common_equivalence_3~5` — 类似场景，需测试
- `common_equivalence_simple_3~6` — 类似场景，需测试
- `equivalence_01~12` — 多种等价场景

## 文件变更
- `deepf2c/codegen/generator.py` — `_collect_equivalence_info` 过滤条件放宽、`_emit_equivalence_refs` 新增数组偏置分支、`_emit_program` 新增 COMMON 容量扩展逻辑
- `PROGRESS.md` — `common_equivalence_2` `[ ]` → `[x]`，统计表更新
