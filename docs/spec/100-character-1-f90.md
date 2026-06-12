# character_1_f90: CHARACTER(1) output with list-directed WRITE

## 问题描述

测试用例 `test/character_1_f90.f` 原本处于 DIFF（输出不一致）状态。Fortran 代码如下：

```fortran
program prog
character(1) str
str = 'x'
write(6, *) str
end
```

使用 `character(1)`（F90 自由格式语法）声明长度为 1 的字符变量，赋值后通过 `write(6, *)` 输出。

## 分析与定位

该用例之前的失败是因为生成的 C++ 代码在处理 `character(1)` 声明时存在问题。`character(1) str` 等价于 `character*1 str`，应生成 `f2c::fstring<1>` 类型，并用 `f2c::write(6), str;` 输出。

经排查，之前已完成的修改（character*1 array passing fix 等）已经覆盖了 `character(1)` 声明的处理路径，生成的 C++ 代码正确：

```cpp
f2c::fstring<1> str = {};
str = 'x';
f2c::write(6), str;
```

## 生成代码效果

```cpp
f2c::fstring<1> str = {};
str = 'x';
f2c::write(6), str;
return 0;
```

输出 `x`，与 Fortran 结果一致。

## 影响范围

- 仅影响 `character(1)` 声明的输出用例
- 不影响其他已有 PASS 测试

## 状态

- ✅ `character_1_f90` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
