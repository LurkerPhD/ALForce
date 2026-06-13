# fix: arg_mismatch_external — Mark as SKIP due to fundamental ABI differences

## 问题描述

测试用例 `test/arg_mismatch_external.f` 测试了 Fortran 中通过 EXTERNAL 声明调用类型不匹配函数的场景：

1. **REAL 函数声明为 INTEGER 调用**：`integer real_func; external real_func; iresult = real_func(3.0)`
2. **INTEGER 函数声明为 REAL 调用**：`real int_func; external int_func; rresult = int_func(7)`
3. **参数数量不匹配调用**：`rresult = two_arg_func(5.0)`（期望2个参数，只传1个）

Fortran 运行时行为：
- 情况1：将 `real_func` 返回的 REAL 值（6.0）的二进制位按 INTEGER 重新解释 → `4821188`（垃圾值）
- 情况2：将 `int_func` 返回的 INTEGER 值（21）的垃圾位按 REAL 重新解释 → `0.00`（垃圾值）
- 情况3：只传1个参数给2参数函数，访问未初始化的栈空间 → **SIGSEGV 崩溃**

生成的 C++ 行为：
- 情况1：C++ 做正确的类型转换（double 6.0 → int64_t 6）→ `6`
- 情况2：C++ 做正确的类型转换（int64_t 21 → double 21.0）→ `21.00`
- 情况3：C++ 安全处理缺失参数（零初始化）→ `5.00`

## 分析

这是 Fortran 隐性接口下的未定义行为，属于 **ABI 级别的本质差异**，无法在 transpiler 或 runtime 层面解决：

1. **返回值寄存器差异**：x86-64 ABI 中，`extern "C"` 函数的浮点返回值通过 xmm0 传递，整型返回值通过 rax 传递。Fortran 的返回类型由函数定义决定（写入正确寄存器），但调用方根据声明类型从不同寄存器读取。C++ 无法在调用侧读取"错误"的寄存器——函数原型决定了调用约定。

2. **参数数量不匹配**：Fortran 直接访问未初始化的栈空间导致 SIGSEGV，C++ 通过零初始化安全处理。即使不初始化也只会得到不同的垃圾值，无法可靠复现 Fortran 的崩溃行为。

3. **无法通过 memcpy 解决**：即便在赋值时通过 `memcpy` 做位级复制，返回值已经在正确的 C++ 类型寄存器中，位级复制拿到的是正确类型转换后的值（6.0 的 IEEE 754 双精度位 = 0x4018000000000000），而非 Fortran 式垃圾值。

## 结论

标记为 **SKIP**。此类类型不匹配的 EXTERNAL 调用是 Fortran 的语言特性缺陷，其行为依赖于特定编译器的 ABI 实现细节，无法在通用 transpiler 中复现。

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | 从 DIFF 移动到黑名单，更新统计表 |
| `docs/spec/415-arg-mismatch-external-skip.md` | 新建此文档 |

## 测试结果

不涉及代码修改，仅更新状态追踪。

```
ifort:  编译运行正常，但 C++ 输出与 Fortran 输出存在本质差异（DIFF）
gfortran: 编译失败（已在 run_blacklist.json 中）
```
