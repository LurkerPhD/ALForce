# fix: logical_star_4 — `logical(kind=4)` 声明与关系表达式赋值

## 问题描述

`test/logical_star_4.f` 使用 `logical(kind=4)` 声明变量并赋值关系表达式 (`4 .eq. 1`)，在早期版本中该案例被标记为 convert 失败。

Fortran 源代码如下：

```fortran
      program tmp
        logical(kind=4):: useNCSsol
        useNCSsol = 4 .eq. 1
        if(useNCSsol)then
          print *, "ture"
        else
          print *, "false"
        endif
      end program tmp
```

## 当前状态

该案例在现有 pipeline 中可直接正确转换，无需任何代码修改。`logical(kind=4)` 被正确映射为 `f2c_logical`，关系表达式 `4 == 1` 被正确生成为 `f2c_logical(4 == 1)`，输出为 `false`。

## 变更文件

无代码变更。

## 验证结果

```text
$ python3 run.py logical_star_4 --int8 --real8 --clean

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] logical_star_4 ... ✓
Phase 2: CMake configure ... ✓
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_logical_star_4_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS logical_star_4

Overall: PASS
```
