# 确认：CONTAINS Function 在 SUBROUTINE 中的完整支持

## 概述

测试 `contains_func_in_sub.f` 在已有的 CONTAINS lambda 生成机制下通过，无需额外代码修改。

## 测试内容

`contains_func_in_sub.f` 测试以下场景：

- 子程序 `foo()` 包含一个 `CONTAINS` 定义的内部函数 `bar(a, b)`
- `bar` 是 `real function`，通过 `[&]` lambda 捕获访问宿主变量 (`cc`, `test1`, `test2`)
- `bar` 修改宿主变量 `test2`，验证宿主变量通过引用可写
- 返回 `foo:` 前缀的宿主变量输出和函数返回值输出
- `bar` 内部输出 `ba1:` 前缀的变量值

## 技术实现

已有机制（spec 54, 80, 208, 209）共同支持此测试：

1. **CONTAINS 子程序 → C++ lambda**（spec 54）：`bar` 被生成为 `auto BAR = [&](void* _p_a, void* _p_b) -> f2c_real { ... };`
2. **宿主变量通过 `[&]` 自动捕获**：`cc`、`test1`、`test2` 等宿主变量在 lambda 体内直接访问
3. **函数名正确调用**（spec 80/208）：表达式 `ans = bar(...)` 正确生成 `ans = BAR(&_f2c_tmp_0, &_f2c_tmp_1);`
4. **状态正确恢复**（spec 209）：`_is_function` 和 `current_function` 在 lambda 生成后正确恢复

## 输出验证

Fortran（ifort）输出与 C++ 输出逐行 `rstrip()` 对比一致，包括：

- 字符串输出格式 `foo:hello`
- 整型列表输出格式
- 实型输出格式
- 宿主变量修改后的正确传递

## 影响范围

- ✅ `contains_func_in_sub` — 从 C++编译失败 → PASS

## 状态

| 状态 | 数量 |
|------|------|
| ❌ C++编译失败 (build) | 68 |
| ❌ convert失败 | 39 |
| ⚠ 输出不一致 (DIFF) | 141 |
| ⊘ 黑名单 (blacklist) | 51 |
| ✅ 已完成 (PASS) | 348 |
| **总计** | **647** |
