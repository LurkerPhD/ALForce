# do_label_4：Arithmetic IF 正分支跳转 DO 循环终标

## 问题描述

测试 `do_label_4.f` 的 Fortran 代码中包含一个 Arithmetic IF 语句，
其中正分支（`I > 0`）的目标标签与外层 DO 循环的结束标签相同：

```fortran
DO 360 I=-1,1
IF(I) 340,360,360
  340 print *, 'I = ', I
360 CONTINUE
```

在之前的代码中，`pos_label` 分支始终被无条件生成为 `goto label_360;`，
但 `label_360` 是 DO 循环的终结标签，在 C++ 中被转换为 `label_360_cont:`，
因此编译器报错 `label 'label_360' used but not defined`。

## 修改

**`src/codegen/generator.py`** — `_emit_arithmetic_if` 方法

为 `pos_lbl` 分支添加与 `zero_lbl`、`neg_lbl` 相同的 DO 循环标签检测逻辑：

- 若 `pos_lbl` 等于当前 DO 循环标签且循环终结语句为 CONTINUE → 生成 `continue;`
- 若 `pos_lbl` 属于某个 DO 循环标签且终结语句为 CONTINUE → 生成 `goto label_N_cont;`
- 否则保持原逻辑 `goto label_N;`

## 测试结果

- `do_label_4`: PASS (--int8)
- 全量回归 (--int8): 710 PASS, 0 DIFF, 1 FAIL（do_label_goto_2 为已知问题）
- 全量回归 (i4): 710 PASS, 0 DIFF, 1 FAIL（do_label_goto_2 为已知问题）
