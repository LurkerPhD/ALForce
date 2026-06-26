# 跨行字符字面量在 FORMAT 中的列填充

## 问题描述

在固定格式 (fixed-format) Fortran 中，FORMAT 语句的字符字面量 (character literal) 跨行时，编译器会将每行的第 7-72 列（共 66 个字符）拼接成完整的逻辑行，不足 72 列的行会在末尾用空格填充。deepf2c 的预处理器在拼接续行时未进行列填充，导致 FORMAT 中跨行的字符串中间丢失了空白。

例如 FORMAT 语句：
```fortran
  430 FORMAT(5X,'STREAM  INLET   OUTLET  CASCADE   DIFF       LOSS
     1DIFFUSION  BLADE  INCIDENCE  EXPANSION INLET  EXPANDED SHOCK   TOT
     2AL',...)
```

gfortran 输出：`LOSS   DIFFUSION`（3个空格）
deepf2c 原先输出：`LOSSDIFFUSION`（无空格）

## 根因

`src/steps/step2_preproc.py` 的 `_join_fixed_format()` 函数在拼接续行时，直接使用 `line[6:]` 取续行的列 7 及之后内容拼接到前一行末尾。然而 Fortran 固定格式要求每行必须视为 72 列宽（列 1-72），不足 72 列的行自动填充空格。对于跨行的字符字面量，前一行的列填充空格必须保留在续行连接结果中。

## 修改

文件：`src/steps/step2_preproc.py`

在 `_join_fixed_format()` 函数中，对所有行（包括首行和续行）在加入逻辑行之前先填充到 72 列。

```python
# 将行填充到 72 列（固定格式：每行贡献列 7-72，共 66 个字符）
if len(line) < 72:
    line = line + ' ' * (72 - len(line))
```

这一修改确保续行拼接时，前一行的列 72 填充空格得以保留，与 gfortran 的行为一致。但 ifort 不保留字符字面量内部的列填充空格（见 spec #448 后续修正）。

## 测试

- 新增测试: `tests/gap_fmt_cont_char.f` — 验证 FORMAT 中跨行字符字面量的列填充
- 验证: `pypy3 run.py gap_fmt_cont_char --int8 --fc gfortran` → PASS
- 全量回归: `pypy3 run.py --int8 --fc gfortran` → 617/661 PASS, 44 DIFF（无新增 DIFF）
