# arg_mismatch_type: 实参类型不匹配的位模式重解释

## 问题描述

测试用例 `test/arg_mismatch_type.f` 之前被标记为「输出不一致」，但实际上生成的 C++ 代码已能正确处理 Fortran 中通过实参类型不匹配进行位重解释（type-punning）的场景。Fortran 代码如下：

```fortran
subroutine sub_use_real(r)
  real r
  write(6, '(f10.2)') r
end

subroutine sub_use_int(n)
  integer n
  write(6, '(i10)') n
end

subroutine sub_use_double(d)
  double precision d
  write(6, '(f15.5)') d
end

program prog
  integer ival
  real rval
  ival = 1078530011     ! 约等于 3.14 的 IEEE 754 位表示
  call sub_use_real(ival)   ! INTEGER 传给 REAL 形参
  rval = 3.14
  call sub_use_int(rval)    ! REAL 传给 INTEGER 形参
  rval = 1.5
  call sub_use_double(rval) ! REAL 传给 DOUBLE PRECISION 形参
end
```

## 分析

这种模式在 ifort 环境下较为常见，用于类型双关（type punning）、字节操作等底层技巧。Fortran 按引用传递参数，不进行类型检查，因此调用者传递什么类型的实参，被调用者就按自己的类型去解释对应的内存。

### ABI 兼容性分析

DeepF2C 使用 `void*` 参数策略：

```cpp
void F2C_ABI_PROC(sub_use_real)(void* _p_r) {
    f2c_real& r = *static_cast<f2c_real*>(_p_r);
    f2c::write(6, "(f10.2)"), r;
}
```

主程序调用时传递 `&ival`（`f2c_integer*`），被自动隐式转换为 `void*`，然后 `sub_use_real` 将其 `static_cast` 为 `f2c_real*`—— 这正是位重解释（type punning），与 Fortran 的行为完全一致。

### 编译选项影响

启用了 `--int8` 和 `--real8` 后：
- `f2c_integer` = `int64_t`（与 gfortran `-fdefault-integer-8` 一致）
- `f2c_real` = `double`（与 gfortran `-fdefault-real-8` 一致）
- `f2c_double` = `double`（与 gfortran `-fdefault-real-8` 一致）

在此选项下，`REAL` 和 `DOUBLE PRECISION` 类型相同（都是 8 字节），因此 `call sub_use_double(rval)` 传递 8 字节的 `f2c_real` 给期望 8 字节的 `f2c_double`，不会读取越界。

## 状态

- ✅ `arg_mismatch_type` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
