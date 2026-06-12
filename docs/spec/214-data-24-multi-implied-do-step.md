# 修复：DATA 多组 Implied-DO 目标与循环步长支持

## 概述

修复 `test/data_24.f` 中 DATA 语句包含多组（逗号分隔的）隐含 DO 循环以及带步长的嵌套隐含 DO 循环时的代码生成问题。

## 测试内容

`data_24.f` 测试以下场景：

- `CHARACTER*2` 二维字符数组 `s2s(2,2)` + 整型数组 `nums(2,2)`
- DATA 语句包含**两组**嵌套 Implied-DO，逗号分隔：
  ```fortran
  data ((nums(i,j), s2s(i,j), i=1,2,2), j=1,2),
       &     ((nums(i,j), s2s(i,j), i=2,2,2), j=1,2)
       &  /12, 'Xy', 34, 'Za', 56, 'cD', 78, 'eF'/
  ```
- 内层隐含 DO 带**非 1 步长**（`i=1,2,2` 步长为 2）
- 两组数据连续赋值，共用 8 个值
- DO 循环输出验证

## 问题分析

### AST 结构

DataStmt 的 `targets` 列表包含**两个** `ImpliedDo` 节点（对应逗号分隔的两组）：

```json
{
  "targets": [
    {
      "__type__": "ImpliedDo",
      "var": "j", "start": 1, "end": 2,
      "body": {
        "__type__": "ImpliedDo",
        "var": "i", "start": 1, "end": 2, "step": 2,
        "body": [
          {"name": "nums", "args": [{"name": "i"}, {"name": "j"}]},
          {"name": "s2s",  "args": [{"name": "i"}, {"name": "j"}]}
        ]
      }
    },
    {
      "__type__": "ImpliedDo",
      "var": "j", "start": 1, "end": 2,
      "body": {
        "__type__": "ImpliedDo",
        "var": "i", "start": 2, "end": 2, "step": 2,
        "body": [
          {"name": "nums", "args": [{"name": "i"}, {"name": "j"}]},
          {"name": "s2s",  "args": [{"name": "i"}, {"name": "j"}]}
        ]
      }
    }
  ],
  "values": [12, "'Xy'", 34, "'Za'", 56, "'cD'", 78, "'eF'"]
}
```

### 根因

两个问题交织：

1. **多组 Implied-DO 目标未处理**：`_emit_data()` 仅处理 `len(targets) == 1` + ImpliedDo 的情况；当有多个 ImpliedDo 目标时，代码落入最后的一对一赋值路径，将整个 ImpliedDo 表达式字符串当左值使用（如 `nums[(i - 1) + (j - 1) * (2)], s2s[...] = 12;`），其中 `i`、`j` 未声明且逗号表达式语义错误。

2. **嵌套 Implied-DO 丢失步长**：`_emit_data_nested_implied_do_loop()` 和 `_emit_data_nested_implied_do_loop_multi()` 在生成 `for` 循环时硬编码 `+= 1`，忽略了 ImpliedDo 节点中的 `step` 字段。对于 `i=1,2,2`（步长 2），应生成 `i += 2` 而非 `i += 1`，否则循环次数翻倍且赋值索引错误。

### 修复

1. **重构 `_emit_data()`**：当检测到 ImpliedDo 目标时，
   - `len(targets) == 1`：调用 `_emit_data_single_implied_do()`（提取原逻辑为独立方法）
   - `len(targets) > 1`：计算每组 ImpliedDo 消耗的值数量，分区后分别调用 `_emit_data_single_implied_do()`

2. **新增 `_emit_data_single_implied_do()`**：从原 `_emit_data()` 中提取单组 ImpliedDo 的处理逻辑，保持与原有行为一致。

3. **新增 `_implied_do_value_count()`**：递归计算一个（可能嵌套的）ImpliedDo 总共消耗的数据值数量，用于分区。

4. **修复 `_emit_data_nested_implied_do_loop()` 和 `_emit_data_nested_implied_do_loop_multi()`**：从 `ido.get("step")` 读取步长值，生成 `{var} += {step}` 而非硬编码的 `+= 1`。

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | 重构 `_emit_data()`，新增 `_emit_data_single_implied_do()`、`_implied_do_value_count()`；修复两个嵌套循环发射器的步长丢失 |
| `docs/spec/214-data-24-multi-implied-do-step.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | data_24 从 `❌ C++编译失败` 移至 `✅ 已完成`；统计数据更新 |

## 影响范围

- 直接影响：data_24 通过测试
- 间接影响：所有带步长的嵌套 Implied-DO 的 DATA 语句（如 `data ((a(i), i=1,10,2), (b(i), i=2,10,2)) /.../`）
- 多组 Implied-DO 的 DATA 语句现在正确分区并分别生成循环

## 状态

- [x] data_24 PASS
