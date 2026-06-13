# fix: equivalence_08 — 标量与数组元素的 EQUIVALENCE 索引修正

## 问题描述

`test/equivalence_08.f` 的 Fortran 源代码：

```fortran
      program prog
      dimension nums(2)
      equivalence (nums(1), n1), (nums(2), n2)
      n1 = 12
      n2 = 34
      write(6, *) nums
      nums(1) = 56
      nums(2) = 78
      write(6, *) n1
      write(6, *) n2
      end
```

**预期行为**：
- `n1` 与 `nums(1)` 共享内存，`n2` 与 `nums(2)` 共享内存
- 设置 `n1=12, n2=34` 后输出 `nums` 应显示 `12 34`
- 设置 `nums(1)=56, nums(2)=78` 后输出 `n1, n2` 应显示 `56` 和 `78`

**实际生成的 C++ 代码（错误）**：
```cpp
f2c_integer& n1 = nums[(1 - 1)];  // nums[0] ✓
f2c_integer& n2 = nums[(1 - 1)];  // nums[0] ✗ (应为 nums[1])
```

两个别名都指向 `nums[0]`，导致 `n2` 错误地覆盖 `n1` 的值。

**实际输出（错误）**：
```
34 34
78
78
```

## 根因分析

### `_collect_equivalence_info` 的元组结构不一致

在 `codegen/generator.py` 的 `_collect_equivalence_info` 方法中，`EQUIVALENCE` 有两种处理路径：

1. **COMMON 变量路径** — 元组为 `(base_var, array_indices, indices)`，其中第二个元素是 **COMMON 变量的 Fortran 下标**（base 的维度索引）
2. **局部变量路径（local-to-local）** — 元组为 `(base_var, indices if indices else [1], base_indices if base_indices else [1])`，其中第二个元素是 **别名变量（alias）的 Fortran 下标**，第三个元素是 **基变量（base）的 Fortran 下标**

两个路径的第二个和第三个元素顺序不一致：
- COMMON 路径：第 2 个 = base 的索引，第 3 个 = alias 的索引
- 局部路径：第 2 个 = alias 的索引，第 3 个 = base 的索引

在 `_emit_equivalence_refs` 中，非 COMMON 的标量别名分支（第 2850 行）使用 `indices`（第二个元素）计算基数组的下标：

```python
sub_strs = []
for i, idx in enumerate(indices):
    ...
```

对于 `(nums(2), n2)` 这个组：`n2` 是标量无下标 → `indices` 默认为 `[1]` → 总是取 `nums[0]`，而正确的应是 `nums[1]`。

### 修复

交换局部路径的元组顺序，使其与 COMMON 路径一致：

```python
# 修复前
equiv_map[vname] = (base_var, indices if indices else [1], base_indices if base_indices else [1])

# 修复后
equiv_map[vname] = (base_var, base_indices if base_indices else [1], indices if indices else [1])
```

这样，第二个元素始终是 **base 的 Fortran 索引**，供 `_emit_equivalence_refs` 中的数组下标计算使用。

### 修复后的生成代码

```cpp
f2c_integer& n1 = nums[(1 - 1)];  // nums[0] ✓
f2c_integer& n2 = nums[(2 - 1)];  // nums[1] ✓
```

### 回归风险

此修改仅影响 `_collect_equivalence_info` 中局部变量的 `equiv_map` 元组结构。COMMON 路径不受影响。已 PASS 的 `equivalence_02`, `equivalence_03` 等案例继续 PASS。

## 变更文件

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | `_collect_equivalence_info` 中局部 EQUIVALENCE 的元组顺序交换 |
| `docs/spec/306-equivalence-08-scalar-array-element-alias.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | equivalence_08 从 `⚠ 输出不一致` 移至 `✅ 已完成`；统计数据更新 |

## 测试结果

```text
$ python3 run.py --fc ifort --int8 --real8 --clean equivalence_08

Phase 1: Convert Fortran → C++ (1 tests)   — ✓
Phase 2: CMake configure                    — ✓
Phase 3: Build C++ executables (1 tests)    — ✓
Phase 4: Run & compare (1 tests)            — PASS equivalence_08

Overall: 1/1 PASS, 0 DIFF, 0 FAIL, 0 SKIP  —  3.9s total

$ python3 run.py --fc gfortran --int8 --real8 --clean equivalence_08

All 1 test passed (4 phases).
```

- [x] equivalence_08 PASS（ifort + gfortran 双编译器通过）
