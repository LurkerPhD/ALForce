# fix: cabs/cdabs — CABS and CDABS intrinsic function support

## 问题描述

`test/cabs.f` 包含 CABS 和 CDABS 复绝对值 intrinsic 函数调用：

```fortran
PROGRAM CABS_example
  COMPLEX Z
  DOUBLE COMPLEX ZD
  REAL RESULT
  DOUBLE PRECISION RESULT_D

  Z = (3.0, 4.0)  ! 定义复数 3 + 4i
  RESULT = CABS(Z)  ! 调用 CABS 函数计算复数的绝对值

  ZD = (3.0, 4.0)  ! 定义复数 3 + 4i
  RESULT_D = CDABS(Z)  ! 调用 CDABS 函数计算双精度复数的绝对值

  PRINT *, 'The absolute value of the complex number is: ', RESULT
  PRINT *, 'The absolute value of the complex number is: ', RESULT_D
END
```

该测试被列入 `run_blacklist.json` ifort 黑名单。C++ 编译失败，错误信息：

```
error: no matching function for call to 'abs(f2c_dcomplex&)'
result = (std::abs(z)).r;
```

两个问题：
1. `CABS` 映射为 `std::abs`，但 `f2c_dcomplex` 是自定义 struct（`{ f2c_double r, i; }`），不是 `std::complex<double>`，`std::abs` 无法接受 `f2c_dcomplex` 参数
2. `CDABS` 未出现在 `FORTRAN_INTRINSIC_TO_C` 映射表中，被当作外部函数调用
3. 代码生成器在 `_emit_assignment_rhs` 中对含复数引用的值添加了 `.r` 后缀，但 `CABS`/`CDABS` 返回标量（复数的模），不应有 `.r` 后缀

## 修改方案

1. 将 `CABS` 的映射从 `std::abs` 改为 `f2c::abs` — `f2c::abs` 在 `runtime/intrinsics.h` 已有针对 `f2c_complex` 和 `f2c_dcomplex` 的重载，返回标量实数值
2. 新增 `CDABS` 到 `FORTRAN_INTRINSIC_TO_C` 映射表，同样映射为 `f2c::abs`
3. 在 `codegen/generator.py` 的 `.r` 后缀添加逻辑中排除 `std::abs(` 和 `f2c::abs(` — 因为这两个函数无论输入类型如何，始终返回标量值

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/ast_nodes.py` | `CABS` 映射从 `std::abs` 改为 `f2c::abs`；新增 `CDABS` → `f2c::abs` |
| `deepf2c/codegen/generator.py` | 在 `_emit_assignment_rhs` 中添加 `std::abs(` 和 `f2c::abs(` 排除条件，防止错误添加 `.r` 后缀 |
| `docs/spec/358-cabs-cdabs-intrinsic-fix.md` | 新增：本说明文档 |
| `PROGRESS.md` | cabs 从 ⊘ 黑名单移至 ✅ 已完成；更新统计表（黑名单 61→60，PASS 623→624） |

## 测试结果

```
python3 run.py --fc ifort --int8 --real8 --clean cabs
```

输出对比 PASS。生成的 C++ 代码：

```cpp
z = f2c_dcomplex{3.0, 4.0};
result = f2c::abs(z);
zd = f2c_dcomplex{3.0, 4.0};
result_d = f2c::abs(z);
```

C++ 输出与 ifort 一致。
