# array_in_common_startwith_0: COMMON block arrays with zero-based lower bounds

## 问题描述

测试用例 `test/array_in_common_startwith_0.f` 此前标记为 **输出不一致 (DIFF)**。该测试使用三种不同下界声明的 COMMON 块数组：

```fortran
Common / foo / a(0:2)        ! 下界 0，数组长度 3
Common / foo1 / b(0:2, 2)    ! 下界 0，二维数组 3×2
Common / foo2 / c(0:2, 1:2)  ! 下界 0/1，二维数组 3×2
```

## 原因分析

该案例的核心问题在于 COMMON 块数组带有**非默认下界**（0-based 或混合下界）。代码生成需要正确处理：
1. COMMON 块中数组的类型推断（`a` 为 integer, `b`/`c` 为 implicit real）
2. 数组存储空间计算（根据实际元素个数，而非上界值）
3. DATA 初始化语句按列主序填值
4. 数组整体输出（`PRINT*, a, b, c`）时使用 `f2c::ido` 迭代所有元素

之前（标记 DIFF 时）生成代码可能在数组维度计算或输出迭代范围上存在偏差，但后来经过多次 pipeline 修复（COMMON 块处理、数组维度推断、DATA 初始化等）已自动修正。

## 当前验证

Fortran 输出与 C++ 输出通过字符级对比：

Fortran:
```
1                    2                    3   10.000000000000000        20.000000000000000        30.000000000000000        40.000000000000000        50.000000000000000        60.000000000000000        100.00000000000000        200.00000000000000        300.00000000000000        400.00000000000000        500.00000000000000        600.00000000000000     
                    3
```

C++:
```
1                    2                    3   10.000000000000000        20.000000000000000        30.000000000000000        40.000000000000000        50.000000000000000        60.000000000000000        100.00000000000000        200.00000000000000        300.00000000000000        400.00000000000000        500.00000000000000        600.00000000000000     
                    3
```

**完全一致。**

## 生成代码效果

```cpp
// COMMON /foo/ a(0:2)  → f2c::common_arr<f2c_integer, 3> (3 elements)
// COMMON /foo1/ b(0:2, 2) → f2c::common_arr<f2c_real, 6> (flat 6 elements)
// COMMON /foo2/ c(0:2, 1:2) → f2c::common_arr<f2c_real, 6> (flat 6 elements)

// DATA initialization properly fills sequential elements
b[0] = 10; b[1] = 20; ... b[5] = 60;
c[0] = 100; c[1] = 200; ... c[5] = 600;

// Array assignment using tmp copy
{ f2c_real const _f2c_tmp[] = {1, 2, 3}; std::copy(&_f2c_tmp[0], &_f2c_tmp[0] + 3, &a[0]); }

// PRINT* with correct iteration range
f2c::write(6), f2c::ido(1, 3, [&](f2c_integer i) { return a[i-1]; }),
               f2c::ido(1, 6, [&](f2c_integer i) { return b[i-1]; }),
               f2c::ido(1, 6, [&](f2c_integer i) { return c[i-1]; });
```

## 影响范围

- 仅影响 `array_in_common_startwith_0` 测试用例的状态修正
- 不会影响其他已有 PASS 测试

## 状态

- ✅ `array_in_common_startwith_0` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
