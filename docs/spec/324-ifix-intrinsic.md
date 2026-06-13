# fix: ifix — IFIX intrinsic truncation-to-integer support

## 问题描述

`test/ifix.f` 使用了 F77 `IFIX` 内建函数，将 REAL 转换为 INTEGER 并截断小数部分：

```fortran
program prog
  INTEGER :: I
  REAL    :: X
  
  X = 3.7
  I = IFIX(X)  ! I = 3
  
  X = -2.9
  I = IFIX(X)  ! I = -2
  
  print*,I
end
```

期望输出：`-2`（第二个赋值覆盖第一个）。

## 修改方案

无需代码修改。`IFIX` 已在以下位置获得支持：

1. **`deepf2c/ast_nodes.py`** (line 614) — `FORTRAN_INTRINSIC_TO_C` 映射表中将 `"IFIX"` 映射为 `"static_cast<f2c_integer>"`。`static_cast<f2c_integer>` 对正负数均向零截断，与 Fortran `IFIX` 语义一致。
2. **`deepf2c/runtime/intrinsics.h`** (line 314) — 提供 `inline f2c_integer ifix(f2c_real a)` 运行时后备函数，同样使用 `static_cast<f2c_integer>(a)`。

生成的 C++ 代码直接将 `IFIX(X)` 展开为 `static_cast<f2c_integer>(x)`，无需额外头文件或辅助代码。

## 测试结果

```text
$ python3 run.py --fc ifort --int8 --real8 --clean ifix
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS ifix
...
```

ifort 平台 PASS。
