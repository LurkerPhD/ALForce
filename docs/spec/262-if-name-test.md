# fix: if_name_test — 变量名包含 `if` 前缀时的标识符解析

## 问题描述

Fortran 源文件 `test/if_name_test.f` 中声明了一个名为 `ifxxx` 的整型变量。`if` 是 Fortran 关键字（条件分支语句），但 `ifxxx` 是合法的用户标识符。转换管道需要正确区分 `if` 关键字和以 `if` 开头的变量名，避免将赋值语句 `ifxxx = ...` 误解析为 `if` 条件语句。

Fortran 源代码如下：

```fortran
program main_program
    implicit none
    integer :: i, ifxxx
    integer :: a
    common /test/ a(100)

    do i = 1, 100
        a(i) = i
    end do

    ifxxx = a(5) + a(10) + a(11) + a(12)
    print *, "初始计算结果: ", ifxxx

    call modify_array()

    ifxxx = a(5) + a(10) + a(11) + a(12)
    print *, "修改后计算结果:  ", ifxxx
end program main_program
```

预期输出（ifort）：
```
  初始计算结果:                     38
  修改后计算结果:                     150
```

## 修改方案

该案例无需代码修改。Pratt 表达式解析器在词法分析阶段已将 `ifxxx` 正确识别为标识符（identifier）而非关键字 `if`。词法分析器在匹配关键字时要求完整匹配并检查后续字符是否为非字母数字，因此 `if`（完整匹配）作为关键字，而 `ifxxx`（`if` 后紧跟字母 `x`）被正确归类为标识符。

具体逻辑在 `lexer/lexer.py` 的关键字匹配中：匹配到 `if` 后，会检查下一个字符是否仍为字母/数字/下划线，如果是则作为标识符而非关键字处理。

## 变更文件

无代码变更。

## 测试结果

```
$ python3 run.py if_name_test --int8 --real8 --clean

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] if_name_test ... ✓
Phase 2: CMake configure ... ✓
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_if_name_test_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS if_name_test

Overall: 1 PASS
```
