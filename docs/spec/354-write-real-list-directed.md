# fix: write_real — List-directed real output for various magnitudes

## 问题描述

`test/write_real.f` 使用 list-directed `WRITE(*,*)` 输出 20 个不同数量级的 `real` 变量（从 1.234E-3 到 1.234E17）。需要验证 C++ 转换后的输出与 ifort 输出一致。

Fortran 源码:

```fortran
program main
  real real_1
  real real_2, real_3, real_4, real_5

  real_1 = 0.00123456789012345678
  real_2 = 0.123456789012345678
  ...
  real_20 = 123456789012345678.

  write(*,*) real_1
  ...
  write(*,*) real_20
end
```

## 修改方案

无需修改代码。现有的 list-directed 输出 pipeline 已经正确处理了各种数量级的 real 值输出。对于 `-r8` (`--real8`) 模式，`real` 被映射为 `double`，list-directed 格式使用 24.15e 宽度，与 ifort (2021.4.0) 的输出一致。

关键实现：
- `runtime/write.h` 中的 `write_builder` 类处理 list-directed real 输出
- `codegen/generator.py` 中的类型映射 `real → double` (当 `--real8`)

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | `write_real` 从 DIFF 移至 PASS |
| `docs/spec/354-write-real-list-directed.md` | 新增本文档 |

## 测试结果

```
$ python3 run.py write_real --int8 --real8 --clean --compare-mode live
Phase 5: Run & compare
    [1/1] PASS write_real
```
