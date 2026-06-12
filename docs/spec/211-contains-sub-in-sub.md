# 确认：CONTAINS 内置 SUBROUTINE 的完整支持

## 概述

测试 `contains_sub_in_sub.f` 在已有的 CONTAINS lambda 生成机制下通过，无需额外代码修改。

## 测试内容

`contains_sub_in_sub.f` 测试以下场景：

- 子程序 `foo()` 包含一个 `CONTAINS` 定义的内置子程序 `bar(a, b)`
- `bar` 通过 `[&]` lambda 捕获访问宿主变量 (`aa`, `cc`)
- `bar` 修改宿主变量 `cc`，验证宿主变量通过引用可写
- 宿主子程序 `foo` 先打印，调用 `bar` 后再打印，验证变量读写正确
- `CHARACTER*5` 字符串通过 `f2c::fstring<5>` 在 lambda 中正确捕获

## 技术实现

已有机制（spec 54, 80, 208, 209, 210）共同支持此测试：

1. **CONTAINS 子程序 → C++ lambda**（spec 54）：`bar` 被生成为 `auto BAR = [&](void* _p_a, void* _p_b) -> void { ... };`
2. **宿主变量通过 `[&]` 自动捕获**：`aa`、`cc` 等宿主变量在 lambda 体内直接访问和修改
3. **函数名正确调用**（spec 80/208）：`call bar(...)` 正确生成 `BAR(&_f2c_arg_1, &bb);`
4. **字符型参数正确传递**：`CHARACTER*5` 参数 `a` 转换为 `f2c::fstring<5>&` 引用

## 输出验证

Fortran（ifort）输出与 C++ 输出逐行 `rstrip()` 对比一致：

```
foo:hello                   123                   321
bar:world                   123                   321
bar:world                   123                   123
foo:hello                   123                   123
```

## 影响范围

- ✅ `contains_sub_in_sub` — 从 C++编译失败 → PASS

## 状态

| 状态 | 数量 |
|------|------|
| ❌ C++编译失败 (build) | 67 |
| ❌ convert失败 | 39 |
| ⚠ 输出不一致 (DIFF) | 141 |
| ⊘ 黑名单 (blacklist) | 51 |
| ✅ 已完成 (PASS) | 349 |
| **总计** | **647** |
