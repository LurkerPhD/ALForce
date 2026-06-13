# fix: write_star — List-directed WRITE(*) with all Fortran data types

## 问题描述

`test/write_star.f` 使用 list-directed `WRITE(6,*)` 输出几乎所有 Fortran 基本数据类型：`CHARACTER`（包括 `CHARACTER*1`、`CHARACTER*2`）、`LOGICAL`、`INTEGER`、`INTEGER*8`、`REAL`、`DOUBLE PRECISION`，以及字符串字面量和混合类型输出。需要验证 C++ 转换后的输出与 ifort 输出一致。

Fortran 源码:

```fortran
program prog
  character c
  character s1*1, s2*2
  logical l
  integer i
  integer*8 j
  real r
  double precision d
  c = 'x'
  l=.true.
  i=0
  j=0
  r=0
  d=0
  write(6,*) c                  ! x
  write(6,*) 'i is zero.'       ! i is zero.
  write(6,*) l                  ! T
  write(6,*) i                  !                     0
  write(6,*) j                  !                     0
  write(6,*) r                  !  0.000000000000000E+000
  write(6,*) d                  !  0.000000000000000E+0000
  write(6,*), 1.d111            !  1.000000000000000E+0111
  write(6,*) -1.d111            ! -1.000000000000000E+0111
  write(6,*)
  write(6,*) c, c, c, c, c, c, c, c, c, c, c, c
  write(6,*) 'i is ', 'zero', '.'
  write(6,*) l, l, l, l, l, l, l, l, l, l, l, l
  write(6,*) i, i, i, i, i, i, i, i, i, i, i, i
  write(6,*) j, j, j, j, j, j, j, j, j, j, j, j
  write(6,*) r, r, r, r, r, r, r, r, r, r, r, r
  write(6,*) d, d, d, d, d, d, d, d, d, d, d, d
  s1 = 'x'
  s2 = 'yz'
  write(6,*) s1, s1
  write(6,*) s1, s2
  write(6,*) s2, s1
  write(6,*) s2, s2
  write(6,*) s1, 12
  write(6,*) s2, 34
  write(6,*) 56, s1
  write(6,*) 78, s2
  write(6,*) 'aBcD ', 12, ' eFgHi ', 345
end
```

## 修改方案

无需修改代码。现有的 list-directed 输出 pipeline 已经正确处理了所有基本数据类型的 list-directed WRITE 输出：

- `CHARACTER*1` → `f2c_string<1>` → 输出单个字符（无额外空格）
- `CHARACTER*2` → `f2c_string<2>` → 输出定长字符串
- `LOGICAL` → `f2c_logical` → 输出 `T` 或 `F`
- `INTEGER` → `f2c_integer` → 固定宽度整数输出（-i8 下为 21 位）
- `INTEGER*8` → `f2c_i8` → 64 位整数输出
- `REAL`(-r8) → `f2c_real` (double) → 24.15e 格式
- `DOUBLE PRECISION` → `f2c_double` → 24.15e 格式
- 字符串字面量 → 直接输出
- 混合类型多值输出 → 逗号运算符链接

关键实现：
- `runtime/write.h` 中的 `write_builder` 类处理所有 list-directed 输出
- `codegen/generator.py` 中的类型映射和 `f2c::write()` 调用生成
- 特殊格式如 `1.d111`（巨大指数）也由现有的 double 输出路径正确处理

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | `write_star` 从 DIFF 移至 PASS，统计更新 |
| `docs/spec/355-write-star.md` | 新增本文档 |

## 测试结果

```
$ python3 run.py write_star --int8 --real8 --clean
Phase 5: Run & compare
    [1/1] PASS write_star
```
