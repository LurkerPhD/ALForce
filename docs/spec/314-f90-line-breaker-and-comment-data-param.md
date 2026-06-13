# fix: f90_line_breaker_and_comment — DATA statement with PARAMETER references

## 问题描述

Fortran 源文件 `test/f90_line_breaker_and_comment.f90` 使用 `DATA` 语句初始化数组，但 DATA 的值引用的是 `PARAMETER` 常量（`DTYPES_typel` 和 `DTYPES_typea`）：

```fortran
Integer, parameter:: DTYPES_typel = 1
Integer, parameter:: DTYPES_typea = 4
data DTYPES_datype  / &
                     DTYPES_typel,    & !   DTYPES_typel
                     DTYPES_typea /   !   DTYPES_typea
```

Parser 将 DATA 值解析为 `Identifier` 节点（而非 `Literal`），但代码生成器在构建 `data_map` 时对值节点直接调用 `v.get("value", 0)`，对于 `Identifier` 节点返回 0，导致生成的 C++ 代码为：

```cpp
static f2c::data_var<f2c_integer> dtypes_datype[2] = {0, 0};
```

期望输出为 `{1, 4}`，实际输出 `{0, 0}`，产生 DIFF。

## 修改方案

在 `deepf2c/codegen/generator.py` 中：

1. 新增 `_resolve_data_node(self, node)` 方法，用于将 DATA 值节点转换为 `(raw, lit_type)` 元组。当节点类型为 `Identifier` 时，通过 `self._param_values` 查找对应的 PARAMETER 常量值。
2. 将所有 8 处 DATA 值提取代码中的 `raw = v.get("value", 0)` / `lit_type = v.get("lit_type", "")` 替换为 `raw, lit_type = self._resolve_data_node(v)`。

`_param_values` 在程序体解析时已通过 `_collect_param_values(body)` 收集完成，包含所有 `PARAMETER` 常量的已解析整数值（例如 `{'dtypes_typel': 1, 'dtypes_typea': 4}`）。使用 `getattr(self, '_param_values', {})` 安全访问，防止在 `_build_data_map`（可能先于 `_param_values` 初始化调用）时出错。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | 新增 `_resolve_data_node` 方法；更新 8 处 DATA 值提取 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean f90_line_breaker_and_comment --run diff

Phase 5: Compare
    [1/1] PASS f90_line_breaker_and_comment

--- Overall: 1 PASS, 0 DIFF, 0 FAIL, 0 SKIP
```

回归测试：`data_01` ~ `data_06` 仍然 PASS。
