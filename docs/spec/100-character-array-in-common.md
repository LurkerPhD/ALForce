# character_array_in_common: CHARACTER array in COMMON block with DATA initialization

## 问题描述

测试用例 `test/character_array_in_common.f` 在 PROGRESS.md 中标记为"输出不一致"，但实际已 PASS。Fortran 代码如下：

```fortran
subroutine bar
  implicit none
  common /foo/ char_array
  character*5 char_array(6)

  data char_array /'11111',
 *  '22222',
 *  '33333',
 *  '44444',
 *  '55555',
 *  '66666'/
  
  print*, char_array(3)
  end

program main
  implicit none
  common /foo/ char_array
  character*5 char_array(6)

  call bar

  print*,char_array(4)

  end
```

主程序通过 COMMON 块 `/foo/` 与子程序 `bar` 共享 `CHARACTER*5` 数组（6 个元素）。`bar` 用 DATA 语句初始化数组，主程序调用 `bar` 后输出。

## 状态确认

该案例在之前的开发迭代中已被正确处理，只是 PROGRESS.md 的 checkbox 未更新为已完成状态。

## 生成代码效果

生成的 C++ 代码正确使用 `common_blocks.h` / `common_blocks.cpp` 中的 COMMON 块共享机制，`char_array` 通过 `foo_` 原始字节缓冲区映射为 `f2c::fstring<5>` 数组引用：

```cpp
// subroutine bar
f2c::fstring<5>(&char_array)[6] = *reinterpret_cast<f2c::fstring<5>(*)[6]>(foo_ + 0);
char_array[0] = "11111";
char_array[1] = "22222";
char_array[2] = "33333";
char_array[3] = "44444";
char_array[4] = "55555";
char_array[5] = "66666";
f2c::write(6), char_array[(3 - 1)];
```

输出对比一致：
```
 33333
 44444
```

## 影响范围

- 仅更新 PROGRESS.md 状态
- 该案例原本已在 PASS 行列，无需修改任何代码

## 状态

- ✅ `character_array_in_common` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
