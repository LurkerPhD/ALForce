# 修复：DATA 语句中 Implied-DO 多目标列表的处理

## 概述

修复 `test/data_22.f` 中 DATA 语句带 Implied-DO 且 body 为多元素列表时，C++ 代码生成将 AST JSON 直接输出到代码中的问题。

## 测试内容

`data_22.f` 测试以下场景：

- `CHARACTER*2` 字符数组 `s2s(2)`
- DATA 语句使用 Implied-DO 同时初始化整数数组和字符数组：`data (nums(i), s2s(i), i=1,2) /12, 'Xy', 34, 'Za'/`
- Implied-DO body 为**列表**：`[nums(i), s2s(i)]`
- DO 循环输出验证

## 问题分析

### AST 结构

DATA 语句 `(nums(i), s2s(i), i=1,2) /12, 'Xy', 34, 'Za'/` 的解析结果为：

```json
{
  "targets": [{
    "__type__": "ImpliedDo",
    "body": [
      {"__type__": "FunctionCall", "name": "nums", "args": [{"name": "i"}]},
      {"__type__": "FunctionCall", "name": "s2s", "args": [{"name": "i"}]}
    ],
    "var": "i",
    "start": 1,
    "end": 2
  }],
  "values": [12, "'Xy'", 34, "'Za'"]
}
```

ImpliedDo 的 `body` 字段是一个**列表**（多目标），而非单个表达式或嵌套 ImpliedDo。

### 根因

`codegen/generator.py` 中 `_emit_data()` 方法：

1. 仅处理 `body` 为 `dict`（单个表达式）或 `body.__type__ == "ImpliedDo"`（嵌套）的情况
2. 未处理 `body` 为 `list`（多目标列表）的情况
3. 当 `body` 是列表时，`self._expr_str(body)` 将 Python 列表直接转为字符串，输出 RAW AST JSON

### 修复

修改 `_emit_data()` 方法，将 body 归一化为列表处理：

1. 将 body 统一转为列表：`body_items = body if isinstance(body, list) else [body]`
2. `num_body = len(body_items)` 确定每次迭代的赋值数量
3. `vals_per_iter = num_body` — 每次迭代消费 `num_body` 个值
4. 单值时使用 for 循环，对每个 body_item 赋值
5. 多值时使用内联展开，每组 `num_body` 个值对应一次迭代

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | `_emit_data()` 支持 body 列表 |
| `docs/spec/212-data-implied-do-list-body.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | data_22 从 `[ ]` 移至 `[x]` |

## 影响范围

- 直接影响：data_22 通过测试
- 间接影响：所有 DATA 语句中 Implied-DO body 为列表的案例（如 data_23, data_24 等可能受惠）
- data_23 已验证通过，但需要额外修复：混合类型值数组 + CHARACTER 数组声明扁平化
- 无回归风险：仅修改了原先输出 RAW JSON 的代码路径，不影响其他正常路径

## 状态

- [x] data_22 PASS
- [x] data_23 — 已验证通过（需额外修复多类型值数组 + 字符数组扁平化）
- [ ] data_24 — 待验证
