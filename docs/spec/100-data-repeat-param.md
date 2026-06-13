# fix: data-repeat-param — PARAMETER repeat count in DATA statement

## 问题描述

当 DATA 语句中使用 PARAMETER 变量作为重复计数时，例如：

```fortran
parameter(num=2)
real vals(num)
data vals /num*1.2/
write(6, *) (vals(i), i=1,num)
end
```

解析器中仅处理 `INTEGER_LIT * value` 的重复计数模式，而 `num` 是标识符（PARAMETER 名称），因此被误解析为两个独立的值 `[Identifier("num"), Literal(1.2)]`。

在代码生成器中，`_resolve_data_node` 将 `Identifier("num")` 解析为 PARAMETER 值 `2`，于是 DATA 值变为 `[2, 1.2]`。最终生成的 C++ 代码为：

```cpp
static f2c::data_var<f2c_integer> vals[2] = {2, 1.2};
```

- 类型错误：应为 `f2c_real` 而非 `f2c_integer`（因为 `2` 是重复计数而非数据值，导致类型推断错误）
- 值错误：输出 `2` 和 `1.2` 而非 `1.2` 和 `1.2`

预期结果为：
```
1.20000000000000        1.20000000000000
```

## 修改方案

### 1. 解析器（`deepf2c/parser/parser.py`）

在 `parse_data()` 方法的 DATA 值解析循环中，增加对 `IDENTIFIER * value` 模式的检测：

- 在现有的 `INTEGER_LIT` 重复计数检查之后，添加 `IDENTIFIER` 的类似检查
- 当检测到 `IDENTIFIER *` 模式时，设置 `repeat_count_param` 变量存储 PARAMETER 名称
- 在处理字面量值时，若 `repeat_count_param` 已设置，则存储一个 `DataRepeatCount` 节点而非直接展开值

`DataRepeatCount` 节点格式：
```json
{"__type__": "DataRepeatCount", "count_name": "num", "value": <value_node>}
```

覆盖的值类型：字面量（INTEGER/REAL/DOUBLE/STRING/HEX）、HOLLERITH、负数字面量、逻辑常量、标识符值。

### 2. 代码生成器（`deepf2c/codegen/generator.py`）

- 新增 `_expand_data_repeat_counts(values, param_values)` 静态方法：遍历 DATA 值列表，遇到 `DataRepeatCount` 节点时，通过 `param_values` 解析重复次数并将值展开为多个副本
- 更新 `_resolve_data_node()` 方法：遇到 `DataRepeatCount` 节点时递归解析内部值
- 在以下所有构建 `data_map` 的位置调用 `_expand_data_repeat_counts`：
  - `_build_data_map()` — 文件级 DATA 映射
  - `_emit_program()` — PROGRAM 单元内联 DATA
  - `_emit_subroutine()` — SUBROUTINE 内联 DATA
  - `_emit_subroutine_entry()` — ENTRY 点内联 DATA

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/parser/parser.py` | 在 DATA 值解析中增加 `IDENTIFIER * value` 重复计数模式检测 |
| `deepf2c/codegen/generator.py` | 新增 `_expand_data_repeat_counts()` 方法；更新 `_resolve_data_node()`；在 4 个 data_map 构建点调用展开函数 |
| `PROGRESS.md` | `data_16` 从 DIFF 移至 PASS；更新统计表 |

## 测试结果

```text
$ python3 run.py --fc ifort --int8 --real8 --clean data_16

Phase 4: Run & compare (1 tests)
    [1/1] PASS data_16

Overall: 1 PASS, 0 DIFF, 0 FAIL
```

回归测试（全部 48 个 data_* 测试）：45 PASS, 1 DIFF（data_trans 为既有差异）, 2 SKIP（既有跳过），无回归。
