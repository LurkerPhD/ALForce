# 修复：ENTRY 点中 alternate return 引用未定义标签的问题

## 概述

修复 `test/entry_sub_3.f` 中 ENTRY 点（`entry foo1`、`entry foo2`）引用 Fortran 标签 `80` 但生成的 C++ 函数中未定义该标签的编译错误。

## 测试内容

`entry_sub_3.f` 测试以下场景：

- **带 alternate return 的 ENTRY 点**：`foo` 子程序包含两个无参 ENTRY 点 `foo1` 和 `foo2`，它们共享 `foo` 体内的 `call bar(*80, a)` 调用，且 Fortran 标签 `80` 定义在 ENTRY 点之后
- **多个 ENTRY 点共享标签**：验证所有 ENTRY 点都能正确引用同一个标签
- **`bar` 子程序的 alternate return**：当 `a > 2` 时 `return 1` 跳转到标签 `80`

预期输出：
```
 hello world
 hello world
 hello world
```

## 问题分析

### 根因

`generator.py` 中 `_emit_subroutine_entry()` 方法存在三个缺陷：

1. **标签截断**（lines 4199-4200）：提取 ENTRY 点尾部 body 时，遇到带标签的语句就直接 `break`，导致标签语句（`label_80: print*`）被排除在 entry 函数体外。但 alternate return 生成的 `goto label_80;` 仍存在于 entry 函数体中，导致编译错误。

2. **alternate return 标签未被检测**（lines 4207-4212）：fallback 机制仅检测 `Goto` 语句的引用标签，未检测 `Call` 语句中的 `alternate_return_labels`。如果标签定义在 ENTRY 点之前，fallback 无法正确识别并回退到 alias 模式。

3. **body_pos 偏移量错误**（line 4200）：当父程序有多个 ENTRY 点时，body_pos 指向的是**原始 body** 中的索引。所有 ENTRY Subroutine 节点被移除后，后续条目的 body_pos 需要减去前面已移除的 ENTRY 节点数。原代码只按单个移除计算偏移（"body is one shorter"），对第二个及以后的 ENTRY 点使用错误的起始索引。

### 修改策略

1. **移除标签截断**：删掉 `if isinstance(stmt, dict) and stmt.get("label", 0): break` 条件，因为 `Subroutine` 类型检查（line 4197）已足以正确定界 body 范围

2. **检测 alternate return 标签**：在 `referenced_labels` 收集中增加对 `Call` 语句中 `alternate_return_labels` 的提取

3. **修正 body_pos 偏移量**：在循环调用 `_emit_subroutine_entry()` 时，传递累计的 `entry_shift` 参数（每处理一个 ENTRY 点 +1），在提取 body 时使用 `body_pos - entry_shift` 作为起始索引

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | 1) `_emit_subroutine_entry()` 移除标签截断；2) 增加 alternate return 标签检测；3) 增加 `entry_shift` 参数修正多 ENTRY body_pos 偏移；4) 调用方（`_emit_program` Subroutine/Function 分支）传入累计偏移 |
| `docs/spec/216-entry-sub-3-alternate-return-label.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | entry_sub_3 从 `❌ C++编译失败` 移至 `✅ 已完成`；统计数据更新 |

## 影响范围

- 直接修复：entry_sub_3 通过测试
- 间接影响：所有含多个 ENTRY 点且包含标签引用（特别是 alternate return）的 Fortran 代码
- 不影响：entry_sub_1（单 ENTRY）、alter_return_in_entry（有参 ENTRY + alternate return）、entry_and_format_label（ENTRY + FORMAT 标签）

## 状态

- [x] entry_sub_3 PASS
