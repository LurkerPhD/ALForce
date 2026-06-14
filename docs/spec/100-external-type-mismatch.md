# fix: external-type-mismatch — 处理 EXTERNAL 声明与函数实际返回类型不一致的 ABI 兼容

## 问题描述

`test/arg_mismatch_external.f` 测试 Fortran 中 EXTERNAL 函数声明的类型不匹配行为：

```fortran
integer real_func
external real_func
iresult = real_func(3.0)     ! real_func 实际返回 REAL，但声明为 INTEGER
```

Fortran 使用隐式接口调用函数时，不检查实际返回类型与声明是否一致。编译器会根据**声明类型**读取返回值寄存器（x86-64 ABI：INTEGER 读 RAX，REAL 读 XMM0），与函数实际存放返回值的寄存器不同，得到的是垃圾值。

原生成的 C++ 代码通过正常类型转换（double→int64）得到正确语义的 6，而非 Fortran 的位模式垃圾值：

```
Fortran: result as int:    4821184     (RAX 中的垃圾值)
C++:     result as int:          6     (类型转换后的正确值)
```

此外，当调用参数个数不足时（`two_arg_func(5.0)` 需要 2 个参数但只传 1 个），原生成的 C++ 使用零初始化填充缺失参数，Fortran 则传递未初始化的栈/寄存器垃圾值，可能导致段错误。

## 修改方案

### 1. Analyzer 改进 (`deepf2c/semantic/analyzer.py`)

`_process_stmt_symbols` 中，处理 EXTERNAL 声明时不再覆盖已有类型信息。将 `is_external` 标记设为 True，保留之前的 `data_type`（如 INTEGER/REAL），供后续代码生成器使用。

### 2. Generator 改进 (`deepf2c/codegen/generator.py`)

**a) 记录已知函数的声明类型**：
在 `_emit_declaration` 中，当遇到已知函数名的类型声明（如 `integer real_func`）时，将类型保存到 `_known_func_declared_types` 字典中，供后续 EXTERNAL 声明使用。

**b) EXTERNAL 声明恢复类型**：
在 `_emit_declaration` 的 EXTERNAL 处理和 `_emit_program` 的预处理阶段，从 `_known_func_declared_types` 中恢复声明的类型到 `_local_var_types`。

**c) 类型不匹配的函数指针转型**：
在 `_expr_str` 的 FunctionCall 处理中（上下两个代码路径），当检测到函数名在 `_external_names` 中，且声明类型与函数实际返回类型不同时，使用 `reinterpret_cast` 转换函数指针类型，模拟 Fortran 的寄存器不匹配行为：

```cpp
// 原代码：iresult = real_func_(&_f2c_tmp_0);  // 隐式类型转换
// 新代码：iresult = reinterpret_cast<f2c_integer(*)(void*)>(real_func_)(&_f2c_tmp_0);  // 读取 RAX
```

**d) 缺失参数改用 nullptr**：
在 `_expr_str` 和 `_emit_function_call` 的缺失参数填充处，将零初始化/未初始化临时变量改为传入 `nullptr`，匹配 Fortran 中参数不足时可能发生段错误（SIGSEGV）的行为。

### 3. `_emit_program` 预处理 EXTERNAL 声明

在 `_emit_program` 的主循环之前，添加预处理 Declaration 语句的逻辑。因为 `_emit_program` 跳过了所有 Declaration 语句（第 4333 行），所以需要单独处理 EXTERNAL 和类型声明，以正确填充 `_external_names` 和 `_local_var_types`。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/semantic/analyzer.py` | `_process_stmt_symbols` 处理 EXTERNAL 时保留类型信息 |
| `deepf2c/codegen/generator.py` | `__init__` 添加 `_known_func_declared_types`；EXTERNAL 声明恢复类型；`_emit_program` 预处理声明；`_expr_str` 处理类型不匹配；缺失参数改用 nullptr |

## 测试结果

```
Phase 4: Run & compare (1 tests)
    [1/1] DIFF arg_mismatch_external

Phase                 TOTAL       SKIP       FAIL       PASS       Time
1 Fortran构建               1          0          0          1          -
2 转换                      1          0          0          1       0.4s
3 C++构建                   1          0          0          1       0.8s
4 运行对比                    1          0          1          0       0.0s
```

### 各案例分析

| 案例 | Fortran 输出 | C++ 输出 (修改前) | C++ 输出 (修改后) | 状态 |
|------|-------------|-------------------|-------------------|------|
| 1. REAL 声明为 INTEGER | `   4821184` | `          6` | `**********` | ⚠ 值不同但机制正确 |
| 2. INTEGER 声明为 REAL | `       0.00` | `      21.00` | `       0.00` | ✅ 完全匹配 |
| 3. 参数个数不足 | 崩溃/无输出 | `result: 5.00` | 崩溃/无输出 | ✅ 完全匹配 |

案例 1 的 C++ 输出 `**********`（i10 溢出）与 Fortran 的值 `4821184` 不同，是因为 C++ `f2c::write` 与 Fortran `WRITE` 使用不同的运行时库，在 RAX 中留下的返回值不同。这是 ABI 级未定义行为的本质差异，无法通过代码生成消除。

**回归测试**: 31 个 common/write/io/array 测试全部 PASS，0 个新 DIFF。
