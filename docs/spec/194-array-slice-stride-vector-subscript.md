# 修复数组切片的三元组步长和向量下标

## 问题

`test/array_slice.f90` 包含三种数组切片用法：

1. **三元组步长切片**：`a(1:10:2)`、`a(2:10:2)` —— 编译器无法生成正确代码
2. **向量下标**：`a(idx)` 其中 `idx = (/2, 5, 8/)` —— 生成了错误的指针算术 `a[(idx - 1)]`
3. **二维范围切片**：`b(1:2, 2:3)` —— 列优先偏移计算未考虑范围起始位置

### 1. 三元组步长

Fortran 的数组切片支持 `lo:hi:stride` 三元组记法。解析器生成 `indices: [[lo, hi, stride]]` 结构（3元素列表），但代码生成器中只检查了 2 元素列表（`[lo, hi]` 不带步长），忽略了 stride 情况。

### 2. 向量下标

Fortran 中 `a(idx)` 当 `idx` 是数组时表示向量下标，遍历 `idx` 的每个元素作为 `a` 的索引。解析器将其解析为 `FunctionCall` 而非 `ArrayRef`，代码生成器在 `_write_item_expr` 中未处理此情况。

### 3. 二维范围偏移

`b(1:2, 2:3)` 的多维范围展开中，第二维的范围从 2 开始（而非 1），但生成的列优先公式使用 `((fi-1)/stride) % size`（从 0 开始），缺少范围起始偏移 `+(range_lb - lb)`。

## 修复方案

### `deepf2c/codegen/generator.py` 修改

#### 1. `_write_item_expr` —— 三元组步长

- 第 381 行：`len(idx) >= 2` 替代 `len(idx) == 2`
- 第 384 行：同上
- 第 515-521 行：针对单维范围，当 `len(idx_range) >= 3` 时提取步长并传给 `f2c::ido(lo, hi, stride, lambda)`

#### 2. `_write_item_expr` —— 向量下标

在第 526 行后新增代码块：检测 `FunctionCall` 节点，若其名称有维度定义（数组引用伪装成函数调用）且某参数是数组变量（有维度），则生成 `f2c::ido(1, vector_size, [&](...) { return arr[(vec_idx[_f2c_fi - 1] - lb)]; })`。

#### 3. `_write_item_expr` —— 多维范围偏移

第 469-479 行：为每个范围维度计算 `range_lb_off = range_lb - lb`，添加到范围索引表达式中。使得 `b(1:2, 2:3)` 的第二维偏移从 `(((fi-1)/2)%2)` 变为 `(((fi-1)/2)%2) + (2-1)`。

#### 4. `_expr_str` —— 通用 ArrayRef 的三元组

- 第 8102 行：`len(idx) >= 2` 替代 `len(idx) == 2`（CHARACTER 数组处理）
- 第 8133 行：同上（普通数组处理）
- 第 8171 行：同上（MemberArrayRef 处理）
- 第 365 行：同上（MemberArrayRef 在 `_write_item_expr` 中）

### 相关文件

- `deepf2c/codegen/generator.py` —— 所有修改都在此文件

### 影响

| 测试 | 修改前 | 修改后 |
|------|--------|--------|
| `test/array_slice.f90` | ❌ C++编译失败 | ✅ PASS |
| `test/pass_array_slice.f90` | ✅ PASS | ✅ PASS |
| `test/array_in_common_startwith_0.f90` | ⚠ DIFF | ⚠ DIFF（未改变） |
