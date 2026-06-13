# fix: call_matmul_para — 列表导向输出中 DOUBLE PRECISION 零值字段宽度修正

## 问题描述

`test/call_matmul_para.f` 中，三个 `DOUBLE PRECISION` 二维数组初始值（全零）通过 `PRINT *, M1` 输出。转换后的 C++ 代码输出中，零值之间缺少分隔空格，导致输出与 ifort 不一致：

```fortran
program call_matmul
    DOUBLE PRECISION CONV(12,12),MGCONV(12,12),M1(12,12)
    M1 = matmul(TRANSPOSE(CONV),MGCONV)
    print *, M1
end program call_matmul
```

ifort 输出（每行 3 个零，各占 24 字符宽字段）：
```
  0.000000000000000E+000  0.000000000000000E+000  0.000000000000000E+000
```

C++ 输出（零值连续拼接，无分隔符）：
```
0.000000000000000E+0000.000000000000000E+0000.000000000000000E+000
```

## 修改方案

`fortran_list_real<15>()` 函数中 `FieldWidth` 设为 22，但 ifort `-r8` 模式下 DOUBLE PRECISION 列表导向输出使用 24 字符宽的字段（2 个前导空格 + 22 字符数值）。零值字符串恰好 22 字符，无前导空格，后续值直接拼接。

将 `FieldWidth` 从 22 改为 24，并在 `write_one_default` 中同步更新 `est`（行折绕估计宽度）和 `col_pos`（列位置跟踪）为 24。

### 变更细节

`deepf2c/runtime/write.h`:

| 位置 | 改前 | 改后 |
|------|------|------|
| `fortran_list_real` FieldWidth (SigDigits≠9) | 22 | 24 |
| `write_one_default` f2c_real est (F2C_REAL_IS_DOUBLE) | 25 | 24 |
| `write_one_default` f2c_double est | 25 | 24 |
| `write_one_default` f2c_real col_pos (F2C_REAL_IS_DOUBLE) | 25 | 24 |
| `write_one_default` f2c_double col_pos | 25 | 24 |

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/write.h` | `fortran_list_real` FieldWidth 22→24；`write_one_default` 中 `est` 25→24、`col_pos` 25→24 |
| `PROGRESS.md` | `call_matmul_para` 从 `⚠ 输出不一致` 移至 `✅ 已完成`，更新统计表 |
| `docs/spec/282-call-matmul-para.md` | 新增本文档 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean call_matmul_para
Phase 4: Run & compare ... PASS call_matmul_para
```

回归验证（已有 PASS 测试未受影响）：
```
$ python3 run.py --fc ifort --int8 --real8 --clean add_reals array_ops
Phase 4: Run & compare ... PASS add_reals PASS array_ops
```
