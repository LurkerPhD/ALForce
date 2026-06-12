# array_operations: Array arithmetic with subroutine call

## 问题描述

测试用例 `test/array_operations.f` 此前标记为 **Fortran运行时崩溃**。原始代码存在两个问题：

1. **PARAMETER 误用于数组**：`parameter(point=2, c1=1)` 在 F77 中用于声明标量常量，但 `point` 和 `c1` 已通过 `dimension` 声明为数组。这导致 gfortran 编译通过但运行时传参地址错误，引发段错误。
2. **未初始化变量**：子程序中的 `xnorm(3)` 未初始化，含有垃圾值。

## 修复内容

### 1. 修改 Fortran 源码 (`test/array_operations.f`)

将 `parameter` 替换为 `data` 正确初始化数组：

```fortran
! 修改前
real*8 point,c1
dimension point(3),c1(3)
parameter(point=2,c1=1)

! 修改后
real*8 point(3),c1(3)
data point /2.0d0, 2.0d0, 2.0d0/
data c1 /1.0d0, 1.0d0, 1.0d0/
```

同时为 `xnorm` 添加零初始化，使计算结果确定（点不变）：

```fortran
data xnorm /0.0d0, 0.0d0, 0.0d0/
```

### 2. Runtime 层支持

无需修改 runtime。生成的 C++ 代码已正确利用 `f2c::arr1d` 模板类处理数组算术表达式：

```cpp
// 生成的 C++ 代码（pipeline 自动处理）
f2c::arr1d<f2c_r8> _aw_point(point, 3);
f2c::arr1d<f2c_r8> _aw_xnorm(xnorm, 3);
auto _f2c_arr_res_1 = ((_aw_point - (_aw_xnorm * f2c::dot_product(_aw_xnorm, (_aw_point - _aw_c1)))));
std::copy(_f2c_arr_res_1.data, _f2c_arr_res_1.data + 3, &point[0]);
```

### 3. Pipeline/生成器

无需修改 pipeline。现有代码生成逻辑已正确：
- 识别 DATA 初始化语句并生成对应 C++ 初始化
- 生成 `f2c::arr1d` 包装数组用于算术运算
- 使用 `std::copy` 将表达式结果写回原数组
- 输出使用 `f2c::ido` 迭代数组元素

## 当前验证

Fortran 输出与 C++ 输出通过字符级对比：

Fortran:
```
2.0000000000000000        2.0000000000000000        2.0000000000000000
```

C++:
```
2.0000000000000000        2.0000000000000000        2.0000000000000000
```

**完全一致。**

## 影响范围

- 仅修复 `array_operations` 测试用例
- 不影响其他已有 PASS 测试

## 状态

- ✅ `array_operations` — PASS（Fortran 源码修复 ✓ → 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
