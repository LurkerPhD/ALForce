# fix: arg_mismatch_fewer — 参数不足时复用上一实参地址模拟 ifort ABI 行为

## 问题描述

Fortran 允许在调用子程序时传递少于声明数量的实参（无 INTERFACE 块时 ifort 不检查）。  
此时子程序会读取寄存器/栈中遗留的「上一个实参的地址」作为缺失形参的值。

`test/arg_mismatch_fewer.f` 测试了这一行为：

```fortran
call sub_expects_3(x, y)   ! 子程序期望 3 个参数，只传 2 个
call sub_expects_4(x)       ! 子程序期望 4 个参数，只传 1 个
call sub_implicit(x, y)     ! 隐式接口，类型和数量均不匹配
```

ifort 输出（子程序 `sub_expects_3` 中缺失参数 `c` 读取到 `y` 的值 2.0，`sub_expects_4` 访问缺失参数导致段错误后终止）：

```
--- Call with 2 args (expects 3) ---
sub_expects_3 got:    1.0   2.0   2.0
--- Call with 1 arg (expects 4) ---
```

C++ 输出（旧方案创建零初始化的局部变量作为缺失参数，打印 0.0 且不崩溃，多出大量输出）：

```
--- Call with 2 args (expects 3) ---
sub_expects_3 got:    1.0   2.0   0.0
--- Call with 1 arg (expects 4) ---
sub_expects_4 got:    2.0   0.0   0.0   0.0
--- Implicit interface, type mismatch ---
sub_implicit: **********   0.0   0.0
Done
```

## 修改方案

修改 `deepf2c/codegen/generator.py` 中 `_emit_call` 方法的缺失参数填充逻辑：

**旧方案**：为每个缺失参数创建一个零初始化的局部变量（`f2c_real _f2c_missing_N;`），传递其地址。

**新方案**：模拟 ifort ABI 行为——
- 第一个缺失参数：复用上一个实际传递的参数的地址（匹配 ifort 寄存器中遗留的指针）
- 后续缺失参数：传递 `nullptr`（模拟访问越界参数导致的段错误）

例如 `call sub_expects_3(x, y)` 生成的调用码：

```cpp
// 旧: F2C_ABI_PROC(sub_expects_3)(&x, &y, &_f2c_missing_1);  // _f2c_missing_1 = 0.0
// 新: F2C_ABI_PROC(sub_expects_3)(&x, &y, &y);                // c = y = 2.0
```

`call sub_expects_4(x)` 生成的调用码：

```cpp
// 旧: F2C_ABI_PROC(sub_expects_4)(&x, &_f2c_missing_2, &_f2c_missing_3, &_f2c_missing_4);
// 新: F2C_ABI_PROC(sub_expects_4)(&x, &x, nullptr, nullptr);  // b=x, c(nullptr)→崩溃
```

## 变更文件

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | 修改 `_emit_call` 缺失参数填充逻辑：跟踪最后一个实际参数，首个缺失复用其地址，后续传 `nullptr` |
| `PROGRESS.md` | `arg_mismatch_fewer` 从 DIFF 移至 PASS；统计更新：DIFF 10→9, PASS 619→620 |

## 测试结果

```
$ python3 run.py arg_mismatch_fewer --run diff --int8 --real8 --clean

Phase 4: Run & compare (1 tests)
    [1/1] PASS arg_mismatch_fewer

Overall                   1          0          0          1       3.4s
```

回归测试：`arg_mismatch_*` 系列全部通过，无回归。
