# 修复：DATA 嵌套 Implied-DO 多类型值数组与字符数组扁平化

## 概述

修复 `test/data_23.f` 中 DATA 嵌套 Implied-DO 的多元素列表在值类型混排时（整数 + 字符）的代码生成问题，同时修复多维度字符数组未扁平化导致的类型不匹配。

## 测试内容

`data_23.f` 测试以下场景：

- `CHARACTER*2` 二维字符数组 `s2s(2,2)`
- 嵌套 Implied-DO：`data ((nums(i,j), s2s(i,j), i=1,2), j=1,2) /12, 'Xy', 34, 'Za', 56, 'cD', 78, 'eF'/`
- 混合类型值（INTEGER + CHARACTER 交替出现）
- 2 维数组使用 2 重嵌套 Implied-DO
- DO 循环输出验证

## 问题分析

### AST 结构

嵌套 Implied-DO `((nums(i,j), s2s(i,j), i=1,2), j=1,2)` 的解析结果为：

```json
{
  "targets": [{
    "__type__": "ImpliedDo",
    "var": "j",
    "start": 1, "end": 2,
    "body": {
      "__type__": "ImpliedDo",
      "var": "i",
      "start": 1, "end": 2,
      "body": [
        {"__type__": "FunctionCall", "name": "nums", "args": [{"name": "i"}, {"name": "j"}]},
        {"__type__": "FunctionCall", "name": "s2s", "args": [{"name": "i"}, {"name": "j"}]}
      ]
    }
  }],
  "values": [
    {"value": 12, "lit_type": "INTEGER"},
    {"value": "'Xy'", "lit_type": "CHARACTER"},
    {"value": 34, "lit_type": "INTEGER"},
    {"value": "'Za'", "lit_type": "CHARACTER"},
    {"value": 56, "lit_type": "INTEGER"},
    {"value": "'cD'", "lit_type": "CHARACTER"},
    {"value": 78, "lit_type": "INTEGER"},
    {"value": "'eF'", "lit_type": "CHARACTER"}
  ]
}
```

### 根因

三个问题交织：

1. **混合类型值数组**：`_emit_data_nested_implied_do()` 使用 `_data_value_c_type()` 为整个 values 列表选择单一类型，然后创建 `static const {c_type} _di_vals[8] = {12, "Xy", 34, ...}`。整数和字符不能共存于同一个类型数组中。

2. **多元素 body 列表未处理**：`_emit_data_nested_implied_do_loop()` 在 leaf 层假设 body 为单个节点，对列表调用 `_expr_str(body)` 输出 RAW JSON。

3. **CHARACTER 数组声明未扁平化**：`_emit_declaration()` 中 CHARACTER 变量的 `init_str = " = {}"` 被前置于类型判断之前，导致二维 CHARACTER 数组 `s2s` 进入 braced-init-list 路径产生 `s2s[2][2]`（多维 C++ 数组）而非 `s2s[2*2]`（扁平数组）。代码生成器在表达式中将所有数组（含 CHARACTER）按扁平化索引访问（如 `s2s[(i-1)+(j-1)*2]`），多维声明与扁平访问矛盾导致编译错误：`incompatible types in assignment of 'const char*' to 'f2c::fstring<2> [2]'`。

### 修复

1. **`_data_value_c_type()`**：对 CHARACTER 类型区分单字符（返回 `char`）和多字符（返回 `char*`，配合外层 `static const` 形成 `const char*` 数组元素类型）

2. **`_emit_data_nested_implied_do()`**：新增多 leaf item 检测。当 leaf body 为列表时，按 body item 位置将 values 分组为独立类型数组（`_di_vals_0` for INTEGER, `_di_vals_1` for CHARACTER 等），每个 body item 对应一个类型正确的值数组

3. **`_emit_data_nested_implied_do_loop_multi()`**：新增递归 loop 发射器，在 leaf 层循环 body items，每个 item 从对应类型数组取值赋值

4. **`_emit_declaration()`**：修复 CHARACTER 数组 braced-init-list 检测条件，增加 `init_str != " = {}"` 排除默认空初始化器，使二维 CHARACTER 数组正确走扁平化 `[2*2]` 路径

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | 新增 `_get_data_implied_do_leaf_items()`、`_emit_data_nested_implied_do_loop_multi()`；修改 `_emit_data_nested_implied_do()`、`_data_value_c_type()`、`_emit_declaration()` |
| `docs/spec/213-data-23-nested-implied-do-multi-type.md` | 新增 | 本文档 |
| `docs/spec/212-data-implied-do-list-body.md` | 修改 | 更新 data_23 状态为已验证 |
| `PROGRESS.md` | 修改 | data_23 从 `[ ]` 移至 `[x]` |

## 影响范围

- 直接影响：data_23 通过测试
- 间接影响：所有带混合类型值 + 嵌套 Implied-DO 的 DATA 语句
- CHARACTER 数组声明路径修复后，所有带维度的 CHARACTER 变量声明统一为扁平格式（如 `s2s[2*2]`），与表达式中扁平索引一致

## 状态

- [x] data_23 PASS
