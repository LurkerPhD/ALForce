# `parameters_2.f`: COMPLEX PARAMETER 值与声明顺序修复

## 问题描述

`test/parameters_2.f` 定义了四个 PARAMETER 语句，包含 COMPLEX 类型的参数常量：

```fortran
complex zero, one_two, three_four
parameter(zero=(0.0e+0,0.0e+0))
parameter(three=3)
parameter(four=three+1)
parameter(one_two=(1.0e+0,2.0e+0), three_four=(three,four))
```

转换时出现两个问题：

1. **`_eval_param_expr` 崩溃**：当 PARAMETER 的初始值为 COMPLEX 类型时，`value` 字段是一个包含实部和虚部两个子节点的列表。`_eval_param_expr` 尝试 `int(expr.get("value", 0))`，但 `value` 是列表，导致 `TypeError`。

2. **声明顺序错乱**：`_merge_declarations` 在合并声明时，先处理了第 1 行 `complex zero, one_two, three_four` 类型声明，将这 3 个变量插入到 `merged` 字典的前面位置。后续 `parameter(three=3)` 和 `parameter(four=three+1)` 反而被插到后面。导致生成的 C++ 代码中 `three_four = f2c_dcomplex{three, four}` 引用的 `three` 和 `four` 尚未声明。

## 修改方案

### 修改 1: `deepf2c/codegen/generator.py` — `_eval_param_expr`

当 `lit_type == "COMPLEX"` 时直接返回 0。COMPLEX 常量不会用于维度计算，无需解析为整数值。

```python
if expr.get("__type__") == "Literal":
    lit_type = expr.get("lit_type", "")
    if lit_type == "COMPLEX":
        return 0  # Complex values not used for dimension calculations
    return int(expr.get("value", 0))
```

### 修改 2: `deepf2c/codegen/generator.py` — `_merge_declarations`

引入 `stmt_order` 字典跟踪每个变量最后出现的语句索引。对于 PARAMETER 语句更新的变量，更新其 `stmt_order`。在构建结果时，按 `stmt_order` 排序变量，确保声明按源码顺序输出。

关键改动：
- 使用 `enumerate(body)` 获取 `si`（语句索引）
- `stmt_order[vname] = si`：首次声明或 PARAMETER 更新时记录索引
- 排序：`sorted(merged.keys(), key=lambda n: stmt_order.get(n, 0))`

## 影响范围

- `parameters_2.f` 从 convert 失败 → PASS
- 不影响其他测试的声明顺序（既有测试中变量不会被重复排序）

## 状态

- [x] parameters_2 PASS
