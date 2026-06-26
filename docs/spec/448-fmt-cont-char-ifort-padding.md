# 修正 FORMAT 跨行字符字面量的 ifort 列填充行为

## 问题描述

spec #100 修复了固定格式 FORMAT 中跨行字符字面量的列填充问题：将行填充到 72 列后再拼接续行。但该修复假设 gfortran 和 ifort 行为一致，实际上两者不同：

- **gfortran**：保留列填充空格（符合 F77 标准 §3.3.3）
- **ifort**：不保留列填充空格（deepf2c 默认编译器）

因此 `gap_fmt_cont_char` 测试在 `--fc ifort` 下依然 DIFF：
- ifort 输出：`LOSSDIFFUSION`（无空格）
- deepf2c 输出：`LOSS      DIFFUSION`（6 个空格 = 72 - 66 列填充）

## 根因

`src/steps/step2_preproc.py` 的 `_join_fixed_format()` 对所有行无条件填充到 72 列，包括字符字面量内部的续行。ifort 不保留字符字面量内部的列填充空格。

## 修改

文件：`src/steps/step2_preproc.py`

在续行拼接时，如果当前处于字符串字面量内部（`_is_inside_string` 返回 True），则：
1. 从 `result[-1]` 末尾移除前一行添加的列填充空格（`72 - prev_orig_len`）
2. 从当前续行片段 `stmt` 末尾移除本行添加的列填充空格（`72 - cur_orig_len`）

非字符串续行（如 `DIMENSION` + `NUMS` → `DIMENSION NUMS`）仍保留填充以正确分隔 token。

## 测试

- `pypy3 run.py gap_fmt_cont_char --int8` → PASS
- `pypy3 run.py --int8` 全量回归：736 测试，706 PASS，1 DIFF（hollerith，预存），0 FAIL
- `pypy3 run.py`（i4）全量回归：736 测试，706 PASS，1 DIFF（hollerith，预存），0 FAIL
