# fix: write_double — list-directed double precision output already supported

## 问题描述

`test/write_double.f` 使用 `IMPLICIT DOUBLE PRECISION (A-Z)` 声明，输出 40 个不同数量级的双精度浮点数，覆盖从 `1.234e-3` 到 `1.234e+37` 的宽范围。

Fortran 源码 (`test/write_double.f`)：
```fortran
      program main
        implicit double precision (a-z)
        double_1 = 0.001234567890123456789012345678901234567890
        ...
        write(*,*) double_1
        ...
      end
```

该案例已在 `PROGRESS.md` 的 ⚠ 输出不一致 (DIFF) 分类中被标记为 `[ ]`，但实际测试可以通过。

## 修改方案

无需修改代码。该案例已被现有 pipeline 正确支持：

1. `implicit double precision (a-z)` 声明中使用的隐式类型已被 parser 正确解析为 `f2c_double` 类型。
2. 列表导向输出的 list-directed 格式 `% 24.15e` 已通过已有 runtime 支持（`write.h` / `io.h`），能够准确处理从 `1.234e-3` 到 `1.234e+37` 的所有输出格式。
3. 生成的 C++ 代码干净，无冗余辅助代码。

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | `write_double` 从 DIFF 分类移至 PASS 分类，更新统计表 |
| `docs/spec/352-write-double.md` | 新增本文档 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean write_double
...
[1/1] PASS write_double
```
